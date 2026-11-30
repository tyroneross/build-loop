// SPDX-License-Identifier: Apache-2.0
//! Bounded orchestration plus reusable `bl_gate::pre_bash` fast-pass.
//! Uses `poll(STDIN_FILENO, POLLIN, 2ms)` so an open idle pipe (e.g. host
//! cancellation tests with unclosed stdin) spawns the supervised shell group
//! immediately without consuming stdin, while ready event payloads take the
//! ~4ms Rust fast-pass when eligible or rewind onto `pre_bash_dispatch.sh`.
use crate::sys;
use std::io::{Read, Write};
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::time::{Duration, Instant};

const MAX_OUT: usize = 65_536;
const DENY: &[u8] = br#"{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"Build Loop checks did not finish. Retry the command so its required checks can run."}}"#;
static CANCELLED: AtomicBool = AtomicBool::new(false);

#[repr(C)]
struct PollFd {
    fd: i32,
    events: i16,
    revents: i16,
}
const POLLIN: i16 = 0x0001;

extern "C" {
    fn signal(sig: i32, handler: usize) -> usize;
    fn kill(pid: i32, sig: i32) -> i32;
    fn getppid() -> i32;
    fn poll(fds: *mut PollFd, nfds: u32, timeout: i32) -> i32;
    fn read(fd: i32, buf: *mut core::ffi::c_void, count: usize) -> isize;
}
extern "C" fn cancel(_: i32) {
    CANCELLED.store(true, Ordering::SeqCst);
}

/// Own cleanup from spawn through exit and EOF. Cancellation handlers never
/// inspect this owner, so a signal during spawn cannot miss registration.
struct Group {
    child: Child,
    status: Option<ExitStatus>,
    finished: bool,
}
impl Group {
    fn signal(&self, sig: i32) {
        // SAFETY: these calls only send a signal to our child's group/PID.
        unsafe {
            kill(-(self.child.id() as i32), sig);
            if self.status.is_none() {
                kill(self.child.id() as i32, sig);
            }
        }
    }
    fn poll(&mut self) {
        if self.status.is_none() {
            self.status = self.child.try_wait().ok().flatten();
        }
    }
}
impl Drop for Group {
    fn drop(&mut self) {
        if self.finished {
            return;
        }
        self.signal(15);
        let until = Instant::now() + Duration::from_millis(50);
        while Instant::now() < until {
            self.poll();
            std::thread::sleep(Duration::from_millis(5));
        }
        self.signal(9);
        let until = Instant::now() + Duration::from_millis(20);
        while self.status.is_none() && Instant::now() < until {
            self.poll();
            std::thread::sleep(Duration::from_millis(1));
        }
    }
}

fn budget() -> Duration {
    let value = std::env::var("BUILD_LOOP_BASH_DEADLINE_MS").ok();
    let ms = value
        .filter(|v| !v.is_empty() && v.bytes().all(|c| c.is_ascii_digit()))
        .and_then(|v| v.parse::<u64>().ok())
        .filter(|v| (100..=18_000).contains(v))
        .unwrap_or(18_000);
    Duration::from_millis(ms)
}

enum StdinPeek {
    /// No bytes arrived within the 2ms poll window; leave fd 0 untouched.
    NotReady,
    /// Immediate EOF (`Stdio::null()` or empty closed pipe).
    EmptyEof,
    /// Complete payload read to EOF within `MAX_OUT`.
    Complete(Vec<u8>),
    /// Exceeded cap or stalled mid-payload past deadline.
    Abort,
}

fn peek_ready_stdin(until: Instant) -> StdinPeek {
    let mut pfd = PollFd { fd: 0, events: POLLIN, revents: 0 };
    // SAFETY: `pfd` is a valid stack struct with `nfds = 1`.
    let first = unsafe { poll(&mut pfd, 1, 2) };
    if first <= 0 {
        return StdinPeek::NotReady;
    }
    let mut buf = Vec::with_capacity(1024);
    let mut chunk = [0u8; 8192];
    loop {
        if CANCELLED.load(Ordering::SeqCst) || Instant::now() >= until {
            return StdinPeek::Abort;
        }
        // SAFETY: `chunk` is a valid mutable stack buffer.
        let n = unsafe { read(0, chunk.as_mut_ptr().cast(), chunk.len()) };
        if n == 0 {
            return if buf.is_empty() {
                StdinPeek::EmptyEof
            } else {
                StdinPeek::Complete(buf)
            };
        }
        if n < 0 {
            let err = std::io::Error::last_os_error();
            if err.kind() == std::io::ErrorKind::Interrupted {
                continue;
            }
            return StdinPeek::Abort;
        }
        let n = n as usize;
        if buf.len() + n > MAX_OUT {
            return StdinPeek::Abort;
        }
        buf.extend_from_slice(&chunk[..n]);
        let rem_ms = until.saturating_duration_since(Instant::now()).as_millis().min(50) as i32;
        pfd.revents = 0;
        let ready = unsafe { poll(&mut pfd, 1, rem_ms.max(1)) };
        if ready < 0 {
            continue;
        }
        if ready == 0 && Instant::now() >= until {
            return StdinPeek::Abort;
        }
    }
}

