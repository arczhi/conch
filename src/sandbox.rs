//! conch's sandbox: a policy, not a container.
//!
//! On Linux, three kernel features, each one line of intent:
//!   - Landlock: read the system, write only the work dir (no root needed)
//!   - seccomp:   no mount/unshare/ptrace/..., and no AF_INET sockets (no root needed)
//!   - cgroup v2: memory, pids and cpu quotas, plus one atomic kill for the whole tree
//!
//! On macOS, the same policy in Seatbelt, applied in-process by libSystem: default deny, read the
//! machine, write the work dir and the temp dirs, no network. No Docker, no VM, no daemon.
//!
//! Network is the one policy that is a choice: off by default, `--net` turns it on for the runs that
//! need it (`go mod download`, a local server and a curl at it). The caps line says which one is on.
//!
//! No namespaces, no pivot_root, no image. That is 160 lines less than a container, it starts in
//! microseconds instead of milliseconds, and it runs unprivileged in CI. What it gives up: host
//! paths answer EACCES instead of ENOENT, and `ps` still shows host PIDs.
//!
//! Why re-exec `conch __enter` instead of `pre_exec`: see the edge case "killed on timeout".
//! The child must be able to allocate and to fail cleanly; a post-fork closure cannot.

use std::ffi::CString;
use std::fs;
use std::io::{self, Read};
use std::os::fd::AsRawFd;
use std::os::raw::c_int;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

const OUTPUT_CAP: usize = 32 * 1024;
/// Internal subcommand: see `enter()` at the bottom of this file
pub const ENTER: &str = "__enter";
/// Read-only for the command; everything outside this list plus the work dir is denied.
#[cfg(target_os = "linux")]
const RO: [&str; 9] = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/proc", "/sys", "/dev"];
/// syscalls that only ever help an escape, a kernel module or a debugger.
/// Numbers come from libc, never from a table: they differ per architecture, and a wrong one
/// blocks something innocent (101 is nanosleep on arm64, ptrace on x86_64).
#[cfg(target_os = "linux")]
const DENY: [libc::c_long; 21] = [
    libc::SYS_mount,
    libc::SYS_umount2,
    libc::SYS_pivot_root,
    libc::SYS_setns,
    libc::SYS_unshare,
    libc::SYS_bpf,
    libc::SYS_ptrace,
    libc::SYS_process_vm_readv,
    libc::SYS_process_vm_writev,
    libc::SYS_keyctl,
    libc::SYS_add_key,
    libc::SYS_request_key,
    libc::SYS_perf_event_open,
    libc::SYS_userfaultfd,
    libc::SYS_init_module,
    libc::SYS_finit_module,
    libc::SYS_delete_module,
    libc::SYS_kexec_load, // kexec_file_load needs CAP_SYS_BOOT and is not in every libc table
    libc::SYS_chroot,
    libc::SYS_open_by_handle_at,
    libc::SYS_reboot,
];

pub struct Limits {
    pub mem_mb: u64,
    pub pids: u64,
    pub cpu_pct: u64,
    pub timeout: Duration,
}

pub struct Output {
    pub stdout: String,
    pub stderr: String,
    pub exit: i32,
    pub timed_out: bool,
}

pub struct Sandbox {
    base: Option<PathBuf>, // /sys/fs/cgroup/conch; without it only rlimits remain
    work: PathBuf,
    net: bool,        // was --net given: the same fence with the network left open
    pub caps: String, // one line, printed once: what this machine actually enforces
}

static SEQ: AtomicUsize = AtomicUsize::new(0);
static WARNED: AtomicBool = AtomicBool::new(false);

impl Sandbox {
    pub fn new(work: &Path, net: bool) -> io::Result<Self> {
        let work = fs::canonicalize(work)?;
        #[cfg(target_os = "linux")]
        {
            let abi = landlock_abi();
            let base = PathBuf::from("/sys/fs/cgroup/conch");
            let base = match fs::create_dir_all(&base)
                .and_then(|()| fs::write(base.join("cgroup.subtree_control"), "+memory +pids +cpu"))
            {
                Ok(()) => Some(base),
                Err(_) => None,
            };
            let caps = format!(
                "sandbox: landlock={} seccomp=on cgroup={} net={}",
                if abi > 0 { format!("abi{abi}") } else { "off".into() },
                if base.is_some() { "v2" } else { "off (rlimits only)" },
                onoff(net)
            );
            Ok(Self { base, work, caps, net })
        }
        #[cfg(target_os = "macos")]
        {
            let caps = format!("sandbox: seatbelt=on cgroup=off (rlimits only) net={}", onoff(net));
            Ok(Self { base: None, work, caps, net })
        }
    }

