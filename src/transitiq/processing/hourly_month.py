"""Turn one approved hourly Bronze month into Silver Parquet and Gold JSON."""

import argparse
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import os

from src.transitiq.ingestion.backfill_hourly_month import month_windows, window_root
from src.transitiq.ingestion.hourly_aggregates import MODES, check_summary, source_id_for
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client, split_s3_uri


SERVICE = {"subway": "subway", "staten_island_railway": "sir"}


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def saved_json(client, bucket: str, key: str, info: dict) -> object:
    """Read exactly the file named by a manifest and verify its saved bytes."""
    body = read_bytes(client, bucket, key)
    if (len(body) != info.get("bytes")
            or hashlib.sha256(body).hexdigest() != info.get("sha256")
            or info.get("http_status") != 200):
        raise ValueError(f"Bronze response differs from its manifest: {key}")
    return json.loads(body)


def find_month_manifest(client, bucket: str, month: str,
                        selected_set_id: str | None = None) -> tuple[str, dict]:
    """Select an approved Bronze set explicitly when a month has revisions."""
    windows = month_windows(month)
    source_id = source_id_for(*windows[0])
    root = f"bronze/mta/hourly-entries-aggregates/source_id={source_id}/month={month}/"
    listed = client.list_objects_v2(Bucket=bucket, Prefix=root + "bronze_set_id=", Delimiter="/")
    sets = listed.get("CommonPrefixes", [])
    if listed.get("IsTruncated") or not sets:
        raise ValueError(f"No unambiguous Bronze set for {month}")
    if selected_set_id:
        sets = [item for item in sets if item["Prefix"].rstrip("/").endswith(
            f"bronze_set_id={selected_set_id}")]
    if len(sets) != 1:
        raise ValueError(f"Select one of the {len(listed.get('CommonPrefixes', []))} "
                         f"Bronze sets for {month} with --bronze-set-id")
    prefix = sets[0]["Prefix"].rstrip("/")
    manifest = json.loads(read_bytes(client, bucket, prefix + "/manifest.json"))
    set_id = prefix.rsplit("bronze_set_id=", 1)[-1]
    expected_id = hashlib.sha256(json.dumps(manifest["windows"], sort_keys=True).encode()).hexdigest()[:16]
    if (manifest.get("status") != "passed" or manifest.get("source_id") != source_id
            or manifest.get("month") != month or set_id != expected_id
            or manifest.get("window_count") != len(windows)
            or len(manifest["windows"]) != len(windows)):
        raise ValueError("Month manifest has a mismatched scope or set ID")
    return set_id, manifest


