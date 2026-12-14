// SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
// SPDX-License-Identifier: Apache-2.0
//! `bl hook post-edit-architecture`: native twin of
//! `hooks/pre-edit-architecture.sh` (PostToolUse, matcher Edit|Write).
//!
//! The shell hook is a thin launcher. Everything native here mirrors it:
//! the native-binary freshness stale-mark, the stat() bail-outs, spilling
//! stdin to a `bl-pre-edit.XXXXXX` temp file, and starting the detached
//! runner. The runner itself (`hooks/_arch_pre_edit_bg.py`: payload
//! classification, `architecture_freshness.py --mark-stale`, the scan) is
//! still Python and is started detached exactly as the script starts it.
//! Contract: stdout and stderr empty, exit 0 for every outcome; exit 75
//! (nothing read) only when no plugin checkout surrounds the binary.

use std::fs::OpenOptions;
use std::io::{Read, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

fn workdir() -> PathBuf {
    if let Some(dir) = std::env::var_os("CLAUDE_PROJECT_DIR").filter(|d| !d.is_empty()) {
        return PathBuf::from(dir);
    }
    if let Some(pwd) = std::env::var_os("PWD").filter(|d| !d.is_empty()) {
        return PathBuf::from(pwd);
    }
    std::env::current_dir().unwrap_or_default()
}

fn detached(cmd: &mut Command, own_group: bool) {
    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    if own_group {
        cmd.process_group(0);
    }
    let _ = cmd.spawn();
}

/// `mktemp "${TMPDIR:-/tmp}/bl-pre-edit.XXXXXX"` (mode 0600, exclusive).
fn payload_file() -> Option<(PathBuf, std::fs::File)> {
    let dir = std::env::var_os("TMPDIR").filter(|d| !d.is_empty()).map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/tmp"));
    let alphabet = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
    for attempt in 0..32u64 {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0);
        let mut seed = nanos ^ ((std::process::id() as u64) << 20) ^ attempt.wrapping_mul(0x9E37_79B9_7F4A_7C15);
        let mut suffix = String::new();
        for _ in 0..6 {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            suffix.push(alphabet[((seed >> 33) % 62) as usize] as char);
        }
        let path = dir.join(format!("bl-pre-edit.{suffix}"));
        if let Ok(file) = OpenOptions::new().write(true).create_new(true).mode(0o600).open(&path) {
            return Some((path, file));
        }
    }
    None
}

pub fn run(root: &Path) -> i32 {
    let workdir = workdir();
    let arch_dir = workdir.join(".build-loop/architecture");
    let file_map = arch_dir.join("file_map.json");
    let mut freshness = root.join("scripts/architecture_freshness.py");
    if !freshness.is_file() {
        freshness = workdir.join("scripts/architecture_freshness.py");
    }
    let worker = root.join("hooks/_arch_scan_bg.py");
    let runner = root.join("hooks/_arch_pre_edit_bg.py");

    // Native hook freshness: mark the digest stale, recompute it detached.
    // Only for a session working in this plugin checkout.
    let native_dir = root.join("bin/native");
    if std::env::var("BUILD_LOOP_NATIVE_HOOKS").map(|v| v != "off").unwrap_or(true)
        && crate::sys::executable(&native_dir.join("bl").to_string_lossy())
        && workdir.canonicalize().ok().as_deref() == root.canonicalize().ok().as_deref()
    {
        let _ = std::fs::write(native_dir.join("sources.current"),
            format!("stale {}\n", std::process::id()));
        detached(Command::new("python3").arg(root.join("scripts/build_native.py"))
            .arg("--write-current").arg("--dest").arg(&native_dir), false);
    }

    if !file_map.is_file() || !freshness.is_file() || !worker.is_file() || !runner.is_file() {
        return 0;
    }

    let mut bytes = Vec::new();
    let _ = std::io::stdin().lock().read_to_end(&mut bytes);
    if bytes.is_empty() {
        return 0;
    }
    let Some((path, mut file)) = payload_file() else { return 0 };
    if file.write_all(&bytes).is_err() || file.flush().is_err() {
        let _ = std::fs::remove_file(&path);
        return 0;
    }
    drop(file);
    detached(Command::new("python3").arg(&runner).arg("--workdir").arg(&workdir)
        .arg("--payload").arg(&path), true);
    0
}
