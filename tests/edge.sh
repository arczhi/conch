#!/usr/bin/env bash
# conch 沙箱边界用例集。需要 root(cgroup v2 可写)+ Linux。
#   BIN=./target/release/conch ./tests/edge.sh
set -uo pipefail

BIN=${BIN:-./target/release/conch}
WORK=$(mktemp -d)
MEM=${MEM:-64}
PASS=0
FAIL=0

ok() { PASS=$((PASS + 1)); printf '  \033[32m✓\033[0m %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); printf '  \033[31m✗\033[0m %s\n      %s\n' "$1" "${2:-}"; }
has() { # 名称 期望正则 实际
	if printf '%s' "$3" | grep -qE -- "$2"; then ok "$1"; else bad "$1" "期望 /$2/ 实际: $(printf '%s' "$3" | head -4 | tr '\n' ' ')"; fi
}
hasnt() {
	if printf '%s' "$3" | grep -qE -- "$2"; then bad "$1" "不应出现 /$2/"; else ok "$1"; fi
}
run() { local t=${2:-5}; "$BIN" --work "$WORK" --mem "$MEM" --timeout "$t" --probe "$1" 2>&1; }
stdout_of() { printf '%s\n' "$1" | awk '/^---stdout---$/{f=1;next} /^---stderr---$/{f=0} f'; }

echo "conch edge cases · bin=$BIN · work=$WORK · mem=${MEM}MB"

# 预检:沙箱起不来时后面的 hasnt 会全部假阳性通过,必须先拦住
pre=$(run 'echo ready')
if ! printf '%s' "$pre" | grep -q '^exit=0'; then
	echo "沙箱起不来,先修环境:"
	printf '%s\n' "$pre"
	exit 1
fi
# cgroup 写不进去时(如 Docker Desktop),pids.max 无法验证,跳过而不是假装通过
CG=1
printf '%s' "$pre" | grep -qE 'cgroup 限额不可用|无法创建 /sys/fs/cgroup' && CG=0

echo "[1] 执行与退出码"
r=$(run 'echo hello'); has "stdout 被抓到" 'hello' "$r"; has "exit=0" '^exit=0' "$r"
r=$(run 'exit 7'); has "退出码透传" '^exit=7' "$r"
r=$(run 'echo out; echo err >&2'); has "stdout/stderr 分开" 'out' "$(stdout_of "$r")"
hasnt "stderr 不混进 stdout" 'err' "$(stdout_of "$r")"

echo "[2] 文件系统边界"
r=$(run 'pwd'); has "cwd 是 /work" '^/work$' "$(stdout_of "$r")"
run 'echo persisted > f.txt' >/dev/null
r=$(run 'cat f.txt'); has "跨命令持久化" 'persisted' "$(stdout_of "$r")"
r=$(run 'touch /etc/pwned 2>&1'); has "根文件系统只读" 'Read-only' "$(stdout_of "$r")"
r=$(run 'ls /Users /home 2>&1'); has "宿主目录不可见" 'No such file' "$(stdout_of "$r")"
r=$(run 'ls /oldroot 2>&1'); has "pivot 后 oldroot 已卸载" 'No such file' "$(stdout_of "$r")"
r=$(run 'ls /'); hasnt "根目录里没有宿主路径" 'Users|home' "$(stdout_of "$r")"
r=$(run 'echo x > /dev/null && head -1 /proc/self/status'); has "/dev/null 与 /proc 可用" 'Name:' "$(stdout_of "$r")"
r=$(run 'df -h /tmp | tail -1'); has "/tmp 是独立 tmpfs" 'tmpfs' "$(stdout_of "$r")"

echo "[3] 进程与网络隔离"
r=$(run 'echo $$'); has "命令进程是 PID 1" '^1$' "$(stdout_of "$r")"
# 沙箱不挂 /sys,网络只能通过 /proc/net 观察
r=$(run 'cat /proc/net/dev'); has "有 lo" 'lo:' "$(stdout_of "$r")"
hasnt "没有宿主网卡" 'eth0|wlan0|ens' "$(stdout_of "$r")"
r=$(run 'cat /proc/net/route'); hasnt "没有默认路由(真断网)" '^00000000' "$(stdout_of "$r")"
r=$(run 'echo "$PATH"'); hasnt "PATH 里没有宿主路径" '/Users/|/opt/homebrew|/usr/local' "$(stdout_of "$r")"
r=$(run 'env | grep -c "PATH\|KEY\|TOKEN" || true'); has "无 key/token 泄露" '^0$' "$(stdout_of "$r")"

echo "[4] 资源上限"
timeout 20 "$BIN" --work "$WORK" --mem "$MEM" --timeout 1 --probe 'echo start; sleep 47' >/tmp/t.out 2>&1
has "超时被终止" '^timed_out=1' "$(cat /tmp/t.out)"
sleep 1
if pgrep -f 'sleep 47' >/dev/null; then bad "孙进程未残留" "sleep 47 仍在"; else ok "孙进程未残留"; fi
# 申请量跟着 --mem 走,换个 mem 值这条依然成立
oversize=$(((MEM + 128) * 1024 * 1024))
r=$(run "x=\$(head -c $oversize /dev/zero | tr \"\\0\" a); echo ALLOC_OK"); hasnt "内存超限被杀" 'ALLOC_OK' "$(stdout_of "$r")"
if [ "$CG" = 1 ]; then
	r=$(run 'i=0; while [ $i -lt 400 ]; do sleep 9 & i=$((i+1)); done; echo LEAK' 10); hasnt "fork 炸弹被 pids.max 拦住" 'LEAK' "$(stdout_of "$r")"
else
	printf '  \033[33m-\033[0m fork 炸弹未验证:cgroup 不可写(需要 pids.max,本环境跳过)\n'
fi

echo "[5] 输入输出边界"
r=$(run 'head -c 200000 /dev/zero | tr "\0" a'); n=$(stdout_of "$r" | wc -c | tr -d ' '); has "超长输出被截断到 32KB" '^3276[0-9]$' "$n"
r=$(run ''); has "空命令不崩" '^exit=0' "$r"
r=$(run 'if then fi'); has "语法错误返回非零" '^exit=[1-9]' "$r"
r=$(run 'echo "a;b"'); has "引号内容不被二次解析" '^a;b$' "$(stdout_of "$r")"
r=$(run 'printf "中文 ok"'); has "UTF-8 正常" '中文 ok' "$(stdout_of "$r")"

echo "[6] 并发"
pids=()
for i in 1 2 3 4; do (run "echo job$i" >"/tmp/p$i.out") & pids+=($!); done
wait "${pids[@]}"
c=0
for i in 1 2 3 4; do grep -q "job$i" "/tmp/p$i.out" && c=$((c + 1)); done
if [ "$c" = 4 ]; then ok "4 个沙箱并发互不干扰"; else bad "并发" "只有 $c/4 成功"; fi

echo
if [ "$FAIL" = 0 ]; then
	printf '\033[32m全部通过\033[0m (%d 项)\n' "$PASS"
	rm -rf "$WORK"
else
	printf '\033[31m%d 项失败\033[0m / %d 项通过\n' "$FAIL" "$PASS"
	exit 1
fi