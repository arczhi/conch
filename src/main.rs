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
use std::collections::HashMap;
use std::fs::OpenOptions;
use std::hash::{Hash, Hasher};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

const SYSTEM: &str = "\
You are conch, a shell agent. Every turn you reply with bash, and bash is the only tool you have.

You have a hard budget of {steps} steps. Each step costs a full round trip, so spend them on the
work itself, not on looking around. Once the failing check passes, stop: do not audit the rest of
the project, and do not fix things nobody asked about.

Reply with one or more ```bash blocks. They run in order as the steps of one plan, the plan stops
at the first block that fails, and you get every block's exit and output back in one observation.
So one turn can be a whole cycle - read the file, patch it, run the check - instead of three.
Make the last command of a block the one that proves that step, and guard a command that is allowed
to fail with `|| true`.

Work like a surgeon:
- When something fails, run just that one failing check and read the first traceback, not the tail
  of the whole suite.
- Search the project at most once; go straight to the file the error names.
- Change only what the report is about. Do not fix imports, style or other services on the way.
- Fix the rule, not the symptom: a green check only counts if the rule itself is now right, not
  just unreachable from that one caller.

When the work is finished and proven, reply with the single line: DONE

Environment:
- /work is the only writable directory. The rest of the filesystem is read-only.
- There is no network. Each block runs in a fresh process; only files under /work survive.
- Observations are truncated, so read line ranges instead of whole files and keep output short.";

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
  --reply-tokens <n> cap on one reply, default 4096
  --no-sandbox       run unisolated (debugging only, no protection at all)

Exit code: 0 = the model declared done, 1 = out of steps or an error";

#[derive(Debug, PartialEq, Eq)]
enum Action {
    /// The blocks of one plan, in the order they were written.
    Run(Vec<String>),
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
    let reply_tokens: u64 = num(&argv, "--reply-tokens", 4096);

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
    .map(|l| l.with_effort(get(&argv, "--effort").as_deref()).with_reply_tokens(reply_tokens))
    .unwrap_or_else(|e| die(&e));

    let sandbox = open_sandbox(&work, no_sandbox);
    let limits = Limits { mem_mb, pids: 128, cpu_pct: 200, timeout: Duration::from_secs(timeout) };
    let trace_path = work.parent().unwrap_or(Path::new(".")).join("trace.jsonl");
    let mut trace = OpenOptions::new().create(true).append(true).open(&trace_path).ok();

    let started = Instant::now();
    let (mut steps, mut tokens, mut done) = (0usize, 0u64, false);
    let system = SYSTEM.replace("{steps}", &max_steps.to_string());
    let mut msgs = vec![Msg::user(task)];
    let mut seen: HashMap<u64, usize> = HashMap::new();

    while steps < max_steps {
        steps += 1;
        let (reply, t) = match llm.complete(&system, &msgs) {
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
            Some(Action::Run(blocks)) => {
                // Run the plan block by block, stop at the first failure, and hand every result
                // back at once: that is what makes a read-patch-check cycle cost one turn.
                let mut ran: Vec<(String, Output)> = Vec::new();
                for (i, block) in blocks.iter().enumerate() {
                    let last = i + 1 == blocks.len();
                    let out = exec(sandbox.as_ref(), &work, block, &limits, last);
                    eprintln!(
                        "[{steps}] {}/{} exit={}{} {:?}",
                        i + 1,
                        blocks.len(),
                        out.exit,
                        if out.timed_out { " TIMEOUT" } else { "" },
                        block.lines().next().unwrap_or("")
                    );
                    if let Some(f) = trace.as_mut() {
                        let _ = writeln!(
                            f,
                            "{}",
                            serde_json::json!({"step": steps, "block": i + 1, "cmd": block, "exit": out.exit, "timed_out": out.timed_out})
                        );
                    }
                    let failed = out.exit != 0;
                    ran.push((block.clone(), out));
                    if failed {
                        break;
                    }
                }
                let mut obs = render(&ran, blocks.len() - ran.len(), &work);
                if ran.len() == blocks.len() {
                    if let Some((cmd, out)) = ran.last() {
                        // An edit that ran but changed nothing reads like success. Say it out loud,
                        // or the model spends two turns verifying a change nobody made.
                        if out.exit == 0 && looks_like_edit(cmd) && obs.contains("[changed]\nnothing") {
                            obs.push_str("\nno file changed: that edit did not apply (wrong pattern or path?)\n");
                        }
                    }
                }
                // The same observation twice means the last command taught nothing: say so in eight
                // words instead of paying for the same six thousand characters again.
                let h = hash(&obs);
                let obs = match seen.insert(h, steps) {
                    Some(prev) => {
                        format!("(step {steps} is byte-identical to step {prev}: nothing new. Change the command.)")
                    }
                    None => obs,
                };
                msgs.push(Msg::user(format!("Observation (step {steps}/{max_steps}):\n{obs}")));
            }
            None => msgs.push(Msg::user(format!(
                "No ```bash block found (step {steps}/{max_steps}). Reply with bash, or DONE when finished.",
            ))),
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

