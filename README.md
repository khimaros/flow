# <img src="docs/media/icon.svg" alt="" width="40" valign="middle"> flow

a local-first visual DAG workflow engine with a web editor, native CLI, and scriptable nodes in Python, TypeScript, and Rhai.

![flow dark OLED workflow canvas](docs/media/hero.webp)

status: active | tags: ai, cli, web

chain LLMs, shell commands, HTTP requests, scripts, audio, and images into typed graphs with no cloud account or external database. `flow-server` embeds the React canvas inside a single Rust binary, caches each node by input hash, and streams partial output downstream as it runs.

## features

- **visual DAG editor**: drag-and-drop ReactFlow canvas with dark/light OLED themes, keyboard shortcuts, a job queue, and inline markdown, JSON, image, and audio viewers.
- **native CLI execution**: run any saved workflow from the terminal, pipe stdin into `Read` nodes, override inputs with `--set`, or target a single node.
- **content-addressed caching**: each node hashes its inputs and persists results to disk so re-runs only execute changed branches.
- **streaming output**: long-running LLM, `ShellCommand`, and HTTP SSE nodes emit partial output live through downstream nodes.
- **hackable user nodes**: drop `.py` (CPython via PyO3), `.ts` (embedded Boa), `.rhai` (sandboxed Rhai), or `.json` (declarative graph) files into [`user_nodes/`](user_nodes).
- **bring your own LLM**: talks to any OpenAI-compatible HTTP server (`llama.cpp`, `llama-swap`, `ollama`, `vllm`, or OpenAI) via `OPENAI_API_BASE`.

## quick start

install a prebuilt Linux or macOS bundle via `reap` (pick `py3.11`, `py3.12`, or `py3.13` to match your system `python3`, or `nopy` for zero Python runtime dependency) or download a tarball and `SHA256SUMS` from [GitHub Releases](https://github.com/khimaros/flow/releases/latest):

```sh
# install with reap (bundles flow-server, flow-cli, workflows/, and user_nodes/)
reap install --bundle -b flow-server -a '*-py3.13.tgz' github.com/khimaros/flow

# or verify and extract a release tarball manually
sha256sum -c SHA256SUMS --ignore-missing
tar -xzf flow-*-<platform>-<arch>-<variant>.tgz && cd flow-*/

# launch the web UI at http://127.0.0.1:3000
./flow-server

# or run a bundled workflow from the CLI
./flow-cli workflows/uuid-echo.json
```

to connect the bundled LLM, TTS, STT, and image nodes to a local or remote OpenAI-compatible backend, set `OPENAI_API_BASE` (or copy `.env.example` to `.env`):

```sh
OPENAI_API_BASE=http://127.0.0.1:8080/v1 ./flow-server
```

## usage

run workflows interactively in the web editor or compose them in shell pipelines with `flow-cli`:

```sh
flow-server --listen 127.0.0.1:3000 --data-dir .          # serve UI + API
flow-cli workflows/shell-pipes.json                        # run a saved workflow
echo "hello" | flow-cli -q workflows/read-echo.json        # pipe stdin to Read, print terminal Echo
flow-cli workflows/text-to-speech.json \
  --set tts_input/text="hello from flow"                   # override an input on the CLI
flow-cli handles workflows/haiku-echo.json 'openai_*'      # inspect node input/output handles
flow-cli lint --fix                                        # validate and normalize workflows
flow-cli env                                               # list FLOW_* and alias env bindings
flow-cli cache stats && flow-cli cache prune               # inspect or prune .flow_cache.json
```

see [DESIGN.md](DESIGN.md) for the full builtin node catalog, bundled [workflows/](workflows), environment variable resolution order, and editor keyboard shortcuts.

## architecture

```text
web UI (React + ReactFlow, embedded via rust-embed) / flow-cli
                             |
                             v
      axum HTTP + SSE job queue / CLI runner (Rust)
                             |
                             v
  DAG engine (topological scheduler + SHA-256 input cache)
     |               |                |                 |
     v               v                v                 v
builtin nodes    Rhai (.rhai)    Python (.py)     TypeScript (.ts)
```

`flow-server` compiles the Vite React bundle into the binary via `rust-embed` and shares the exact same Rust execution engine and node registry with `flow-cli`.

caveats:
- `py<ver>` release binaries dynamically link the host's matching CPython minor `libpython<ver>`; use the `nopy` build if Python user nodes are not needed.
- `flow-server` binds `127.0.0.1:3000` with no built-in authentication; place it behind a tunnel or reverse proxy for remote use (see [docs/REMOTE.md](docs/REMOTE.md)).
- AI workflows require an external OpenAI-compatible endpoint via `OPENAI_API_BASE`.

## development

toolchains are pinned in [.mise.toml](.mise.toml):

```sh
mise install
make            # build UI and stripped release binaries (target/release/)
make lint       # eslint + cargo clippy
make test       # API, UI, CLI, workflow, release, and brand/media tests
make test-e2e   # run shipped workflows against fake-openai mock
make media      # regenerate docs/media/hero.webp (1280x800 dark mode)
make release    # package local tarball + SHA256SUMS into dist/
make precommit  # full pre-commit gate
```

see [REQUIREMENTS.md](REQUIREMENTS.md), [DESIGN.md](DESIGN.md), [ROADMAP.md](ROADMAP.md), and [CONTRIBUTING.md](CONTRIBUTING.md).