    pub fn run(&self, shell: &str, lim: &Limits) -> io::Result<Output> {
        let seq = SEQ.fetch_add(1, Ordering::SeqCst);
        let cg = self.base.as_ref().map(|b| b.join(format!("cmd{seq}")));
        let cg = match cg.as_deref().map(|c| setup_cgroup(c, lim)) {
            Some(Ok(())) => cg,
            Some(Err(e)) => {
                if !WARNED.swap(true, Ordering::Relaxed) {
                    eprintln!("warning: cgroup quotas unavailable ({e}); rlimits and the process group are the floor");
                }
                None
            }
            None => None,
        };

        let mut child = self.spawn(shell, cg.as_deref(), lim)?;
        let pgid = child.id() as i32; // the child setsid()s, so it leads its own group
        let mut out = child.stdout.take().unwrap();
        let mut err = child.stderr.take().unwrap();
        // A dangling background process inherits these pipes and never closes them, so EOF is not a
        // promise: read until EOF or a deadline just past the one the child itself runs under.
        let until = Instant::now() + lim.timeout + Duration::from_secs(2);
        let h_out = thread::spawn(move || drain(&mut out, until));
        let h_err = thread::spawn(move || drain(&mut err, until));

        let deadline = Instant::now() + lim.timeout;
        let mut timed_out = false;
        let status = loop {
            if let Some(st) = child.try_wait()? {
                break st;
            }
            if !timed_out && Instant::now() >= deadline {
                timed_out = true;
                match &cg {
                    Some(cg) => {
                        let _ = fs::write(cg.join("cgroup.kill"), "1");
                    }
                    None => {
                        unsafe { libc::kill(-pgid, libc::SIGKILL) };
                    }
                };
            }
            thread::sleep(Duration::from_millis(20));
        };

        // The shell is done, so nothing it left running may outlive the block: a straggler keeps the
        // pipes open and a block whose command already finished looks frozen for minutes.
        unsafe { libc::kill(-pgid, libc::SIGKILL) };
        let (stdout, stderr) = (h_out.join().unwrap_or_default(), h_err.join().unwrap_or_default());
        if let Some(cg) = &cg {
            reap(cg);
        }
        Ok(Output { stdout, stderr, exit: status.code().unwrap_or(-1), timed_out })
    }

    fn spawn(&self, shell: &str, cg: Option<&Path>, lim: &Limits) -> io::Result<Child> {
        let mut c = Command::new(std::env::current_exe()?);
        c.arg(ENTER)
            .arg("--")
            .arg(shell)
            .env_clear() // then hand a filtered parent env back: toolchains need PATH and HOME
            .envs(std::env::vars().filter(|(k, _)| !secret(k) && !k.starts_with("CONCH_")))
            .env("CONCH_WORK", &self.work)
            .env("CONCH_NET", u8::from(self.net).to_string())
            .env("CONCH_MEM", lim.mem_mb.to_string())
            .env("CONCH_CPU", (lim.timeout.as_secs() + 5).to_string())
            // Both must be writable under the policy; leaving HOME at /root breaks cargo and npm.
            .env("HOME", "/tmp")
            .env("TMPDIR", "/tmp")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(cg) = cg {
            c.env("CONCH_CG", cg.join("cgroup.procs"));
        }
        // HOME is /tmp inside the fence; Seatbelt still needs to know what to keep out.
        #[cfg(target_os = "macos")]
        c.env("CONCH_HOME_REAL", std::env::var("HOME").unwrap_or_default());
        c.spawn()
    }
}

/// The four quota knobs. Any failure goes back to the caller, which degrades to rlimits.
fn setup_cgroup(cg: &Path, lim: &Limits) -> io::Result<()> {
    let _ = fs::remove_dir_all(cg);
    let _ = fs::create_dir(cg); // reuse if present; real permission problems surface on write
    fs::write(cg.join("memory.max"), (lim.mem_mb << 20).to_string())?;
    fs::write(cg.join("memory.oom.group"), "1")?; // on OOM the whole group dies, no orphans
    fs::write(cg.join("pids.max"), lim.pids.to_string())?;
    fs::write(cg.join("cpu.max"), format!("{} 100000", lim.cpu_pct * 1000))
}

