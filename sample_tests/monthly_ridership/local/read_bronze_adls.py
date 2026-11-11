"""Read one small monthly-ridership Bronze run from ADLS into the local cache.

This uses the student's interactive Azure identity. It never writes to ADLS.
The cached files are checked against the original Bronze manifest.
"""

from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[3]
CACHE_ROOT = ROOT / ".cache" / "phase9" / "bronze" / "mta" / "monthly-ridership"
ACCOUNT = "transitiqdl20263847"
FILE_SYSTEM = "transitiq"
SOURCE_ID = "xfre-bxip"
MAX_MANIFEST_BYTES = 64_000
MAX_PAGE_BYTES = 2_000_000
MAX_RUN_BYTES = 2_000_000


def read_run(ingest_date: str, run_id: str) -> Path:
    """Download one ADLS run and check it against its Bronze manifest."""
    from azure.identity import InteractiveBrowserCredential
    from azure.storage.filedatalake import DataLakeServiceClient

    remote = (
        f"bronze/mta/monthly-ridership/source_id={SOURCE_ID}/"
        f"ingest_date={ingest_date}/run_id={run_id}"
    )
    with InteractiveBrowserCredential() as credential:
        service = DataLakeServiceClient(
            account_url=f"https://{ACCOUNT}.dfs.core.windows.net",
            credential=credential,
        )
        file_system = service.get_file_system_client(FILE_SYSTEM)
        manifest_bytes = file_system.get_file_client(
            f"{remote}/manifest.json"
        ).download_file().readall()
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise ValueError("Bronze manifest is larger than the 64 KB safety limit")
        manifest = json.loads(manifest_bytes)
        if (manifest.get("source_id") != SOURCE_ID
                or manifest.get("run_id") != run_id
                or manifest.get("retrieved_at_utc", "")[:10] != ingest_date):
            raise ValueError("Bronze manifest does not match the requested source and run")
        pages = manifest.get("pages")
        if not isinstance(pages, list) or not 1 <= len(pages) <= 5:
            raise ValueError("Bronze manifest has an invalid page list")
        files = {"manifest.json": manifest_bytes}
        total_bytes = 0
        total_rows = 0
        for page in pages:
            if not isinstance(page, dict):
                raise ValueError("Bronze manifest has an invalid page entry")
            name = page.get("file")
            if (not isinstance(name, str)
                    or not re.fullmatch(r"response(?:-page-[0-9]{4})?\.json", name)
                    or name in files):
                raise ValueError("Bronze manifest has an unsafe or duplicate page name")
            if (not isinstance(page.get("bytes"), int)
                    or not 0 <= page["bytes"] <= MAX_PAGE_BYTES
                    or page.get("http_status") != 200):
                raise ValueError(f"Bronze manifest has an invalid page size or status: {name}")
            body = file_system.get_file_client(f"{remote}/{name}").download_file().readall()
            if (len(body) != page["bytes"]
                    or hashlib.sha256(body).hexdigest() != page.get("sha256")):
                raise ValueError(f"ADLS Bronze page differs from its manifest: {name}")
            rows = json.loads(body)
            if not isinstance(rows, list) or len(rows) != page.get("row_count"):
                raise ValueError(f"ADLS Bronze page row count differs: {name}")
            files[name] = body
            total_bytes += len(body)
            total_rows += len(rows)
        if total_bytes > MAX_RUN_BYTES or total_rows != manifest.get("row_count"):
            raise ValueError("ADLS Bronze run exceeds the size limit or has the wrong row count")

    target = (CACHE_ROOT / f"source_id={SOURCE_ID}" /
              f"ingest_date={ingest_date}" / f"run_id={run_id}")
    if target.exists():
        if all((target / name).read_bytes() == body for name, body in files.items()):
            return target
        raise FileExistsError(f"Cached run differs from ADLS: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    work = target.parent / f".partial-{run_id}"
    work.mkdir(exist_ok=False)
    try:
        for name, body in files.items():
            (work / name).write_bytes(body)
        work.rename(target)
    except Exception:
        for item in work.iterdir():
            item.unlink()
        work.rmdir()
        raise
    return target


def main() -> None:
    """Accept an exact ingestion date and run ID; show the cached result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ingest-date", required=True, help="UTC date: YYYY-MM-DD")
    parser.add_argument("--run-id", required=True, help="Python Bronze run ID")
    args = parser.parse_args()
    try:
        if date.fromisoformat(args.ingest_date).isoformat() != args.ingest_date:
            raise ValueError("Ingest date must use YYYY-MM-DD")
        if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", args.run_id):
            raise ValueError("Run ID does not match the Python Bronze run format")
        target = read_run(args.ingest_date, args.run_id)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"ADLS Bronze read failed: {exc}\n")
    print(f"Verified ADLS Bronze run in local cache: {target}")
    cached_manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    print(f"Source: {cached_manifest['source_id']}; rows: {cached_manifest['row_count']}")
    print("Files: " + ", ".join(sorted(p.name for p in target.iterdir())))


if __name__ == "__main__":
    main()
