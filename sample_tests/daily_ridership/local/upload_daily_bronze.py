"""Verify and upload a completed daily-ridership run to ADLS Bronze."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sys

from daily_ridership import BRONZE_ROOT, MODES, SOURCE_ID, validate_rows
# Direct script execution needs the project root for this shared helper.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from sample_tests.shared_local.adls import ACCOUNT, FILE_SYSTEM, run_date, upload_files  # noqa: E402

DEFAULT_ACCOUNT = ACCOUNT
DEFAULT_FILE_SYSTEM = FILE_SYSTEM


def read_run(folder: Path) -> tuple[dict, list[tuple[str, bytes]]]:
    """Check the exact daily run, including two known missing SIR days."""
    resolved = folder.resolve(strict=True)
    if resolved.parent != BRONZE_ROOT.resolve(strict=True) or not resolved.name.startswith("run_id="):
        raise ValueError("Run folder must be directly inside the daily pilot Bronze folder")
    manifest_bytes = (resolved / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest.get("source_id") != SOURCE_ID or manifest.get("run_id") != resolved.name.removeprefix("run_id="):
        raise ValueError("Manifest source ID or run ID does not match its folder")
    run_date(manifest)  # The manifest supplies the date used in ADLS.
    if manifest.get("modes") != list(MODES):
        raise ValueError("Manifest mode list changed")
    start = date.fromisoformat(manifest["requested_start_date"])
    end = date.fromisoformat(manifest["requested_end_date"])
    days = (end - start).days + 1
    if days < 1 or days > 14:
        raise ValueError("Run date range exceeds the 14-day pilot limit")
    allowed_dates = {(start + timedelta(days=index)).isoformat() for index in range(days)}
    pages = manifest.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("Manifest has no response pages")

    files: list[tuple[str, bytes]] = []
    seen_names: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    missing_counts = 0
    total_bytes = 0
    total_rows = 0
    for page in pages:
        if not isinstance(page, dict):
            raise ValueError("Invalid page record")
        name = page.get("file")
        if not isinstance(name, str) or not (name == "response.json" or name.startswith("response-page-")):
            raise ValueError("Unexpected response filename")
        if name in seen_names or Path(name).name != name or not name.endswith(".json"):
            raise ValueError("Duplicate or unsafe response filename")
        seen_names.add(name)
        body = (resolved / name).read_bytes()
        if len(body) != page.get("bytes") or hashlib.sha256(body).hexdigest() != page.get("sha256"):
            raise ValueError(f"Response checksum failed: {name}")
        if page.get("http_status") != 200:
            raise ValueError(f"Page did not succeed: {name}")
        rows = json.loads(body)
        if not isinstance(rows, list) or len(rows) != page.get("row_count"):
            raise ValueError(f"Page row count failed: {name}")
        missing_counts += validate_rows(rows, allowed_dates, seen_keys)
        total_rows += len(rows)
        total_bytes += len(body)
        files.append((name, body))
    expected = {(mode, travel_date) for mode in MODES for travel_date in allowed_dates}
    if seen_keys != expected:
        raise ValueError(f"Missing mode-date rows: {sorted(expected - seen_keys)[:5]}")
    if total_rows != manifest.get("row_count") or missing_counts != manifest.get("missing_count_rows"):
        raise ValueError("Manifest row or missing-count total failed")
    if total_bytes > 2_000_000:
        raise ValueError("Run exceeds 2 MB upload limit")
    files.append(("manifest.json", manifest_bytes))
    return manifest, files


def main() -> None:
    """Preview or upload the daily Bronze sample."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-folder", type=Path, required=True)
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--account", default=DEFAULT_ACCOUNT)
    parser.add_argument("--file-system", default=DEFAULT_FILE_SYSTEM)
    args = parser.parse_args()
    try:
        manifest, files = read_run(args.run_folder)
        destination = (
            f"bronze/mta/daily-ridership/source_id={SOURCE_ID}/"
            f"ingest_date={run_date(manifest)}/run_id={manifest['run_id']}"
        )
        print(f"Validated rows: {manifest['row_count']}; missing counts: {manifest['missing_count_rows']}")
        print(f"ADLS destination: {args.file_system}@{args.account}/{destination}")
        print("Files: " + ", ".join(name for name, _ in files))
        if args.upload:
            upload_files(destination, files, args.account, args.file_system)
        else:
            print("Dry run only. Add --upload to sign in and write to ADLS.")
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Daily Bronze upload stopped: {exc}\n")


if __name__ == "__main__":
    main()
