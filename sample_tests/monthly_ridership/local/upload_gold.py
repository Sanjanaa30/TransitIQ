"""Verify and upload the first small Gold JSON run to ADLS."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from monthly_gold import DEFAULT_CSV, DEFAULT_OUTPUT, RUN_FOLDER, RUN_ID, build

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # Locate shared pilot code.
from sample_tests.shared_local.adls import upload_files  # noqa: E402


ACCOUNT = "transitiqdl20263847"
FILE_SYSTEM = "transitiq"
REMOTE_DIR = f"gold/ridership/monthly/run_id={RUN_ID}"
MAX_BYTES = 100_000


def checked_files() -> list[tuple[str, bytes]]:
    """Rebuild and compare Gold before packaging metrics and manifest."""
    expected = build(DEFAULT_CSV, RUN_FOLDER)
    body = DEFAULT_OUTPUT.read_bytes()
    if len(body) > MAX_BYTES:
        raise ValueError("Gold sample exceeds the 100 KB upload limit")
    actual = json.loads(body)
    if actual != expected:
        raise ValueError("Gold JSON differs from the validated SQL export and Silver records")
    manifest = {
        "source_id": expected["source"]["id"],
        "bronze_run_id": RUN_ID,
        "source_rows_updated_at_utc": expected["source"]["source_rows_updated_at_utc"],
        "row_count": expected["row_count"],
        "sample": True,
        "file": "metrics.json",
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    return [("metrics.json", body), ("manifest.json", manifest_bytes)]


def upload(files: list[tuple[str, bytes]]) -> None:
    """Upload metrics first and the completion manifest last."""
    upload_files(REMOTE_DIR, files, ACCOUNT, FILE_SYSTEM)


def main() -> None:
    """Preview the Gold upload or write it when --upload is specified."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upload", action="store_true", help="Sign in and upload to ADLS")
    args = parser.parse_args()
    try:
        files = checked_files()
        print(f"Validated Gold sample: {DEFAULT_OUTPUT}")
        print(f"ADLS destination: {FILE_SYSTEM}@{ACCOUNT}/{REMOTE_DIR}")
        print("Files: metrics.json, manifest.json")
        if args.upload:
            upload(files)
        else:
            print("Dry run only. Add --upload to write to ADLS.")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Gold upload stopped: {exc}\n")


if __name__ == "__main__":
    main()
