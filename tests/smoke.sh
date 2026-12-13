#!/usr/bin/env bash
# End-to-end smoke: mock provider + the real agent loop. No network, no key.
set -euo pipefail

BIN=${BIN:-./target/release/conch}
# A fixed port makes the suite fail whenever an earlier server is still holding it, and worse, pass
# against a server this script does not own.
PORT=${PORT:-$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')}
WORK=$(mktemp -d)

python3 tests/mock_server.py "$PORT" >/dev/null 2>&1 &
MOCK=$!
trap 'kill $MOCK 2>/dev/null || true; rm -rf "$WORK"' EXIT
sleep 1

SUM=$(mktemp)
# The sandbox is a policy, not a container: it runs unprivileged, so smoke covers the real thing
if ! "$BIN" --provider mock --base-url "http://127.0.0.1:$PORT/v1" --model mock \
	--work "$WORK" --task "write /work/out.txt containing hi" >"$SUM" 2>/tmp/smoke.err; then
	echo "conch exited non-zero:"; cat "$SUM" /tmp/smoke.err; exit 1
fi

grep -q '"done":true' "$SUM" || { echo "the model never reached DONE: $(cat "$SUM")"; exit 1; }
grep -qx 'hi' "$WORK/out.txt" || { echo "no out.txt came out of the sandbox: $(cat /tmp/smoke.err)"; exit 1; }
# The prompt is the same loop with a keyboard instead of argv: two tasks on one history.
printf 'write /work/second.txt containing bye\n/exit\n' |
	"$BIN" --provider mock --base-url "http://127.0.0.1:$PORT/v1" --model mock --work "$WORK" >"$SUM" 2>/tmp/smoke.repl.err ||
	{
		echo "the prompt exited non-zero:"
		cat "$SUM" /tmp/smoke.repl.err
		exit 1
	}
grep -q 'done · ' "$SUM" || {
	echo "the prompt never finished a task: $(cat "$SUM")"
	exit 1
}

echo "smoke ok: $(cat "$SUM")"
