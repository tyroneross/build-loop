//! Read-only prototype. No runtime integration, retention or write authority.
#![forbid(unsafe_code)]
use serde_json::{Value, json};
use std::{collections::HashMap, fs::File, io::{BufRead, BufReader, Read}, path::Path};
const MAX_BYTES: u64 = 64 * 1024 * 1024;
const MAX_RECORD: u64 = 8 * 1024 * 1024;
fn summarize(path: &Path, run: Option<&str>) -> Result<Value, Box<dyn std::error::Error>> {
    match std::fs::metadata(path) {
        Ok(meta) if !meta.is_file() || meta.len() > MAX_BYTES => return Err("invalid source or source budget".into()),
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e.into()),
        _ => (),
    }
    let requested_run = run;
    let run = run.filter(|value| !value.is_empty());
    let file = match File::open(path) {
        Ok(file) => Some(file),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(e) => return Err(e.into()),
    };
    let available = file.is_some();
    let mut count = 0_u64;
    let mut errors = 0_u64;
    let mut rates = 0_u64;
    let mut durations: Vec<f64> = Vec::new();
    let mut tools: Vec<(String,u64)> = Vec::new();
    let mut tool_positions: HashMap<String, usize> = HashMap::new();
    let mut hashes: HashMap<String,u64> = HashMap::new();
    let rate = regex::Regex::new(r"(?i)(?:(?:^|[^\p{L}\p{N}_])429(?:$|[^\p{L}\p{N}_])|rate.?l[iİı]m[iİı]t)")?;
    if let Some(file) = file {
        let meta = file.metadata()?;
        if !meta.is_file() || meta.len() > MAX_BYTES { return Err("invalid source or source budget".into()); }
        let mut reader = BufReader::new(file);
        let mut consumed = 0;
        loop {
            let mut line = Vec::new();
            let n = reader.by_ref().take(MAX_RECORD+1).read_until(b'\n', &mut line)?;
            if n == 0 { break; }
            consumed += n as u64;
            if n as u64 > MAX_RECORD || consumed > MAX_BYTES { return Err("record/source budget".into()); }
            let row: Value = match serde_json::from_slice(&line) {Ok(v)=>v,Err(_)=>continue};
            if !row.is_object() || row["event"] != "reconciled" {continue;}
            let attrs = row.get("attributes").filter(|v|v.is_object());
            let get = |key: &str| attrs.and_then(|a|a.get(key)).cloned().unwrap_or(Value::Null);
            if run.is_some_and(|r|get("build_loop.run_id") != r) {continue;}
            count += 1;
            if row["status"]["code"] == "ERROR" {errors+=1;}
            let name = attrs.and_then(|a|a.get("gen_ai.tool.name")).unwrap_or(&Value::String("unknown".into())).clone();
            let name = name.as_str().map(String::from).unwrap_or_else(||name.to_string());
            let pos = match tool_positions.get(&name) {Some(p)=>*p,None=>{let p=tools.len();tool_positions.insert(name.clone(),p);tools.push((name.clone(),0));p}};
            tools[pos].1+=1;
            let key=serde_json::to_string(&(get("gen_ai.tool.name"),get("gen_ai.tool.call.arguments.sha256")))?;
            *hashes.entry(key).or_insert(0)+=1;
            let preview=get("gen_ai.tool.call.result.preview");
            let preview=preview.as_str().map(String::from).unwrap_or_else(||preview.to_string());
            if rate.is_match(&preview){rates+=1;}
            let duration = if let Some(b)=row["duration_ms"].as_bool(){Some(if b{1.0}else{0.0})}else{row["duration_ms"].as_f64()};
            if let Some(d)=duration {if d.is_finite(){durations.push(d);}}
        }
    }
    durations.sort_by(f64::total_cmp);
    let p95=if durations.is_empty(){None}else{Some(durations[((durations.len() as f64*0.95) as usize).min(durations.len()-1)])};
    tools.sort_by(|a,b|b.1.cmp(&a.1)); // stable tie order matches Counter.most_common
    let tools:serde_json::Map<String,Value>=tools.into_iter().take(12).map(|(n,c)|(n,json!(c))).collect();
    let error_rate=if count==0 {0.0}else{format!("{:.4}",errors as f64/count as f64).parse::<f64>()?};
    Ok(json!({"tool_calls":count,"tool_errors":errors,"error_rate":error_rate,
      "repeated_calls":hashes.values().map(|n|n.saturating_sub(1)).sum::<u64>(),
      "provider_429s":rates,"p95_duration_ms":p95,"tools":tools,
      "coverage":{"source":"observed_reconciled_spans","complete_tool_coverage":"unavailable","source_available":available,"run_filter":requested_run}}))
}
fn main(){
    let args:Vec<String>=std::env::args().collect();
    if args.len()<2 || args.len()>3 {eprintln!("usage: summary <trace.jsonl> [run-id]");std::process::exit(2);}
    match summarize(Path::new(&args[1]),args.get(2).map(String::as_str)){
        Ok(value)=>println!("{value}"),Err(error)=>{eprintln!("{error}");std::process::exit(1);}
    }
}
