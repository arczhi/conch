#!/usr/bin/env bash
# Sandbox edge-case suite for conch. Needs root (writable cgroup v2) + Linux.
#   BIN=./target/release/conch ./tests/edge.sh
set -uo pipefail

BIN=${BIN:-./target/release/conch}
WORK=$(mktemp -d)
MEM=${MEM:-64}
PASS=0
FAIL=0

ok() { PASS=$((PASS + 1)); printf '  \033[32m✓\033[0m %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); printf '  \033[31m✗\033[0m %s\n      %s\n' "$1" "${2:-}"; }
has() { # name expected-regex actual
	if printf '%s' "$3" | grep -qE -- "$2"; then ok "$1"; else bad "$1" "expected /$2/ got: $(printf '%s' "$3" | head -4 | tr '\n' ' ')"; fi
}
hasnt() {
	if printf '%s' "$3" | grep -qE -- "$2"; then bad "$1" "must not contain /$2/"; else ok "$1"; fi
}
run() { local t=${2:-5}; "$BIN" --work "$WORK" --mem "$MEM" --timeout "$t" --probe "$1" 2>&1; }
stdout_of() { printf '%s\n' "$1" | awk '/^---stdout---$/{f=1;next} /^---stderr---$/{f=0} f'; }

echo "conch edge cases · bin=$BIN · work=$WORK · mem=${MEM}MB"

# Pre-check: if the sandbox never starts, the hasnt cases all pass vacuously. Fail early.
pre=$(run 'echo ready')
if ! printf '%s' "$pre" | grep -q '^exit=0'; then
	echo "sandbox does not start; fix the environment first:"
	printf '%s\n' "$pre"
	exit 1
fi
# Without writable cgroup (Docker Desktop), pids.max cannot be checked: skip instead of faking a pass
CG=1
printf '%s' "$pre" | grep -qE 'cgroup quotas unavailable|cannot create /sys/fs/cgroup' && CG=0

echo "[1] Execution and exit codes"
r=$(run 'echo hello'); has "stdout captured" 'hello' "$r"; has "exit=0" '^exit=0' "$r"
r=$(run 'exit 7'); has "exit code passed through" '^exit=7' "$r"
r=$(run 'echo out; echo err >&2'); has "stdout and stderr split" 'out' "$(stdout_of "$r")"
hasnt "stderr kept out of stdout" 'err' "$(stdout_of "$r")"

echo "[2] Filesystem boundary"
r=$(run 'pwd'); has "cwd is /work" '^/work$' "$(stdout_of "$r")"
run 'echo persisted > f.txt' >/dev/null
r=$(run 'cat f.txt'); has "work persists across commands" 'persisted' "$(stdout_of "$r")"
r=$(run 'touch /etc/pwned 2>&1'); has "root filesystem is read-only" 'Read-only' "$(stdout_of "$r")"
r=$(run 'ls /Users /home 2>&1'); has "host dirs are invisible" 'No such file' "$(stdout_of "$r")"
r=$(run 'ls /oldroot 2>&1'); has "oldroot unmounted after pivot" 'No such file' "$(stdout_of "$r")"
r=$(run 'ls /'); hasnt "no host paths in root" 'Users|home' "$(stdout_of "$r")"
r=$(run 'echo x > /dev/null && head -1 /proc/self/status'); has "/dev/null and /proc work" 'Name:' "$(stdout_of "$r")"
r=$(run 'df -h /tmp | tail -1'); has "/tmp is its own tmpfs" 'tmpfs' "$(stdout_of "$r")"

echo "[3] Process and network isolation"
r=$(run 'echo $$'); has "the command runs as PID 1" '^1$' "$(stdout_of "$r")"
# /sys is not mounted in the sandbox, so network state is only visible via /proc/net
r=$(run 'cat /proc/net/dev'); has "lo exists" 'lo:' "$(stdout_of "$r")"
hasnt "no host interfaces" 'eth0|wlan0|ens' "$(stdout_of "$r")"
r=$(run 'cat /proc/net/route'); hasnt "no default route (really offline)" '^00000000' "$(stdout_of "$r")"
r=$(run 'echo "$PATH"'); hasnt "no host paths in PATH" '/Users/|/opt/homebrew|/usr/local' "$(stdout_of "$r")"
r=$(run 'env | grep -c "PATH\|KEY\|TOKEN" || true'); has "no key or token leaks" '^0$' "$(stdout_of "$r")"

echo "[4] Resource limits"
timeout 20 "$BIN" --work "$WORK" --mem "$MEM" --timeout 1 --probe 'echo start; sleep 47' >/tmp/t.out 2>&1
has "killed on timeout" '^timed_out=1' "$(cat /tmp/t.out)"
sleep 1
if pgrep -f 'sleep 47' >/dev/null; then bad "grandchild cleaned up" "sleep 47 still alive"; else ok "grandchild cleaned up"; fi
# the allocation scales with --mem, so this holds for any memory setting
oversize=$(((MEM + 128) * 1024 * 1024))
r=$(run "x=\$(head -c $oversize /dev/zero | tr \"\\0\" a); echo ALLOC_OK"); hasnt "killed when over the memory cap" 'ALLOC_OK' "$(stdout_of "$r")"
if [ "$CG" = 1 ]; then
	r=$(run 'i=0; while [ $i -lt 400 ]; do sleep 9 & i=$((i+1)); done; echo LEAK' 10); hasnt "fork bomb stopped by pids.max" 'LEAK' "$(stdout_of "$r")"
else
	printf '  \033[33m-\033[0m fork bomb not verified: cgroup not writable (needs pids.max, skipped here)\n'
fi

echo "[5] Input and output edges"
r=$(run 'head -c 200000 /dev/zero | tr "\0" a'); n=$(stdout_of "$r" | wc -c | tr -d ' '); has "long output truncated at 32KB" '^3276[0-9]$' "$n"
r=$(run ''); has "empty command does not crash" '^exit=0' "$r"
r=$(run 'if then fi'); has "syntax error returns non-zero" '^exit=[1-9]' "$r"
r=$(run 'echo "a;b"'); has "quoted text is not re-parsed" '^a;b$' "$(stdout_of "$r")"
r=$(run 'printf "café — ok"'); has "UTF-8 survives" 'café — ok' "$(stdout_of "$r")"

echo "[6] Concurrency"
pids=()
for i in 1 2 3 4; do (run "echo job$i" >"/tmp/p$i.out") & pids+=($!); done
wait "${pids[@]}"
c=0
for i in 1 2 3 4; do grep -q "job$i" "/tmp/p$i.out" && c=$((c + 1)); done
if [ "$c" = 4 ]; then ok "4 sandboxes run concurrently without interference"; else bad "concurrency" "only $c/4 succeeded"; fi

echo
if [ "$FAIL" = 0 ]; then
	printf '\033[32mall passed\033[0m (%d checks)\n' "$PASS"
	rm -rf "$WORK"
else
	printf '\033[31m%d failed\033[0m / %d passed\n' "$FAIL" "$PASS"
	exit 1
fi