/// One turn allows exactly one action: run the bash of that turn, or declare done.
/// Every block of the reply is one step of the plan, kept separate so the runtime can stop the
/// plan at the first one that fails.
fn parse(reply: &str) -> Option<Action> {
    let mut parts: Vec<String> = Vec::new();
    let mut rest = reply;
    while let Some(start) = rest.find("```") {
        let after = &rest[start + 3..];
        let body = after.split_once('\n').map_or(after, |(_, b)| b);
        let Some(end) = body.find("```") else { break };
        if !body[..end].trim().is_empty() {
            parts.push(body[..end].trim().to_string());
        }
        rest = &body[end + 3..];
    }
    if !parts.is_empty() {
        return Some(Action::Run(parts));
    }
    reply.lines().any(|l| l.trim().eq_ignore_ascii_case("done")).then_some(Action::Done)
}

/// What the turn changed, appended to its own output. A silent `sed` that matches nothing looks
/// exactly like a successful edit otherwise, and the model then "verifies" a change nobody made.
const CHANGED: &str = r#"
if git rev-parse --git-dir >/dev/null 2>&1; then
  s=$( { git diff --stat -- . 2>/dev/null; git ls-files --others --exclude-standard | sed 's/^/?? /'; } | tail -6)
  printf '\n[changed]\n%s\n' "${s:-nothing}"
fi
"#;

/// `with_changed` is only set on the last block that actually ran, so the diffstat is paid once
/// per turn instead of once per block.
fn exec(sandbox: Option<&Sandbox>, work: &Path, shell: &str, lim: &Limits, with_changed: bool) -> Output {
    let shell = &if with_changed { format!("{shell}{CHANGED}") } else { shell.to_string() };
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
    let sb = Sandbox::new(work).unwrap_or_else(|e| die(&e.to_string()));
    eprintln!("{}", sb.caps); // one honest line: what this machine actually enforces
    Some(sb)
}

/// Run one command and print a structured result. CI and the edge-case script use only this.
fn probe(work: &Path, cmd: &str, mem_mb: u64, timeout: u64, no_sandbox: bool) -> ! {
    let sb = open_sandbox(work, no_sandbox);
    let lim = Limits { mem_mb, pids: 128, cpu_pct: 200, timeout: Duration::from_secs(timeout) };
    let out = exec(sb.as_ref(), work, cmd, &lim, false);
    // Plain text so shell scripts can assert on it; the JSON summary is the last line
    println!("exit={}", out.exit);
    println!("timed_out={}", u8::from(out.timed_out));
    println!("---stdout---\n{}", out.stdout);
    println!("---stderr---\n{}", out.stderr);
    std::process::exit(if out.timed_out { 124 } else { 0 })
}

/// Room per observation, in characters. Reading a 400-line file in three turns instead of one is a
/// worse trade than paying for the extra 6k characters: a turn costs a round trip, a token does not.
const OBS_CHARS: usize = 6000;

