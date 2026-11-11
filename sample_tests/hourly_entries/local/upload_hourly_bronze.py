"""Verify and upload one bounded hourly-entry run to ADLS Bronze."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from hourly_entries_2025 import BRONZE_ROOT, COMPLEXES, PILOT_DATE, SOURCE_ID, validate_rows
# Direct script execution needs the project root for this shared helper.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from sample_tests.shared_local.adls import ACCOUNT, FILE_SYSTEM, run_date, upload_files  # noqa: E402

DEFAULT_ACCOUNT = ACCOUNT
DEFAULT_FILE_SYSTEM = FILE_SYSTEM


def read_run(folder: Path) -> tuple[dict, list[tuple[str, bytes]]]:
    """Recheck pages, unique fare-category rows, and complex coverage."""
    resolved = folder.resolve(strict=True)
    if resolved.parent != BRONZE_ROOT.resolve(strict=True) or not resolved.name.startswith("run_id="):
        raise ValueError("Run folder must be directly inside the hourly pilot Bronze folder")
    manifest_bytes = (resolved / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest.get("source_id") != SOURCE_ID or manifest.get("run_id") != resolved.name.removeprefix("run_id="):
        raise ValueError("Manifest source ID or run ID does not match its folder")
    run_date(manifest)  # The manifest supplies the date used in ADLS.
    if manifest.get("pilot_date") != PILOT_DATE.isoformat():
        raise ValueError("Manifest pilot date differs")
    selected = {
        (item.get("transit_mode"), item.get("station_complex_id"))
        for item in manifest.get("selected_complexes", [])
    }
    if selected != COMPLEXES:
        raise ValueError("Manifest pilot complexes differ")
    pages = manifest.get("pages")
    if not isinstance(pages, list) or not pages or len(pages) > 8:
        raise ValueError("Invalid number of hourly response pages")

    files: list[tuple[str, bytes]] = []
    seen_keys: set[tuple[str, ...]] = set()
    found: set[tuple[str, str]] = set()
    total_bytes = 0
    total_rows = 0
    for number, page in enumerate(pages, 1):
        if not isinstance(page, dict) or page.get("page") != number or page.get("http_status") != 200:
            raise ValueError("Invalid hourly page metadata")
        name = "response.json" if len(pages) == 1 else f"response-page-{number:04d}.json"
        if page.get("file") != name:
            raise ValueError("Hourly response filename differs from its page number")
        body = (resolved / name).read_bytes()
        if len(body) != page.get("bytes") or hashlib.sha256(body).hexdigest() != page.get("sha256"):
            raise ValueError(f"Response checksum failed: {name}")
        rows = json.loads(body)
        if not isinstance(rows, list) or len(rows) != page.get("row_count"):
            raise ValueError(f"Response row count failed: {name}")
        validate_rows(rows, seen_keys, found)
        total_bytes += len(body)
        total_rows += len(rows)
        files.append((name, body))
    if total_rows != manifest.get("row_count") or total_rows > 2000:
        raise ValueError("Manifest row count or pilot limit failed")
    if total_bytes > 2_000_000 or found != COMPLEXES or len(seen_keys) != total_rows:
        raise ValueError("Pilot byte size, complex coverage or unique grain failed")
    files.append(("manifest.json", manifest_bytes))
    return manifest, files


def main() -> None:
    """Preview or upload the hourly Bronze sample."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-folder", type=Path, required=True)
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--account", default=DEFAULT_ACCOUNT)
    parser.add_argument("--file-system", default=DEFAULT_FILE_SYSTEM)
    args = parser.parse_args()
    try:
        manifest, files = read_run(args.run_folder)
        destination = (
            f"bronze/mta/hourly-entries-2025/source_id={SOURCE_ID}/"
            f"ingest_date={run_date(manifest)}/run_id={manifest['run_id']}"
        )
        print(f"Validated source rows: {manifest['row_count']}; pages: {len(manifest['pages'])}")
        print(f"ADLS destination: {args.file_system}@{args.account}/{destination}")
        print("Files: " + ", ".join(name for name, _ in files))
        if args.upload:
            upload_files(destination, files, args.account, args.file_system)
        else:
            print("Dry run only. Add --upload to sign in and write to ADLS.")
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Hourly Bronze upload stopped: {exc}\n")


if __name__ == "__main__":
    main()
