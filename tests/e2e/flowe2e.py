"""helpers for driving flow-cli against a fake-openai mock.

each run gets a scratch working directory holding only a `user_nodes` symlink,
so the node registry resolves while the repo's own .env, cache, and
generated_assets are left alone -- the workflows under test write their assets
into the scratch dir instead.
"""

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
CLI = REPO / "target" / "debug" / "flow-cli"
SERVER = REPO / "target" / "debug" / "flow-server"
WORKFLOWS = REPO / "workflows"

sys.path.insert(0, str(REPO.parent / "fake-openai" / "clients" / "python"))
import fakeopenai  # noqa: E402

# every openai node reads its model from FLOW_<NODE>_<INPUT>; the workflows ship
# with the field blank so the environment decides. pin them so a run does not
# depend on whatever the developer's shell has set.
MODEL_ENV = {
    "FLOW_OPENAI_LLM_MODEL": "fake-model",
    "FLOW_OPENAI_TTS_MODEL": "fake-tts",
    "FLOW_OPENAI_TTI_MODEL": "fake-tti",
    "FLOW_OPENAI_STT_MODEL": "fake-stt",
    "FLOW_OPENAI_VOICE_CLONE_MODEL": "fake-tts",
}

RUN_TIMEOUT_S = 120

# the venv `make deps` provisions for the python user nodes. the binaries find it
# through VIRTUAL_ENV, which mise exports in a dev shell -- pinned here so a test
# run does not depend on the suite being started from one.
VENV = REPO / ".venv"


def _venv_env():
    return {"VIRTUAL_ENV": str(VENV)} if VENV.is_dir() else {}

PASS = FAIL = 0


def check(desc, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS: {desc}")
    else:
        FAIL += 1
        print(f"FAIL: {desc}")
        if detail:
            for line in str(detail).rstrip().splitlines():
                print(f"  {line}")


def summary():
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


def available():
    """true when the pieces a run needs are built."""
    return CLI.exists() and SERVER.exists() and fakeopenai.available()


class Run:
    """the result of one flow-cli invocation."""

    def __init__(self, proc, cwd):
        self.returncode = proc.returncode
        self.stdout = proc.stdout
        self.stderr = proc.stderr
        self.cwd = cwd

    @property
    def ok(self):
        return self.returncode == 0

    @property
    def output(self):
        return self.stdout + self.stderr

    def assets(self, suffix=""):
        """files the workflow wrote into the scratch generated_assets dir."""
        d = self.cwd / "generated_assets"
        if not d.is_dir():
            return []
        return sorted(p for p in d.iterdir() if p.name.endswith(suffix))


class Workspace:
    """a scratch cwd for flow-cli runs, torn down on exit."""

    def __init__(self, extra_nodes=None):
        self.dir = None
        # {filename: source} of test-only user nodes, e.g. a probe that reports
        # what the embedded interpreter can import
        self.extra_nodes = extra_nodes or {}

    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="flow-e2e-"))
        # user_nodes is the node registry's search path; docs is read by a
        # workflow that feeds its own scripting guide to the model.
        for name in ("user_nodes", "docs"):
            (self.dir / name).symlink_to(REPO / name)
        if self.extra_nodes:
            # a symlinked dir cannot take extra files, so shadow it with a real
            # one holding a link per shipped node plus the test's own
            (self.dir / "user_nodes").unlink()
            (self.dir / "user_nodes").mkdir()
            for src in (REPO / "user_nodes").iterdir():
                if src.is_file():
                    (self.dir / "user_nodes" / src.name).symlink_to(src)
            for name, source in self.extra_nodes.items():
                (self.dir / "user_nodes" / name).write_text(source)
        # flow-server pre-creates this under its data dir; the rhai
        # save_asset_base64 host fn does not create it itself.
        (self.dir / "generated_assets").mkdir()
        return self

    def __exit__(self, *exc):
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
        return False

    def run(self, base_url, workflow, sets=(), stdout_targets=(), env=None):
        """run a workflow from ./workflows by name, against the given mock."""
        cmd = [str(CLI), "-f", "--cache-file", str(self.dir / "cache.json")]
        for s in sets:
            cmd += ["--set", s]
        for t in stdout_targets:
            cmd += ["--stdout", t]
        cmd.append(str(WORKFLOWS / workflow))

        child_env = dict(os.environ)
        # drop anything inherited that would point a node at a real server
        for k in list(child_env):
            if k.startswith(("FLOW_OPENAI", "OPENAI_")):
                del child_env[k]
        child_env.update(MODEL_ENV)
        child_env.update(_venv_env())
        child_env["OPENAI_API_BASE"] = base_url
        child_env["OPENAI_API_KEY"] = "test"
        child_env.update(env or {})

        proc = subprocess.run(
            cmd,
            cwd=self.dir,
            env=child_env,
            capture_output=True,
            text=True,
            timeout=RUN_TIMEOUT_S,
        )
        return Run(proc, self.dir)

    def wav(self, name="sample.wav", seconds=0.1, rate=16000):
        """write a small silent wav for the AudioInput-driven workflows."""
        path = self.dir / name
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(struct.pack("<h", 0) * int(rate * seconds))
        return path


