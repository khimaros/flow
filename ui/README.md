# flow UI

the react + vite + reactflow frontend for flow. `cargo build` embeds the
contents of `dist/` into `flow-server` via `rust-embed`, so the server serves
whatever this directory last built.

## working here

run these from the repo root:

```bash
make build-ui     # tsc -b && vite build, into dist/
make start        # rebuild the UI, then run flow-server on port 3000
make test-ui-e2e  # playwright specs in tests/, against a server on port 3001
make lint         # eslint (with cargo clippy)
make format       # prettier (with cargo fmt and black)
```

for UI-only iteration, `npx vite` serves with hot reload and proxies `/api` to
a `flow-server` already listening on port 3000.

## layout

```
src/App.tsx             # canvas, execution, workflow load/save
src/components/         # node components, sidebar, dialogs, result viewers
tests/                  # playwright specs
TESTING.md              # the manual scenario the specs mirror
```

see [../CONTRIBUTING.md](../CONTRIBUTING.md) for the architecture overview and
for how to add the react component that goes with a new node type.