def read_month(client, bucket: str, month: str, selected_set_id: str | None = None
               ) -> tuple[list[dict], list[dict], dict, str, int]:
    """Recheck saved windows, then combine fare groups across the month."""
    windows = month_windows(month)
    set_id, month_manifest = find_month_manifest(client, bucket, month, selected_set_id)
    source_id = month_manifest["source_id"]
    revision = month_manifest["source_rows_updated_at_utc"]
    hours = []
    fare_groups = defaultdict(lambda: [Decimal(0), Decimal(0), 0])
    seen_hours, observed_days = set(), set()
    month_rows, month_entries, negative_transfer_groups = 0, Decimal(0), 0
    for (first, end), window in zip(windows, month_manifest["windows"]):
        expected_root = window_root(source_id, first, end) + "/run_id="
        window_bucket, manifest_key = split_s3_uri(window["manifest_path"])
        if (window_bucket != bucket or not manifest_key.startswith(expected_root)
                or not manifest_key.endswith("/manifest.json")
                or window.get("start_date") != first.isoformat()
                or window.get("end_exclusive") != end.isoformat()):
            raise ValueError(f"Month points outside the expected window: {first}")
        manifest_body = read_bytes(client, bucket, manifest_key)
        if hashlib.sha256(manifest_body).hexdigest() != window.get("manifest_sha256"):
            raise ValueError(f"Window manifest changed: {first}")
        part = json.loads(manifest_body)
        if (part.get("status") != "passed" or part.get("source_id") != source_id
                or part.get("source_rows_updated_at_utc") != revision
                or part.get("start_date") != first.isoformat()
                or part.get("end_exclusive") != end.isoformat()
                or part.get("modes") != sorted(MODES)):
            raise ValueError(f"Window scope or source revision differs: {first}")
        run_prefix = manifest_key.removesuffix("/manifest.json")
        if part.get("run_id") != run_prefix.rsplit("run_id=", 1)[-1]:
            raise ValueError(f"Window run ID differs: {first}")
        summaries = {item["file"]: item for item in part.get("summaries", [])}
        if set(summaries) != {"complex_hour.json", "fare.json"}:
            raise ValueError(f"Window lacks one summary: {first}")
        expected = (int(part["source_rows"]), Decimal(part["entry_estimate"]))
        if expected != (window["source_rows"], Decimal(window["entry_estimate"])):
            raise ValueError(f"Month and window totals disagree: {first}")
        total_info = part["independent_total"]
        total = saved_json(client, bucket, run_prefix + "/source_total.json", total_info)
        if (total_info.get("file") != "source_total.json" or not isinstance(total, list)
                or len(total) != 1
                or (int(total[0]["source_rows"]), Decimal(total[0]["entry_estimate"])) != expected):
            raise ValueError(f"Independent source total differs: {first}")
        for name in ("complex_hour", "fare"):
            info = summaries[name + ".json"]
            raw = saved_json(client, bucket, run_prefix + "/" + info["file"], info)
            groups, source_rows, entries = check_summary(raw, name, first, end)
            if (groups != info.get("groups") or (source_rows, entries) != expected
                    or source_rows != info.get("source_rows")
                    or entries != Decimal(info.get("entry_estimate", "-1"))):
                raise ValueError(f"Saved {name} does not reconcile: {first}")
            if name == "fare":
                count = sum(Decimal(row["transfer_subset_estimate"]) < 0 for row in raw)
                if count != info.get("negative_transfer_groups", 0):
                    raise ValueError(f"Negative transfer count differs from manifest: {first}")
                negative_transfer_groups += count
            for row in raw:
                mode = row["transit_mode"]
                if name == "complex_hour":
                    local_hour = row["transit_timestamp"]
                    key = (mode, row["station_complex_id"], local_hour)
                    if key in seen_hours:
                        raise ValueError(f"Complex-hour repeated across windows: {key}")
                    seen_hours.add(key)
                    day = date.fromisoformat(local_hour[:10])
                    observed_days.add(day)
                    hours.append({
                        "year_month": month, "local_hour": local_hour,
                        "local_date": day, "hour_of_day": int(local_hour[11:13]),
                        "source_mode": mode, "service_id": SERVICE[mode],
                        "station_complex_id": row["station_complex_id"],
                        "entry_estimate": Decimal(row["entry_estimate"]),
                        "source_rows": int(row["source_rows"]), "source_id": source_id,
                        "bronze_set_id": set_id, "bronze_run_id": part["run_id"],
                        "bronze_sha256": info["sha256"], "source_revision_utc": revision,
                    })
                else:
                    key = (mode, row["station_complex_id"], row["payment_method"],
                           row["fare_class_category"])
                    group = fare_groups[key]
                    group[0] += Decimal(row["entry_estimate"])
                    group[1] += Decimal(row["transfer_subset_estimate"])
                    group[2] += int(row["source_rows"])
        month_rows += expected[0]
        month_entries += expected[1]
    expected_days = {windows[0][0] + timedelta(days=n)
                     for n in range((windows[-1][1] - windows[0][0]).days)}
    if observed_days != expected_days:
        raise ValueError(f"Measured date coverage differs: {sorted(expected_days - observed_days)}")
    fares = [{"year_month": month, "month_start": windows[0][0],
              "source_mode": key[0], "service_id": SERVICE[key[0]],
              "station_complex_id": key[1], "payment_method": key[2],
              "fare_class_category": key[3], "entry_estimate": values[0],
              "transfer_subset_estimate": values[1], "source_rows": values[2],
              "source_id": source_id, "bronze_set_id": set_id,
              "source_revision_utc": revision}
             for key, values in sorted(fare_groups.items())]
    for name, rows in (("complex-hour", hours), ("fare-month", fares)):
        if (sum(row["source_rows"] for row in rows) != month_rows
                or sum((row["entry_estimate"] for row in rows), Decimal(0)) != month_entries):
            raise ValueError(f"{name} does not reconcile to the month manifest")
    if month_rows != month_manifest["source_rows"] or month_entries != Decimal(month_manifest["entry_estimate"]):
        raise ValueError("Source totals differ from the month manifest")
    return hours, fares, month_manifest, set_id, negative_transfer_groups


