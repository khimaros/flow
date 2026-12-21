#!/usr/bin/env bash
# deterministically capture docs/media/hero.webp (1280x800 dark mode) using a
# synthetic fixture workflow with zero secrets or external network access.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERVER_BIN="$ROOT/target/release/flow-server"
OUT_DIR="$ROOT/docs/media"
OUT_FILE="$OUT_DIR/hero.webp"

if [[ ! -x "$SERVER_BIN" ]]; then
    echo "error: $SERVER_BIN not found; run 'make build' first" >&2
    exit 1
fi

PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
TMP_DIR="$(mktemp -d)"
TMP_PNG="$TMP_DIR/hero.png"
SERVER_PID=""

cleanup() {
    if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT

mkdir -p "$TMP_DIR/workflows" "$TMP_DIR/generated_assets" "$TMP_DIR/user_nodes" "$OUT_DIR"

cat > "$TMP_DIR/workflows/pipeline-demo.json" <<'EOF'
{
  "nodes": [
    {
      "id": "shellcommand_source",
      "type": "ShellCommand",
      "position": { "x": 40.0, "y": 175.0 },
      "size": { "width": 310.0, "height": 330.0 },
      "inputs": {
        "command": "printf '{\"service\":\"flow\",\"status\":\"ok\",\"latency_ms\":12,\"nodes\":5,\"pipeline\":{\"stages\":[\"ingest\",\"query\",\"render\"],\"cache\":\"hit\"}}'"
      },
      "skipCache": false,
      "bypassed": false
    },
    {
      "id": "jsonquery_pipeline",
      "type": "JsonQuery",
      "position": { "x": 420.0, "y": 20.0 },
      "size": { "width": 290.0, "height": 230.0 },
      "inputs": {
        "path": "/pipeline"
      },
      "skipCache": false,
      "bypassed": false
    },
    {
      "id": "displayjson_stage",
      "type": "DisplayJson",
      "position": { "x": 780.0, "y": 20.0 },
      "size": { "width": 320.0, "height": 250.0 },
      "inputs": {},
      "skipCache": false,
      "bypassed": false
    },
    {
      "id": "templatize_summary",
      "type": "Templatize",
      "position": { "x": 420.0, "y": 300.0 },
      "size": { "width": 290.0, "height": 270.0 },
      "inputs": {
        "template": "### {{ service }} summary\n\n- **status**: {{ status }}\n- **latency**: {{ latency_ms }} ms\n- **nodes**: {{ nodes }}\n- **cache**: {{ pipeline.cache }}"
      },
      "skipCache": false,
      "bypassed": false
    },
    {
      "id": "displaymarkdown_report",
      "type": "DisplayMarkdown",
      "position": { "x": 780.0, "y": 300.0 },
      "size": { "width": 320.0, "height": 270.0 },
      "inputs": {},
      "skipCache": false,
      "bypassed": false
    }
  ],
  "edges": [
    {
      "id": "e-src-json",
      "source": "shellcommand_source",
      "sourceHandle": "stdout",
      "target": "jsonquery_pipeline",
      "targetHandle": "json"
    },
    {
      "id": "e-json-disp",
      "source": "jsonquery_pipeline",
      "sourceHandle": "result",
      "target": "displayjson_stage",
      "targetHandle": "json"
    },
    {
      "id": "e-src-tmpl",
      "source": "shellcommand_source",
      "sourceHandle": "stdout",
      "target": "templatize_summary",
      "targetHandle": "context"
    },
    {
      "id": "e-tmpl-md",
      "source": "templatize_summary",
      "sourceHandle": "output",
      "target": "displaymarkdown_report",
      "targetHandle": "markdown"
    }
  ],
  "forceRun": false,
  "targetNodeId": null
}
EOF

# run from TMP_DIR with provider env vars cleared so repo .env is never loaded
(
    cd "$TMP_DIR"
    unset OPENAI_API_BASE OPENAI_API_KEY
    exec "$SERVER_BIN" --listen "127.0.0.1:$PORT" --data-dir "$TMP_DIR"
) > "$TMP_DIR/server.log" 2>&1 &
SERVER_PID=$!

for _ in $(seq 1 30); do
    if curl -fsS "http://127.0.0.1:$PORT/api/nodes" >/dev/null 2>&1; then
        break
    fi
    sleep 0.5
done

if ! curl -fsS "http://127.0.0.1:$PORT/api/nodes" >/dev/null 2>&1; then
    echo "error: flow-server did not become ready" >&2
    cat "$TMP_DIR/server.log" >&2
    exit 1
fi

node "$ROOT/scripts/capture-media.mjs" "http://127.0.0.1:$PORT" "$TMP_PNG"

if command -v cwebp >/dev/null 2>&1; then
    cwebp -quiet -q 85 "$TMP_PNG" -o "$OUT_FILE"
else
    python3 -c 'import sys; from PIL import Image; Image.open(sys.argv[1]).save(sys.argv[2], "WEBP", quality=85)' "$TMP_PNG" "$OUT_FILE"
fi

echo "wrote $OUT_FILE ($(wc -c < "$OUT_FILE") bytes)"
