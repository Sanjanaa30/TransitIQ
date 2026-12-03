"""Save checked Subway customer journey metrics to S3 Bronze."""

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from urllib.parse import urlencode
from uuid import uuid4

from src.transitiq.ingestion.subway_otp import fetch, next_month
from src.transitiq.s3_store import put_immutable, s3_client


SOURCE_ID = "r7qk-6tcy"
SOURCE_URL = f"https://data.ny.gov/resource/{SOURCE_ID}.json"
METADATA_URL = f"https://data.ny.gov/api/views/{SOURCE_ID}.json"
LIMIT = 5000
FIELDS = ("month", "division", "line", "period", "num_passengers",
          "additional_platform_time", "additional_train_time", "total_apt",
          "total_att", "over_five_mins", "over_five_mins_perc",
          "customer_journey_time")
TOLERANCE = Decimal("0.000000001")


def source_revision() -> str:
    stamp = json.loads(fetch(METADATA_URL)).get("rowsUpdatedAt")
    if type(stamp) is not int:
        raise ValueError("Publisher revision is unavailable")
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def checked_rows(rows: object, first: str, last: str) -> dict:
    """Check source grain, nonempty coverage, and published share identities."""
    if not isinstance(rows, list) or not rows or len(rows) >= LIMIT:
        raise ValueError("Expected a nonempty, bounded list of journey rows")
    seen, months, lines = set(), set(), set()
    negative_time_rows = 0
    for row in rows:
        if not isinstance(row, dict) or not set(FIELDS).issubset(row):
            raise ValueError("Journey row is missing a required field")
        month = row["month"][:10]
        if date.fromisoformat(month).day != 1 or not first <= month[:7] <= last:
            raise ValueError(f"Invalid journey month: {month}")
        key = (month, row["division"], row["line"], row["period"])
        if (not row["division"] or not row["line"]
                or row["period"] not in {"peak", "offpeak"} or key in seen):
            raise ValueError(f"Missing or repeated journey key: {key}")
        seen.add(key)
        months.add(month[:7])
        lines.add((row["division"], row["line"]))
        try:
            values = {field: Decimal(row[field]) for field in FIELDS[4:]}
        except (TypeError, InvalidOperation) as error:
            raise ValueError(f"Invalid journey number: {key}") from error
        if any(not value.is_finite() for value in values.values()):
            raise ValueError(f"Nonfinite journey number: {key}")
        if (values["num_passengers"] <= 0 or values["over_five_mins"] < 0
                or values["over_five_mins"] > values["num_passengers"]
                or not 0 <= values["over_five_mins_perc"] <= 1
                or not 0 <= values["customer_journey_time"] <= 1):
            raise ValueError(f"Out-of-range journey count or share: {key}")
        if (abs(values["customer_journey_time"] + values["over_five_mins_perc"] - 1)
                > TOLERANCE or
                abs(values["over_five_mins"] / values["num_passengers"]
                    - values["over_five_mins_perc"]) > TOLERANCE):
            raise ValueError(f"Published journey shares do not reconcile: {key}")
        if (values["additional_platform_time"] < 0
                or values["additional_train_time"] < 0):
            negative_time_rows += 1
    expected_months = set()
    month = first
    while month <= last:
        expected_months.add(month)
        month = next_month(month)
    if months != expected_months:
        raise ValueError("One or more requested journey months are missing")
    return {"row_count": len(rows), "observed_months": len(months),
            "first_observed_month": min(months), "last_observed_month": max(months),
            "distinct_division_lines": len(lines),
            "negative_additional_time_rows": negative_time_rows}


def collect(first: str, last: str) -> tuple[bytes, dict]:
    """Fetch the full history and confirm its revision and API row count."""
    if date.fromisoformat(first + "-01") < date(2019, 1, 1) or first > last:
        raise ValueError("Choose an ordered month range starting in 2019")
    end = next_month(last)
    where = f"month >= '{first}-01T00:00:00' AND month < '{end}-01T00:00:00'"
    query = urlencode({"$where": where,
                       "$order": "month ASC,division ASC,line ASC,period ASC",
                       "$limit": LIMIT})
    request_url = f"{SOURCE_URL}?{query}"
    before = source_revision()
    body = fetch(request_url)
    report = checked_rows(json.loads(body), first, last)
    count_url = f"{SOURCE_URL}?{urlencode({'$select': 'count(*) as rows', '$where': where})}"
    total = json.loads(fetch(count_url))
    after = source_revision()
    if before != after or len(total) != 1 or int(total[0]["rows"]) != report["row_count"]:
        raise ValueError("Publisher changed or source response is incomplete")
    return body, {"status": "passed", "source_id": SOURCE_ID, "source_url": SOURCE_URL,
                  "request_url": request_url, "requested_start_month": first,
                  "requested_end_month": last, "source_rows_updated_at_utc": after,
                  "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                  "response_file": "response.json", "response_bytes": len(body),
                  "response_sha256": hashlib.sha256(body).hexdigest(), **report}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-month", required=True)
    parser.add_argument("--end-month", required=True)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    body, manifest = collect(args.start_month, args.end_month)
    print(f"PASS: {manifest['row_count']:,} journey rows across "
          f"{manifest['observed_months']} months and "
          f"{manifest['distinct_division_lines']} division/line pairs")
    print(f"Rows with negative published additional time: "
          f"{manifest['negative_additional_time_rows']}")
    if not args.upload:
        print("Preview only; add --upload to save Bronze.")
        return
    if not args.bucket:
        parser.error("Pass --bucket before --upload")
    client = s3_client(args.profile, args.region)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = (f"bronze/mta/reliability/subway-customer-journey/source_id={SOURCE_ID}/"
              f"period={args.start_month}_to_{args.end_month}/run_id={run_id}")
    put_immutable(client, args.bucket, prefix + "/response.json", body, "application/json")
    manifest["run_id"] = run_id
    manifest_body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    put_immutable(client, args.bucket, prefix + "/manifest.json", manifest_body,
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
