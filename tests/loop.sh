#!/usr/bin/env bash
# The loop guard, both directions: a model that slides a 20-line window down one file forever must be
# stopped, and a model that reads that file in four chunks, greps it once and edits it must not be.
# Mock provider, no key, no network.
set -euo pipefail

BIN=${BIN:-./target/release/conch}
WORK=$(mktemp -d)
trap 'kill ${MOCK:-0} 2>/dev/null; rm -rf "$WORK"' EXIT
printf 'package main\n%.0s' $(seq 1000) >"$WORK/big.go"

free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])'; }

serve() { # $1 = mode (scan|legit); sets PORT, MOCK
	PORT=$(free_port)
	python3 - "$PORT" "$1" <<'PY' >/dev/null 2>&1 &
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
mode, n = sys.argv[2], 0
PLAN = ([f"```bash\nsed -n '{2000 - 20 * i},{1980 - 20 * i}p' big.go\n```" for i in range(1, 40)] if mode == "scan"
        else [f"```bash\nsed -n '{(i - 1) * 300},{i * 300}p' big.go | tail -2\n```" for i in range(1, 5)]
        + ["```bash\ngrep -n 'package' big.go\n```",
           "```bash\nsed -i '1s/^/\\/\\/ touched\\n/' big.go && head -1 big.go\n```", "DONE"])
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        global n
        self.rfile.read(int(self.headers.get('content-length', 0)))
        n += 1
        body = json.dumps({"choices": [{"message": {"role": "assistant",
                          "content": PLAN[min(n - 1, len(PLAN) - 1)]}}], "usage": {"total_tokens": 5}}).encode()
        self.send_response(200); self.send_header('content-type', 'application/json')
        self.send_header('content-length', str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()
PY
	MOCK=$!
	sleep 1
}

run() { "$BIN" --provider mock --base-url "http://127.0.0.1:$PORT/v1" --model mock --work "$WORK" --task "$1" 2>&1 || true; }

serve scan
OUT=$(run "find the bug in big.go")
kill $MOCK 2>/dev/null || true
grep -q 'stopped: the same command 12 times' <<<"$OUT" || { echo "the scan was not stopped: $OUT"; exit 1; }
grep -q '"steps":12' <<<"$OUT" || { echo "it stopped at the wrong step: $OUT"; exit 1; }

serve legit
OUT=$(run "read big.go in chunks, then change it")
grep -q '"done":true' <<<"$OUT" || { echo "a chunked read was cut off: $OUT"; exit 1; }
grep -q '"steps":7' <<<"$OUT" || { echo "the chunked read took the wrong number of steps: $OUT"; exit 1; }
echo "loop guard ok"