//! One bash command = one throwaway namespace + one cgroup.
//!
//! Why not fork inside `pre_exec`: that path leaves Rust's spawn waiting for an exec
//! handshake that never comes, so the parent hangs and the timeout never fires. Re-exec self:
//! the parent spawns `conch __enter`; the child isolates itself single-threaded, then execs /bin/sh.
//!
//! cgroup is best effort: nested containers and non-delegated CI often refuse quota writes,
//! so we fall back to rlimits + process-group cleanup. Isolation still holds; the caps just get coarse.
//! Degrading prints one warning.

use std::ffi::{CStr, CString};
use std::fs;
use std::io::{self, Read};
use std::os::raw::{c_int, c_ulong};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

const OUTPUT_CAP: usize = 32 * 1024;
/// Internal subcommand: see `enter()` at the bottom of this file
pub const ENTER: &str = "__enter";
/// Host directories bind-mounted read-only into the sandbox
const RO_DIRS: [&str; 6] = ["bin", "sbin", "lib", "lib64", "usr", "etc"];
/// Directory skeleton created inside the sandbox root
const SKELETON: [&str; 11] = ["bin", "sbin", "lib", "lib64", "usr", "etc", "tmp", "dev", "proc", "work", "oldroot"];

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
    base: Option<PathBuf>, // /sys/fs/cgroup/conch; without it we only have rlimits
    work: PathBuf,         // writable host dir, mapped to /work inside the sandbox
}

static SEQ: AtomicUsize = AtomicUsize::new(0);
static WARNED: AtomicBool = AtomicBool::new(false);

impl Sandbox {
    pub fn new(work: &Path) -> io::Result<Self> {
        // cgroup is only for quotas; we must run without it. Isolation comes from namespaces.
        let base = PathBuf::from("/sys/fs/cgroup/conch");
        let base = match fs::create_dir_all(&base) {
            Ok(()) => {
                let _ = fs::write(base.join("cgroup.subtree_control"), "+memory +pids +cpu");
                Some(base)
            }
            Err(e) => {
                if !WARNED.swap(true, Ordering::Relaxed) {
                    eprintln!("warning: cannot create {}: {e}; using namespaces + rlimits only", base.display());
                }
                None
            }
        };
        Ok(Self { base, work: fs::canonicalize(work)? })
    }

    pub fn run(&self, shell: &str, lim: &Limits) -> io::Result<Output> {
        let seq = SEQ.fetch_add(1, Ordering::SeqCst);
        let cg = self.base.as_ref().map(|b| b.join(format!("cmd{seq}")));
        let enforce = match cg.as_deref().map(|cg| setup_cgroup(cg, lim)) {
            Some(Ok(())) => true,
            Some(Err(e)) => {
                if !WARNED.swap(true, Ordering::Relaxed) {
                    eprintln!(
                        "warning: cgroup quotas unavailable ({e}); falling back to rlimits + process-group cleanup"
                    );
                }
                false
            }
            None => false,
        };

        let job = Job::new(cg.as_deref().filter(|_| enforce), &self.work, lim, seq)?;
        let mut child = job.spawn(shell)?;
        let pgid = child.id() as i32; // the child setsid()s, so it is also the group leader

        let mut out = child.stdout.take().unwrap();
        let mut err = child.stderr.take().unwrap();
        let h_out = thread::spawn(move || drain(&mut out));
        let h_err = thread::spawn(move || drain(&mut err));

        let deadline = Instant::now() + lim.timeout;
        let mut timed_out = false;
        let status = loop {
            if let Some(st) = child.try_wait()? {
                break st;
            }
            if !timed_out && Instant::now() >= deadline {
                timed_out = true;
                match (cg.as_deref(), enforce) {
                    (Some(cg), true) => {
                        let _ = fs::write(cg.join("cgroup.kill"), "1");
                    }
                    _ => {
                        unsafe { libc::kill(-pgid, libc::SIGKILL) };
                    }
                }
            }
            thread::sleep(Duration::from_millis(20));
        };

        let (stdout, stderr) = (h_out.join().unwrap_or_default(), h_err.join().unwrap_or_default());
        let _ = fs::remove_dir_all(&job.root_host);
        if let (Some(cg), true) = (&cg, enforce) {
            reap(cg);
        }
        Ok(Output { stdout, stderr, exit: status.code().unwrap_or(-1), timed_out })
    }
}

/// Host-side prep for one command: build the skeleton, note the cgroup, hand args to `conch __enter`.
struct Job {
    root_host: PathBuf,
    root: PathBuf,
    work: PathBuf,
    cgroup_procs: Option<PathBuf>,
    mem_mb: u64,
    cpu_seconds: u64,
}

