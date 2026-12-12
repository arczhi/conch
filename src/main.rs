//! conch — an agent runtime that does two things: run the bash the model writes,
//! and keep that bash inside a fence.
//!
//! No memory layer, no context compaction, no tool schemas. State lives only in
//! the files under /work,
//! and how to use them is the model's business.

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
conch — a minimal shell agent runtime

  conch --task \"count the lines under /work\"          # task on the command line
  conch --file evals/tasks/01-rounding/task.md         # task from a file

Options
  --provider <name>  default deepseek; one of: {providers}
  --model <name>     defaults to that provider's default model
  --effort <level>   reasoning effort: off/minimal/low/medium/high/max
  --base-url <url>   any OpenAI-compatible endpoint (self-hosted vllm, one-api, ...)
  --key <sk-...>     defaults to $DEEPSEEK_API_KEY and friends
  --work <dir>       host dir mounted as /work in the sandbox, default ./work
  --max-steps <n>    default 20
  --timeout <secs>   per-command timeout, default 120
  --mem <MB>         memory cap, default 512
  --no-sandbox       run unisolated (debugging only, no protection at all)

Exit code: 0 = the model declared done, 1 = out of steps or an error";

#[derive(Debug, PartialEq, Eq)]
enum Action {
    Run(String),
    Done,
}

fn main() {
    let argv: Vec<String> = std::env::args().skip(1).collect();

    // Internal subcommand: isolate on the child side, then exec /bin/sh. Never returns.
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

    std::fs::create_dir_all(&work).unwrap_or_else(|e| die(&format!("cannot create {}: {e}", work.display())));

    // --probe: run one command and print a structured result, for CI and edge-case assertions
    if let Some(cmd) = get(&argv, "--probe") {
        probe(&work, &cmd, mem_mb, timeout, no_sandbox);
    }

    let task = match (get(&argv, "--task"), get(&argv, "--file")) {
        (Some(t), _) => t,
        (None, Some(f)) => std::fs::read_to_string(&f).unwrap_or_else(|e| die(&format!("cannot read {f}: {e}"))),
        _ => die("need --task or --file"),
    };

    let llm = Llm::new(
        &get(&argv, "--provider").unwrap_or_else(|| "deepseek".into()),
        get(&argv, "--model").as_deref(),
        get(&argv, "--base-url").as_deref(),
        get(&argv, "--key").as_deref(),
    )
    .map(|l| l.with_effort(get(&argv, "--effort").as_deref()))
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
                eprintln!("model call failed: {e}");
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
            None => msgs.push(Msg::user(
                "No ```bash block found. Reply with exactly one bash block per turn, and DONE when finished.",
            )),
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

/// One turn allows exactly one action: run a bash block, or declare done.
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
            stderr: format!("sandbox failed to start: {e}"),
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
        eprintln!("warning: --no-sandbox, commands run unprotected on the current filesystem");
        return None;
    }
    Some(Sandbox::new(work).unwrap_or_else(|e| die(&e.to_string())))
}

/// Run one command and print a structured result. CI and the edge-case script use only this.
fn probe(work: &Path, cmd: &str, mem_mb: u64, timeout: u64, no_sandbox: bool) -> ! {
    let sb = open_sandbox(work, no_sandbox);
    let lim = Limits { mem_mb, pids: 128, cpu_pct: 200, timeout: Duration::from_secs(timeout) };
    let out = exec(sb.as_ref(), work, cmd, &lim);
    // Plain text so shell scripts can assert on it; the JSON summary is the last line
    println!("exit={}", out.exit);
    println!("timed_out={}", u8::from(out.timed_out));
    println!("---stdout---\n{}", out.stdout);
    println!("---stderr---\n{}", out.stderr);
    std::process::exit(if out.timed_out { 124 } else { 0 })
}

fn render(cmd: &str, out: &Output) -> String {
    let body = format!("{}{}", out.stdout, out.stderr);
    let body = if out.timed_out { format!("(killed by cgroup.kill on timeout)\n{body}") } else { body };
    format!("$ {cmd}\n[exit {}]\n{}", out.exit, truncate(&body, 3000))
}

fn truncate(s: &str, n: usize) -> String {
    if s.chars().count() <= n {
        return s.to_string();
    }
    let head: String = s.chars().take(n).collect();
    format!("{head}\n…(truncated)")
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
        let r = "let me look around first:\n```bash\nls -la /work\n```\nthen talk";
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
        assert_eq!(action("after DONE I want to run ```bash\ntrue\n```"), Some(Action::Run("true".into())));
    }

    #[test]
    fn prose_without_action_is_none() {
        assert_eq!(action("I think we should read the file first."), None);
        assert_eq!(action("```bash\n```"), None, "an empty block is not an action");
    }

    #[test]
    fn truncate_respects_char_boundary() {
        let s = "abcdefg";
        assert_eq!(truncate(s, 2), "ab\n…(truncated)");
        assert_eq!(truncate(s, 99), s);
    }
}
