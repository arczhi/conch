#!/usr/bin/env bash
# The loop guard, four directions: a run that edits once and then reads forever is stopped, a run
# that re-asks the same question and is told the same answer is stopped sooner, a run that reads a
# big file in chunks and then edits is not, and a run that repeats the same check around every edit
# (test before, test after - a productive cycle) is not either. Mock provider, no key.
set -euo pipefail

BIN=${BIN:-./target/release/conch}
WORK=$(mktemp -d)
trap 'kill ${MOCK:-0} 2>/dev/null || true; rm -rf "$WORK"' EXIT
printf 'package main\n%.0s' $(seq 1000) >"$WORK/big.go"

free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])'; }

serve() { # $1 = mode (scan|wedge|legit|cycle); sets PORT, MOCK
	PORT=$(free_port)
	python3 - "$PORT" "$1" <<'PY' >/dev/null 2>&1 &
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
mode, n = sys.argv[2], 0
TOUCH = "```bash\nsed -i '1s/^/\\/\\/ touched\\n/' big.go && head -1 big.go\n```"
GREP = "```bash\ngrep -n 'package' big.go\n```"
SCAN = [f"```bash\nsed -n '{2000 - 20 * i},{1980 - 20 * i}p' big.go\n```" for i in range(1, 40)]
CHUNK = [f"```bash\nsed -n '{(i - 1) * 300},{i * 300}p' big.go | tail -2\n```" for i in range(1, 5)]
PLAN = {"scan": [TOUCH] + SCAN,
        "wedge": [GREP] * 20,
        "legit": CHUNK + [GREP, TOUCH, "DONE"],
        "cycle": [GREP] * 4 + [TOUCH] + [GREP] * 4 + ["DONE"]}[mode]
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

run() { # $1 = mode, $2 = task
	serve "$1"
	OUT=$("$BIN" --provider mock --base-url "http://127.0.0.1:$PORT/v1" --model mock --work "$WORK" --task "$2" 2>&1 || true)
	kill $MOCK 2>/dev/null || true
}

run scan "find the bug in big.go"
grep -q 'stopped: 30 steps without touching the tree' <<<"$OUT" || { echo "the scan was not stopped: $OUT"; exit 1; }
grep -q '"steps":31' <<<"$OUT" || { echo "it stopped at the wrong step: $OUT"; exit 1; }

run wedge "grep for it until it shows up"
grep -q 'stopped: the same command and the same answer 8 times' <<<"$OUT" || { echo "the wedge was not stopped: $OUT"; exit 1; }
grep -q '"steps":8' <<<"$OUT" || { echo "it stopped at the wrong step: $OUT"; exit 1; }

run legit "read big.go in chunks, then change it"
grep -q '"done":true' <<<"$OUT" || { echo "a chunked read was cut off: $OUT"; exit 1; }
grep -q '"steps":7' <<<"$OUT" || { echo "the chunked read took the wrong number of steps: $OUT"; exit 1; }

run cycle "run the same check on both sides of the edit"
grep -q '"done":true' <<<"$OUT" || { echo "a productive cycle was cut off: $OUT"; exit 1; }
grep -q '"steps":10' <<<"$OUT" || { echo "the cycle took the wrong number of steps: $OUT"; exit 1; }
echo "loop guard ok"