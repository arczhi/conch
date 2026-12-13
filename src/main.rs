//! conch — an agent runtime that does two things: run the bash the model writes,
//! and keep that bash inside a fence.
//!
//! No memory layer, no context compaction, no tool schemas. State lives only in
//! the files under /work,
//! and how to use them is the model's business.

mod llm;
mod sandbox;
mod tui;

use llm::{Llm, Msg};
use sandbox::{Limits, Output, Sandbox};
use std::collections::HashMap;
use std::fs::OpenOptions;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

const SYSTEM: &str = "\
You are conch, a shell agent. Every turn you reply with bash, and bash is the only tool you have.

{budget}Each step costs a full round trip and real tokens, so spend them on the work itself, not on
looking around. Once the failing check passes, stop: do not audit the rest of the project, and do
not fix things nobody asked about.

Reply with one or more ```bash blocks. They run in order as the steps of one plan, the plan stops
at the first block that fails, and you get every block's exit and output back in one observation.
So one turn can be a whole cycle - read the file, patch it, run the check - instead of three.
Make the last command of a block the one that proves that step, and guard a command that is allowed
to fail with `|| true`.

Work like a surgeon:
- Run a check raw. Do not pipe it through `tail`, `head` or `sed -n`: the runtime prints the
  failing lines first and truncates the rest, so slicing it yourself only hides the traceback and
  costs another turn. To keep output small, ask for less (`grep -n`, `-q`, `--stat`, one test).
- Never run the same command twice. If the answer was not in the output, the command was wrong.
  The runtime counts command shapes ignoring numbers, so twelve `sed -n` windows of one file end the
  run: read 200 lines at once, or `grep -n` for the symbol you actually want.
- The [tree] in the first message lists every file in the repo. Never run `ls`, `ls -R` or `find`:
  it buys nothing and costs a turn. Go straight to the file the error names.
- Search once, and never the same token twice.
- Pick the test command once - the one the Makefile or README names - and reuse it exactly. Do not
  try a second runner to see if it agrees.
- Change only what the report is about. Do not fix imports, style or other services on the way.
- Stay inside `$CONCH_WORK`. Reading outside it buys nothing and writing there is refused, so a
  disk-wide search for your own files is the classic way to burn ten turns finding nothing.
- Fix the rule, not the symptom: a green check only counts if the rule itself is now right, not
  just unreachable from that one caller.

When the work is finished and proven, reply with the single line: DONE

Environment:
- Your shell starts in the work directory (`$CONCH_WORK`, which is `.`). It and /tmp are the only
  writable places; the rest of the filesystem is read-only.
- There is no network. Each block runs in a fresh process; only files in the work directory and
  /tmp survive, so `cd` does not carry over: prefix a block with `cd \"$CONCH_WORK\" &&` if it needs to.
- Observations are cut at 6k characters; a failure gets 12k and lists its key lines first.
- Read line ranges for big files, but one range per file per turn, not four turns of it.";

const USAGE: &str = "\
conch — a minimal shell agent runtime

  conch --task \"count the lines of every .log here\"    # task on the command line
  conch --file evals/tasks/01-rounding/task.md         # task from a file

