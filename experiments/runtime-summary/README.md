# Retained runtime summary experiment

Test whether a release Rust implementation can reduce the complete process cost of the corrected Python telemetry summary without changing its declared behavior. This branch is an experiment and adds no production runtime or dependency.

On October 19, 2026, 30 alternating pairs over 218 actual spans (408,427 bytes) matched the output oracle. Median process wall time, including `/usr/bin/time -l`, was 53.63 ms for Python and 8.18 ms for Rust. Median RSS was 22.23 MiB and 4.69 MiB. The already-running Python call took 2.33 ms. Current retrospective and supervisor callers import the Python function. Replacing that inline call with this Rust subprocess would add latency on this fixture. A full native runtime or binding remains eligible for a later comparison.

The corrected production source baseline is `11db0d218423dcd8e4bbc00375ae07a40fa28bba`, merged into experiment head `41fae0b44a6930a25093179d1e54e77477ce4f05` before measurement. All five oracle tests passed again. The Python module hash in the receipt guards this baseline; rerun after changes rather than carrying these timings forward.

The private measurement receipt binds source content, Python module, Rust source, lockfile and binary hashes, plus compiler/platform versions. OS caches were warm. This run used Python 3.14.5 and rustc 1.99.1 on macOS arm64; other workstation load was uncontrolled. Process medians changed across the prior 59.35/8.77 ms and 81.18/10.49 ms runs, so these observations do not establish a stable gain across runs. This is one component and workload, with no transport/store integration or whole-loop performance conclusion. Repeat after material changes; these figures do not select a runtime.

Reproduce locally:

```sh
cargo build --release --offline --locked --manifest-path experiments/runtime-summary/Cargo.toml
python3 experiments/runtime-summary/test_benchmark.py
python3 experiments/runtime-summary/benchmark.py --trace /authorized/trace.jsonl --samples 30 --out /private/receipt.json
```

`--session` can generate an ephemeral trace from an authorized source using the corrected Python owner. The harness removes temporary content and emits only hashes/metrics. It does not write the source. The own Rust crate forbids unsafe code, uses bounded regular-file reads and has no artifact publication path. Five black-box tests cover oracle/filters (including empty filters and Unicode cases), competing readers, record limits, cancellation, and FIFO rejection. The record-budget mutant was killed by its real regression.

Retain until a repeatable representative caller-level comparison is reviewed. Adoption still requires recent-time filtering, broader numeric/Unicode and corpus equivalence, supported packaging/platform checks, resource and cancellation tests on those targets, and review of the integration boundary. Nonstandard nonfinite JSON values are outside the current experiment oracle. No allocator or object-store migration follows from this result. Rebase after canonical telemetry/schema changes; rerun the oracle and timing study. Preserve the recovery ref and measurement receipt when disposing of this branch.
