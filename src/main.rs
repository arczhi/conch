//! conch — 只做两件事的 agent 运行时:把模型写的 bash 跑掉,并保证它跑不出边界。
//!
//! 没有记忆层、没有上下文压缩、没有工具 schema。状态只存在于 /work 里的文件,
//! 怎么用这些文件是模型自己的事。

mod llm;
mod sandbox;

use llm::{Llm, Msg};
use sandbox::{Limits, Output, Sandbox};
use std::fs::OpenOptions;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

const SYSTEM: &str = "\
You are conch, a shell agent. Solve the task by running bash.
Reply with exactly one ```bash block per turn. When the task is complete, reply with the single line: DONE

Environment:
- /work is the only writable directory. The rest of the filesystem is read-only.
- There is no network.
- Every command runs in a fresh process. Only files under /work survive between commands.
- Prefer one command that finishes the job over many that explore. Keep output small.";

const USAGE: &str = "\
conch — 极简 shell agent 运行时

  conch --task \"统计 /work 下有多少行 log\"            # 直接给任务
  conch --file evals/tasks/01-count/task.md            # 从文件读任务

选项
  --provider <名>   默认 deepseek,可选: {providers}
  --model <名>      不填用该 provider 的默认模型
  --base-url <url>  指向任意 OpenAI 兼容服务(自建 vllm、one-api 等)
  --key <sk-...>    默认读环境变量 DEEPSEEK_API_KEY 等
  --work <目录>     挂载为沙箱 /work 的宿主机目录,默认 ./work
  --max-steps <n>   默认 20
  --timeout <秒>    单条命令超时,默认 120
  --mem <MB>        默认 512
  --no-sandbox      不隔离直接跑(仅开发调试,没有任何保护)

退出码:0 = 模型自己判定完成,1 = 步数用尽或出错";

#[derive(Debug, PartialEq, Eq)]
enum Action {
    Run(String),
    Done,
}

fn main() {
    let argv: Vec<String> = std::env::args().skip(1).collect();

    // 内部子命令:子进程侧做隔离,做完 exec 到 /bin/sh。不返回。
    if argv.first().map(String::as_str) == Some(sandbox::ENTER) {
        sandbox::enter();
    }

    if argv.is_empty() || argv.iter().any(|a| a == "-h" || a == "--help") {
        println!("{}", USAGE.replace("{providers}", &llm::names()));
        return;
    }

    let work = PathBuf::from(get(&argv, "--work").unwrap_or_else(|| "./work".into()));
    let max_steps: usize = num(&argv, "--max-steps", 20);
    let mem_mb: u64 = num(&argv, "--mem", 512);
    let timeout: u64 = num(&argv, "--timeout", 120);
    let no_sandbox = argv.iter().any(|a| a == "--no-sandbox");

    std::fs::create_dir_all(&work).unwrap_or_else(|e| die(&format!("建 {} 失败: {e}", work.display())));

    // --probe: 只跑一条命令并输出结构化结果,给 CI 和边界测试脚本断言用
    if let Some(cmd) = get(&argv, "--probe") {
        probe(&work, &cmd, mem_mb, timeout, no_sandbox);
    }

    let task = match (get(&argv, "--task"), get(&argv, "--file")) {
        (Some(t), _) => t,
        (None, Some(f)) => std::fs::read_to_string(&f).unwrap_or_else(|e| die(&format!("读 {f} 失败: {e}"))),
        _ => die("需要 --task 或 --file"),
    };

    let llm = Llm::new(
        &get(&argv, "--provider").unwrap_or_else(|| "deepseek".into()),
        get(&argv, "--model").as_deref(),
        get(&argv, "--base-url").as_deref(),
        get(&argv, "--key").as_deref(),
    )
    .unwrap_or_else(|e| die(&e));

    let sandbox = open_sandbox(&work, no_sandbox);
    let limits = Limits { mem_mb, pids: 128, cpu_pct: 200, timeout: Duration::from_secs(timeout) };
    let trace_path = work.parent().unwrap_or(Path::new(".")).join("trace.jsonl");
    let mut trace = OpenOptions::new().create(true).append(true).open(&trace_path).ok();

    let started = Instant::now();
    let (mut steps, mut tokens, mut done) = (0usize, 0u64, false);
    let mut msgs = vec![Msg::user(task)];

    while steps < max_steps {
        steps += 1;
        let (reply, t) = match llm.complete(SYSTEM, &msgs) {
            Ok(v) => v,
            Err(e) => {
                eprintln!("模型调用失败: {e}");
                break;
            }
        };
        tokens += t;
        msgs.push(Msg::assistant(reply.clone()));

        match parse(&reply) {
            Some(Action::Done) => {
                done = true;
                break;
            }
            Some(Action::Run(cmd)) => {
                let out = exec(sandbox.as_ref(), &work, &cmd, &limits);
                eprintln!(
                    "[{steps}] exit={}{} {:?}",
                    out.exit,
                    if out.timed_out { " TIMEOUT" } else { "" },
                    cmd.lines().next().unwrap_or("")
                );
                if let Some(f) = trace.as_mut() {
                    let _ = writeln!(
                        f,
                        "{}",
                        serde_json::json!({"step": steps, "cmd": cmd, "exit": out.exit, "timed_out": out.timed_out})
                    );
                }
                msgs.push(Msg::user(format!("Observation:\n{}", render(&cmd, &out))));
            }
            None => msgs.push(Msg::user("没有找到 ```bash 代码块。每轮只回一个 bash 代码块,完成时回 DONE。")),
        }
    }

    println!(
        "{}",
        serde_json::json!({
            "done": done,
            "steps": steps,
            "tokens": tokens,
            "seconds": (started.elapsed().as_secs_f64() * 10.0).round() / 10.0,
            "model": llm.model,
            "trace": trace_path.display().to_string(),
        })
    );
    std::process::exit(if done { 0 } else { 1 });
}

