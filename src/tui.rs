//! The interactive face: a handful of colours and a line editor small enough to read in one
//! sitting. Both switch themselves off when stdin or stdout is not a terminal, so a pipe, a CI
//! log and the smoke test keep the plain output they already assert on.

use std::io::{self, Write};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

static TTY: AtomicBool = AtomicBool::new(false);
static COLOR: AtomicBool = AtomicBool::new(false);

pub fn init() {
    let tty = unsafe { libc::isatty(0) == 1 && libc::isatty(1) == 1 };
    // A panic with `panic = "abort"` would otherwise leave the tty in raw mode and take the
    // whole window with it. Put the tty back and say what happened, in that order.
    let default = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        restore();
        let _ = writeln!(io::stderr(), "\r\nconch: internal error: {info}");
        default(info);
    }));
    let plain = std::env::var_os("NO_COLOR").is_some() || std::env::var("TERM").map(|t| t == "dumb").unwrap_or(false);
    TTY.store(tty, Ordering::Relaxed);
    COLOR.store(tty && !plain, Ordering::Relaxed);
}

/// A line of output. `println!` panics when the write fails, and the write fails exactly when the
/// window went away: a closed terminal must not turn into an abort.
pub fn say(s: &str) {
    let _ = io::stdout().write_all(format!("{s}\n").as_bytes());
    let _ = io::stdout().flush();
}

fn out(s: &str) {
    let _ = io::stdout().write_all(s.as_bytes());
    let _ = io::stdout().flush();
}

/// A live line for the longest silence in the program: the wait for the model. It redraws on the
/// current line and erases itself when dropped, so the reply starts where it left off. A pipe gets
/// nothing, because a log has no cursor to move.
pub struct Wait(Option<(Arc<AtomicBool>, std::thread::JoinHandle<()>)>);

pub fn wait(label: &'static str) -> Wait {
    if !TTY.load(Ordering::Relaxed) {
        return Wait(None);
    }
    let stop = Arc::new(AtomicBool::new(false));
    let flag = stop.clone();
    let paint = format!("{} ", dim(label));
    let h = std::thread::spawn(move || {
        let mut tenths = 0u32;
        while !flag.load(Ordering::Relaxed) {
            out(&format!("\r\x1b[K{paint}{}.{}s", tenths / 10, tenths % 10));
            std::thread::sleep(Duration::from_millis(100));
            tenths += 1;
        }
    });
    Wait(Some((stop, h)))
}

impl Drop for Wait {
    fn drop(&mut self) {
        if let Some((stop, h)) = self.0.take() {
            stop.store(true, Ordering::Relaxed);
            let _ = h.join();
            out("\r\x1b[K");
        }
    }
}

pub fn tty() -> bool {
    TTY.load(Ordering::Relaxed)
}

/// Paint with one ANSI code, or hand the text back untouched when colour is off.
pub fn paint(code: &str, s: &str) -> String {
    if COLOR.load(Ordering::Relaxed) {
        format!("\x1b[{code}m{s}\x1b[0m")
    } else {
        s.to_string()
    }
}

pub fn dim(s: &str) -> String {
    paint("2", s)
}
pub fn bold(s: &str) -> String {
    paint("1", s)
}
pub fn cyan(s: &str) -> String {
    paint("36", s)
}
pub fn green(s: &str) -> String {
    paint("32", s)
}
pub fn red(s: &str) -> String {
    paint("31", s)
}

/// Rows a string takes on screen. CJK and emoji count two cells, which is all the editor needs to
/// keep its cursor honest.
pub fn width(s: &str) -> usize {
    s.chars().map(cell).sum()
}

fn cell(c: char) -> usize {
    match c as u32 {
        0x1100..=0x115f
        | 0x2e80..=0xa4cf
        | 0xac00..=0xd7a3
        | 0xf900..=0xfaff
        | 0xfe30..=0xfe6f
        | 0xff00..=0xff60
        | 0xffe0..=0xffe6
        | 0x1f300..=0x1f64f
        | 0x1f900..=0x1f9ff
        | 0x20000..=0x3fffd => 2,
        _ => 1,
    }
}

/// Human scale for numbers people read: 1234 -> 1.2k.
pub fn human(n: u64) -> String {
    match n {
        0..=999 => n.to_string(),
        1_000..=999_999 => format!("{:.1}k", n as f64 / 1e3),
        _ => format!("{:.1}M", n as f64 / 1e6),
    }
}

/// The tty settings to go back to, kept where the panic hook can reach them.
static SAVED: Mutex<Option<libc::termios>> = Mutex::new(None);

