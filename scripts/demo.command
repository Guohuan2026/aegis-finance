#!/bin/bash
# Shows the project (docs/DEMO.md). Double-click this file in the Finder: the app page opens in the browser, and Return
# in this window rebuilds Hershey's case from the public files. Closing the window stops the page. For a Mac.

cd "$(dirname "$0")/.." || exit 1

stop_with() {
  printf '%s\n' "$1"
  read -r -p "Press Return to close."
  exit 1
}

[ -x .venv/bin/streamlit ] || stop_with "The project is not set up yet. Do the steps under \"Run it\" in README.md first."

log=$(mktemp "${TMPDIR:-/tmp}/aegis-demo.XXXXXX") || exit 1
port=$(.venv/bin/python -c 'import socket; s = socket.socket(); s.bind(("localhost", 0)); print(s.getsockname()[1])')
address="http://localhost:$port"
.venv/bin/streamlit run src/aegis/app/page.py --server.port "$port" >"$log" 2>&1 &
page=$!
trap 'kill "$page" 2>/dev/null; rm -f "$log"' EXIT
trap 'exit 1' HUP INT TERM

echo "The page is starting ..."
ready=no
for _ in $(seq 120); do
  kill -0 "$page" 2>/dev/null || break
  if curl --silent --fail --output /dev/null "$address/_stcore/health"; then ready=yes && break; fi
  sleep 0.25
done
[ "$ready" = yes ] || stop_with "The page did not start. It said: $(cat "$log")"

open "$address"
echo "The page is open in your browser: $address"
echo
echo "The proof (step 7 of docs/DEMO.md): click this window and press Return."
echo "To stop: close this window."
while read -r; do
  .venv/bin/aegis reproduce
  echo
  echo "Press Return to run it again, or close this window to stop."
done
