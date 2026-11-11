"""Verify and upload one small monthly-ridership Silver run to ADLS."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))  # Allow this file to run directly from PowerShell.
from sample_tests.shared_local.adls import upload_files  # noqa: E402
SILVER_ROOT = ROOT / "data" / "pilots" / "monthly_ridership" / "silver"
ACCOUNT = "transitiqdl20263847"
FILE_SYSTEM = "transitiq"
MAX_BYTES = 2_000_000


def read_run(folder: Path) -> tuple[dict, list[tuple[str, bytes]]]:
    """Check the local Silver file, its hash, and its source run ID."""
    run_folder = folder.resolve(strict=True)
    if not run_folder.is_relative_to(SILVER_ROOT.resolve(strict=True)):
        raise ValueError("Silver run must be inside the monthly pilot Silver folder")
    manifest_bytes = (run_folder / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    run_id = run_folder.name.removeprefix("run_id=")
    if (run_folder.name != f"run_id={run_id}"
            or manifest.get("bronze_run_id") != run_id
            or manifest.get("source_id") != "xfre-bxip"
            or manifest.get("record_file") != "records.jsonl"):
        raise ValueError("Silver manifest does not match the source or run folder")
    records_bytes = (run_folder / "records.jsonl").read_bytes()
    if (len(records_bytes) > MAX_BYTES
            or hashlib.sha256(records_bytes).hexdigest() != manifest.get("sha256")):
        raise ValueError("Silver records exceed the size limit or differ from the manifest checksum")
    rows = [json.loads(line) for line in records_bytes.splitlines() if line]
    if len(rows) != manifest.get("row_count"):
        raise ValueError("Silver record count differs from its manifest")
    if any(row.get("bronze_run_id") != run_id or row.get("source_id") != "xfre-bxip"
           for row in rows):
        raise ValueError("Silver row has an unexpected source or Bronze run")
    return manifest, [("records.jsonl", records_bytes), ("manifest.json", manifest_bytes)]


def upload(remote_dir: str, files: list[tuple[str, bytes]]) -> None:
    """Use the common pilot upload routine after local Silver validation."""
    upload_files(remote_dir, files, ACCOUNT, FILE_SYSTEM)


def main() -> None:
    """Show the ADLS destination; upload only on explicit request."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-folder", type=Path, required=True)
    parser.add_argument("--upload", action="store_true", help="Sign in and write the checked run to ADLS")
    args = parser.parse_args()
    try:
        manifest, files = read_run(args.run_folder)
        remote_dir = f"silver/mta/monthly-ridership/run_id={manifest['bronze_run_id']}"
        print(f"Validated local Silver rows: {manifest['row_count']}")
        print(f"ADLS destination: {FILE_SYSTEM}@{ACCOUNT}/{remote_dir}")
        print("Files: records.jsonl, manifest.json")
        if args.upload:
            upload(remote_dir, files)
        else:
            print("Dry run only. Add --upload to write to ADLS.")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Silver upload stopped: {exc}\n")


if __name__ == "__main__":
    main()