def parquet_bytes(records: list[dict], kind: str) -> bytes:
    """Write exact decimals and local date labels to compressed Parquet."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    shared = [("year_month", pa.string())]
    if kind == "complex_hour":
        fields = shared + [
            ("local_hour", pa.string()), ("local_date", pa.date32()),
            ("hour_of_day", pa.int8()), ("source_mode", pa.string()),
            ("service_id", pa.string()), ("station_complex_id", pa.string()),
            ("entry_estimate", pa.decimal128(38, 18)), ("source_rows", pa.int64()),
            ("source_id", pa.string()), ("bronze_set_id", pa.string()),
            ("bronze_run_id", pa.string()), ("bronze_sha256", pa.string()),
            ("source_revision_utc", pa.string()),
        ]
    else:
        fields = shared + [
            ("month_start", pa.date32()), ("source_mode", pa.string()),
            ("service_id", pa.string()), ("station_complex_id", pa.string()),
            ("payment_method", pa.string()), ("fare_class_category", pa.string()),
            ("entry_estimate", pa.decimal128(38, 18)),
            ("transfer_subset_estimate", pa.decimal128(38, 18)),
            ("source_rows", pa.int64()), ("source_id", pa.string()),
            ("bronze_set_id", pa.string()), ("source_revision_utc", pa.string()),
        ]
    buffer = BytesIO()
    pq.write_table(pa.Table.from_pylist(records, schema=pa.schema(fields)), buffer,
                   compression="snappy")
    return buffer.getvalue()


def gold_metrics(hours: list[dict], fares: list[dict], manifest: dict, set_id: str) -> dict:
    """Prepare small monthly measures without adding the two summary views."""
    service = defaultdict(lambda: [Decimal(0), 0, 0])
    complexes = defaultdict(lambda: [Decimal(0), 0, None])
    profiles = defaultdict(lambda: [Decimal(0), 0])
    payments = defaultdict(lambda: [Decimal(0), 0])
    categories = defaultdict(lambda: [Decimal(0), 0])
    for row in hours:
        mode, station, hour, value = (row["service_id"], row["station_complex_id"],
                                      row["local_hour"], row["entry_estimate"])
        s = service[mode]
        s[0] += value
        s[1] += row["source_rows"]
        s[2] += 1
        c = complexes[(mode, station)]
        c[0] += value
        c[1] += 1
        if c[2] is None or value > c[2][1] or (value == c[2][1] and hour < c[2][0]):
            c[2] = (hour, value)
        p = profiles[(mode, station, row["hour_of_day"])]
        p[0] += value
        p[1] += 1
    for row in fares:
        for groups, key in ((payments, (row["service_id"], row["payment_method"])),
                            (categories, (row["service_id"], row["fare_class_category"]))):
            groups[key][0] += row["entry_estimate"]
            groups[key][1] += row["source_rows"]
    if {mode for mode, _ in payments} != set(service) or {mode for mode, _ in categories} != set(service):
        raise ValueError("The two summary views cover different services")
    for mode in service:
        if (sum((v[0] for (m, _), v in payments.items() if m == mode), Decimal(0)) != service[mode][0]
                or sum((v[0] for (m, _), v in categories.items() if m == mode), Decimal(0)) != service[mode][0]
                or sum(v[1] for (m, _), v in payments.items() if m == mode) != service[mode][1]
                or sum(v[1] for (m, _), v in categories.items() if m == mode) != service[mode][1]):
            raise ValueError(f"Gold fare categories do not match complex-hour entries for {mode}")
    return {
        "source_id": manifest["source_id"], "month": manifest["month"],
        "bronze_set_id": set_id, "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "measure": "estimated fare entries", "scope": "measured Subway and SIR fare-control locations",
        "note": "Complex-hour and fare views summarize the same entries; never add them together.",
        "service_totals": [{"service_id": mode, "entry_estimate": str(v[0]),
                            "source_rows": v[1], "observed_complex_hours": v[2]}
                           for mode, v in sorted(service.items())],
        "complex_totals": [{"service_id": mode, "station_complex_id": station,
                            "entry_estimate": str(v[0]), "observed_hours": v[1],
                            "busiest_local_hour": v[2][0], "busiest_hour_estimate": str(v[2][1])}
                           for (mode, station), v in sorted(complexes.items())],
        "hour_of_day_profile": [{"service_id": mode, "station_complex_id": station,
                                 "hour_of_day": hour, "entry_estimate": str(v[0]),
                                 "observed_hours": v[1]}
                                for (mode, station, hour), v in sorted(profiles.items())],
        "payment_mix": [{"service_id": mode, "payment_method": payment,
                         "entry_estimate": str(v[0]), "source_rows": v[1]}
                        for (mode, payment), v in sorted(payments.items())],
        "fare_categories": [{"service_id": mode, "fare_class_category": category,
                             "entry_estimate": str(v[0]), "source_rows": v[1]}
                            for (mode, category), v in sorted(categories.items())],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True, help="Approved month, YYYY-MM")
    parser.add_argument("--bronze-set-id", help="Required when a month has more than one saved version")
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true", help="Save checked Silver and Gold objects")
    args = parser.parse_args()
    if not args.bucket:
        parser.error("Set TRANSITIQ_S3_BUCKET or pass --bucket")
    client = s3_client(args.profile, args.region)
    hours, fares, manifest, set_id, negative_transfer_groups = read_month(
        client, args.bucket, args.month, args.bronze_set_id)
    hour_parquet = parquet_bytes(hours, "complex_hour")
    fare_parquet = parquet_bytes(fares, "fare_month")
    gold = gold_metrics(hours, fares, manifest, set_id)
    source_id = manifest["source_id"]
    base = f"source_id={source_id}/month={args.month}/bronze_set_id={set_id}"
    hour_key = f"silver/mta/hourly-entries/complex-hour/{base}/records.parquet"
    fare_key = f"silver/mta/hourly-entries/fare-month/{base}/records.parquet"
    quality_key = f"quality/mta/hourly-entries/{base}/report.json"
    gold_prefix = f"gold/hourly-entries/{base}"
    quality = {
        "status": "passed", "source_id": source_id, "month": args.month,
        "bronze_set_id": set_id, "source_rows_updated_at_utc": manifest["source_rows_updated_at_utc"],
        "source_rows": manifest["source_rows"], "entry_estimate": manifest["entry_estimate"],
        "complex_hour_rows": len(hours), "fare_month_rows": len(fares),
        "negative_transfer_groups": negative_transfer_groups,
        "transfer_note": "Negative source transfer adjustments are retained; Gold uses entry estimates.",
        "complex_hour_sha256": hashlib.sha256(hour_parquet).hexdigest(),
        "fare_month_sha256": hashlib.sha256(fare_parquet).hexdigest(),
        "coverage": {"start_date": month_windows(args.month)[0][0].isoformat(),
                     "end_exclusive": month_windows(args.month)[-1][1].isoformat()},
    }
    metrics_body = json_bytes(gold)
    gold_manifest = {
        "status": "passed", "source_id": source_id, "month": args.month,
        "bronze_set_id": set_id,
        "complex_hour_path": f"s3://{args.bucket}/{hour_key}",
        "fare_month_path": f"s3://{args.bucket}/{fare_key}",
        "quality_path": f"s3://{args.bucket}/{quality_key}",
        "metrics_file": "metrics.json", "metrics_sha256": hashlib.sha256(metrics_body).hexdigest(),
    }
    print(f"PASS: {args.month}; {len(hours):,} complex-hour rows; {len(fares):,} monthly fare groups")
    print(f"Each Silver view represents {manifest['source_rows']:,} source rows and "
          f"{manifest['entry_estimate']} estimated entries")
    if negative_transfer_groups:
        print(f"Source warning: {negative_transfer_groups} fare groups have negative transfer adjustments")
    print(f"Parquet data bytes: {len(hour_parquet) + len(fare_parquet):,}")
    if not args.publish:
        print("Checked only. Add --publish to save Silver, quality, and Gold.")
        return
    put_immutable(client, args.bucket, hour_key, hour_parquet, "application/octet-stream")
    put_immutable(client, args.bucket, fare_key, fare_parquet, "application/octet-stream")
    put_immutable(client, args.bucket, quality_key, json_bytes(quality), "application/json")
    put_immutable(client, args.bucket, f"{gold_prefix}/metrics.json", metrics_body, "application/json")
    put_immutable(client, args.bucket, f"{gold_prefix}/manifest.json", json_bytes(gold_manifest), "application/json")
    print(f"PASS: complete Silver and Gold month at s3://{args.bucket}/{gold_prefix}/manifest.json")


if __name__ == "__main__":
    main()
