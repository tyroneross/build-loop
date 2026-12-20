// SPDX-License-Identifier: Apache-2.0
use crate::Result;
use chrono::{DateTime, Days, NaiveDate};
use serde_json::{json, Value};
use std::{
    collections::{BTreeSet, HashSet},
    fs::File,
    io::{BufRead, BufReader},
    path::Path,
};

#[derive(Default)]
struct Window {
    searches: usize,
    misses: usize,
    reads: usize,
    writes: usize,
    search_days: BTreeSet<NaiveDate>,
    write_days: BTreeSet<NaiveDate>,
    latency: Vec<f64>,
    ids: HashSet<String>,
    effects: HashSet<String>,
    uses: HashSet<String>,
}
impl Window {
    fn ingest(&mut self, date: NaiveDate, row: &Value) {
        let id = row["correlation_id"].as_str().filter(|s| !s.is_empty());
        match row["kind"].as_str() {
            Some("memory-write") => {
                self.writes += 1;
                self.write_days.insert(date);
            }
            Some("memory-read") => {
                self.reads += 1;
                if !matches!(
                    row["reader_or_writer"].as_str(),
                    Some("memory_locator" | "blm.find")
                ) {
                    return;
                }
                self.searches += 1;
                self.search_days.insert(date);
                self.misses += usize::from(row["zero_result"] == true);
                if let Some(id) = id {
                    self.ids.insert(id.into());
                }
                if let Some(ms) = row["latency_ms"].as_f64().filter(|x| *x >= 0.) {
                    self.latency.push(ms);
                }
            }
            Some("memory-use")
                if row["files_read"].as_array().is_some_and(|v| !v.is_empty())
                    || row["memory_ids_used"]
                        .as_array()
                        .is_some_and(|v| !v.is_empty()) =>
            {
                if let Some(id) = id {
                    self.uses.insert(id.into());
                }
            }
            Some("memory-effect")
                if matches!(
                    row["effect"].as_str(),
                    Some(
                        "changed_plan"
                            | "changed_routing"
                            | "added_check"
                            | "informed_decision"
                            | "ignored"
                            | "stale"
                    )
                ) =>
            {
                if let Some(id) = id {
                    self.effects.insert(id.into());
                }
            }
            _ => {}
        }
    }
    fn summary(&mut self) -> Value {
        self.latency.sort_by(f64::total_cmp);
        let p95 = (self.latency.len() * 95)
            .div_ceil(100)
            .checked_sub(1)
            .and_then(|i| self.latency.get(i));
        let gap = self
            .write_days
            .iter()
            .rev()
            .take_while(|day| self.search_days.last().is_none_or(|last| *day > last))
            .count();
        json!({"searches":self.searches,"read_events":self.reads,"runtime_writes":self.writes,
          "search_days":self.search_days.len(),"write_days":self.write_days.len(),"write_days_since_search":gap,
          "zero_results":self.misses,"latency_samples":self.latency.len(),"p95_ms":p95,
          "searches_with_use":self.ids.intersection(&self.uses).count(),
          "searches_with_effect":self.ids.intersection(&self.effects).count()})
    }
}

pub fn check(root: &Path, end: NaiveDate) -> Result<Value> {
    let file = File::open(root.join("indexes/TELEMETRY.jsonl"))?;
    analyze(BufReader::new(file), end)
}