class Server:
    """a flow-server on a free port with its own data dir, for the http api."""

    def __init__(self, base_url, port=0, env=None):
        self.base_url = base_url
        self.port = port or _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.dir = None
        self.proc = None
        # applied last, over MODEL_ENV; a None value unsets the variable, for a
        # test that needs a node to fall back to its own declared default.
        self.env = env or {}

    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="flow-e2e-srv-"))
        for sub in ("workflows", "user_nodes", "generated_assets"):
            (self.dir / sub).mkdir()
        for src in (REPO / "user_nodes").iterdir():
            if src.is_file():
                shutil.copy(src, self.dir / "user_nodes" / src.name)

        env = dict(os.environ)
        for k in list(env):
            if k.startswith(("FLOW_OPENAI", "OPENAI_")):
                del env[k]
        env.update(MODEL_ENV)
        env.update(_venv_env())
        env["OPENAI_API_BASE"] = self.base_url
        env["OPENAI_API_KEY"] = "test"
        for key, val in self.env.items():
            if val is None:
                env.pop(key, None)
            else:
                env[key] = val
        self.proc = subprocess.Popen(
            [str(SERVER), "--listen", f"127.0.0.1:{self.port}", "--data-dir", str(self.dir)],
            cwd=self.dir,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self.url + "/api/nodes")
        return self

    def __exit__(self, *exc):
        if self.proc:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
        return False

    def write_workflow(self, name, nodes):
        (self.dir / "workflows" / f"{name}.json").write_text(
            json.dumps({"nodes": nodes, "edges": []})
        )

    def input_default(self, node_type, input_name):
        """the default a node declares for an input, as the ui reads it -- shown
        as a placeholder rather than filled in, so the value is never sent."""
        with urllib.request.urlopen(self.url + "/api/nodes", timeout=10) as r:
            specs = json.loads(r.read())
        node_spec = next(n for n in specs if n["name"] == node_type)
        return next(i for i in node_spec["inputs"] if i["name"] == input_name).get("default")

    def options(self, workflow, node_id, input_name, inputs):
        """fetch a dynamic_select's options the way the ui does."""
        url = f"{self.url}/api/workflows/{workflow}/nodes/{node_id}/options/{input_name}"
        req = urllib.request.Request(
            url,
            data=json.dumps({"inputs": inputs}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())


def node(node_id, node_type, inputs):
    """a workflow node entry in the on-disk schema."""
    return {
        "id": node_id,
        "type": node_type,
        "position": {"x": 0.0, "y": 0.0},
        "inputs": inputs,
        "skipCache": False,
        "bypassed": False,
    }


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for(url, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"timed out waiting for {url}")


def node_ids(workflow, node_type):
    """ids of every node of a type in a workflow, for --set targeting."""
    data = json.loads((WORKFLOWS / workflow).read_text())
    return [n["id"] for n in data["nodes"] if n["type"] == node_type]


def chat_bodies(fake):
    """the parsed body of each chat request the mock received."""
    return [c["body"] for c in fake.chat_captures()]


def captured_paths(fake):
    return [c["path"] for c in fake.captures()]
