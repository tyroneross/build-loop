// SPDX-License-Identifier: Apache-2.0
use crate::Result;
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    fs::File,
    io::{BufRead, BufReader},
    path::Path,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Trial {
    case: String,
    model: String,
    revision: String,
    check: String,
    host: String,
    memory: bool,
    first_pass: bool,
    tokens: u64,
    elapsed_ms: u64,
    evidence: String,
}

pub fn compare(path: &Path) -> Result<Value> {
    summarize(BufReader::new(File::open(path)?))
}

fn summarize(input: impl BufRead) -> Result<Value> {
    let mut pairs = HashMap::new();
    let mut receipts = std::collections::HashSet::new();
    for line in input.lines() {
        let t: Trial = serde_json::from_str(&line?)?;
        if [
            &t.case,
            &t.model,
            &t.revision,
            &t.check,
            &t.host,
            &t.evidence,
        ]
        .iter()
        .any(|s| s.trim().is_empty())
            || t.tokens == 0
            || t.elapsed_ms == 0
            || !receipts.insert(t.evidence.clone())
        {
            return Err("missing trial identity, cost or unique evidence reference".into());
        }
        let pair = pairs
            .entry((
                t.case.clone(),
                t.model.clone(),
                t.revision.clone(),
                t.check.clone(),
                t.host.clone(),
            ))
            .or_insert([None, None]);
        if pair[usize::from(t.memory)].replace(t).is_some() {
            return Err("duplicate trial arm".into());
        }
    }
    if pairs.is_empty() {
        return Err("no trials".into());
    }
    let mut totals = [[0u64; 3]; 2];
    let (mut wins, mut losses) = (0, 0);
    for pair in pairs.values() {
        let [Some(off), Some(on)] = pair else {
            return Err("incomplete or unmatched pair".into());
        };
        wins += usize::from(on.first_pass && !off.first_pass);
        losses += usize::from(!on.first_pass && off.first_pass);
        for (total, t) in totals.iter_mut().zip([off, on]) {
            for (n, add) in total
                .iter_mut()
                .zip([t.first_pass as u64, t.tokens, t.elapsed_ms])
            {
                *n = n.checked_add(add).ok_or("trial totals overflow")?;
            }
        }
    }
    let [off, on] = totals
        .map(|[passed, tokens, ms]| json!({"first_pass":passed,"tokens":tokens,"elapsed_ms":ms}));
    Ok(
        json!({"pairs":pairs.len(),"off":off,"on":on,"wins":wins,"losses":losses,
        "evidence":"caller-reported paired trials"}),
    )
}

#[test]
fn matched_only() {
    let a = r#"{"case":"c","host":"cli","model":"m","revision":"r","check":"test","memory":false,"first_pass":false,"tokens":90,"elapsed_ms":7,"evidence":"a"}"#;
    let b = a.replace("false", "true").replace("\"a\"", "\"b\"");
    let pair = format!("{a}\n{b}");
    assert_eq!(summarize(pair.as_bytes()).unwrap()["wins"], 1);
    assert!(summarize(a.as_bytes()).is_err());
    assert!(summarize(pair.replacen("\"m\"", "\"x\"", 1).as_bytes()).is_err());
    assert!(summarize(format!("{pair}\n{a}").as_bytes()).is_err());
}
