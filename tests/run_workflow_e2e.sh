#!/bin/bash
# python end-to-end tests: run the shipped workflows against a fake-openai mock,
# so the openai-backed nodes are covered without a live provider.
set -e

FAKE_OPENAI_DIR="${FAKE_OPENAI_DIR:-../fake-openai}"

for bin in flow-cli flow-server; do
    if [ ! -x "./target/debug/$bin" ]; then
        echo "ERROR: ./target/debug/$bin not found. run 'make build-api' first."
        exit 1
    fi
done

if [ ! -d "$FAKE_OPENAI_DIR" ]; then
    echo "SKIP: fake-openai checkout not found at $FAKE_OPENAI_DIR"
    echo "      clone it beside this repo, or set FAKE_OPENAI_DIR"
    exit 0
fi

# the tests drive the real binary, so it has to exist
if [ ! -x "$FAKE_OPENAI_DIR/target/debug/fake-openai" ]; then
    echo "building fake-openai..."
    (cd "$FAKE_OPENAI_DIR" && cargo build)
fi

STATUS=0
for test_file in tests/e2e/test_*.py; do
    echo ""
    echo "=== $test_file"
    python3 "$test_file" || STATUS=1
done

exit $STATUS