Options
  --provider <name>  default deepseek; one of: {providers}
  --model <name>     defaults to that provider's default model
  --effort <level>   reasoning effort: off/minimal/low/medium/high/max
  --base-url <url>   any OpenAI-compatible endpoint (self-hosted vllm, one-api, ...)
  --key <sk-...>     defaults to $DEEPSEEK_API_KEY and friends
  --work <dir>       the directory the model works in, default . in a project, ./work otherwise
  --max-steps <n>    default 0 = no cap; a positive number is a hard budget
  --timeout <secs>   per-command timeout, default 120
  --mem <MB>         memory cap, default 512
  --net              let commands reach the network (go mod download, curl, a local server)
  --reply-tokens <n> cap on one reply, default 8192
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

    let work = PathBuf::from(get(&argv, "--work").unwrap_or_else(|| default_work().into()));
    // 0 means no cap: the same deal pi gets. Anything positive is a hard budget.
    let max_steps: usize = num(&argv, "--max-steps", 0);
    let mem_mb: u64 = num(&argv, "--mem", 512);
    let timeout: u64 = num(&argv, "--timeout", 120);
    let no_sandbox = argv.iter().any(|a| a == "--no-sandbox");
    let net = argv.iter().any(|a| a == "--net");
    let reply_tokens: u64 = num(&argv, "--reply-tokens", 8192); // room for a 3-block plan

    std::fs::create_dir_all(&work).unwrap_or_else(|e| die(&format!("cannot create {}: {e}", work.display())));
    // An empty window is not an error (the task may be "write this from scratch"), but it is the
    // one thing that makes the model hunt the filesystem instead of working, so say it out loud.
    if std::fs::read_dir(&work).map(|mut d| d.next().is_none()).unwrap_or(false) {
        let abs = std::fs::canonicalize(&work).unwrap_or_else(|_| work.clone());
        eprintln!("{} the work dir is empty: {}", tui::dim("note:"), abs.display());
    }

    // --probe: run one command and print a structured result, for CI and edge-case assertions
    if let Some(cmd) = get(&argv, "--probe") {
        probe(&work, &cmd, mem_mb, timeout, no_sandbox, net);
    }

    // No --task and no --file is not an error any more: it opens the prompt.
    let task = match (get(&argv, "--task"), get(&argv, "--file")) {
        (Some(t), _) => Some(t),
        (None, Some(f)) => Some(std::fs::read_to_string(&f).unwrap_or_else(|e| die(&format!("cannot read {f}: {e}")))),
        _ => None,
    };

    let llm = Llm::new(
        &get(&argv, "--provider").unwrap_or_else(|| "deepseek".into()),
        get(&argv, "--model").as_deref(),
        get(&argv, "--base-url").as_deref(),
        get(&argv, "--key").as_deref(),
    )
    .map(|l| l.with_effort(get(&argv, "--effort").as_deref()).with_reply_tokens(reply_tokens))
    .unwrap_or_else(|e| die(&e));

    let sandbox = open_sandbox(&work, no_sandbox, net);
    let limits = Limits { mem_mb, pids: 128, cpu_pct: 200, timeout: Duration::from_secs(timeout) };
    let trace_path = work.parent().unwrap_or(Path::new(".")).join("trace.jsonl");
    let mut trace = OpenOptions::new().create(true).append(true).open(&trace_path).ok();

    // 0 means no cap: the same deal pi gets. Anything positive is a hard budget.
    let budget = if max_steps == 0 { String::new() } else { format!("You have a hard budget of {max_steps} steps. ") };
    let system = SYSTEM.replace("{budget}", &budget);

    // One task on the command line, or a prompt when there is none: the same runtime either way.
    let mut agent = Agent {
        llm: &llm,
        sandbox: &sandbox,
        work: &work,
        limits: &limits,
        system: &system,
        max_steps,
        trace: &mut trace,
        msgs: Vec::new(),
        cold_sent: false,
        echo: false,
    };
    let Some(first) = task else {
        repl(&mut agent);
        return;
    };

    let started = Instant::now();
    let (done, steps, tokens) = agent.drive(&first);
    tui::say(
        &serde_json::json!({
            "done": done,
            "steps": steps,
            "tokens": tokens,
            "seconds": (started.elapsed().as_secs_f64() * 10.0).round() / 10.0,
            "model": llm.model,
            "trace": trace_path.display().to_string(),
        })
        .to_string(),
    );
    std::process::exit(if done { 0 } else { 1 });
}

/// One conversation with one work directory. `drive` runs a task to DONE or to the step cap; the
/// interactive loop calls it again on the same history, so a follow-up ("now add a test") still
/// knows what was said before.
struct Agent<'a> {
    llm: &'a Llm,
    sandbox: &'a Option<Sandbox>,
    work: &'a Path,
    limits: &'a Limits,
    system: &'a str,
    max_steps: usize,
    trace: &'a mut Option<std::fs::File>,
    msgs: Vec<Msg>,
    cold_sent: bool,
    echo: bool,
}