fn analyze(input: impl BufRead, end: NaiveDate) -> Result<Value> {
    let start = end
        .checked_sub_days(Days::new(60))
        .ok_or("date outside supported range")?;
    let split = start + Days::new(30);
    let (mut prev, mut cur) = (Window::default(), Window::default());
    let mut malformed = 0;
    for line in input.split(b'\n') {
        let line = line?;
        if line.is_empty() {
            continue;
        }
        let Ok(row) = serde_json::from_slice::<Value>(&line) else {
            malformed += 1;
            continue;
        };
        if row["source"] != "runtime" {
            continue;
        }
        let Some((major, minor)) = row["schema_version"]
            .as_str()
            .and_then(|s| s.split_once('.'))
        else {
            malformed += 1;
            continue;
        };
        if major != "1" || minor.parse::<u32>().unwrap_or(0) < 1 {
            continue;
        }
        let Some(ts) = row["ts"]
            .as_str()
            .and_then(|s| DateTime::parse_from_rfc3339(s).ok())
        else {
            malformed += 1;
            continue;
        };
        let d = ts.to_utc().date_naive();
        if d >= start && d < end {
            if d < split {
                prev.ingest(d, &row)
            } else {
                cur.ingest(d, &row)
            }
        }
    }
    let current = cur.summary();
    let mut alerts = vec![];
    if malformed > 0 {
        alerts.push("invalid_ledger_rows")
    }
    if cur.writes == 0 && cur.reads == 0 {
        alerts.push("no_runtime_data")
    }
    if prev.searches >= 10 && cur.searches * 10 < prev.searches * 7 {
        alerts.push("search_volume_down_over_30_percent")
    }
    if current["write_days_since_search"].as_u64().unwrap_or(0) >= 3 {
        alerts.push("three_write_days_without_search")
    }
    if current["p95_ms"].as_f64().is_some_and(|ms| ms > 2000.) {
        alerts.push("search_p95_above_2s")
    }
    if cur.searches > 0 && current["searches_with_effect"] == 0 {
        alerts.push("no_linked_effects")
    }
    Ok(
        json!({"baseline_start":start.to_string(),"current_start":split.to_string(),"end_exclusive":end.to_string(),
        "previous":prev.summary(),"current":current,"malformed_rows_in_ledger":malformed,"alerts":alerts}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ignores_noise_and_detects_drop() {
        let mut lines = vec![];
        for i in 0..11 {
            let ts = if i == 10 {
                "2026-11-19T00:00:00Z"
            } else {
                "2026-10-20T00:00:00Z"
            };
            lines.push(json!({"source":"runtime","schema_version":"1.1","kind":"memory-read","ts":ts,"reader_or_writer":"memory_locator","correlation_id":i.to_string(),"latency_ms":2100}).to_string());
        }
        for (kind, day) in [
            ("memory-effect", 20),
            ("memory-write", 21),
            ("memory-write", 22),
            ("memory-write", 23),
            ("memory-read", 24),
        ] {
            lines.push(json!({"source":"runtime","schema_version":"1.1","kind":kind,"ts":format!("2026-11-{day}T00:00:00Z"),"reader_or_writer":"memory_facade.recall","correlation_id":"10","effect":"added_check"}).to_string());
        }
        for (field, value) in [
            ("source", "test"),
            ("schema_version", "1.0"),
            ("ts", "2026-12-19T00:00:00Z"),
        ] {
            let mut row: Value = serde_json::from_str(&lines[10]).unwrap();
            row[field] = json!(value);
            lines.push(row.to_string());
        }
        lines.push("broken".into());
        let r = analyze(lines.join("\n").as_bytes(), "2026-12-19".parse().unwrap()).unwrap();
        assert_eq!(r["previous"]["searches"], 10);
        assert_eq!(r["current"]["searches"], 1);
        assert_eq!(r["current"]["read_events"], 2);
        assert_eq!(r["current"]["searches_with_effect"], 1);
        assert_eq!(
            r["alerts"],
            json!([
                "invalid_ledger_rows",
                "search_volume_down_over_30_percent",
                "three_write_days_without_search",
                "search_p95_above_2s"
            ])
        );
    }
    #[test]
    fn silence_is_unknown() {
        let r = analyze(&b""[..], "2026-12-19".parse().unwrap()).unwrap();
        assert_eq!(r["alerts"], json!(["no_runtime_data"]));
        assert!(r["current"]["p95_ms"].is_null());
    }
}