impl Job {
    fn new(cgroup: Option<&Path>, work: &Path, lim: &Limits, seq: usize) -> io::Result<Self> {
        let root_host = std::env::temp_dir().join(format!("conch-{}-{seq}", std::process::id()));
        let root = root_host.join("root");
        for d in SKELETON {
            fs::create_dir_all(root.join(d))?;
        }
        Ok(Self {
            root_host,
            root,
            work: work.to_path_buf(),
            cgroup_procs: cgroup.map(|c| c.join("cgroup.procs")),
            mem_mb: lim.mem_mb,
            cpu_seconds: lim.timeout.as_secs() + 5,
        })
    }

    fn spawn(&self, shell: &str) -> io::Result<Child> {
        let mut c = Command::new(std::env::current_exe()?);
        c.arg(ENTER)
            .arg("--")
            .arg(shell)
            .env_clear() // never leak the API key into the sandbox
            .env("CONCH_ROOT", &self.root)
            .env("CONCH_WORK", &self.work)
            .env("CONCH_MEM", self.mem_mb.to_string())
            .env("CONCH_CPU", self.cpu_seconds.to_string())
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(cg) = &self.cgroup_procs {
            c.env("CONCH_CG", cg);
        }
        c.spawn()
    }
}

/// The four quota knobs. Any failure is returned to the caller to degrade on; never panics.
fn setup_cgroup(cg: &Path, lim: &Limits) -> io::Result<()> {
    let _ = fs::remove_dir_all(cg);
    let _ = fs::create_dir(cg); // reuse if present; real permission problems surface on write
    fs::write(cg.join("memory.max"), (lim.mem_mb << 20).to_string())?;
    fs::write(cg.join("memory.oom.group"), "1")?; // on OOM the whole group dies, no orphans
    fs::write(cg.join("pids.max"), lim.pids.to_string())?;
    fs::write(cg.join("cpu.max"), format!("{} 100000", lim.cpu_pct * 1000))
}

/// `conch __enter`: child-side entry. Single threaded, so allocation is fine; ends in exec /bin/sh.
pub fn enter() -> ! {
    let cmd = std::env::args().nth(3).unwrap_or_default(); // conch __enter -- <cmd>
    let var = |k: &str| std::env::var(k).unwrap_or_default();
    std::process::exit(enter_inner(
        &var("CONCH_ROOT"),
        &var("CONCH_WORK"),
        &var("CONCH_MEM"),
        &var("CONCH_CPU"),
        std::env::var("CONCH_CG").ok(),
        &cmd,
    ))
}

fn enter_inner(root: &str, work: &str, mem: &str, cpu: &str, cg: Option<String>, cmd: &str) -> i32 {
    unsafe {
        // 1. join the cgroup first; anything spawned before this escapes the quota
        if let Some(p) = cg {
            if let Ok(p) = CString::new(p) {
                let _ = self_into_cgroup(&p);
            }
        }

        // 2. rlimits as the floor: even without cgroup we keep hard memory and CPU caps
        let _ = set_limit(libc::RLIMIT_AS as c_int, mem.parse::<u64>().unwrap_or(512) << 20);
        let _ = set_limit(libc::RLIMIT_CPU as c_int, cpu.parse().unwrap_or(125));

        // 3. own session: the parent can kill(-pid) to wipe the whole group at once
        libc::setsid();

        // 4. namespaces. CLONE_NEWPID only applies to children, hence one more fork
        let ns = libc::CLONE_NEWNS | libc::CLONE_NEWUTS | libc::CLONE_NEWIPC | libc::CLONE_NEWNET;
        if libc::unshare(ns) != 0 || libc::unshare(libc::CLONE_NEWPID) != 0 {
            eprintln!("sandbox: unshare failed: {}", io::Error::last_os_error());
            return 125;
        }
        match libc::fork() {
            -1 => 125,
            0 => child_side(root, work, cmd), // grandchild: PID 1 in the new PID ns
            pid => {
                let mut st = 0;
                libc::waitpid(pid, &mut st, 0);
                exit_of(st) // the middle process only forwards the exit code
            }
        }
    }
}

/// Mount, pivot root, exec. Never returns on success.
unsafe fn child_side(root: &str, work: &str, cmd: &str) -> i32 {
    if let Err(e) = setup_root(root, work) {
        eprintln!("sandbox: mount failed: {e}");
        return 125;
    }
    let err = Command::new("/bin/sh").arg("-c").arg(cmd).env_clear().exec();
    eprintln!("sandbox: exec failed: {err}");
    127
}

