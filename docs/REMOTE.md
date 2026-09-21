# flow-remote design

a CLI client that executes workflows on a running flow-server via HTTP,
providing the same UX as flow-cli but without requiring a local engine,
node registry, or cache.

## motivation

flow-cli embeds the full engine: it loads a node registry, resolves
dependencies, runs nodes in-process, and manages its own cache file.
this is fine for local use, but means every machine that wants to run
workflows needs the full rust toolchain, optional python/typescript
runtimes, and any user_nodes installed locally.

flow-remote shifts execution to the server. the client only needs to
fetch a workflow, apply overrides, handle stdin, submit a job, and
stream results back. this enables:

- thin clients on machines without the full build environment
- shared execution against a central server with user_nodes already
  deployed
- scripting and automation against a running flow instance

## CLI interface

```
flow-remote [OPTIONS] <WORKFLOW_NAME> [NODE]

Arguments:
  <WORKFLOW_NAME>    workflow name on the server (not a local file path)
  [NODE]             specific node to execute (sets targetNodeId)

Options:
  -s, --server <URL>                server URL [default: http://127.0.0.1:3000]
  -f, --force                       force run, ignoring cache
  -t, --terse                       terse output mode
  -v, --verbose                     verbose output
      --set <NODE_ID/INPUT=VALUE>   set node input values
      --list-workflows              list available workflows on server

# (also: `flow-remote nodes <wf>` / `handles <wf> [pattern]` mirroring flow-cli)
```

the interface mirrors flow-cli with three differences:

1. the positional argument is a workflow **name** (as known to the
   server) rather than a local file path
2. `--server` replaces `--cache` since caching is server-side
3. `--list-workflows` is new (no local filesystem to browse)

## API mapping

each flow-cli feature maps to one or more server API calls:

| feature | API calls |
|---|---|
| load workflow | `GET /api/workflows/{name}` |
| `--list-workflows` | `GET /api/workflows` |
| `nodes <wf>` | fetch workflow, print node table client-side |
| `handles <wf> [pat]` | fetch workflow + `GET /api/nodes` for specs |
| `--set node/input=value` | mutate workflow JSON before submission |
| stdin piping to Read nodes | detect unfilled Read nodes, inject stdin |
| interactive Read prompts | same as flow-cli, using edge info from workflow |
| execute workflow | `POST /api/queue/submit` |
| progress / streaming | `GET /api/queue/stream` (SSE), filter by job ID |
| `--force` | set `forceRun: true` on workflow |
| `--node NODE` | set `targetNodeId` on workflow |
| `--terse` | filter SSE: print only terminal Echo outputs |
| `--verbose` | print all SSE events for the job |
| cancel on ctrl-c | `POST /api/queue/{job_id}/cancel` |

## execution flow

```
1. parse CLI arguments
2. if --list-workflows: GET /api/workflows, print, exit
3. GET /api/workflows/{name} -> Workflow
4. if `nodes` subcommand: print node table, exit
5. if `handles` subcommand: GET /api/nodes for specs, print table, exit
6. apply --set overrides to workflow node inputs
7. handle Read node stdin/interactive input (same logic as flow-cli)
8. set forceRun / targetNodeId if requested
9. POST /api/queue/submit { workflow, workflow_name } -> Job { id }
10. connect to GET /api/queue/stream (SSE)
11. filter events by job_id, handle:
    - NodeStarted    -> verbose: log
    - NodeProgress   -> verbose: log progress
    - NodeFinished   -> terse: print terminal Echo output
                        verbose: print result + cached status
    - PartialOutput  -> verbose: print streaming delta
    - NodeError      -> print to stderr
    - JobCompleted   -> print cache stats summary, exit 0
    - JobError       -> print error, exit 1
12. on SIGINT -> POST /api/queue/{job_id}/cancel, exit 1
```

## dependencies

flow-remote needs far fewer dependencies than flow-cli:

- **clap** -- argument parsing (already in workspace)
- **reqwest** -- HTTP client (already in workspace via nodes)
- **serde / serde_json** -- workflow JSON manipulation (already in workspace)
- **tokio** -- async runtime + signal handling (already in workspace)
- **anyhow** -- error handling (already in workspace)

for SSE parsing, either:
- **eventsource-client** crate, or
- manual line-based parsing of the `text/event-stream` format (simple
  enough that a small helper function suffices)

no new external dependencies are strictly required since reqwest and
tokio are already in the workspace.

## code reuse

the Read node stdin/interactive input logic in flow-cli (~70 lines)
should be extracted into a shared function in `src/lib.rs` or a new
`src/cli_common.rs` so both binaries can use it without duplication.

the workflow struct and value types are already in the library crate
(`flow_rs::graph::Workflow`, `flow_rs::value::Value`), so flow-remote
can deserialize server responses directly into the same types.

## SSE filtering

the current `/api/queue/stream` endpoint broadcasts all job events.
flow-remote filters client-side by matching the `job_id` field present
on every event variant. this is sufficient and avoids API changes.

a future optimization could add `/api/queue/{job_id}/stream` for
per-job filtering, but this is not required for the initial
implementation.

## terminal node detection

to replicate flow-cli's terse behavior (printing only terminal Echo
node output), flow-remote computes terminal nodes the same way: a node
is terminal if its ID does not appear as an edge source in the
workflow. this computation happens client-side after fetching the
workflow.

## error handling

- server unreachable: print connection error, exit 1
- workflow not found: print 404 message, exit 1
- job submission failure: print server error, exit 1
- SSE stream drops: attempt reconnect or print warning and exit
- node execution error: print to stderr, continue listening for
  remaining events (matches flow-cli behavior where one node error
  doesn't necessarily abort the whole workflow)

## testing

- extend `tests/run_cli_tests.sh` or create `tests/run_remote_tests.sh`
- tests require a running flow-server, so they start one in the
  background (similar to `tests/run_e2e.sh`)
- test cases should mirror existing flow-cli tests:
  - basic workflow execution
  - `--set` overrides
  - `--terse` output
  - `nodes` / `handles`
  - `--force` re-execution
  - stdin piping
  - error workflows

## file structure

```
src/bin/flow-remote.rs    # the new binary (~200 lines)
src/cli_common.rs         # shared stdin/Read logic (extracted from flow-cli)
tests/run_remote_tests.sh # e2e tests
```

`Cargo.toml` gains a new `[[bin]]` entry. no new crate dependencies.
