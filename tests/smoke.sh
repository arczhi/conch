#!/usr/bin/env bash
# 端到端冒烟:假 provider + 真沙箱循环。不需要网络和 key。
set -euo pipefail

BIN=${BIN:-./target/release/conch}
PORT=${PORT:-18080}
WORK=$(mktemp -d)

python3 tests/mock_server.py "$PORT" &
MOCK=$!
trap 'kill $MOCK 2>/dev/null; rm -rf "$WORK"' EXIT
sleep 1

SUM=$(mktemp)
# 非 root 时 namespace 起不来,冒烟只验循环(隔离由 edge.sh 在 root 下验)
EXTRA=""
[ "$(id -u)" != 0 ] && EXTRA="--no-sandbox"
if ! "$BIN" --provider mock --base-url "http://127.0.0.1:$PORT/v1" --model mock $EXTRA \
	--work "$WORK" --task "在 /work 建一个 out.txt 写上 hi" >"$SUM" 2>/tmp/smoke.err; then
	echo "conch 退出非零:"; cat "$SUM" /tmp/smoke.err; exit 1
fi

grep -q '"done":true' "$SUM" || { echo "模型没走到 DONE: $(cat "$SUM")"; exit 1; }
grep -qx 'hi' "$WORK/out.txt" || { echo "沙箱里没写出 out.txt: $(cat /tmp/smoke.err)"; exit 1; }
echo "smoke ok: $(cat "$SUM")"