fn supervise(started: Instant, root: &Path) -> (Vec<u8>, i32) {
    let until = started + budget();
    let stdin_stdio = match peek_ready_stdin(until) {
        StdinPeek::NotReady => Stdio::inherit(),
        StdinPeek::EmptyEof => Stdio::null(),
        StdinPeek::Complete(bytes) => {
            if let Some(allow) = bl_gate::pre_bash::fast_decision(&bytes) {
                return (allow.to_vec(), 0);
            }
            let Some(file) = crate::stdin_file(&bytes) else {
                return (DENY.to_vec(), 0);
            };
            Stdio::from(file)
        }
        StdinPeek::Abort => return (DENY.to_vec(), 0),
    };
    let script = root.join("scripts/hooks/pre_bash_dispatch.sh");
    let shell = std::env::var_os("BUILD_LOOP_PRE_BASH_SHELL").unwrap_or_else(|| "/bin/bash".into());
    let parent = std::env::var("BUILD_LOOP_PRE_BASH_PARENT_PID")
        .ok()
        .filter(|s| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()))
        .unwrap_or_else(|| unsafe { getppid() }.to_string());
    let mut command = Command::new(shell);
    command
        .arg(&script)
        .stdin(stdin_stdio)
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .env("BUILD_LOOP_BOUNDED_HOOK_CHILD", &script)
        .env("BUILD_LOOP_RALLY_START_PARENT_PID", parent)
        .env_remove("BUILD_LOOP_PRE_BASH_SHELL")
        .env_remove("BUILD_LOOP_PRE_BASH_PARENT_PID");
    // SAFETY: only the async-signal-safe setsid runs between fork and exec.
    unsafe {
        command.pre_exec(sys::new_session);
    }
    if CANCELLED.load(Ordering::SeqCst) || Instant::now() >= until {
        return (DENY.to_vec(), 0);
    }
    let Ok(child) = command.spawn() else {
        return (DENY.to_vec(), 0);
    };
    let mut group = Group { child, status: None, finished: false };
    let stdout = group.child.stdout.take().expect("piped stdout");
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let mut out = Vec::new();
        let result = stdout.take(MAX_OUT as u64 + 1).read_to_end(&mut out);
        let _ = tx.send(result.map(|_| out));
    });
    let mut output = None;
    while !CANCELLED.load(Ordering::SeqCst) && Instant::now() < until {
        if output.is_none() {
            match rx.try_recv() {
                Ok(Ok(out)) if out.len() <= MAX_OUT => output = Some(out),
                Ok(_) | Err(mpsc::TryRecvError::Disconnected) => return (DENY.to_vec(), 0),
                Err(mpsc::TryRecvError::Empty) => (),
            }
        }
        group.poll();
        if let (Some(status), Some(out)) = (group.status, output.as_ref()) {
            group.finished = true;
            let code = status.code();
            if code != Some(0) && code != Some(2) {
                return (DENY.to_vec(), 0);
            }
            let valid = serde_json::from_slice::<serde_json::Value>(out)
                .map(|v| v.is_object())
                .unwrap_or(false);
            return (
                if valid { out.clone() } else { DENY.to_vec() },
                if code == Some(2) { 2 } else { 0 },
            );
        }
        std::thread::sleep(Duration::from_millis(2));
    }
    (DENY.to_vec(), 0)
}

pub fn main(started: Instant, root: &Path) -> ! {
    // Installed before spawning: cleanup sees cancellation even during spawn.
    unsafe {
        for sig in [1, 2, 15] {
            signal(sig, cancel as *const () as usize);
        }
    }
    let (out, code) = std::panic::catch_unwind(|| supervise(started, root))
        .unwrap_or_else(|_| (DENY.to_vec(), 0));
    // The host cancelled this invocation; preserve the Perl supervisor silence.
    if !CANCELLED.load(Ordering::SeqCst) {
        let mut stdout = std::io::stdout().lock();
        let _ = stdout.write_all(&out);
        let _ = stdout.flush();
    }
    std::process::exit(code)
}
