#!/usr/bin/env python3
"""end-to-end tests for user nodes: every node a shipped workflow names has to
be registered, a python user node must not take ITSELF out of the registry when
an optional third-party dependency is missing, and the interpreter pyo3 embeds
has to offer the same stdlib as the one it was built against.

run with `make test-e2e`."""

import json
import sys
import tempfile
import urllib.request
from pathlib import Path

import flowe2e
from flowe2e import check

# any base url will do -- nothing here synthesizes, it only reads the registry
UNUSED_BASE = "http://127.0.0.1:1/v1"


def registered(srv):
    with urllib.request.urlopen(srv.url + "/api/nodes", timeout=10) as r:
        return {n["name"] for n in json.loads(r.read())}


def workflow_node_types():
    """{node type: [workflow, ...]} over the shipped workflows. the ui's scratch
    .temp_ workflows live here too and are not shipped surface."""
    used = {}
    for path in sorted((flowe2e.REPO / "workflows").glob("*.json")):
        if path.name.startswith("."):
            continue
        for node in json.loads(path.read_text()).get("nodes", []):
            used.setdefault(node["type"], []).append(path.name)
    return used


def declarative_node_types():
    """{node type: [declarative user node, ...]} -- what the json user nodes
    compose out of. a declarative node registers on its own, so a missing part
    is not visible until the node is run."""
    used = {}
    for path in sorted((flowe2e.REPO / "user_nodes").glob("*.json")):
        impl = json.loads(path.read_text()).get("implementation", {})
        for node in impl.get("nodes", []):
            used.setdefault(node["type"], []).append(path.name)
    return used


def shadowed(module):
    """a directory that makes `import <module>` fail, whatever is installed.

    PYTHONPATH is searched ahead of site-packages, so a stub that raises stands
    in for an absent dependency -- letting the test hold on a machine that has
    the real thing installed."""
    d = Path(tempfile.mkdtemp(prefix="flow-e2e-nodep-"))
    (d / f"{module}.py").write_text(
        f'raise ImportError("simulated missing {module} (e2e test stub)")\n'
    )
    return d


def test_every_node_type_a_shipped_workflow_names_is_registered():
    """a workflow naming a node that failed to load cannot run, and the only
    sign is a WARN at startup: the node list just comes back shorter."""
    with flowe2e.Server(UNUSED_BASE) as srv:
        have = registered(srv)
    missing = {t: w for t, w in workflow_node_types().items() if t not in have}
    check("every shipped workflow's node types are registered", not missing, missing)


def test_every_node_type_a_declarative_node_composes_is_registered():
    """a declarative node registers whether or not its parts did, so a missing
    part surfaces only when someone runs the workflow that uses it."""
    with flowe2e.Server(UNUSED_BASE) as srv:
        have = registered(srv)
    missing = {t: w for t, w in declarative_node_types().items() if t not in have}
    check("every declarative node's parts are registered", not missing, missing)


def test_a_python_node_survives_a_missing_third_party_dependency():
    """importing the dependency at module scope fails the whole load, so the
    node disappears from the ui instead of explaining itself when run. deferring
    the import keeps it listed and moves the failure to where it can be
    reported. XmlSelect needs lxml; meshtastic_send already does this."""
    stub = shadowed("lxml")
    with flowe2e.Server(UNUSED_BASE, env={"PYTHONPATH": str(stub)}) as srv:
        have = registered(srv)
    check("XmlSelect is registered without lxml", "XmlSelect" in have, sorted(have))
    check("the node it composes into is registered too",
          "FetchHtmlSelect" in have, sorted(have))


def test_a_node_needing_a_third_party_package_runs_after_make_deps():
    """`make deps` provisions .venv with the packages the shipped python nodes
    need, and the embedded interpreter adds it to sys.path -- pyo3 reads no
    pyvenv.cfg, so nothing picks a venv up on its own. XmlSelect is the case
    with teeth: two shipped workflows compose it through FetchHtmlSelect."""
    with flowe2e.Workspace() as ws:
        wf = {"nodes": [flowe2e.node("x1", "XmlSelect", {
            "input": "<ul><li>alpha</li><li>beta</li></ul>", "query": "//li"})], "edges": []}
        path = ws.dir / "xml.json"
        path.write_text(json.dumps(wf))
        run = ws.run(UNUSED_BASE, str(path), stdout_targets=["x1/matches"])
        check("XmlSelect runs (run `make deps` if lxml is missing)", run.ok, run.output)
        check("it selected both nodes", "alpha" in run.stdout and "beta" in run.stdout,
              run.stdout)


# a python user node that reports what the embedded interpreter can reach. the
# shipped FetchRSS node fetches over https, which urllib only offers when the
# ssl module imports -- otherwise it reports "unknown url type: https", naming
# the url rather than the interpreter that cannot speak to it.
STDLIB_PROBE = '''
def spec():
    return {
        "name": "StdlibProbe", "title": "Stdlib Probe", "category": "Data",
        "description": "report what the embedded interpreter can import",
        "inputs": [],
        "outputs": [{"name": "report", "type": "string", "description": "findings"}],
    }


def execute(inputs):
    import sys
    import urllib.request
    out = [f"version={sys.version.split()[0]}", f"prefix={sys.prefix}"]
    try:
        import ssl
        out.append(f"ssl=OK {ssl.OPENSSL_VERSION}")
    except Exception as e:
        out.append(f"ssl=FAIL {type(e).__name__}: {e}")
    handlers = [h.__class__.__name__ for h in urllib.request.build_opener().handlers]
    out.append("https_handler=" + str("HTTPSHandler" in handlers))
    return {"report": " | ".join(out)}
'''


def test_the_embedded_interpreter_has_a_working_ssl_module():
    """pyo3 embeds a SHARED libpython and sets no rpath, so the loader can bind a
    different build than the interpreter the stdlib path came from. the pair is
    silent until a node imports something the mismatch hides: a
    python-build-standalone install compiles ssl INTO libpython, so pairing it
    with the system libpython leaves no reachable _ssl and every https url in a
    python node fails as "unknown url type: https"."""
    with flowe2e.Workspace(extra_nodes={"stdlib_probe.py": STDLIB_PROBE}) as ws:
        wf = {"nodes": [flowe2e.node("p1", "StdlibProbe", {})], "edges": []}
        path = ws.dir / "probe.json"
        path.write_text(json.dumps(wf))
        run = ws.run(UNUSED_BASE, str(path), stdout_targets=["p1/report"])
        report = run.stdout.strip()
        check("the probe node ran", run.ok, run.output)
        check("ssl imports in the embedded interpreter", "ssl=OK" in report, report)
        check("urllib offers an https handler", "https_handler=True" in report, report)


def main():
    if not flowe2e.available():
        print("skipping: flow binaries or fake-openai not built")
        return 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            print(f"\n--- {name}")
            fn()
    return flowe2e.summary()


if __name__ == "__main__":
    sys.exit(main())
