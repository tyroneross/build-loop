// SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
// SPDX-License-Identifier: Apache-2.0
//! Strict zero-false-allow fast-pass classifier for `PreToolUse:Bash` events.
//!
//! Reusable across `bl hook pre-bash`, `bl run`, and companion harnesses.
//! Returns `Some(allow_json_bytes)` ONLY when the event is a single, unchained,
//! metacharacter-free local read/test invocation and the environment/repository
//! carries no custom overrides or fault-injected interpreter shims. Every other
//! input returns `None` so the canonical dispatcher owns policy evaluation.

use serde_json::Value;
use std::fs;
use std::io::Read;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

const ALLOW_OPTED: &[u8] = b"{}\n";
const ALLOW_UNOPTED: &[u8] = b"{}";

const GIT_ENV_INERT: &[&str] = &[
    "GIT_EDITOR",
    "GIT_SEQUENCE_EDITOR",
    "GIT_PAGER",
    "GIT_TERMINAL_PROMPT",
    "GIT_ASKPASS",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_AUTHOR_DATE",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
    "GIT_COMMITTER_DATE",
    "GIT_MERGE_AUTOEDIT",
    "GIT_OPTIONAL_LOCKS",
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM",
    "GIT_CONFIG_NOSYSTEM",
];

fn has_moving_git_env() -> bool {
    for (k, _) in std::env::vars_os() {
        let Some(name) = k.to_str() else { return true; };
        if name.starts_with("GIT_") && !GIT_ENV_INERT.contains(&name) {
            return true;
        }
    }
    false
}

fn is_native_executable_magic(magic: &[u8; 4]) -> bool {
    matches!(
        magic,
        [0x7f, b'E', b'L', b'F']
            | [0xfe, 0xed, 0xfa, 0xce]
            | [0xce, 0xfa, 0xed, 0xfe]
            | [0xfe, 0xed, 0xfa, 0xcf]
            | [0xcf, 0xfa, 0xed, 0xfe]
            | [0xca, 0xfe, 0xba, 0xbe]
            | [0xbe, 0xba, 0xfe, 0xca]
            | [0xca, 0xfe, 0xba, 0xbf]
            | [0xbf, 0xba, 0xfe, 0xca]
    )
}

/// Ensure the first `python3` entry on `PATH` is an executable native Mach-O/ELF
/// binary, preserving fail-closed delegation when `python3` is absent, non-executable,
/// or replaced with a shell/script shim (with or without `#!`).
fn has_native_python_on_path() -> bool {
    let Some(path_var) = std::env::var_os("PATH") else { return false; };
    for dir in std::env::split_paths(&path_var) {
        let cand = dir.join("python3");
        if fs::symlink_metadata(&cand).is_err() {
            continue;
        }
        let Ok(meta) = fs::metadata(&cand) else { return false; };
        if !meta.is_file() || (meta.permissions().mode() & 0o111) == 0 {
            return false;
        }
        let Ok(mut file) = fs::File::open(&cand) else { return false; };
        let mut magic = [0u8; 4];
        if file.read_exact(&mut magic).is_err() {
            return false;
        }
        return is_native_executable_magic(&magic);
    }
    false
}

enum RepoScope {
    OptedIn,
    Unopted,
    Delegate,
}

fn config_mentions_worktree_or_include(cfg: &Path) -> bool {
    let Ok(text) = fs::read_to_string(cfg) else { return false; };
    let lower = text.to_ascii_lowercase();
    lower
        .split(|c: char| !c.is_ascii_alphabetic())
        .any(|tok| matches!(tok, "worktree" | "include" | "includeif"))
}

fn is_valid_gitdir(gitdir: &Path) -> bool {
    gitdir.join("HEAD").is_file()
}