/// One section per block that ran, plus a note about the blocks the failure skipped. The commands
/// are echoed back as one clipped line each: they are the model's own words, so the only thing it
/// needs is the anchor that says which section is which.
fn render(ran: &[(String, Output)], skipped: usize, work: &Path) -> String {
    let total = ran.len() + skipped;
    let share = (OBS_CHARS / ran.len().max(1)).max(400);
    let mut s = String::new();
    for (i, (cmd, out)) in ran.iter().enumerate() {
        let first = cmd.lines().next().unwrap_or("");
        let first: String = first.chars().take(90).collect();
        s.push_str(&format!(
            "[{}/{}] exit={}{}  {first}\n",
            i + 1,
            total,
            out.exit,
            if out.timed_out { " TIMEOUT" } else { "" }
        ));
        let body = format!("{}{}", out.stdout, out.stderr);
        let body = if out.timed_out { format!("(killed by cgroup.kill on timeout)\n{body}") } else { body };
        // A failure is the only section the model has to act on, so it gets the room.
        s.push_str(&truncate(&body, if out.exit != 0 { share * 2 } else { share }));
        if out.exit != 0 {
            s.push_str(&context(&body, work)); // the traceback already named the line
        }
    }
    if skipped > 0 {
        s.push_str(&format!("plan stopped at the failing block: {skipped} of {total} blocks not run\n"));
    }
    s
}

/// The compiler or the traceback already said where it broke. Open that window here instead of
/// letting the model spend a whole round trip on `sed -n '40,60p' file`.
fn context(text: &str, work: &Path) -> String {
    let text = text.replace("\", line ", ":"); // python: File "x.py", line 12 -> x.py:12
    let mut out = String::new();
    let mut shown = 0;
    for tok in text.split_whitespace() {
        if shown == 2 {
            break;
        }
        let Some((path, line)) = at_line(tok) else { continue };
        let p = if path.starts_with('/') { PathBuf::from(&path) } else { work.join(&path) };
        let Ok(p) = p.canonicalize() else { continue };
        if !p.starts_with(work) {
            continue; // never read outside the work dir, however convincing the error looks
        }
        let Ok(src) = std::fs::read_to_string(&p) else { continue };
        let lines: Vec<&str> = src.lines().collect();
        let from = line.saturating_sub(9).max(1);
        let to = (line + 8).min(lines.len());
        if to < from {
            continue;
        }
        out.push_str(&format!("\n--- {}:{line} ---\n", p.strip_prefix(work).unwrap_or(&p).display()));
        for n in from..=to {
            out.push_str(&format!("{n:>5}| {}\n", lines[n - 1]));
        }
        shown += 1;
    }
    out
}

/// `x.py:12`, `x.py:12:5`, `foo.c:12:3: error:` — pull the path and the line out of any of them.
fn at_line(tok: &str) -> Option<(String, usize)> {
    let t = tok.trim_matches(|c: char| !(c.is_alphanumeric() || "/._-".contains(c)));
    let parts: Vec<&str> = t.split(':').collect();
    for (i, p) in parts.iter().enumerate().skip(1) {
        if p.is_empty() || !p.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let path = parts[..i].join(":");
        if path.contains('.') || path.contains('/') {
            return p.parse().ok().map(|n| (path, n));
        }
    }
    None
}

/// Does this command intend to write a file? Used only to call out a write that did nothing.
fn looks_like_edit(cmd: &str) -> bool {
    ["sed -i", "tee ", ">>", " > ", "cat >", "patch ", "mv ", "cp ", "rm ", "mkdir "].iter().any(|m| cmd.contains(m))
}

fn hash(s: &str) -> u64 {
    let mut h = std::collections::hash_map::DefaultHasher::new();
    s.hash(&mut h);
    h.finish()
}

