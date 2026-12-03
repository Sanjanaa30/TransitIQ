"""Snapshot five in-scope official railroad fare-table PDFs in S3 Bronze."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import subprocess
from uuid import uuid4

from src.transitiq.s3_store import put_immutable, s3_client


PDFS = {
    "lirr_station_fares.pdf": "https://www.mta.info/document/194866",
    "mnr_hudson_harlem_zone1.pdf": "https://www.mta.info/document/194931",
    "mnr_new_haven_zone1.pdf": "https://www.mta.info/document/194941",
    "mnr_hudson_harlem_intermediate.pdf": "https://www.mta.info/document/194936",
    "mnr_new_haven_intermediate.pdf": "https://www.mta.info/document/194946",
}
MAX_PDF_BYTES = 5_000_000


def download_pdf(url: str) -> bytes:
    """Use curl for the official PDFs; MTA rejects Python's HTTP client."""
    result = subprocess.run(
        ["curl.exe", "--fail", "--location", "--silent", "--show-error",
         "--max-time", "90", "--max-filesize", str(MAX_PDF_BYTES), url],
        capture_output=True, check=True,
    )
    body = result.stdout
    if len(body) > MAX_PDF_BYTES or not body.startswith(b"%PDF-"):
        raise ValueError(f"Fare document is missing, oversized, or not a PDF: {url}")
    return body


def collect() -> tuple[dict[str, bytes], dict]:
    """Record the exact source bytes so later fare rows can cite one version."""
    files = {}
    details = []
    for name, url in PDFS.items():
        body = download_pdf(url)
        files[name] = body
        details.append({"file": name, "source_url": url, "bytes": len(body),
                        "sha256": hashlib.sha256(body).hexdigest()})
        print(f"Checked {name}: {len(body):,} bytes", flush=True)
    manifest = {
        "status": "passed",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "policy_url": "https://www.mta.info/fares-tolls/lirr-metro-north",
        "document_count": len(details),
        "documents": details,
        "note": "PDF snapshot only. Effective dates, station-zone mappings, and prices require separate checks before publication.",
    }
    return files, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    if args.upload and not args.bucket:
        parser.error("Pass --bucket before --upload")
    s3 = s3_client(args.profile, args.region) if args.upload else None
    if s3:
        s3.head_bucket(Bucket=args.bucket)  # Check the login before fetching PDFs.
    files, manifest = collect()
    print(f"PASS: {len(files)} official fare-table PDFs checked")
    if not args.upload:
        print("Preview only; add --upload to save the source snapshot in S3.")
        return
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = f"bronze/mta/fares/railroad-tables/run_id={run_id}"
    for name, body in files.items():
        put_immutable(s3, args.bucket, f"{prefix}/{name}", body, "application/pdf")
    manifest["run_id"] = run_id
    put_immutable(s3, args.bucket, f"{prefix}/manifest.json",
                  (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(),
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
