#!/bin/sh
# The ws-status.py tests are Python; this wrapper lets make ws-test, which runs every build/*.test.sh, run them and keep their JUnit results.
exec python3 "$(dirname "$0")/junit_run.py" "$(dirname "$0")/ws_status_test.py" "$(dirname "$0")/out/junit/ws_status_test.xml"