/// Keep the head and the tail, drop the middle: context comes first, the failure usually last.
fn truncate(s: &str, n: usize) -> String {
    let total = s.chars().count();
    if total <= n {
        return s.to_string();
    }
    let head_n = n * 2 / 5;
    let tail_n = n - head_n;
    let head: String = s.chars().take(head_n).collect();
    let tail: String = s.chars().skip(total - tail_n).collect();
    format!("{head}\n…({} chars elided, use line ranges)\n{tail}", total - n)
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
        assert_eq!(action(r), Some(Action::Run(vec!["ls -la /work".into()])));
    }

    #[test]
    fn accepts_bare_fence_and_sh_tag() {
        assert_eq!(action("```sh\necho hi\n```"), Some(Action::Run(vec!["echo hi".into()])));
        assert_eq!(action("```\nprintf 'a'\n```"), Some(Action::Run(vec!["printf 'a'".into()])));
    }

    #[test]
    fn done_line_finishes() {
        assert_eq!(action("DONE"), Some(Action::Done));
        assert_eq!(action("  done \n"), Some(Action::Done));
    }

    #[test]
    fn block_wins_over_done_text() {
        assert_eq!(action("after DONE I want to run ```bash\ntrue\n```"), Some(Action::Run(vec!["true".into()])));
    }

    #[test]
    fn prose_without_action_is_none() {
        assert_eq!(action("I think we should read the file first."), None);
        assert_eq!(action("```bash\n```"), None, "an empty block is not an action");
    }

    #[test]
    fn truncate_keeps_head_and_tail() {
        let s = "abcdefg";
        assert_eq!(truncate(s, 5), "ab\n…(2 chars elided, use line ranges)\nefg");
        assert_eq!(truncate(s, 99), s);
        assert_eq!(truncate("café—ok", 4), "c\n…(3 chars elided, use line ranges)\n—ok");
    }

    #[test]
    fn several_blocks_are_one_plan() {
        let r = "first\n```bash\ncd /work\n```\nthen\n```sh\nls\n```";
        assert_eq!(action(r), Some(Action::Run(vec!["cd /work".into(), "ls".into()])));
    }

    #[test]
    fn a_failing_block_hides_the_blocks_behind_it() {
        let ran = vec![
            (
                "grep -n tax a.py".to_string(),
                Output { stdout: "7:tax\n".into(), stderr: String::new(), exit: 0, timed_out: false },
            ),
            (
                "sed -i s/x/y/ a.py".to_string(),
                Output { stdout: String::new(), stderr: "sed: no such file".into(), exit: 2, timed_out: false },
            ),
        ];
        let out = render(&ran, 1, Path::new("/nonexistent"));
        assert!(out.starts_with("[1/3] exit=0  grep -n tax a.py\n7:tax\n"), "{out}");
        assert!(out.contains("[2/3] exit=2  sed -i s/x/y/ a.py"), "{out}");
        assert!(out.ends_with("plan stopped at the failing block: 1 of 3 blocks not run\n"), "{out}");
    }

    #[test]
    fn reads_a_location_out_of_any_error_format() {
        let at = |s: &str| at_line(s);
        assert_eq!(at("x.py:12:5"), Some(("x.py".into(), 12)), "python and node");
        assert_eq!(at("(/work/a.js:7)"), Some(("/work/a.js".into(), 7)), "node stack frame");
        assert_eq!(at("foo.c:12:3:"), Some(("foo.c".into(), 12)), "gcc");
        assert_eq!(at("src/main.rs:40"), Some(("src/main.rs".into(), 40)), "rustc, after the -->");
        assert_eq!(at("main.go:9"), Some(("main.go".into(), 9)), "go");
        assert_eq!(at("12:30"), None, "a time is not a location");
        assert_eq!(at("error:"), None);
    }

    #[test]
    fn opens_the_named_window_and_nothing_outside_work() {
        let work = std::env::temp_dir().join(format!("conch-ctx-{}", std::process::id()));
        std::fs::create_dir_all(&work).unwrap();
        std::fs::write(work.join("a.py"), "1\n2\n3\n4\n").unwrap();
        let text = "Traceback (most recent call last):\n  File \"a.py\", line 3, in f\nZeroDivisionError";
        let got = context(text, &work);
        assert!(got.contains("--- a.py:3 ---"), "{got}");
        assert!(got.contains("3| 3"), "{got}");
        assert_eq!(context("File \"/etc/passwd\", line 1", &work), "", "outside work is refused");
        std::fs::remove_dir_all(&work).ok();
    }

    #[test]
    fn an_edit_that_writes_nothing_is_worth_flagging() {
        assert!(looks_like_edit("sed -i 's/a/b/' x.py"));
        assert!(looks_like_edit("printf x > out.txt"));
        assert!(!looks_like_edit("cat x.py"));
        assert!(!looks_like_edit("python3 test.py"));
    }
}
