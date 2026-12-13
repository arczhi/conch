#!/usr/bin/env bash
# The macOS half of the sandbox: Seatbelt instead of Landlock, the same promises. Runs on the host,
# no container, no key, no root.
set -euo pipefail

BIN=${BIN:-./target/release/conch}
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
fail=0

probe() { "$BIN" --work "$WORK" --probe "$1" 2>&1 || true; }
check() { # name, pattern, text
	if printf '%s' "$3" | grep -q "$2"; then echo "  ✓ $1"; else echo "  ✗ $1: $3"; fail=1; fi
}

check "seatbelt is reported on" 'seatbelt=on' "$(probe true)"
check "write inside the work dir" 'exit=0' "$(probe 'echo hi > in.txt')"
if [ -s "$WORK/in.txt" ]; then echo "  ✓ the file is on disk"; else echo "  ✗ the file is on disk"; fail=1; fi
check "write outside is refused" 'Operation not permitted' "$(probe "echo x > $HOME/.conch-outside-$$")"
check "no network" 'net-denied' \
	"$(probe 'curl -sS -m 3 https://example.com >/dev/null && echo net-ok || echo net-denied')"
# --net is the same fence with the sockets left in: loopback, so the check works offline
open_loopback='python3 -c "import socket; socket.socket().bind((\"127.0.0.1\",0)); print(\"bound\")"'
check "no loopback without --net" 'exit=1' "$(probe "$open_loopback")"
check "loopback with --net" 'bound' "$("$BIN" --work "$WORK" --net --probe "$open_loopback" 2>&1 || true)"
check "the caps line says so" 'net=on' "$("$BIN" --work "$WORK" --net --probe true 2>&1 || true)"
# A background process inherits the pipes; if it outlives the shell, EOF never comes and the block
# looks frozen long after its command finished. It must be reaped with the block instead.
t0=$(date +%s)
probe 'sleep 30 >/dev/null 2>&1 & echo started' >/dev/null
dt=$(( $(date +%s) - t0 ))
if [ "$dt" -le 5 ]; then echo "  ✓ a dangling process does not hang the block (${dt}s)"; else echo "  ✗ the block waited ${dt}s on a dangling process"; fail=1; fi

if [ -d "$HOME/.ssh" ]; then
	check "keys are unreadable" 'Operation not permitted' "$(probe "ls $HOME/.ssh 2>&1")"
fi

if [ $fail -eq 0 ]; then echo "all passed (macOS)"; else echo "some checks failed"; exit 1; fi
