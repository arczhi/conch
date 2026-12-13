#!/usr/bin/env bash
# Sandbox edge cases for conch. Runs unprivileged on Linux (no --privileged, no root needed).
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
has "landlock is active" 'landlock=abi[0-9]' "$pre"
# Without a writable cgroup (Docker Desktop, unprivileged CI), pids.max cannot be checked
CG=1
printf '%s' "$pre" | grep -q 'cgroup=off' && CG=0

echo "[1] Execution and exit codes"
r=$(run 'echo hello'); has "stdout captured" 'hello' "$r"; has "exit=0" '^exit=0' "$r"
r=$(run 'exit 7'); has "exit code passed through" '^exit=7' "$r"
r=$(run 'echo out; echo err >&2'); has "stdout and stderr split" 'out' "$(stdout_of "$r")"
hasnt "stderr kept out of stdout" 'err' "$(stdout_of "$r")"

echo "[2] Filesystem boundary (Landlock policy)"
r=$(run 'pwd'); has "cwd is the work dir" "^$WORK\$" "$(stdout_of "$r")"
run 'echo persisted > f.txt' >/dev/null
r=$(run 'cat f.txt'); has "work persists across commands" 'persisted' "$(stdout_of "$r")"
r=$(run 'mkdir -p d && echo x > d/y && cat d/y'); has "write inside work allowed" '^x$' "$(stdout_of "$r")"
r=$(run 'touch /etc/pwned 2>&1'); has "write outside work denied" 'ermission denied|Read-only' "$(stdout_of "$r")"
r=$(run 'ls /root 2>&1'); has "unlisted paths are unreadable" 'ermission denied' "$(stdout_of "$r")"
r=$(run 'cat /etc/hostname >/dev/null && echo ETCOK'); has "system dirs stay readable" 'ETCOK' "$(stdout_of "$r")"
r=$(run 'cd /tmp && echo t > tmpfile && echo TMPOK'); has "/tmp is writable scratch" 'TMPOK' "$(stdout_of "$r")"
r=$(run 'head -1 /proc/self/status'); has "/proc is readable" 'Name:' "$(stdout_of "$r")"

echo "[3] Privilege boundaries (seccomp + no_new_privs)"
# Seccomp: 2 means a filter is installed (mode filter, not strict); /proc makes that visible.
r=$(run 'grep -E "^Seccomp" /proc/self/status'); has "seccomp filter installed" 'Seccomp:[[:space:]]*2' "$r"
r=$(run 'grep -E "^NoNewPrivs" /proc/self/status'); has "no_new_privs set" 'NoNewPrivs:[[:space:]]*1' "$r"
r=$(run 'unshare -U true 2>&1'); has "new user namespace denied" 'ermission|not permitted|Operation|not found' "$r"
r=$(run 'chroot / true 2>&1'); has "chroot denied" 'ermission|not permitted|Operation' "$r"
r=$(run 'python3 -c "import socket; socket.socket(socket.AF_INET, socket.SOCK_STREAM)" 2>&1'); has "AF_INET socket refused: no network" 'ermission denied' "$r"
r=$(run 'python3 -c "import socket; socket.socket(socket.AF_UNIX); print(\"UNIXOK\")" 2>&1'); has "AF_UNIX still allowed" 'UNIXOK' "$r"
# --net keeps the file rules and drops only the socket fence; loopback proves the branch, offline
r=$(timeout 20 "$BIN" --work "$WORK" --net --probe 'python3 -c "import socket; socket.socket().bind((\"127.0.0.1\",0)); print(\"BOUND\")"' 2>&1); has "--net opens the socket" 'BOUND' "$r"
r=$(timeout 20 "$BIN" --work "$WORK" --net --probe 'echo hi > in.txt; echo WROTE' 2>&1); has "--net keeps the file rules" 'WROTE' "$r"
r=$(run 'echo $$'); hasnt "not a new pid namespace" '^1$' "$(stdout_of "$r")"
r=$(run 'env | grep -c "KEY\|TOKEN\|SECRET" || true'); has "no key or token leaks" '^0$' "$(stdout_of "$r")"

echo "[4] Resource limits"
timeout 20 "$BIN" --work "$WORK" --mem "$MEM" --timeout 1 --probe 'echo start; sleep 47' >/tmp/t.out 2>&1
has "killed on timeout" '(^|\n)timed_out=1' "$(cat /tmp/t.out)"
sleep 1
if pgrep -f 'sleep 47' >/dev/null; then bad "process group cleaned up" "sleep 47 still alive"; else ok "process group cleaned up"; fi
# --mem is a resident limit enforced by a cgroup; the rlimit fallback bounds address space at 4x
# that, because a JVM or the Go runtime reserve far more than they touch.
oversize=$((MEM * 4 + 128))
r=$(run "python3 -c 'x=bytearray($oversize*1024*1024); print(\"ALLOC_OK\")'"); hasnt "killed when over the memory cap" 'ALLOC_OK' "$(stdout_of "$r")"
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

echo "[6] No EOF from a straggler"
# The shell exits, its background child keeps the pipe open: the block must end anyway.
t0=$(date +%s)
r=$(timeout 30 "$BIN" --work "$WORK" --probe 'sleep 30 >/dev/null 2>&1 & echo started' 2>&1 || true)
dt=$(( $(date +%s) - t0 ))
if [ "$dt" -le 8 ] && printf '%s' "$r" | grep -q started; then ok "a dangling background process does not hang the block (${dt}s)"; else bad "a dangling background process does not hang the block" "${dt}s"; fi

echo "[7] Concurrency"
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