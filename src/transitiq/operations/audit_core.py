"""Read saved monthly, daily, fare, and reference approvals without changing S3."""

import argparse
import gzip
import hashlib
import json
import os

from src.transitiq.s3_store import read_bytes, s3_client


def keys_under(s3, bucket, prefix, suffix):
    """List completed objects for one small source family."""
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    return sorted(item["Key"] for page in pages for item in page.get("Contents", [])
                  if item["Key"].endswith(suffix))


def read_json(s3, bucket, key):
    return json.loads(read_bytes(s3, bucket, key))


def check_file(s3, bucket, key, expected_hash):
    body = read_bytes(s3, bucket, key)
    if hashlib.sha256(body).hexdigest() != expected_hash:
        raise ValueError(f"File differs from its approval: {key}")
    return body


def key_in_bucket(uri, bucket):
    prefix = f"s3://{bucket}/"
    if not uri.startswith(prefix):
        raise ValueError(f"File points outside TransitIQ bucket: {uri}")
    return uri[len(prefix):]


def audit_ridership(s3, bucket, family):
    """Check every complete Bronze run and its Silver, quality, and Gold version."""
    bronze_keys = keys_under(s3, bucket, f"bronze/mta/{family}/", "/manifest.json")
    gold_keys = keys_under(s3, bucket, f"gold/{family}/", "/manifest.json")
    if not bronze_keys or not gold_keys or len(bronze_keys) != len(gold_keys):
        raise ValueError(f"{family}: Bronze and Gold version counts differ")
    bronze_by_id = {}
    for key in bronze_keys:
        manifest = read_json(s3, bucket, key)
        run_id = manifest["run_id"]
        if manifest.get("status") != "passed" or f"/run_id={run_id}/" not in key:
            raise ValueError(f"{family}: invalid Bronze manifest: {key}")
        for page in manifest["pages"]:
            body = check_file(s3, bucket, key.rsplit("/", 1)[0] + "/" + page["file"],
                              page["sha256"])
            if len(body) != page["bytes"]:
                raise ValueError(f"{family}: Bronze page size changed: {key}")
        if run_id in bronze_by_id:
            raise ValueError(f"{family}: repeated Bronze run ID: {run_id}")
        bronze_by_id[run_id] = manifest
    gold_ids = set()
    for key in gold_keys:
        gold = read_json(s3, bucket, key)
        run_id = gold["bronze_run_id"]
        if (gold.get("status") != "passed" or f"/version={run_id}/" not in key
                or run_id not in bronze_by_id or run_id in gold_ids):
            raise ValueError(f"{family}: Gold version has no matching Bronze run: {key}")
        gold_ids.add(run_id)
        quality = read_json(s3, bucket, key_in_bucket(gold["quality_path"], bucket))
        if (quality.get("status") != "passed" or quality["bronze_run_id"] != run_id
                or quality["row_count"] != bronze_by_id[run_id]["row_count"]
                or quality["source_rows_updated_at_utc"] !=
                bronze_by_id[run_id]["source_rows_updated_at_utc"]):
            raise ValueError(f"{family}: quality does not approve Bronze: {run_id}")
        check_file(s3, bucket, key_in_bucket(gold["silver_path"], bucket),
                   quality["silver_sha256"])
        folder = key.rsplit("/", 1)[0]
        files = (gold["files"] if family == "daily-ridership" else
                 {gold["metrics_file"]: gold["metrics_sha256"]})
        for name, digest in files.items():
            check_file(s3, bucket, f"{folder}/{name}", digest)
        print(f"PASS: {family} {run_id}; {quality['row_count']:,} rows")
    if gold_ids != set(bronze_by_id):
        raise ValueError(f"{family}: a Bronze run has no Gold version")


