"""Read publisher revisions for the six approved reliability source families."""

import argparse
import os

from src.transitiq.operations.audit_core import keys_under, read_json
from src.transitiq.operations.refresh_ridership import revision
from src.transitiq.s3_store import s3_client


SOURCES = {
    "lirr-otp": "6kq9-5ikh",
    "metro-north-otp": "83hw-i6xw",
    "metro-north-service": "sguy-yhj4",
    "sir-otp": "fccm-griq",
    "subway-customer-journey": "r7qk-6tcy",
    "subway-terminal-otp": "f6rf-2a3t",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")
    s3 = s3_client(args.profile, args.region)
    changed = []
    for family, source_id in SOURCES.items():
        # A complete Gold manifest identifies which Bronze run was approved.
        gold_keys = keys_under(s3, args.bucket, f"gold/reliability/{family}/",
                               "/manifest.json")
        approved = {read_json(s3, args.bucket, key)["bronze_run_id"] for key in gold_keys}
        if not approved:
            raise ValueError(f"No approved Gold version for {family}")
        bronze_keys = keys_under(s3, args.bucket,
                                 f"bronze/mta/reliability/{family}/source_id={source_id}/",
                                 "/manifest.json")
        baselines = [read_json(s3, args.bucket, key) for key in bronze_keys
                     if key.rsplit("/run_id=", 1)[-1].removesuffix("/manifest.json") in approved]
        if len(baselines) != len(approved):
            raise ValueError(f"{family}: Gold and Bronze versions do not match")
        saved = max(baselines, key=lambda item: item["run_id"])
        current = revision(source_id)
        status = "CHANGED" if current != saved["source_rows_updated_at_utc"] else "SAME"
        if status == "CHANGED":
            changed.append(family)
        print(f"{status}: {family}; saved {saved['source_rows_updated_at_utc']}; "
              f"publisher {current}; through {saved['requested_end_month']}")
    print(f"Publisher revisions changed for {len(changed)} of {len(SOURCES)} families: "
          f"{', '.join(changed) if changed else 'none'}")
    print("Read-only check; no S3 version or Athena table changed.")


if __name__ == "__main__":
    main()
