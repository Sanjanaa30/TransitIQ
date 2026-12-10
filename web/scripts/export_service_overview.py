"""Export checked reliability Gold metrics for the Service overview page.

AWS is read-only. Run from the repository root with the transitiq profile.
"""

import argparse
import hashlib
import json
from pathlib import Path

from src.transitiq.s3_store import read_bytes, s3_client, split_s3_uri


FAMILIES = {
    "Subway": ("subway-terminal-otp", "monthly_by_line"),
    "SIR": ("sir-otp", "monthly_by_time_group"),
    "LIRR": ("lirr-otp", "monthly_by_branch"),
    "MNR": ("metro-north-otp", "territory_monthly"),
}
EXTRAS = {
    "subwayJourney": ("subway-customer-journey", "monthly_by_line_period"),
    "metroNorthService": ("metro-north-service", "monthly_by_territory"),
}
OUTPUT = Path("web/public/data/service-overview.json")


def checked_family(s3, bucket, family, row_key):
    base = f"gold/reliability/{family}/"
    versions = sorted({item["Prefix"].removeprefix(base).removesuffix("/")
                       for page in s3.get_paginator("list_objects_v2").paginate(
                           Bucket=bucket, Prefix=base, Delimiter="/")
                       for item in page.get("CommonPrefixes", [])
                       if item["Prefix"].removeprefix(base).startswith("version=")})
    if not versions:
        raise ValueError(f"No Gold version found for {family}")
    for version in reversed(versions):
        prefix = base + version
        manifest = json.loads(read_bytes(s3, bucket, prefix + "/manifest.json"))
        if manifest.get("status") != "passed" or manifest.get("metrics_file") != "metrics.json":
            continue
        body = read_bytes(s3, bucket, prefix + "/metrics.json")
        if hashlib.sha256(body).hexdigest() != manifest.get("metrics_sha256"):
            raise ValueError(f"Gold hash mismatch: {family}")
        metrics = json.loads(body)
        rows = metrics[row_key]
        expected_rows = (manifest.get("territory_rows") if family == "metro-north-otp"
                         else manifest.get("monthly_rows"))
        if len(rows) != expected_rows:
            raise ValueError(f"Gold row count mismatch: {family}")
        quality_bucket, quality_key = split_s3_uri(manifest["quality_path"])
        quality = json.loads(read_bytes(s3, quality_bucket, quality_key))
        if (quality.get("status") != "passed" or
                quality.get("bronze_run_id") != manifest.get("bronze_run_id") or
                quality.get("row_count") != manifest.get("monthly_rows")):
            raise ValueError(f"Quality report mismatch: {family}")
        return {"sourceUrl": metrics["source_url"], "coverage": metrics["coverage"],
                "revisionUtc": metrics["source_rows_updated_at_utc"],
                "version": version.removeprefix("version="), "measure": metrics.get("measure"),
                "note": metrics["note"], "rows": rows}
    raise ValueError(f"No approved Gold version found for {family}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    s3 = s3_client(args.profile, args.region)
    families = {service: checked_family(s3, args.bucket, family, row_key)
                for service, (family, row_key) in FAMILIES.items()}
    extras = {name: checked_family(s3, args.bucket, family, row_key)
              for name, (family, row_key) in EXTRAS.items()}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps({"status": "approved", "families": families, "extras": extras},
                                 separators=(",", ":")) + "\n", encoding="utf-8")
    for service, family in families.items():
        print(f"PASS: {service}: {len(family['rows'])} rows, through {family['coverage']['last_month']}")
    for name, extra in extras.items():
        print(f"PASS: {name}: {len(extra['rows'])} rows, through {extra['coverage']['last_month']}")
    print(f"PASS: {OUTPUT}")


if __name__ == "__main__":
    main()