def audit_fares(s3, bucket):
    """Check the five saved PDFs and both approved fare Parquet tables."""
    bronze_keys = keys_under(s3, bucket, "bronze/mta/fares/railroad-tables/", "/manifest.json")
    if len(bronze_keys) != 1:
        raise ValueError(f"Expected one fare PDF snapshot, found {len(bronze_keys)}")
    key = bronze_keys[0]
    bronze = read_json(s3, bucket, key)
    if bronze.get("status") != "passed" or len(bronze["documents"]) != bronze["document_count"]:
        raise ValueError("Fare PDF manifest is incomplete")
    for document in bronze["documents"]:
        body = check_file(s3, bucket, key.rsplit("/", 1)[0] + "/" + document["file"],
                          document["sha256"])
        if len(body) != document["bytes"]:
            raise ValueError(f"Fare PDF size changed: {document['file']}")
    for name in ("railroad-zone-prices", "railroad-intermediate-zone-prices"):
        prefix = f"quality/mta/fares/{name}/"
        reports = keys_under(s3, bucket, prefix, "/report.json")
        if not reports:
            raise ValueError(f"No approved {name} version")
        for report_key in reports:
            report = read_json(s3, bucket, report_key)
            version = report_key.split("/version=", 1)[1].split("/", 1)[0]
            if report.get("status") != "passed" or report["bronze_run_id"] != bronze["run_id"]:
                raise ValueError(f"{name}: quality does not match the fare PDFs")
            silver = f"silver/mta/fares/{name}/version={version}/records.parquet"
            check_file(s3, bucket, silver, report["silver_sha256"])
            print(f"PASS: {name} {version}; {report['row_count']:,} rows")
    drafts = keys_under(s3, bucket, "gold/fares/railroad-reviewed-pairs/", "/manifest.json")
    if len(drafts) != 1:
        raise ValueError(f"Expected one internal fare draft, found {len(drafts)}")
    draft = read_json(s3, bucket, drafts[0])
    quotes = json.loads(check_file(s3, bucket,
                                   drafts[0].rsplit("/", 1)[0] + "/" + draft["quotes_file"],
                                   draft["quotes_sha256"]))
    if (draft.get("status") != "review_required" or quotes.get("status") != "review_required"
            or len(quotes["quotes"]) != draft["quote_count"]
            or draft["fare_bronze_run_id"] != bronze["run_id"]):
        raise ValueError("Internal fare draft lost its review-required flag or source link")
    print(f"PASS: internal fare draft; {draft['quote_count']} reviewed pairs; publication blocked")


def audit_references(s3, bucket):
    """Check saved rail stations and all four network-reference tables."""
    reports = keys_under(s3, bucket, "quality/mta/references/rail-stations/", "/report.json")
    if len(reports) != 1:
        raise ValueError(f"Expected one rail-station approval, found {len(reports)}")
    report = read_json(s3, bucket, reports[0])
    run_id = report["bronze_run_id"]
    bronze_key = ("bronze/mta/references/rail-stations/source_id=wxmd-5cpm/"
                  f"run_id={run_id}/manifest.json")
    bronze = read_json(s3, bucket, bronze_key)
    if (report.get("status") != "passed" or bronze.get("status") != "passed"
            or report["row_count"] != bronze["row_count"]):
        raise ValueError("Rail-station approval does not match Bronze")
    check_file(s3, bucket, bronze_key.rsplit("/", 1)[0] + "/response.json",
               bronze["response_sha256"])
    check_file(s3, bucket,
               f"silver/mta/references/rail-stations/version={run_id}/records.parquet",
               report["silver_sha256"])
    print(f"PASS: rail-stations; {report['row_count']:,} rows")

    reports = keys_under(s3, bucket, "quality/mta/references/network/", "/report.json")
    if len(reports) != 1:
        raise ValueError(f"Expected one network-reference approval, found {len(reports)}")
    report = read_json(s3, bucket, reports[0])
    run_id = report["run_id"]
    if report.get("status") != "passed" or len(report["parquet_sha256"]) != 4:
        raise ValueError("Network-reference approval is incomplete")
    for name, digest in report["parquet_sha256"].items():
        bronze_keys = keys_under(s3, bucket, f"bronze/mta/references/{name}/",
                                 "/manifest.json") if name != "subway-complex-membership" else []
        if name != "subway-complex-membership":
            if len(bronze_keys) != 1:
                raise ValueError(f"{name}: expected one Bronze snapshot")
            bronze = read_json(s3, bucket, bronze_keys[0])
            body = check_file(s3, bucket,
                              bronze_keys[0].rsplit("/", 1)[0] + "/response.json.gz",
                              bronze["stored_sha256"])
            if (bronze.get("status") != "passed" or bronze["run_id"] != run_id
                    or bronze["row_count"] != report["table_rows"][name]
                    or hashlib.sha256(gzip.decompress(body)).hexdigest() !=
                    bronze["response_sha256"]):
                raise ValueError(f"{name}: Bronze and quality differ")
        check_file(s3, bucket,
                   f"silver/mta/references/{name}/version={run_id}/records.parquet", digest)
        print(f"PASS: {name}; {report['table_rows'][name]:,} rows")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Provide --bucket or TRANSITIQ_S3_BUCKET")
    s3 = s3_client(args.profile, args.region)
    for family in ("monthly-ridership", "daily-ridership"):
        audit_ridership(s3, args.bucket, family)
    audit_fares(s3, args.bucket)
    audit_references(s3, args.bucket)
    print("PASS: core historical families have matching saved approvals")


if __name__ == "__main__":
    main()