/// 一轮回复只允许一个动作:跑一段 bash,或者宣布结束。
fn parse(reply: &str) -> Option<Action> {
    if let Some(start) = reply.find("```") {
        let rest = &reply[start + 3..];
        let body = rest.split_once('\n').map_or(rest, |(_, b)| b);
        if let Some(end) = body.find("```") {
            let cmd = body[..end].trim();
            if !cmd.is_empty() {
                return Some(Action::Run(cmd.to_string()));
            }
        }
    }
    reply.lines().any(|l| l.trim().eq_ignore_ascii_case("done")).then_some(Action::Done)
}

fn exec(sandbox: Option<&Sandbox>, work: &Path, shell: &str, lim: &Limits) -> Output {
    if let Some(sb) = sandbox {
        return sb.run(shell, lim).unwrap_or_else(|e| Output {
            stdout: String::new(),
            stderr: format!("沙箱启动失败: {e}"),
            exit: 125,
            timed_out: false,
        });
    }
    match Command::new("/bin/sh").arg("-c").arg(shell).current_dir(work).output() {
        Ok(o) => Output {
            stdout: String::from_utf8_lossy(&o.stdout).into_owned(),
            stderr: String::from_utf8_lossy(&o.stderr).into_owned(),
            exit: o.status.code().unwrap_or(-1),
            timed_out: false,
        },
        Err(e) => Output { stdout: String::new(), stderr: e.to_string(), exit: 125, timed_out: false },
    }
}

fn open_sandbox(work: &Path, no_sandbox: bool) -> Option<Sandbox> {
    if no_sandbox {
        eprintln!("警告: --no-sandbox,命令将在当前文件系统直接执行");
        return None;
    }
    Some(Sandbox::new(work).unwrap_or_else(|e| die(&e.to_string())))
}

/// 跑一条命令,把结果结构化输出。CI 和边界测试脚本只依赖这个入口。
fn probe(work: &Path, cmd: &str, mem_mb: u64, timeout: u64, no_sandbox: bool) -> ! {
    let sb = open_sandbox(work, no_sandbox);
    let lim = Limits { mem_mb, pids: 128, cpu_pct: 200, timeout: Duration::from_secs(timeout) };
    let out = exec(sb.as_ref(), work, cmd, &lim);
    // 纯文本块,方便 shell 脚本断言;需要 JSON 的地方读 --json 的汇总行
    println!("exit={}", out.exit);
    println!("timed_out={}", u8::from(out.timed_out));
    println!("---stdout---\n{}", out.stdout);
    println!("---stderr---\n{}", out.stderr);
    std::process::exit(if out.timed_out { 124 } else { 0 })
}

fn render(cmd: &str, out: &Output) -> String {
    let body = format!("{}{}", out.stdout, out.stderr);
    let body = if out.timed_out { format!("(超时被 cgroup.kill 终止)\n{body}") } else { body };
    format!("$ {cmd}\n[exit {}]\n{}", out.exit, truncate(&body, 3000))
}

fn truncate(s: &str, n: usize) -> String {
    if s.chars().count() <= n {
        return s.to_string();
    }
    let head: String = s.chars().take(n).collect();
    format!("{head}\n…(截断)")
}

fn get(argv: &[String], name: &str) -> Option<String> {
    argv.iter().position(|a| a == name).and_then(|i| argv.get(i + 1)).cloned()
}

fn num<T: std::str::FromStr>(argv: &[String], name: &str, default: T) -> T {
    get(argv, name).and_then(|v| v.parse().ok()).unwrap_or(default)
}

fn die(msg: &str) -> ! {
    eprintln!("{msg}");
    std::process::exit(2)
}
#[cfg(test)]
mod tests {
    use super::*;

    fn action(reply: &str) -> Option<Action> {
        parse(reply)
    }

    #[test]
    fn takes_the_bash_block() {
        let r = "先看一下目录:\n```bash\nls -la /work\n```\n然后再说";
        assert_eq!(action(r), Some(Action::Run("ls -la /work".into())));
    }

    #[test]
    fn accepts_bare_fence_and_sh_tag() {
        assert_eq!(action("```sh\necho hi\n```"), Some(Action::Run("echo hi".into())));
        assert_eq!(action("```\nprintf 'a'\n```"), Some(Action::Run("printf 'a'".into())));
    }

    #[test]
    fn done_line_finishes() {
        assert_eq!(action("DONE"), Some(Action::Done));
        assert_eq!(action("  done \n"), Some(Action::Done));
    }

    #[test]
    fn block_wins_over_done_text() {
        assert_eq!(action("DONE 之后我想跑 ```bash\ntrue\n```"), Some(Action::Run("true".into())));
    }

    #[test]
    fn prose_without_action_is_none() {
        assert_eq!(action("我觉得应该先看看文件。"), None);
        assert_eq!(action("```bash\n```"), None, "空代码块不算动作");
    }

    #[test]
    fn truncate_respects_char_boundary() {
        let s = "一二三四五";
        assert_eq!(truncate(s, 2), "一二\n…(截断)");
        assert_eq!(truncate(s, 99), s);
    }
}
