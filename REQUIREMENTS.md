# requirements

core product requirements for `flow`. changes must not regress on these without explicit approval.

## functional

- **local-first single binary**: `flow-server` embeds the built React UI at compile time (`rust-embed`) and serves both the HTTP/SSE API and web editor with zero external database or cloud dependency.
- **dual interfaces**: every workflow saved from the web UI can run headlessly via `flow-cli` with stdin/stdout piping, `--set` input overrides, single-node execution, linting, and cache management.
- **typed DAG execution**: workflows execute in topological order with typed node handles (`String`, `Integer`, `Float`, `Boolean`, `Object`, `List`, `File`, `Any`).
- **content-addressed caching**: node outputs are cached on disk keyed by node type and input hash; unchanged upstream branches skip re-execution unless `--force` / `skipCache` is set.
- **live streaming**: long-running nodes (`ShellCommand`, HTTP SSE, OpenAI LLM) emit partial output that propagates to downstream nodes and streams over SSE to the UI.
- **extensible user nodes**: files dropped into `user_nodes/` register automatically on startup across Rhai (`.rhai`), Python (`.py` via PyO3), TypeScript (`.ts` via Boa), and declarative JSON (`.json`).
- **provider-agnostic LLM integration**: bundled AI nodes talk to any OpenAI-compatible HTTP API configured via `OPENAI_API_BASE` / `OPENAI_API_KEY` or `FLOW_<NODE>_<INPUT>` environment variables.

## quality and release

- **black-box e2e coverage**: HTTP API, Playwright UI, CLI, workflow e2e (against `fake-openai`), release workflow, and brand/media checks all run under `make precommit`.
- **deterministic releases**: `vX.Y.Z` tags match `Cargo.toml`, publish Linux (`x86_64`, `arm64`) and macOS (`arm64`) `py<ver>` / `nopy` tarballs plus sorted `SHA256SUMS`, and stay installable via `reap`.
- **hygiene**: ASCII-only lowercase prose/comments/CLI output, zero leaked local paths or secrets, and deterministic dark-mode media via `make media`.
