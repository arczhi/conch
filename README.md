# conch

> 一个只做两件事的 agent 运行时:把模型写的 bash 真正执行掉,并保证它跑不出边界。

conch(海螺)不提供记忆系统、不做上下文压缩、不定义工具 schema。它给模型一个 `/work` 目录和一条 `bash`,剩下的——记住什么、放在哪、怎么复用——全交给模型自己决定。这个仓库同时是一套实验装置:用来观察"模型拿到 shell 之后会不会自己长出记忆"。

## 快速开始

```bash
# 需要 Linux + root(cgroup v2)。Docker 里的用法见下。
cargo build --release
export DEEPSEEK_API_KEY=sk-...
./target/release/conch --task "统计 /work 下每个 .log 文件的行数,写到 summary.txt"
```

模型每轮回一个 ```bash 代码块,conch 在沙箱里跑掉,把结果贴回去;回 `DONE` 就结束。

## 支持的服务商

一张表覆盖两类协议,**绝大多数服务商都属于这两类**:

| 协议 | 代表 |
|---|---|
| OpenAI 兼容 `/chat/completions` | deepseek、openai、moonshot、zhipu、qwen、siliconflow、openrouter、groq、together、gemini(兼容端点)、ollama、vllm |
| Anthropic `/v1/messages` | anthropic |

```bash
conch --provider deepseek --model deepseek-chat --task "..."
conch --provider anthropic --model claude-sonnet-4-5 --task "..."
# 任意自建 / 中转服务
conch --base-url https://your-gateway/v1 --key sk-xxx --model qwen3 --task "..."
```

key 默认从环境变量读(`DEEPSEEK_API_KEY` 等),**永远不会进入沙箱**:子进程是 `env_clear()` 起的。

## 沙箱做了什么

每条命令 = 一个一次性命名空间 + 一个 cgroup。

- **cgroup v2**:`memory.max`、`pids.max`、`cpu.max`、`memory.oom.group=1`;超时用 `cgroup.kill` 一次性杀掉整组,`sleep 999 &` 逃不掉
- **namespace**:mount / pid / net / uts / ipc 全隔离,`pivot_root` 换成最小根,`/bin /lib /usr /etc` 只读挂入
- **没有网络**:子进程在独立 net ns 里,只有一块 down 掉的 lo
- **只读根 + 唯一可写 `/work`**:宿主路径、宿主的 `/Users`、`/home` 全部不可见

代价要说清楚:不跑 seccomp(需要任意 shell 语义),因此边界依赖 namespace + cgroup + 无网络;`--no-sandbox` 仅供开发调试,没有任何保护。

**cgroup 是尽力而为**:嵌套容器、未委派的 CI、Docker Desktop 都写不进配额。这时 conch 打一条警告,退回 `RLIMIT_AS`/`RLIMIT_CPU` + `setsid` 后的进程组 `kill(-pgid)`,隔离(命名空间、只读根、无网络)不受影响,只有 `pids.max`(fork 炸弹)和 OOM 整组回收这两条失去硬保证。`tests/edge.sh` 会识别这种情况并把对应用例标成跳过,不会假装通过。

## 架构

```
main.rs     循环:请求 → 解析 ```bash → 执行 → 贴回观察      ~270 行
llm.rs      服务商表 + 两种线格式 + 重试                       ~150 行
sandbox.rs  cgroup / namespace / pivot_root / 超时             ~370 行
```

执行路径(出问题按这条链查):

```
task → LLM → parse(```bash | DONE) → sandbox.run
     → cgroup 配额 → spawn conch __enter → unshare → pivot_root → sh -c
     → 抓 stdout/stderr → trace.jsonl → 回填观察 → 下一轮
```

**为什么子进程是 `conch __enter` 而不是 `Command::pre_exec` 里 fork**:`pre_exec` 里再 fork 会让 Rust 的 `spawn` 一直等 exec 握手信号(中间进程永不 exec),父进程卡死在 `recvfrom`,超时逻辑根本没机会跑,而且输出超过管道缓冲(64KB)时直接死锁。改成 re-exec 自己之后,父进程拿到的就是普通子进程,`try_wait` + `kill(-pgid)` + 排空管道全部按预期工作。这个坑在 `tests/edge.sh` 的"超时被终止"和"超长输出被截断"两条用例上会立刻暴露。

每一步都写 `trace.jsonl`(在 work 目录旁边,沙箱内改不到)。

## 在 Docker 里跑

配额能不能用,取决于容器拿到的 cgroup 视图:

```bash
# 真配额(pids.max / memory.max 可写):cgroup 视图用宿主的那份
docker run --rm --privileged --cgroupns=host -v "$PWD":/app -w /app \
  alpine:latest sh -c 'apk add --no-cache bash procps libgcc; BIN=/app/target/release/conch bash /app/tests/edge.sh'

# 默认的 --cgroupns=private 下控制器没被委派,只能降级到 rlimit,edge.sh 会把 pids 用例标跳过
```

## 测试与 CI

```bash
make ci      # = fmt + clippy + test + build + smoke + edge
```

- `cargo test`:解析器、截断、itoa 的单元测试
- `tests/smoke.sh`:起一个假的 OpenAI 兼容服务,跑完整循环,**不需要 key**(非 root 时自动 `--no-sandbox`,只验循环)
- `tests/edge.sh`:28 项真沙箱边界用例(只读根、宿主不可见、无网卡无默认路由、PID 1、env 清空、OOM、fork 炸弹、超时孙进程、32KB 截断、并发……)

GitHub Actions 分两个 job:`check`(fmt/clippy/test/smoke)和 `sandbox`(sudo 下跑 edge)。合并前两个都要绿。`sandbox` job 会先探测 cgroup v2 可写性并在不可写时给出 warning——`pids.max` 这类用例只有在真 Linux + 可委派 cgroup 上才有意义。

## 实验用法

```bash
conch --file evals/tasks/01-grep-sort/task.md --work /tmp/run01
```

`evals/run.sh` 会批量跑一遍并汇总成功率和 token 消耗,用来和 Pi 这类极简基线对比。