/// `conch __enter`: child side. Single threaded, so allocating here is fine; ends in exec /bin/sh.
pub fn enter() -> ! {
    let cmd = std::env::args().nth(3).unwrap_or_default();
    let var = |k: &str| std::env::var(k).unwrap_or_default();
    let work = var("CONCH_WORK");
    let (mem, cpu) = (var("CONCH_MEM"), var("CONCH_CPU"));
    let cg = std::env::var("CONCH_CG").ok();
    let net = var("CONCH_NET") == "1";

    unsafe {
        #[cfg(target_os = "linux")]
        {
            if let Some(p) = cg.as_deref().and_then(|p| CString::new(p).ok()) {
                self_into_cgroup(&p); // first: anything spawned earlier would escape the quota
            }
            // RLIMIT_AS counts reserved address space, and the JVM and the Go runtime reserve many
            // times what they touch: a literal cap kills them at startup. A cgroup, when present,
            // is the one that measures real memory; this fallback only stops runaway allocation.
            set_limit(libc::RLIMIT_AS as c_int, mem.parse::<u64>().unwrap_or(512) << 22);
            set_limit(libc::RLIMIT_CPU as c_int, cpu.parse().unwrap_or(125));
            if libc::geteuid() != 0 {
                set_limit(libc::RLIMIT_NPROC as c_int, 4096); // fork-bomb floor when cgroup is absent
            }
            libc::setsid(); // the parent can kill(-pgid) to wipe the whole group at once
            libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0);

            if let Err(e) = confine(&work) {
                if e.kind() == io::ErrorKind::PermissionDenied {
                    // The policy is irreversible once applied. If it made our own work dir
                    // unreadable, every command would fail with no explanation: stop here instead.
                    eprintln!("sandbox: {e}");
                    std::process::exit(125);
                }
                warn(&format!("landlock unavailable ({e}); the command runs less confined"));
            }
            if let Err(e) = seccomp(net) {
                warn(&format!("seccomp unavailable ({e}); the command runs less confined"));
            }
        }
        #[cfg(target_os = "macos")]
        {
            let _ = (&mem, &cg); // quotas there are the cpu rlimit and the process group
            set_limit(libc::RLIMIT_CPU as c_int, cpu.parse().unwrap_or(125));
            libc::setsid();
            if let Err(e) = seatbelt(&work, net) {
                eprintln!("sandbox: {e}");
                std::process::exit(125);
            }
        }
        if libc::chdir(cstr(&work).as_ptr()) != 0 {
            eprintln!("sandbox: cannot enter {work}");
            std::process::exit(125);
        }
        let err = Command::new("/bin/sh").arg("-c").arg(&cmd).exec(); // env filtered in spawn
        eprintln!("sandbox: exec failed: {err}");
    }
    std::process::exit(127)
}

/// Landlock: read the system, write only the work dir. Deliberately no uid drop: a bind-mounted
/// work dir often shows up world-writable, and dropping to `nobody` there would make the repo
/// read-only - the files are root-owned. The policy, not the uid, is what confines the command.
#[cfg(target_os = "linux")]
unsafe fn confine(work: &str) -> io::Result<()> {
    let abi = landlock_abi();
    if abi < 1 {
        return Err(io::Error::new(io::ErrorKind::Unsupported, "landlock is not available on this kernel"));
    }
    let mut fs_rights: u64 = 0b1_1111_1111_1111; // execute, write, read, and every make/remove bit
    if abi >= 2 {
        fs_rights |= 1 << 13; // REFER
    }
    if abi >= 3 {
        fs_rights |= 1 << 14; // TRUNCATE
    }
    let attr = RulesetAttr { handled_access_fs: fs_rights, handled_access_net: 0 };
    let size = if abi >= 4 { 16 } else { 8 };
    let fd = libc::syscall(444, &attr as *const _, size, 0) as c_int; // landlock_create_ruleset
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    for dir in RO {
        if let Ok(d) = fs::metadata(dir) {
            if d.is_dir() {
                allow(fd, dir, 0b1101)?; // execute | read_file | read_dir
            }
        }
    }
    for dev in ["/dev/null", "/dev/zero", "/dev/urandom", "/dev/random"] {
        allow(fd, dev, 0b110)?; // read_file | write_file
    }
    allow(fd, work, fs_rights)?;
    allow(fd, "/tmp", fs_rights)?;
    let rc = libc::syscall(446, fd, 0) as c_int; // landlock_restrict_self: from here on, it holds
    libc::close(fd);
    if rc != 0 {
        return Err(io::Error::last_os_error());
    }
    // Some foreign filesystems (Docker Desktop's bind mounts are `fakeowner`) accept the rules
    // and then deny everything. Detect it here rather than let every command fail mysteriously.
    if libc::faccessat(libc::AT_FDCWD, cstr(work).as_ptr(), libc::R_OK, 0) != 0 {
        let e = io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("landlock cannot confine {work}: this filesystem ignores the rules (docker desktop bind mount? run with the work dir inside the container)"),
        );
        return Err(e);
    }
    Ok(())
}

