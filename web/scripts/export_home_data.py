"""Copy checked monthly Gold values into the small public Home data file.

Run from the repository root after AWS login. This reads one approved Gold
version; it does not change S3 or run a new data load.
"""

import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from src.transitiq.s3_store import read_bytes, s3_client


SERVICES = ("Subway", "SIR", "LIRR", "MNR")
SOURCE_IDS = {"Subway": "subway", "SIR": "sir", "LIRR": "lirr", "MNR": "mnr"}
OUTPUT = Path("web/public/data/home.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()

    s3 = s3_client(args.profile, args.region)
    prefix = f"gold/monthly-ridership/version={args.run_id}"
    manifest = json.loads(read_bytes(s3, args.bucket, f"{prefix}/manifest.json"))
    if manifest.get("status") != "passed" or manifest.get("bronze_run_id") != args.run_id:
        raise ValueError("The requested monthly Gold version is not approved")

    body = read_bytes(s3, args.bucket, f"{prefix}/{manifest['metrics_file']}")
    if hashlib.sha256(body).hexdigest() != manifest.get("metrics_sha256"):
        raise ValueError("Monthly Gold data does not match its manifest")
    metrics = json.loads(body)
    latest_month = metrics["coverage"]["end_month"]

    latest = {}
    for service in SERVICES:
        matches = [row for row in metrics["monthly"]
                   if row["service_id"] == SOURCE_IDS[service] and row["month"] == latest_month]
        if len(matches) != 1:
            raise ValueError(f"Expected one {service} value for {latest_month}")
        estimate = Decimal(matches[0]["ridership_estimate"])
        if not estimate.is_finite() or estimate < 0:
            raise ValueError(f"Invalid {service} estimate for {latest_month}")
        latest[service] = {"month": latest_month, "estimate": float(estimate)}

    homepage = {
        "status": "approved",
        "monthly": {
            "coverageStart": metrics["coverage"]["start_month"],
            "coverageEnd": latest_month,
            "sourceRevisionUtc": metrics["source_rows_updated_at_utc"],
            "sourceUrl": metrics["source_url"],
            "services": latest,
        },
        "alerts": {"state": "unavailable", "capturedAtUtc": None},
    }
    OUTPUT.write_text(json.dumps(homepage, indent=2) + "\n", encoding="utf-8")
    print(f"PASS: Home data for {latest_month}; four checked service estimates -> {OUTPUT}")


if __name__ == "__main__":
    main()