fn resolve_git_toplevel(canon_cwd: &Path, canon_home: &Path) -> Option<PathBuf> {
    for anc in canon_cwd.ancestors() {
        if anc == Path::new("/") || anc == canon_home {
            break;
        }
        let dotgit = anc.join(".git");
        let Ok(meta) = fs::symlink_metadata(&dotgit) else { continue; };
        if meta.file_type().is_symlink() {
            return None;
        }
        let (gitdir, common_dir) = if meta.is_dir() {
            if !(dotgit.join("HEAD").is_file()
                && dotgit.join("objects").is_dir()
                && dotgit.join("refs").is_dir())
            {
                return None;
            }
            (dotgit.clone(), None)
        } else if meta.is_file() {
            let text = fs::read_to_string(&dotgit).ok()?;
            let rest = text.trim_end_matches(['\r', '\n']).strip_prefix("gitdir: ")?;
            let raw_p = PathBuf::from(rest);
            let p = if raw_p.is_absolute() { raw_p } else { anc.join(raw_p) };
            if !is_valid_gitdir(&p) {
                return None;
            }
            let common = fs::read_to_string(p.join("commondir"))
                .ok()
                .map(|s| {
                    let rel = PathBuf::from(s.trim_end_matches(['\r', '\n']));
                    if rel.is_absolute() { rel } else { p.join(rel) }
                });
            (p, common)
        } else {
            return None;
        };
        if gitdir.join("config.worktree").exists() || config_mentions_worktree_or_include(&gitdir.join("config")) {
            return None;
        }
        if let Some(common) = common_dir {
            if common.join("config.worktree").exists() || config_mentions_worktree_or_include(&common.join("config")) {
                return None;
            }
        }
        return Some(anc.to_path_buf());
    }
    Some(canon_cwd.to_path_buf())
}

fn classify_scope(cwd_str: &str, home_str: &str) -> RepoScope {
    let cwd = Path::new(cwd_str);
    let home = Path::new(home_str);
    if !cwd.is_absolute() || !cwd.is_dir() {
        return RepoScope::Delegate;
    }
    let Ok(canon_cwd) = fs::canonicalize(cwd) else {
        return RepoScope::Delegate;
    };
    let canon_home = fs::canonicalize(home).unwrap_or_else(|_| home.to_path_buf());
    if cwd == Path::new("/") || cwd == home || canon_cwd == Path::new("/") || canon_cwd == canon_home {
        return RepoScope::Unopted;
    }
    let Some(root) = resolve_git_toplevel(&canon_cwd, &canon_home) else {
        return RepoScope::Delegate;
    };
    if root == Path::new("/") || root == canon_home {
        return RepoScope::Unopted;
    }
    for dir in [cwd, canon_cwd.as_path(), root.as_path()] {
        let cfg = dir.join(".build-loop/config.json");
        if let Ok(meta) = fs::symlink_metadata(&cfg) {
            if meta.len() > 65_536 {
                return RepoScope::Delegate;
            }
            let Ok(text) = fs::read_to_string(&cfg) else {
                return RepoScope::Delegate;
            };
            if text.contains("confirmFor") || text.contains("blockFor") {
                return RepoScope::Delegate;
            }
        }
    }
    let opted = cwd.join(".build-loop/state.json").is_file()
        || cwd.join(".build-loop/config.json").is_file()
        || canon_cwd.join(".build-loop/state.json").is_file()
        || canon_cwd.join(".build-loop/config.json").is_file()
        || root.join(".build-loop/state.json").is_file()
        || root.join(".build-loop/config.json").is_file();
    if opted {
        RepoScope::OptedIn
    } else {
        RepoScope::Unopted
    }
}