fn restore() {
    if let Ok(g) = SAVED.lock() {
        if let Some(t) = *g {
            unsafe {
                libc::tcsetattr(0, libc::TCSANOW, &t);
            }
        }
    }
}

/// tcgetattr/tcsetattr around a read loop, restored even if the process unwinds.
struct Raw {
    old: libc::termios,
}

impl Raw {
    fn new() -> Option<Raw> {
        unsafe {
            let mut t: libc::termios = std::mem::zeroed();
            if libc::tcgetattr(0, &mut t) != 0 {
                return None;
            }
            let old = t;
            t.c_lflag &= !(libc::ICANON | libc::ECHO | libc::ISIG | libc::IEXTEN);
            t.c_iflag &= !(libc::IXON | libc::ICRNL);
            t.c_cc[libc::VMIN] = 1;
            t.c_cc[libc::VTIME] = 0;
            if libc::tcsetattr(0, libc::TCSADRAIN, &t) != 0 {
                return None;
            }
            if let Ok(mut g) = SAVED.lock() {
                *g = Some(old);
            }
            Some(Raw { old })
        }
    }
}

impl Drop for Raw {
    fn drop(&mut self) {
        unsafe {
            libc::tcsetattr(0, libc::TCSADRAIN, &self.old);
        }
        if let Ok(mut g) = SAVED.lock() {
            *g = None;
        }
    }
}

fn getc() -> io::Result<Option<u8>> {
    let mut b = 0u8;
    loop {
        let n = unsafe { libc::read(0, &mut b as *mut u8 as *mut libc::c_void, 1) };
        match n {
            1 => return Ok(Some(b)),
            0 => return Ok(None),
            // A resized window or a stopped job interrupts the read, not the session.
            _ if io::Error::last_os_error().kind() == io::ErrorKind::Interrupted => continue,
            _ => return Err(io::Error::last_os_error()),
        }
    }
}

/// One line, edited in place: arrows, Home/End, Ctrl-A/E/U/K/W, Ctrl-C to clear, Ctrl-D to leave,
/// up/down through what was typed before.
pub struct Editor {
    hist: Vec<String>,
}

impl Default for Editor {
    fn default() -> Self {
        Self::new()
    }
}

impl Editor {
    pub fn new() -> Self {
        Self { hist: Vec::new() }
    }

    pub fn read(&mut self, prompt: &str) -> io::Result<Option<String>> {
        if !tty() {
            return self.plain(prompt);
        }
        let Some(_raw) = Raw::new() else {
            return self.plain(prompt);
        };
        let mut buf: Vec<char> = Vec::new();
        let mut at = 0usize;
        let mut seen = self.hist.len();
        let mut draft = String::new();
        let mut paint = Draw::new();
        paint.show(prompt, &buf, at);
        loop {
            let Some(b) = getc()? else {
                eol(&mut paint);
                return Ok(None);
            };
            match b {
                b'\r' | b'\n' => {
                    eol(&mut paint);
                    let line: String = buf.iter().collect();
                    if !line.trim().is_empty() && self.hist.last() != Some(&line) {
                        self.hist.push(line.clone());
                    }
                    return Ok(Some(line));
                }
                127 | 8 => {
                    if at > 0 {
                        at -= 1;
                        buf.remove(at);
                    }
                }
                3 => {
                    // Ctrl-C clears the line instead of killing the session.
                    eol(&mut paint);
                    buf.clear();
                    at = 0;
                    seen = self.hist.len();
                }
                4 => {
                    if buf.is_empty() {
                        eol(&mut paint);
                        return Ok(None);
                    }
                }
                1 => at = 0,
                5 => at = buf.len(),
                11 => buf.truncate(at),
                21 => {
                    buf.clear();
                    at = 0;
                }
                26 => continue,
                23 => {
                    let mut i = at;
                    while i > 0 && buf[i - 1] == ' ' {
                        i -= 1;
                    }
                    while i > 0 && buf[i - 1] != ' ' {
                        i -= 1;
                    }
                    buf.drain(i..at);
                    at = i;
                }
                12 => {
                    out("\x1b[2J\x1b[H");
                    paint.rows = 0; // the screen is blank, so nothing above to wipe
                }
                27 => {
                    // ESC [ A/B/C/D/H/F, and nothing else worth handling.
                    let (Some(a), Some(c)) = (getc()?, getc()?) else { continue };
                    if a != b'[' && a != b'O' {
                        continue;
                    }
                    if c.is_ascii_digit() || c == b'[' {
                        // A CSI with parameters: `ESC [ 2 0 0 ~` brackets a paste, `ESC [ 1 ; 5 C`
                        // is a modified arrow, `ESC [ 3 ~` is Delete. Read to the final byte, then
                        // decide: anything unknown is dropped, never left to be typed as text.
                        let mut last = c;
                        while last.is_ascii_digit() || last == b';' {
                            last = match getc()? {
                                Some(x) => x,
                                None => return Ok(None),
                            };
                        }
                        continue;
                    }
                    match c {
                        b'A' => {
                            if seen > 0 {
                                if seen == self.hist.len() {
                                    draft = buf.iter().collect();
                                }
                                seen -= 1;
                                buf = self.hist[seen].chars().collect();
                                at = buf.len();
                            }
                        }
                        b'B' => {
                            if seen < self.hist.len() {
                                seen += 1;
                                buf = if seen == self.hist.len() {
                                    draft.chars().collect()
                                } else {
                                    self.hist[seen].chars().collect()
                                };
                                at = buf.len();
                            }
                        }
                        b'C' => at = (at + 1).min(buf.len()),
                        b'D' => at = at.saturating_sub(1),
                        b'H' => at = 0,
                        b'F' => at = buf.len(),
                        _ => continue,
                    }
                }
                // Every control byte that means something is handled above. The rest (XOFF, DEL
                // variants, whatever an IME or a pasted escape leaves behind) is not text: sending
                // 0x13 back out to the terminal stops its output, which looks exactly like a hang.
                b if b < 0x20 => continue,
                _ => match decode(b)? {
                    Some(c) => {
                        buf.insert(at, c);
                        at += 1;
                    }
                    None => continue,
                },
            }
            paint.show(prompt, &buf, at);
        }
    }