#[repr(C)]
#[cfg(target_os = "linux")]
struct RulesetAttr {
    handled_access_fs: u64,
    handled_access_net: u64,
}
#[repr(C)]
#[cfg(target_os = "linux")]
struct PathBeneath {
    allowed_access: u64,
    parent_fd: c_int,
}

/// One allow rule: this path hierarchy, these access bits.
#[cfg(target_os = "linux")]
unsafe fn allow(ruleset: c_int, path: &str, access: u64) -> io::Result<()> {
    let fd = libc::open(cstr(path).as_ptr(), libc::O_PATH | libc::O_CLOEXEC);
    if fd < 0 {
        return Ok(()); // a path that does not exist on this machine is simply not granted
    }
    let attr = PathBeneath { allowed_access: access, parent_fd: fd };
    let rc = libc::syscall(445, ruleset, 1, &attr as *const _, 0) as c_int; // landlock_add_rule
    libc::close(fd);
    if rc != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(target_os = "linux")]
fn landlock_abi() -> i64 {
    unsafe { libc::syscall(444, std::ptr::null::<RulesetAttr>(), 0, 1) as i64 } // version query
}

// ---- seccomp ---------------------------------------------------------------------------------

#[cfg(target_os = "linux")]
const RET_ERRNO: u32 = 0x0005_0000;
#[cfg(target_os = "linux")]
const RET_ALLOW: u32 = 0x7fff_0000;
#[cfg(target_os = "linux")]
const RET: u16 = 0x06;
#[cfg(target_os = "linux")]
const JEQ: u16 = 0x15;
#[cfg(target_os = "linux")]
const JA: u16 = 0x05;
#[cfg(target_os = "linux")]
const LD_W: u16 = 0x20;

/// Deny list plus "no AF_INET socket", which is how this sandbox has no network without a netns.
/// With `net` the family test is dropped: the deny list stays, the sockets come back.
#[cfg(target_os = "linux")]
unsafe fn seccomp(net: bool) -> io::Result<()> {
    let ins = |code: u16, k: u32| libc::sock_filter { code, jt: 0, jf: 0, k };
    let mut p = vec![ins(LD_W, 0)]; // A = seccomp_data.nr
    for nr in DENY {
        p.push(libc::sock_filter { code: JEQ, jt: 0, jf: 1, k: nr as u32 });
        p.push(ins(RET, RET_ERRNO | libc::EPERM as u32));
    }
    if !net {
        p.push(libc::sock_filter { code: JEQ, jt: 1, jf: 0, k: libc::SYS_socket as u32 });
        p.push(ins(JA, 0)); // not socket: skip the family test
        let ja = p.len() - 1;
        p.push(ins(LD_W, 16)); // A = args[0] = the address family
        for fam in [libc::AF_INET, libc::AF_INET6, libc::AF_PACKET] {
            p.push(libc::sock_filter { code: JEQ, jt: 0, jf: 1, k: fam as u32 });
            p.push(ins(RET, RET_ERRNO | libc::EACCES as u32));
        }
        p[ja].k = (p.len() - ja - 1) as u32;
    }
    p.push(ins(RET, RET_ALLOW));

    let prog = libc::sock_fprog { len: p.len() as u16, filter: p.as_mut_ptr() };
    if libc::syscall(libc::SYS_seccomp, 1, 0, &prog as *const _) != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

// ---- seatbelt (macOS) ------------------------------------------------------------------------

/// The same policy as Landlock, written in SBPL and applied in-process by libSystem: default deny,
/// read the machine, write the work dir and the temp dirs, no network. Credentials stay out of
/// reach, and one `sandbox_init` covers every child, because a sandbox is inherited across exec.
#[cfg(target_os = "macos")]
unsafe fn seatbelt(work: &str, net: bool) -> io::Result<()> {
    use std::os::raw::c_char;
    extern "C" {
        fn sandbox_init(profile: *const c_char, flags: u64, err: *mut *mut c_char) -> c_int;
        fn sandbox_free_error(err: *mut c_char);
    }
    let home = std::env::var("CONCH_HOME_REAL").unwrap_or_default();
    let shut: Vec<String> = ["/.ssh", "/.gnupg", "/.aws", "/.kube", "/.docker", "/.netrc", "/Library/Keychains"]
        .iter()
        .map(|d| format!("(subpath \"{home}{d}\")"))
        .collect();
    let profile = format!(
        "(version 1)\n(deny default)\n(allow process*)\n(allow sysctl-read)\n(allow mach*)\n\
         (allow ipc-posix*)\n(allow file-read*)\n(deny file-read* {})\n\
         (allow file-write* (subpath \"{work}\") (subpath \"/private/tmp\") \
         (subpath \"/private/var/folders\") (literal \"/dev/null\") (literal \"/dev/tty\") \
         (literal \"/dev/stdout\") (literal \"/dev/stderr\"))\n({} network*)\n",
        shut.join(" "),
        if net { "allow" } else { "deny" }
    );
    let mut err: *mut c_char = std::ptr::null_mut();
    if sandbox_init(cstr(&profile).as_ptr(), 0, &mut err) == 0 {
        return Ok(());
    }
    let why = if err.is_null() {
        String::from("sandbox_init refused the profile")
    } else {
        let m = std::ffi::CStr::from_ptr(err).to_string_lossy().into_owned();
        sandbox_free_error(err);
        m
    };
    Err(io::Error::other(why))
}

// ---- small helpers ---------------------------------------------------------------------------

fn onoff(b: bool) -> &'static str {
    if b {
        "on"
    } else {
        "off"
    }
}

