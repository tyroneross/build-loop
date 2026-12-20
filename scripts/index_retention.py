"""Index Easy Terminal retention receipts together as one searchable project reference."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path


REQUIRED = ("id", "relative_path", "retained_path", "sha256")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", nargs="*", type=Path, help="JSON output of worktrees retain --json")
    parser.add_argument("--name", required=True, help="searchable measurement or product name")
    parser.add_argument("--project", required=True)
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--host", required=True, help="name of the calling agent host")
    parser.add_argument("--capture", type=Path, help="retain one file from --workdir before indexing")
    parser.add_argument("--verification", type=Path, help="digest-bound verification JSON for --capture")
    for field in ("build-revision", "build-command", "target", "profile", "toolchain"):
        parser.add_argument("--" + field)
    args = parser.parse_args()
    if bool(args.receipts) == bool(args.capture):
        parser.error("choose receipt files or --capture FILE")
    metadata = ("build_revision", "build_command", "target", "profile", "toolchain")
    if not args.capture and (args.verification or any(getattr(args, key) for key in metadata)):
        parser.error("capture options require --capture")

    lines = [f"# {args.name}", ""]
    host = args.host.strip()
    if not host or not host.isprintable():
        parser.error("--host must be a single printable name")
    from memory_writer import VALID_HOSTS
    writer_host = host if host in VALID_HOSTS else "other"
    if writer_host != host:
        lines.extend([f"Agent host: {host}", ""])
    inputs = []
    if args.capture:
        command = ["et", "worktrees", "retain", str(args.capture), "--repo", args.workdir,
                   "--consumer", args.project, "--purpose", args.name, "--json"]
        for key in ("verification", *metadata):
            value = getattr(args, key)
            if value:
                command.extend(["--" + key.replace("_", "-"), str(value)])
        capture = subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True)
        inputs.append((args.capture, json.loads(capture.stdout)))
    for source in args.receipts:
        try:
            receipt = json.loads(source.read_text())
        except (OSError, ValueError) as exc:
            parser.error(f"{source}: unreadable receipt ({exc})")
        inputs.append((source, receipt))
    for source, receipt in inputs:
        if not isinstance(receipt, dict) or receipt.get("event") != "artifact-retained":
            parser.error(f"{source} is not an artifact retention receipt")
        missing = [key for key in REQUIRED if not isinstance(receipt.get(key), str) or not receipt[key]]
        proof = {} if receipt.get("verification") is None else receipt["verification"]
        if missing or not isinstance(proof, dict):
            parser.error(f"{source}: malformed receipt ({', '.join(missing) or 'verification'})")
        expected = receipt["sha256"]
        try:
            with Path(receipt["retained_path"]).open("rb") as retained:
                digest = hashlib.sha256()
                for block in iter(lambda: retained.read(1024 * 1024), b""):
                    digest.update(block)
        except OSError as exc:
            parser.error(f"{source}: cannot verify retained copy ({exc})")
        if digest.hexdigest() != expected or (proof and proof.get("sha256") != expected):
            parser.error(f"{source}: retention or verification digest mismatch")
        lines.extend([
            f"## {receipt['relative_path']}", "",
            receipt.get("purpose") or receipt["consumer"],
            f"Receipt {receipt['id']}. SHA-256 {receipt['sha256']}.",
            f"Recovery copy: {receipt['retained_path']}",
            f"Producer revision: {receipt.get('build_revision') or 'unknown'}. "
            f"Checkout revision: {receipt.get('head_at_capture') or receipt.get('staged_head') or 'unknown'}.",
            # Trailing period: memory_writer rejects bodies whose last line lacks terminal punctuation.
            f"Verification: {proof.get('status', 'unchecked')} · {proof.get('tool', '')} · {proof.get('result', '')}.", "",
        ])
    writer = Path(__file__).with_name("memory_writer.py")
    command = [sys.executable, str(writer), "--scope", "project", "--project", args.project,
               "write", "--type", "reference", "--name", args.name, "--description", args.name,
               "--host", writer_host, "--run-id", args.run_id, "--workdir", args.workdir, "--json"]
    result = subprocess.run(command, input="\n".join(lines), text=True, capture_output=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.returncode:
        raise SystemExit(result.returncode)
    try:
        envelope = json.loads(result.stdout)
    except ValueError:
        envelope = {}
    if isinstance(envelope, dict) and "queued" in envelope:
        raise SystemExit("Memory store busy: reference queued for the next closeout drain, not yet saved."
                         if envelope["queued"] else "Memory store busy and queueing failed: reference NOT saved.")
    if "memory auto-commit blocked" in result.stderr:
        raise SystemExit("Reference saved locally. Git-backed search indexing is pending.")



if __name__ == "__main__":
    main()