    fn plain(&mut self, prompt: &str) -> io::Result<Option<String>> {
        out(prompt);
        let mut line = String::new();
        if io::stdin().read_line(&mut line)? == 0 {
            return Ok(None);
        }
        Ok(Some(line.trim_end_matches(['\n', '\r']).to_string()))
    }
}

/// Leave the edited line behind, at column zero of the next row.
fn eol(paint: &mut Draw) {
    out("\r\n");
    paint.rows = 0;
}

/// First byte of a UTF-8 sequence: pull the continuation bytes, hand back one char.
fn decode(first: u8) -> io::Result<Option<char>> {
    let more = match first {
        0x00..=0x7f => 0,
        0xc0..=0xdf => 1,
        0xe0..=0xef => 2,
        0xf0..=0xf7 => 3,
        _ => return Ok(None),
    };
    let mut bytes = vec![first];
    for _ in 0..more {
        match getc()? {
            Some(b) => bytes.push(b),
            None => return Ok(None),
        }
    }
    Ok(std::str::from_utf8(&bytes).ok().and_then(|s| s.chars().next()))
}

fn cols() -> usize {
    unsafe {
        let mut ws: libc::winsize = std::mem::zeroed();
        if libc::ioctl(1, libc::TIOCGWINSZ, &mut ws) == 0 && ws.ws_col > 0 {
            ws.ws_col as usize
        } else {
            80
        }
    }
}

/// Repaint the line and put the cursor back where the typing is. The whole line is rewritten each
/// keystroke, which is cheap at terminal sizes and keeps the state to one number: how many rows the
/// last paint took, so a line that wrapped past the screen edge can be erased properly.
struct Draw {
    rows: usize,
}

impl Draw {
    fn new() -> Self {
        Draw { rows: 0 }
    }

    fn show(&mut self, prompt: &str, buf: &[char], at: usize) {
        let cols = cols().max(1);
        let p = width(prompt);
        let line: String = buf.iter().collect();
        let head: String = buf[..at].iter().collect();
        let end = (p + width(&line)) / cols;
        let cur = (p + width(&head)) / cols;
        let col = (p + width(&head)) % cols;

        let mut s = String::from("\r");
        if self.rows > 0 {
            s.push_str(&format!("\x1b[{}A", self.rows));
        }
        s.push_str("\x1b[J");
        s.push_str(&cyan(prompt));
        s.push_str(&line);
        if end > cur {
            s.push_str(&format!("\x1b[{}A", end - cur));
        }
        s.push('\r');
        if col > 0 {
            s.push_str(&format!("\x1b[{col}C"));
        }
        let mut out = io::stdout();
        let _ = write!(out, "{s}");
        let _ = out.flush();
        self.rows = end;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn width_counts_cjk_as_two() {
        assert_eq!(width("abc"), 3);
        assert_eq!(width("中文"), 4);
    }

    #[test]
    fn human_keeps_small_numbers_exact() {
        assert_eq!(human(42), "42");
        assert_eq!(human(98_855), "98.9k");
        assert_eq!(human(1_434_511), "1.4M");
    }
}
