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
if [ -d "$HOME/.ssh" ]; then
	check "keys are unreadable" 'Operation not permitted' "$(probe "ls $HOME/.ssh 2>&1")"
fi

if [ $fail -eq 0 ]; then echo "all passed (macOS)"; else echo "some checks failed"; exit 1; fi