impl Agent<'_> {
    /// What the model cannot learn for a turn but would like to know: the files, where every
    /// definition lives, and what the project's own check says right now.
    fn cold(&self, task: &str) -> String {
        let files = exec(
            self.sandbox.as_ref(),
            self.work,
            "find . -type f -not -path './.git/*' | sort | head -60",
            self.limits,
            true,
        );
        let map = exec(
            self.sandbox.as_ref(),
            self.work,
            "grep -rnE '^[[:space:]]*(pub )?(def|class|fn|func|function|struct|enum|trait|impl|interface|export|public|private|protected) ' . 2>/dev/null | head -80",
            self.limits,
            true,
        );
        let (precheck, out) = match check(self.sandbox, self.work, self.limits) {
            Some((c, o)) => (c, format!("{}{}", o.stdout, o.stderr)),
            None => (String::from("(none detected)"), String::new()),
        };
        format!(
            "[tree]\n{}\n[map]\n{}\n[check] {precheck}\n{}\n[task]\n{task}",
            truncate(&format!("{}{}", files.stdout, files.stderr), 1200),
            truncate(&format!("{}{}", map.stdout, map.stderr), 2000),
            truncate(&out, 2500),
        )
    }

    /// Returns done, steps, tokens for this task.
    fn drive(&mut self, task: &str) -> (bool, usize, u64) {
        let msg = if self.cold_sent { format!("[task]\n{task}") } else { self.cold(task) };
        self.cold_sent = true;
        self.msgs.push(Msg::user(msg));
        // A check that is red now is the only one that can go green later, and that is the signal
        // the model itself would stop on.
        let red = check_cmd(self.work).and_then(|c| {
            let o = exec(self.sandbox.as_ref(), self.work, &c, self.limits, false);
            (o.exit != 0).then_some(c)
        });
        let (mut steps, mut tokens, mut done, mut quiet) = (0usize, 0u64, false, 0usize);
        let mut shapes: HashMap<String, usize> = HashMap::new();
        let (mut stall, mut touched) = (0usize, false);

        while self.max_steps == 0 || steps < self.max_steps {
            steps += 1;
            let wait = self.echo.then(|| tui::wait("thinking"));
            let reply = self.llm.complete(self.system, &self.msgs);
            drop(wait);
            let (reply, t) = match reply {
                Ok(v) => v,
                Err(e) => {
                    eprintln!("model call failed: {e}");
                    break;
                }
            };
            tokens += t;
            self.msgs.push(Msg::assistant(reply.clone()));
            // The model talks around its commands. That text is the only place it can say why it
            // stopped or what it found, so print it instead of throwing it away.
            if self.echo {
                if let Some(said) = prose(&reply) {
                    tui::say(&tui::dim(&said));
                }
            }

            match parse(&reply) {
                Some(Action::Done) => {
                    done = true;
                    break;
                }
                Some(Action::Run(blocks)) => {
                    quiet = 0;
                    // Run the plan block by block, stop at the first failure, and hand every result
                    // back at once: that is what makes a read-patch-check cycle cost one turn.
                    let mut ran: Vec<(String, Output)> = Vec::new();
                    for (i, block) in blocks.iter().enumerate() {
                        let last = i + 1 == blocks.len();
                        if self.echo {
                            let head = cell(block.lines().next().unwrap_or(""), 100);
                            tui::say(&format!("{} {}", tui::cyan("$"), tui::bold(&head)));
                        }
                        let out = exec(self.sandbox.as_ref(), self.work, block, self.limits, last);
                        eprintln!(
                            "{}",
                            tui::dim(&format!(
                                "[{steps}] {}/{} exit={}{} {:?}",
                                i + 1,
                                blocks.len(),
                                out.exit,
                                if out.timed_out { " TIMEOUT" } else { "" },
                                block.lines().next().unwrap_or("")
                            ))
                        );
                        if self.echo {
                            let body = format!("{}{}", out.stdout, out.stderr);
                            if !body.trim().is_empty() {
                                tui::say(&gutter(truncate(&body, 1500).trim_end()));
                            }
                        }
                        if let Some(f) = self.trace.as_mut() {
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
                    let mut obs = render(&ran, blocks.len() - ran.len(), self.work);
                    // After an edit the runtime re-runs the check that was red at the start, and
                    // ends the run when it goes green: the same signal the model would stop on.
                    if red.is_some()
                        && ran.len() == blocks.len()
                        && ran.iter().any(|(c, o)| o.exit == 0 && looks_like_edit(c))
                    {
                        if let Some((cmd, out)) = check(self.sandbox, self.work, self.limits) {
                            let body = format!("{}{}", out.stdout, out.stderr);
                            if out.exit == 0 {
                                eprintln!("[check] {cmd} is green: done");
                                done = true;
                                break;
                            }
                            obs.push_str(&format!("\n[check] {cmd}\n{}\n", truncate(&body, 1500)));
                        }
                    }
                    if ran.len() == blocks.len() {
                        if let Some((cmd, out)) = ran.last() {
                            // An edit that ran but changed nothing reads like success. Say it out
                            // loud, or the model spends two turns verifying a change nobody made.
                            if out.exit == 0 && looks_like_edit(cmd) && obs.contains("[changed]\nnothing") {
                                obs.push_str("\nno file changed: that edit did not apply (wrong pattern or path?)\n");
                            }
                        }
                    }
                    // A doom loop is visible from outside, and only from outside: a model grading
                    // its own loop is not a stopping condition. Two honest signals, both cheap:
                    // the same question asked again, and a tree that stopped changing.
                    let edited = ran.iter().any(|(c, o)| o.exit == 0 && looks_like_edit(c));
                    touched |= edited;
                    stall = if edited { 0 } else { stall + 1 };
                    let mut asked = 0;
                    for b in blocks.iter().filter(|b| !looks_like_edit(b)) {
                        let n = shapes.entry(shape(b)).or_insert(0);
                        *n += 1;
                        asked = asked.max(*n);
                    }
                    let stuck = (asked >= REPEAT_STOP).then(|| format!("the same command {asked} times"));
                    let idle =
                        (touched && stall >= IDLE_STOP).then(|| format!("{stall} steps without touching the tree"));
                    if let Some(why) = stuck.or(idle) {
                        eprintln!("{}", tui::dim(&format!("■ stopped: {why}")));
                        break;
                    }
                    let obs = if asked == REPEAT_NUDGE {
                        format!("{obs}\n[same command {asked} times: ask a different question. Read 200 lines at once instead of 20, or grep -n for the symbol.]")
                    } else if stall == IDLE_NUDGE {
                        format!(
                            "{obs}\n[{stall} steps without a change to the work tree: make the change, or reply DONE.]"
                        )
                    } else {
                        obs
                    };
                    let cap = self.max_steps;
                    let head = if cap == 0 { format!("step {steps}") } else { format!("step {steps}/{cap}") };
                    self.msgs.push(Msg::user(format!("Observation ({head}):\n{obs}")));
                }
                None => {
                    // One reminder, then the floor: a model that answers in prose twice is talking
                    // to the user, and a run that keeps asking for bash only burns steps.
                    quiet += 1;
                    if quiet > 1 {
                        break;
                    }
                    self.msgs
                        .push(Msg::user("No ```bash block found. Reply with bash, or DONE when finished.".to_string()));
                }
            }
        }
        (done, steps, tokens)
    }
}

/// Interactive mode: a line in, a plan out, on one work directory.
fn repl(agent: &mut Agent) {
    agent.echo = true;
    tui::init();
    tui::say(&format!(
        "{} {}",
        tui::bold("conch"),
        tui::dim(&format!("· {} · {}", agent.llm.model, agent.work.display()))
    ));
    tui::say(&tui::dim(if tui::tty() {
        "one task per line · /exit to leave · ↑↓ history"
    } else {
        "a task per line; /exit to leave"
    }));
    let mut ed = tui::Editor::new();
    loop {
        let line = match ed.read("› ") {
            Ok(Some(l)) => l,
            _ => return,
        };
        let task = line.trim();
        if task.is_empty() {
            continue;
        }
        if matches!(task, "/exit" | "/quit" | "exit" | "quit") {
            return;
        }
        let started = Instant::now();
        let (done, steps, tokens) = agent.drive(task);
        let secs = started.elapsed().as_secs_f64();
        let head = if done { tui::green("✓ done") } else { tui::red("■ stopped") };
        // Tokens are billed, not unique: every step resends the whole history, so the number that
        // tells the truth about cost is the sum, and the per-step average is what it grows from.
        let per = tui::human(if steps > 0 { tokens / steps as u64 } else { 0 });
        tui::say(&format!(
            "{} {}",
            head,
            tui::dim(&format!("· {steps} steps · {} tokens ({per}/step) · {secs:.1}s", tui::human(tokens)))
        ));
    }
}

/// The first `n` characters of the first line: a command can be a heredoc, and one echoed line is
/// all the screen needs.
fn cell(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Indent one block of command output behind a dim bar, the way a shell marks a continuation.
fn gutter(s: &str) -> String {
    s.lines().map(|l| format!("{} {l}", tui::dim("│"))).collect::<Vec<_>>().join("\n")
}

/// One turn allows exactly one action: run the bash of that turn, or declare done.
/// Run the project's own check once and hand back its command and output.
fn check(sandbox: &Option<Sandbox>, work: &Path, limits: &Limits) -> Option<(String, Output)> {
    let cmd = check_cmd(work)?;
    let out = exec(sandbox.as_ref(), work, &cmd, limits, false);
    Some((cmd, out))
}

/// The check this project runs its own tests with, picked from what is in the tree.
fn check_cmd(work: &Path) -> Option<String> {
    let has = |f: &str| work.join(f).exists();
    let pick = if has("pyproject.toml") || has("setup.cfg") || has("pytest.ini") || has("setup.py") {
        "python -m pytest -q"
    } else if has("go.mod") {
        "go test ./... 2>&1 | tail -30"
    } else if has("Cargo.toml") {
        "cargo test -q 2>&1 | tail -30"
    } else if has("package.json") {
        "npm test --silent 2>&1 | tail -30"
    } else if has("pom.xml") {
        "mvn -q -o test 2>&1 | tail -30"
    } else if has("build.gradle") {
        "gradle test -q 2>&1 | tail -30"
    } else if has("Makefile") {
        "make test 2>&1 | tail -30"
    } else {
        return None;
    };
    Some(pick.to_string())
}

/// What the model said around the bash: the fences and a bare DONE are not speech.
fn prose(reply: &str) -> Option<String> {
    let mut kept: Vec<&str> = Vec::new();
    let mut fenced = false;
    for line in reply.lines() {
        if line.trim_start().starts_with("```") {
            fenced = !fenced;
            continue;
        }
        if fenced {
            continue;
        }
        let t = line.trim();
        if !t.is_empty() && t != "DONE" && t != "DONE." {
            kept.push(t);
        }
    }
    let said = kept.join("\n");
    let said = said.trim();
    (!said.is_empty()).then(|| truncate(said, 1200))
}

/// Every block of the reply is one step of the plan, kept separate so the runtime can stop the
/// plan at the first one that fails.
fn parse(reply: &str) -> Option<Action> {
    let mut parts: Vec<String> = Vec::new();
    let mut rest = reply;
    while let Some(start) = rest.find("```") {
        let after = &rest[start + 3..];
        let body = after.split_once('\n').map_or(after, |(_, b)| b);
        let end = body.find("```").unwrap_or(body.len()); // a reply cut at the cap has no closer
        if !body[..end].trim().is_empty() {
            parts.push(body[..end].trim().to_string());
        }
        if end == body.len() {
            break; // nothing left after an unterminated block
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
  d=$(git -c core.quotePath=false diff -U2 -- . 2>/dev/null | head -c 1200)
  u=$(git -c core.quotePath=false ls-files --others --exclude-standard | head -5)
  if [ -z "$d$u" ]; then printf '\n[changed]\nnothing\n'; else printf '\n[changed]\n%s\n%s\n' "$d" "$u"; fi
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

fn open_sandbox(work: &Path, no_sandbox: bool, net: bool) -> Option<Sandbox> {
    if no_sandbox {
        eprintln!("warning: --no-sandbox, commands run unprotected on the current filesystem");
        return None;
    }
    let sb = Sandbox::new(work, net).unwrap_or_else(|e| die(&e.to_string()));
    eprintln!("{}", sb.caps); // one honest line: what this machine actually enforces
    Some(sb)
}

/// Run one command and print a structured result. CI and the edge-case script use only this.
fn probe(work: &Path, cmd: &str, mem_mb: u64, timeout: u64, no_sandbox: bool, net: bool) -> ! {
    let sb = open_sandbox(work, no_sandbox, net);
    let lim = Limits { mem_mb, pids: 128, cpu_pct: 200, timeout: Duration::from_secs(timeout) };
    let out = exec(sb.as_ref(), work, cmd, &lim, false);
    // Plain text so shell scripts can assert on it; the JSON summary is the last line
    println!("exit={}", out.exit);
    println!("timed_out={}", u8::from(out.timed_out));
    println!("---stdout---\n{}", out.stdout);
    println!("---stderr---\n{}", out.stderr);
    std::process::exit(if out.timed_out { 124 } else { 0 })
}

/// A loop is noticed twice: first as advice, then as the end. The repeat numbers sit where Gemini
/// CLI and OpenRouter put theirs (5, then 6-12), and 12 leaves room to read a 2000-line file in
/// 200-line chunks. Idle only counts after the run has edited something, so a review task that
/// reads twenty files and writes nothing is never cut off.
const REPEAT_NUDGE: usize = 5;
const REPEAT_STOP: usize = 12;
const IDLE_NUDGE: usize = 10;
const IDLE_STOP: usize = 20;

/// Room per observation, in characters. Reading a 400-line file in three turns instead of one is a
/// worse trade than paying for the extra 6k characters: a turn costs a round trip, a token does not.
const OBS_CHARS: usize = 12000;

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
        // `python -m pytest | tail -40` exits 0 no matter what the tests said. Read the output too,
        // or a failing check looks like a pass and the model gets no traceback at all.
        let failed = out.exit != 0;
        let masked = !failed && looks_failed(&body);
        if masked {
            s.push_str("(exit=0, but this output has failing lines: the pipe hid the status)\n");
        }
        // A failure is the only section the model has to act on, so it gets the room.
        let budget = if failed || masked { share * 2 } else { share };
        if body.chars().count() > budget {
            // Cutting the middle of a failing log hides the traceback, and the model then pays a
            // turn per `tail`/`head`/`sed -n` slice to find it. Lift those lines out first.
            if failed || masked {
                s.push_str(&digest(&body));
            }
            s.push_str(&truncate(&body, budget));
        } else {
            s.push_str(&body);
        }
        if failed || masked {
            s.push_str(&context(&body, work)); // the traceback already named the line
        }
    }
    if skipped > 0 {
        s.push_str(&format!("plan stopped at the failing block: {skipped} of {total} blocks not run\n"));
    }
    // The model drifts back to one command per turn unless it is reminded every single turn:
    // 3 blocks per reply is a whole look-patch-prove cycle and costs one round trip.
    if ran.len() < 3 && skipped == 0 {
        s.push_str("[next] one reply = up to 3 blocks: look, patch, prove.");
    }
    s
}

/// Failure markers precise enough not to fire on ordinary output ("0 failed" is not a failure).
fn looks_failed(body: &str) -> bool {
    const MARK: [&str; 6] =
        ["Traceback (most recent call last)", "AssertionError", "FAILED (", "FAIL:", "panicked at", "BUILD FAILED"];
    MARK.iter().any(|m| body.contains(m))
}

/// The lines that name the failure, wherever they sit in the output. Deduped, capped, and placed
/// before the truncated log so one turn is enough to see what broke.
fn digest(body: &str) -> String {
    const MARK: [&str; 10] =
        ["rror", "FAIL", "fail", "panic", "Traceback", "assert", "xception", "expected", "undefined", "cannot"];
    let mut out = String::new();
    let mut seen = 0;
    for line in body.lines() {
        let line = line.trim_end();
        if line.is_empty() || !MARK.iter().any(|m| line.contains(m)) || out.contains(line) {
            continue;
        }
        out.push_str(line);
        out.push('\n');
        seen += 1;
        if seen == 20 || out.len() > 1400 {
            break;
        }
    }
    if out.is_empty() {
        return String::new();
    }
    format!("[failure lines]\n{out}[rest of the output, truncated]\n")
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
    ["sed -i", "tee ", ">>", " > ", "cat >", "patch ", "apply_patch", "truncate ", "mv ", "cp ", "rm ", "mkdir "]
        .iter()
        .any(|m| cmd.contains(m))
}

/// The shape of a command, digits blanked: `sed -n '760,780p' a.go` and `sed -n '660,680p' a.go`
/// are the same shape, because they ask the same question. Gemini CLI and OpenHands both key their
/// loop detection on the call fingerprint; this is the leanest version of that idea.
fn shape(cmd: &str) -> String {
    // Only digits inside quotes are blanked: that is where a line range lives (`sed -n '760,780p'`),
    // while `part1.txt` and `part2.txt` stay different files.
    let (mut out, mut quote) = (String::new(), None);
    for c in cmd.chars() {
        if quote == Some(c) {
            quote = None;
        } else if quote.is_none() && (c == '\'' || c == '"') {
            quote = Some(c);
        } else if quote.is_some() && c.is_ascii_digit() {
            out.push('#');
            continue;
        }
        out.push(c);
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Keep the head and the tail, drop the middle: context comes first, the failure usually last.
fn truncate(s: &str, n: usize) -> String {
    let total = s.chars().count();
    if total <= n {
        return s.to_string();
    }
    let head_n = n / 2;
    let tail_n = n - head_n;
    let head: String = s.chars().take(head_n).collect();
    let tail: String = s.chars().skip(total - tail_n).collect();
    format!("{head}\n…({} chars elided, use line ranges)\n{tail}", total - n)
}

/// The directory you are standing in, when it is a project: running conch in a repo should work on
/// that repo, not on an empty `./work` beside it. In a home directory it stays `./work`, so a stray
/// `conch` cannot hand the model everything you own to write into.
fn default_work() -> &'static str {
    let markers = ["Cargo.toml", "package.json", "pyproject.toml", "go.mod", "Makefile", "CMakeLists.txt", ".git"];
    if markers.iter().any(|m| Path::new(m).exists()) {
        "."
    } else {
        "./work"
    }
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
    fn shape_merges_windows_of_one_file_and_keeps_files_apart() {
        assert_eq!(shape("sed -n '760,780p' a.go"), shape("sed -n '660,680p' a.go"));
        assert_ne!(shape("sed -n '1,20p' a.go"), shape("sed -n '1,20p' b.go"));
        assert_ne!(shape("grep -n foo a.go"), shape("grep -n bar a.go"));
        assert_ne!(shape("cat part1.txt"), shape("cat part2.txt"));
    }

    #[test]
    fn prose_keeps_speech_and_drops_the_bash() {
        let r = "The test is failing on a missing import.\n\n```bash\npython -m pytest -q\n```\n";
        assert_eq!(prose(r).as_deref(), Some("The test is failing on a missing import."));
        assert_eq!(prose("DONE"), None);
        assert_eq!(prose("```bash\nls\n```"), None);
    }

    #[test]
    fn truncate_keeps_head_and_tail() {
        let s = "abcdefg";
        assert_eq!(truncate(s, 5), "ab\n…(2 chars elided, use line ranges)\nefg");
        assert_eq!(truncate(s, 99), s);
        assert_eq!(truncate("café—ok", 4), "ca\n…(3 chars elided, use line ranges)\nok");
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
        let work = std::fs::canonicalize(&work).unwrap(); // /var is /private/var on macOS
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