/// Evaluate whether `command` is a provably pure local read/test invocation.
pub fn is_pure_local_read_or_test_command(command: &str) -> bool {
    let cmd = command.trim();
    if cmd.is_empty() || cmd.len() > 4096 || !cmd.is_ascii() {
        return false;
    }
    if cmd.bytes().any(|b| {
        matches!(
            b,
            b';' | b'|' | b'&' | b'`' | b'$' | b'>' | b'<' | b'(' | b')'
                | b'{' | b'}' | b'\\' | b'\'' | b'"' | b'\n' | b'\r'
                | b'*' | b'?' | b'[' | b']' | b'~' | b'#'
        )
    }) {
        return false;
    }
    let lower = cmd.to_ascii_lowercase();
    for forbidden in [
        "secitem",
        "seckeychain",
        "security",
        "keychain",
        "keyring.",
        "osascript",
        "launchctl",
        "crontab",
        "sudo",
        "--no-verify",
        "worktree",
        "trash",
        "safe-del",
        "-delete",
        "xargs",
        "codex",
        "claude",
        "cursor-agent",
        "ollama",
        "sfltool",
    ] {
        if lower.contains(forbidden) {
            return false;
        }
    }
    let tokens: Vec<&str> = cmd.split_ascii_whitespace().collect();
    let Some(&prog) = tokens.first() else { return false; };
    if prog.contains('/') || prog.contains('=') {
        return false;
    }
    match prog {
        "ls" | "pwd" | "wc" | "cat" | "head" | "tail" | "stat" | "file" | "diff" | "grep"
        | "pytest" => true,
        "rg" => !tokens.iter().skip(1).any(|t| {
            *t == "--pre"
                || t.starts_with("--pre=")
                || *t == "--pre-glob"
                || t.starts_with("--pre-glob=")
        }),
        "cargo" => matches!(tokens.get(1).copied(), Some("test" | "check" | "clippy" | "metadata")),
        "git" => {
            let rest = if tokens.len() >= 3 && tokens[1] == "-C" {
                &tokens[3..]
            } else {
                &tokens[1..]
            };
            let Some(&sub) = rest.first() else { return false; };
            let read_sub = matches!(sub, "status" | "diff" | "log" | "show" | "rev-parse" | "ls-files");
            let risky_git_opt = tokens.iter().skip(1).any(|t| {
                *t == "-c"
                    || t.starts_with("-c")
                    || t.starts_with("--git-dir")
                    || t.starts_with("--work-tree")
                    || t.starts_with("--exec-path")
                    || t.starts_with("--config-env")
                    || *t == "--output"
                    || t.starts_with("--output=")
                    || *t == "--ext-diff"
                    || t.starts_with("-O")
            });
            read_sub && !risky_git_opt
        }
        _ => false,
    }
}

fn git_dash_c_target(command: &str) -> Option<&str> {
    let mut it = command.split_ascii_whitespace();
    if it.next()? != "git" {
        return None;
    }
    if it.next()? == "-C" {
        it.next()
    } else {
        None
    }
}