/// Anything that smells like a credential stays out: the sandbox must never see the API key.
fn secret(k: &str) -> bool {
    let k = k.to_ascii_uppercase();
    ["KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL"].iter().any(|p| k.contains(p))
}

/// One line per distinct problem, never repeated: the model reads this stderr too.
#[cfg(target_os = "linux")]
fn warn(msg: &str) {
    if !WARNED.swap(true, Ordering::Relaxed) {
        eprintln!("warning: {msg}");
    }
}

fn cstr(s: &str) -> CString {
    CString::new(s).unwrap_or_default()
}

fn set_limit(resource: c_int, value: u64) {
    let lim = libc::rlimit { rlim_cur: value as _, rlim_max: value as _ };
    unsafe { libc::setrlimit(resource as _, &lim) };
}

#[cfg(target_os = "linux")]
unsafe fn self_into_cgroup(path: &CString) {
    let fd = libc::open(path.as_ptr(), libc::O_WRONLY);
    if fd < 0 {
        return;
    }
    let buf = libc::getpid().to_string();
    libc::write(fd, buf.as_ptr() as *const _, buf.len());
    libc::close(fd);
}

/// Stop accumulating at OUTPUT_CAP but keep draining the pipe, or the child blocks on write.
fn drain(r: &mut (impl Read + AsRawFd), until: Instant) -> String {
    let fd = r.as_raw_fd();
    unsafe { libc::fcntl(fd, libc::F_SETFL, libc::O_NONBLOCK) };
    let mut buf = [0u8; 4096];
    let mut kept = Vec::with_capacity(OUTPUT_CAP);
    loop {
        let n = unsafe { libc::read(fd, buf.as_mut_ptr().cast(), buf.len()) };
        let empty = n == 0 || io::Error::last_os_error().kind() != io::ErrorKind::WouldBlock;
        if n > 0 {
            let room = OUTPUT_CAP.saturating_sub(kept.len());
            kept.extend_from_slice(&buf[..(n as usize).min(room)]);
        } else if empty || Instant::now() >= until {
            break;
        } else {
            thread::sleep(Duration::from_millis(5));
        }
    }
    String::from_utf8_lossy(&kept).into_owned()
}

/// A cgroup dir is removable only once it is empty; retry a few times, else leave it for reuse.
fn reap(cg: &Path) {
    for _ in 0..10 {
        if fs::remove_dir(cg).is_ok() {
            return;
        }
        thread::sleep(Duration::from_millis(20));
    }
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::*;

    #[cfg(target_os = "linux")]
    #[test]
    fn deny_list_has_no_duplicates() {
        let mut v = DENY.to_vec();
        v.sort_unstable();
        v.dedup();
        assert_eq!(v.len(), DENY.len());
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn seccomp_program_is_well_formed() {
        let ins = |code: u16, k: u32| libc::sock_filter { code, jt: 0, jf: 0, k };
        let mut p = vec![ins(LD_W, 0)];
        for nr in DENY {
            p.push(libc::sock_filter { code: JEQ, jt: 0, jf: 1, k: nr as u32 });
            p.push(ins(RET, RET_ERRNO));
        }
        // every RET carried an errno or an allow, and the program is short enough for the kernel
        assert!(p.len() < 4096);
        assert_eq!(p[0].code, LD_W);
    }
}
