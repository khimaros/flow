# design

architecture, node catalog, environment binding rules, bundled workflows, and editor reference for `flow`.

## system overview

```text
web UI (React + ReactFlow, embedded via rust-embed) / flow-cli
                             |
                             v
      axum HTTP + SSE job queue / CLI runner (Rust)
                             |
                             v
  DAG engine (topological sort + SHA-256 input cache + cancel token)
     |               |                |                 |
     v               v                v                 v
builtin nodes    Rhai (.rhai)    Python (.py)     TypeScript (.ts)
```

- `src/engine.rs`: topological DAG scheduler, SHA-256 input-addressed cache (`.flow_cache.json`), cancellation propagation, and `NodeRegistry`.
- `src/node.rs`: `Node` trait (`name()`, `inputs()`, `outputs()`, `execute()`, dynamic options, dynamic per-instance specs) and typed `DataType` descriptors.
- `src/graph.rs`: workflow serialization (`nodes`, `edges`, saved execution state under `workflows/.state/`).
- `src/value.rs`: wire `Value` enum (`Null`, `Boolean`, `Integer`, `Float`, `String`, `Array`, `Object`, `File`).
- `src/scripting/`: Rhai, CPython (PyO3, optional `python` feature), Boa TypeScript (optional `typescript` feature), and declarative JSON node runtimes.
- `src/bin/flow-server.rs`: axum HTTP server with embedded `ui/dist` static assets, REST endpoints (`/api/nodes`, `/api/workflows/*`, `/api/queue/*`, `/api/assets/*`), and SSE job event streaming.
- `src/bin/flow-cli.rs`: terminal runner supporting `run`, `lint`, `nodes`, `handles`, `env`, and `cache` subcommands.
- `ui/`: React + TypeScript + Vite + ReactFlow visual canvas bundled into `flow-server` via `rust-embed`.

see [docs/REMOTE.md](docs/REMOTE.md) for remote deployment guidance, [docs/STREAMING_PLAN.md](docs/STREAMING_PLAN.md) for streaming design notes, and [docs/scripting/](docs/scripting/) for user-node authoring contracts.

## builtin nodes

| category   | nodes |
|------------|-------|
| core       | `Echo`, `Read`, `RandomInteger` |
| process    | `ShellCommand` (stdin, streaming stdout, glob expansion) |
| web / HTTP | `HttpRequest`, `WebFetch`, `WebSearch`, `HtmlToMarkdown` |
| data       | `JsonQuery`, `Templatize`, `Join`, `Split`, `ListToJson`, `RegexpExtract`, `List`, `AudioConvert` |
| display    | `DisplayMarkdown`, `DisplayJson`, `DisplayImage`, `DisplayAudio`, `AudioInput` |

## bundled user nodes

files in [`user_nodes/`](user_nodes) load automatically on startup:

- `openai_llm.rhai` (`OpenAI_LLM`): streaming chat completions with tool calling, JSON schema support, and model dropdown filtering.
- `openai_tts.rhai` (`OpenAI_TTS`): text-to-speech with per-model voice presets and enrolled clone voice listing.
- `openai_stt.rhai` (`OpenAI_STT`): speech-to-text transcription.
- `openai_tti.rhai` (`OpenAI_TTI`): text-to-image generation.
- `openai_voice_clone.rhai` (`OpenAI_Voice_Clone`): voice enrollment.
- `xml_select.py` (`XmlSelect`), `fetch_rss.py` (`FetchRSS`), `meshtastic_send.py` (`MeshtasticSend`): Python user nodes (third-party imports stay inside `execute()` and resolve packages from `FLOW_PYTHON_VENV`, `VIRTUAL_ENV`, or `./.venv`).
- `uuid.ts` (`UUID`): minimal TypeScript user node.
- `speech_to_image.json`, `shell_to_speech.json`, `fetch_article.json`, `fetch_html_select.json`: declarative graph compositions.

## environment variables

every input on every node binds via `FLOW_<NODE_TYPE>_<INPUT_NAME>` (uppercase, non-alphanumerics replaced with `_`). selected nodes also declare shorter aliases:

| variable | purpose | default |
|----------|---------|---------|
| `OPENAI_API_BASE` | base URL of an OpenAI-compatible HTTP server | `https://api.openai.com/v1` |
| `OPENAI_API_KEY` | bearer token sent with requests | *(empty)* |
| `FLOW_PYTHON_VENV` | override virtualenv path for embedded Python nodes | `$VIRTUAL_ENV` or `./.venv` |

resolution order: **explicit node value > `FLOW_<NODE>_<INPUT>` > alias env var > default**.

both `flow-server` and `flow-cli` load `.env` from the working directory on startup. run `flow-cli env` to list every binding or `flow-cli env --defaults` to emit a `.env` template.

### OpenAI model and voice discovery

- the `model` dropdown filters server models by modality. when talking to `llama-swap`, advertised aliases appear at the top labeled with their target model ID so workflows follow alias updates.
- the `voice` dropdown on `OpenAI_TTS` uses per-model presets published by the server, merging enrolled clone voices when the model supports voice cloning or publishes no presets.

## bundled workflows

| workflow | what it demonstrates |
|----------|----------------------|
| `shell-pipes` | multi-stage pipelines built from `ShellCommand`, `Templatize`, `List`, and `Split` |
| `shell-stream` | live streaming stdout rendered into `DisplayMarkdown` |
| `http-request` | `HttpRequest` -> `JsonQuery` -> `Echo` |
| `regexp-extract` | structured extraction with `RegexpExtract` |
| `read-echo` | stdin -> `Read` -> `Echo` |
| `uuid-echo` | TypeScript user node (`UUID`) chained with `Echo` |
| `haiku-echo` | LLM prompt -> `JsonQuery` -> `Echo` (needs OpenAI-compatible backend) |
| `fetch-summarize` | web search -> fetch -> readability -> LLM summary |
| `text-to-speech` | text input -> OpenAI-compatible TTS -> `DisplayAudio` |
| `speech-to-image` | microphone -> STT -> LLM rewrite -> text-to-image -> `DisplayImage` |
| `declarative-s2s` | speech-to-speech pipeline assembled from declarative JSON |
| `stable-diffusion` | random seed + prompt -> text-to-image -> `DisplayImage` |
| `mesh-quip` | generate a one-liner with an LLM and broadcast over Meshtastic |

## editor keyboard shortcuts

| action | binding |
|--------|---------|
| run current workflow | `Ctrl+Shift+Enter` |
| save / save as | `Ctrl+S` |
| new workflow | `Ctrl+N` |
| toggle sidebar | `B` |
| pan canvas | scroll / middle-drag / arrows |
| zoom canvas | `Ctrl+scroll` |
| step through nodes | `[` / `]` |
| delete selected node | `Delete` / `Backspace` |
| show shortcut overlay | `?` |

## project layout

```text
src/                # Rust backend
  bin/              #   flow-server, flow-cli
  nodes/            #   builtin node implementations
  scripting/        #   Rhai / Python / TypeScript runtimes
  engine.rs         #   DAG scheduler + SHA-256 result cache
  graph.rs          #   workflow and node-instance schema
  node.rs           #   Node trait and metadata types
  value.rs          #   dynamic wire Value enum
ui/                 # React + Vite + ReactFlow frontend (embedded via rust-embed)
workflows/          # bundled example workflows (.json)
user_nodes/         # bundled scripted and declarative user nodes
tests/              # Hurl API, Playwright UI, CLI, workflow e2e, release, and brand tests
docs/               # design notes, scripting docs, and media captures (docs/media/)
```
