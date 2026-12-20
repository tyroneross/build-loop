// SPDX-License-Identifier: Apache-2.0
//! Local, aggregate-only memory health check. No model calls or network access.
mod health;
mod investigate;
mod outcomes;
mod status;

use chrono::{DateTime, NaiveDate, Utc};
use std::{env, fs, path::Path, process::ExitCode, time::SystemTime};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

const USAGE: &str = "usage: memory-health STORE [EXCLUSIVE-UTC-DATE | --output-dir DIR] or memory-health compare PAIRS.jsonl";

fn run() -> Result<bool> {
    let args: Vec<_> = env::args().skip(1).collect();
    let today = DateTime::<Utc>::from(SystemTime::now()).date_naive();
    let (report, output) = match args.as_slice() {
        [mode, file] if mode == "compare" => (outcomes::compare(Path::new(file))?, None),
        [root] => (health::check(Path::new(root), today)?, None),
        [root, date] => (
            health::check(Path::new(root), date.parse::<NaiveDate>()?)?,
            None,
        ),
        [root, flag, dest] if flag == "--output-dir" => {
            let dir = Path::new(dest);
            fs::create_dir_all(dir)?;
            match health::check(Path::new(root), today) {
                Ok(report) => (report, Some(dir)),
                Err(e) => {
                    let failure = serde_json::json!({"alerts":["ledger_unavailable"],"end_exclusive":today.to_string()});
                    status::publish(Path::new(root), dir, &failure)?;
                    return Err(e);
                }
            }
        }
        _ => return Err(USAGE.into()),
    };
    if let Some(dir) = output {
        status::publish(Path::new(&args[0]), dir, &report)?;
    } else {
        println!("{}", serde_json::to_string_pretty(&report)?);
    }
    Ok(report["alerts"].as_array().is_some_and(|a| !a.is_empty()))
}

fn main() -> ExitCode {
    match run() {
        Ok(false) => ExitCode::SUCCESS,
        Ok(true) => ExitCode::from(2),
        Err(e) => {
            eprintln!("memory-health: {e}");
            ExitCode::FAILURE
        }
    }
}
