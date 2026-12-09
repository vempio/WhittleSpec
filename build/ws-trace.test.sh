#!/bin/sh
# The ws-trace.py tests are Python; this wrapper lets make ws-test, which runs every build/*.test.sh, run them.
exec python3 "$(dirname "$0")/ws_trace_test.py"