/// Inspect a raw `PreToolUse` JSON payload and return exact allow stdout bytes
/// when eligible for the zero-false-allow fast-pass, or `None` to delegate.
pub fn fast_decision(raw: &[u8]) -> Option<&'static [u8]> {
    if std::env::var("BUILD_LOOP_NATIVE_HOOKS").ok().as_deref() == Some("off")
        || std::env::var("BUILD_LOOP_HOOKS").ok().as_deref() == Some("off")
        || std::env::var("BUILD_LOOP_PRE_BASH_FASTPASS").ok().as_deref() == Some("off")
    {
        return None;
    }
    let home = std::env::var("HOME").ok().filter(|h| !h.is_empty())?;
    if has_moving_git_env() || !has_native_python_on_path() {
        return None;
    }
    let val: Value = serde_json::from_slice(raw).ok()?;
    let obj = val.as_object()?;
    let tool = obj.get("tool_name").and_then(Value::as_str)?;
    if tool != "Bash" && tool != "bash" {
        return None;
    }
    let cwd = obj.get("cwd").and_then(Value::as_str).filter(|s| !s.is_empty())?;
    let cmd = obj
        .get("tool_input")
        .and_then(Value::as_object)
        .and_then(|ti| ti.get("command"))
        .and_then(Value::as_str)?;
    if !is_pure_local_read_or_test_command(cmd) {
        return None;
    }
    if let Some(target_dir) = git_dash_c_target(cmd) {
        let resolved_target = if Path::new(target_dir).is_absolute() {
            PathBuf::from(target_dir)
        } else {
            Path::new(cwd).join(target_dir)
        };
        let Some(target_str) = resolved_target.to_str() else {
            return None;
        };
        if matches!(classify_scope(target_str, &home), RepoScope::Delegate | RepoScope::OptedIn)
            && resolved_target != Path::new(cwd)
        {
            return None;
        }
    }
    match classify_scope(cwd, &home) {
        RepoScope::OptedIn => Some(ALLOW_OPTED),
        RepoScope::Unopted => Some(ALLOW_UNOPTED),
        RepoScope::Delegate => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pure_command_classifier_accepts_safe_and_rejects_risky() {
        for safe in [
            "ls -la",
            "pytest -q tests/unit",
            "rg pattern crates",
            "cargo test --workspace",
            "cargo clippy --all-targets",
            "git status -sb",
            "git -C /tmp/repo diff --stat",
        ] {
            assert!(is_pure_local_read_or_test_command(safe), "expected safe: {safe}");
        }
        for risky in [
            "ls && rm -rf /tmp/x",
            "git push origin main",
            "git -c credential.helper=osxkeychain status",
            "git diff --output=/tmp/victim",
            "git diff --ext-diff",
            "git log --output /tmp/victim",
            "git branch -D feature",
            "cargo run --bin tool",
            "python3 -c 'while True: pass'",
            "FOO=1 ls",
            "ls $HOME",
            "cat \"file.txt\"",
            "rg worktree scripts",
            "rg claude docs",
            "rg --pre rm pattern dir",
            "rg --pre=sh pattern dir",
            "sort -o /tmp/victim /dev/null",
            "uniq /dev/null /tmp/victim",
            "pytest --no-verify",
        ] {
            assert!(!is_pure_local_read_or_test_command(risky), "expected delegate: {risky}");
        }
    }

    #[test]
    fn scope_classifier_delegates_on_symlink_cwd_dummy_git_and_confirm_for() {
        let base = std::env::temp_dir().join(format!("bl-gate-scope-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let home = base.join("home");
        let repo = base.join("opted-repo");
        let sub = repo.join("sub");
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(&sub).unwrap();

        // Dummy `.git` dir without HEAD/objects/refs delegates rather than masking parent.
        fs::create_dir_all(repo.join(".git")).unwrap();
        assert!(matches!(
            classify_scope(sub.to_str().unwrap(), home.to_str().unwrap()),
            RepoScope::Delegate
        ));

        // Valid gitdir + `.build-loop/config.json` with `confirmFor` delegates even via symlinked cwd.
        fs::write(repo.join(".git/HEAD"), "ref: refs/heads/main\n").unwrap();
        fs::create_dir_all(repo.join(".git/objects")).unwrap();
        fs::create_dir_all(repo.join(".git/refs")).unwrap();
        fs::create_dir_all(repo.join(".build-loop")).unwrap();
        fs::write(
            repo.join(".build-loop/config.json"),
            r#"{"confirmFor": ["ls"]}"#,
        )
        .unwrap();
        let sym = base.join("sym-sub");
        std::os::unix::fs::symlink(&sub, &sym).unwrap();
        assert!(matches!(
            classify_scope(sym.to_str().unwrap(), home.to_str().unwrap()),
            RepoScope::Delegate
        ));

        // Shebangless script and non-executable file named `python3` both fail native-python check.
        let shim_dir = base.join("shim-bin");
        fs::create_dir_all(&shim_dir).unwrap();
        let shim_py = shim_dir.join("python3");
        fs::write(&shim_py, b"exit 1\n").unwrap();
        fs::set_permissions(&shim_py, fs::Permissions::from_mode(0o755)).unwrap();
        let mut magic = [0u8; 4];
        assert!(fs::File::open(&shim_py).unwrap().read_exact(&mut magic).is_ok());
        assert!(!is_native_executable_magic(&magic));

        let _ = fs::remove_dir_all(&base);
    }
}
