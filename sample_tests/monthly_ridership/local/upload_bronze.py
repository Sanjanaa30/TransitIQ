"""Upload one validated local monthly-ridership run to ADLS Bronze."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))  # Make the shared pilot helper importable by direct path.
from sample_tests.shared_local.adls import run_date, upload_files  # noqa: E402
BRONZE_ROOT = ROOT / "data" / "pilots" / "monthly_ridership" / "bronze"
DEFAULT_ACCOUNT = "transitiqdl20263847"
DEFAULT_FILE_SYSTEM = "transitiq"
MAX_TOTAL_BYTES = 2_000_000


def latest_run() -> Path:
    """Find the most recent completed local monthly Bronze run."""
    candidates = sorted(BRONZE_ROOT.glob("run_id=*/manifest.json"))
    if not candidates:
        raise ValueError("No completed local Bronze run found; run monthly_ridership.py first")
    return candidates[-1].parent


def read_run(run_folder: Path) -> tuple[dict, list[tuple[str, bytes]]]:
    """Verify local response files against the run manifest before upload."""
    folder = run_folder.resolve(strict=True)
    if folder.parent != BRONZE_ROOT.resolve(strict=True) or not folder.name.startswith("run_id="):
        raise ValueError("Run folder must be directly inside the monthly pilot Bronze folder")
    manifest_bytes = (folder / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest.get("source_id") != "xfre-bxip" or manifest.get("run_id") != folder.name.removeprefix("run_id="):
        raise ValueError("Manifest source ID or run ID does not match its folder")
    run_date(manifest)  # The manifest still records the UTC collection date.
    pages = manifest.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("Manifest has no response pages")
    files: list[tuple[str, bytes]] = []
    total_bytes = 0
    total_rows = 0
    seen_names: set[str] = set()
    for page in pages:
        name = page.get("file") if isinstance(page, dict) else None
        if not isinstance(name, str) or not (name == "response.json" or name.startswith("response-page-")):
            raise ValueError("Manifest has an unexpected response filename")
        if name in seen_names or Path(name).name != name or not name.endswith(".json"):
            raise ValueError("Manifest has a duplicate or unsafe response filename")
        seen_names.add(name)
        body = (folder / name).read_bytes()
        if len(body) != page.get("bytes") or hashlib.sha256(body).hexdigest() != page.get("sha256"):
            raise ValueError(f"Local response does not match its checksum: {name}")
        if page.get("http_status") != 200 or not isinstance(page.get("row_count"), int):
            raise ValueError(f"Manifest records an unsuccessful or invalid response: {name}")
        total_rows += page["row_count"]
        total_bytes += len(body)
        files.append((name, body))
    if total_rows != manifest.get("row_count") or total_bytes > MAX_TOTAL_BYTES:
        raise ValueError("Run row count or 2 MB upload limit failed")
    files.append(("manifest.json", manifest_bytes))
    return manifest, files


def upload(account: str, file_system: str, remote_dir: str, files: list[tuple[str, bytes]]) -> None:
    """Send the validated files through the shared, retry-safe uploader."""
    upload_files(remote_dir, files, account, file_system)


def destination(manifest: dict) -> str:
    """Keep the original dated ADLS path while local folders stay shorter."""
    return (
        f"bronze/mta/monthly-ridership/source_id={manifest['source_id']}/"
        f"ingest_date={run_date(manifest)}/run_id={manifest['run_id']}"
    )


def upload_run(folder: Path, account: str = DEFAULT_ACCOUNT, file_system: str = DEFAULT_FILE_SYSTEM) -> None:
    """Send one checked monthly run to its matching ADLS Bronze path."""
    manifest, files = read_run(folder)
    remote_dir = destination(manifest)
    print(f"Local run: {folder.resolve()}")
    print(f"Validated rows: {manifest['row_count']}")
    print(f"ADLS destination: {file_system}@{account}/{remote_dir}")
    print("Files: " + ", ".join(name for name, _ in files))
    upload(account, file_system, remote_dir, files)


def main() -> None:
    """Preview the target by default; write only when --upload is given."""
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--latest", action="store_true", help="Use the newest completed local run")
    choice.add_argument("--run-folder", type=Path, help="Use this exact local run folder")
    parser.add_argument("--upload", action="store_true", help="Open a student sign-in and upload to Azure")
    parser.add_argument("--account", default=DEFAULT_ACCOUNT)
    parser.add_argument("--file-system", default=DEFAULT_FILE_SYSTEM)
    args = parser.parse_args()
    try:
        folder = latest_run() if args.latest else args.run_folder
        if args.upload:
            upload_run(folder, args.account, args.file_system)
        else:
            manifest, files = read_run(folder)
            remote_dir = destination(manifest)
            print(f"Local run: {folder.resolve()}")
            print(f"Validated rows: {manifest['row_count']}")
            print(f"ADLS destination: {args.file_system}@{args.account}/{remote_dir}")
            print("Files: " + ", ".join(name for name, _ in files))
            print("Dry run only. Add --upload to sign in and write to ADLS.")
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Bronze upload stopped: {exc}\n")


if __name__ == "__main__":
    main()