/// Mount + pivot_root. Everything must be mounted into the new root while host paths are still visible.
unsafe fn setup_root(root: &str, work: &str) -> io::Result<()> {
    let at = |d: &str| cstr(&format!("{root}/{d}"));
    let r = cstr(root)?;

    mount(c"none", c"/", c"", libc::MS_REC | libc::MS_PRIVATE, None)?;
    for d in RO_DIRS {
        if Path::new(&format!("/{d}")).exists() {
            bind_ro(&cstr(&format!("/{d}"))?, &at(d)?)?;
        }
    }
    bind(&cstr(work)?, &at("work")?)?;
    mount(c"tmpfs", &at("tmp")?, c"tmpfs", 0, Some(c"size=64m,mode=1777"))?;
    mount(c"tmpfs", &at("dev")?, c"tmpfs", 0, Some(c"size=1m,mode=0755"))?;
    for (name, major, minor) in [("null", 1, 3), ("zero", 1, 5), ("random", 1, 8), ("urandom", 1, 9)] {
        let dev = libc::makedev(major, minor);
        if libc::mknod(at(&format!("dev/{name}"))?.as_ptr(), libc::S_IFCHR | 0o666, dev) != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    mount(c"proc", &at("proc")?, c"proc", 0, None)?;

    bind(&r, &r)?; // pivot_root requires the new root to be a mount point itself
    if libc::syscall(libc::SYS_pivot_root, r.as_ptr(), at("oldroot")?.as_ptr()) != 0 {
        return Err(io::Error::last_os_error());
    }
    libc::chdir(c"/".as_ptr());
    libc::umount2(c"/oldroot".as_ptr(), libc::MNT_DETACH);
    libc::rmdir(c"/oldroot".as_ptr());

    libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0);
    if libc::chdir(c"/work".as_ptr()) != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn cstr(s: &str) -> io::Result<CString> {
    CString::new(s).map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, format!("path contains NUL: {s}")))
}

fn set_limit(resource: c_int, value: u64) -> io::Result<()> {
    let lim = libc::rlimit { rlim_cur: value as _, rlim_max: value as _ };
    if unsafe { libc::setrlimit(resource as _, &lim) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn self_into_cgroup(path: &CStr) -> io::Result<()> {
    unsafe {
        let fd = libc::open(path.as_ptr(), libc::O_WRONLY);
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        let mut buf = [0u8; 12];
        let n = itoa(libc::getpid(), &mut buf);
        let ok = libc::write(fd, buf.as_ptr() as *const _, n) == n as isize;
        libc::close(fd);
        if ok {
            Ok(())
        } else {
            Err(io::Error::last_os_error())
        }
    }
}

/// No allocation in pre_exec, so here is a hand-rolled integer formatter.
fn itoa(v: i32, buf: &mut [u8; 12]) -> usize {
    let mut x = v as u32;
    let mut n = 0;
    if x == 0 {
        buf[0] = b'0';
        return 1;
    }
    while x > 0 {
        buf[n] = b'0' + (x % 10) as u8;
        x /= 10;
        n += 1;
    }
    buf[..n].reverse();
    n
}

unsafe fn mount(src: &CStr, dst: &CStr, fstype: &CStr, flags: c_ulong, data: Option<&CStr>) -> io::Result<()> {
    let data = data.map_or(std::ptr::null(), |d| d.as_ptr() as *const _);
    if libc::mount(src.as_ptr(), dst.as_ptr(), fstype.as_ptr(), flags, data) != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

unsafe fn bind(src: &CStr, dst: &CStr) -> io::Result<()> {
    mount(src, dst, c"", libc::MS_BIND | libc::MS_REC, None)
}

/// Read-only bind: bind first, then remount with the read-only flag.
unsafe fn bind_ro(src: &CStr, dst: &CStr) -> io::Result<()> {
    bind(src, dst)?;
    let flags = libc::MS_BIND | libc::MS_REMOUNT | libc::MS_RDONLY | libc::MS_NOSUID | libc::MS_NODEV;
    mount(src, dst, c"", flags, None)
}

fn exit_of(st: i32) -> i32 {
    if libc::WIFEXITED(st) {
        libc::WEXITSTATUS(st)
    } else {
        128 + libc::WTERMSIG(st)
    }
}

/// Stop accumulating at OUTPUT_CAP but keep draining the pipe, or the child blocks on write.
fn drain(r: &mut impl Read) -> String {
    let mut buf = [0u8; 4096];
    let mut kept = Vec::with_capacity(OUTPUT_CAP);
    loop {
        match r.read(&mut buf) {
            Ok(0) | Err(_) => break,
            Ok(n) => {
                let room = OUTPUT_CAP.saturating_sub(kept.len());
                kept.extend_from_slice(&buf[..n.min(room)]);
            }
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn itoa_matches_display() {
        for v in [0, 1, 7, 10, 99, 1234, i32::MAX] {
            let mut buf = [0u8; 12];
            let n = itoa(v, &mut buf);
            assert_eq!(std::str::from_utf8(&buf[..n]).unwrap(), v.to_string());
        }
    }

    #[test]
    fn exit_code_decoding() {
        assert_eq!(exit_of(0), 0);
        assert_eq!(exit_of(7 << 8), 7);
        assert_eq!(exit_of(9), 128 + 9, "a signalled process reports 128+n");
    }
}
