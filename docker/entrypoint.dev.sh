#!/bin/bash
set -e

# Let Xvfb choose a free display, even if a previous container run left
# a lock behind. It writes the display number only once it is listening.
if ! read -r -t 15 display < <(exec Xvfb -displayfd 1 -nolisten tcp -screen 0 1024x768x24); then
    echo "Xvfb failed to start or timed out" >&2
    exit 1
fi
xvfb_pid=$!
trap 'kill "$xvfb_pid" 2>/dev/null || true' EXIT
export DISPLAY=":$display"

# Give the API a chance to stop its workers before tearing down Xvfb.
python -m watchfiles "python backend/main.py" backend &
api_pid=$!
trap 'kill -TERM "$api_pid" 2>/dev/null || true; wait "$api_pid"' TERM INT
wait "$api_pid"
