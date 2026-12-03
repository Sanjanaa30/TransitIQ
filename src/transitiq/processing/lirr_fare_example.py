"""Publish one checked LIRR fare-table example for the first dashboard."""

import argparse
import hashlib
import json
import os

from src.transitiq.processing.railroad_fare_quotes import (
    FARE_RUN, STATION_RUN, checked_parquet,
)
from src.transitiq.s3_store import put_immutable, read_bytes, s3_client


SOURCE_URL = "https://www.mta.info/document/194866"
PRODUCTS = {"one_way_peak": "18.25", "one_way_off_peak": "13.50"}


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def build_example(stations, fares):
    """Match the reviewed station codes to the official zone-pair prices."""
    selected = [row for row in stations if row["railroad"] == "LIRR"
                and row["station_code"] in {"NYK", "BTA"}]
    if len(selected) != 2 or {row["station_code"] for row in selected} != {"NYK", "BTA"}:
        raise ValueError("The reviewed LIRR stations are missing or repeated")
    by_code = {row["station_code"]: row for row in selected}
    origin, destination = by_code["NYK"], by_code["BTA"]
    if (origin["fare_zone"], destination["fare_zone"]) != (1, 9):
        raise ValueError("Penn Station or Babylon has an unexpected fare zone")

    prices = [row for row in fares if row["railroad"] == "LIRR"
              and row["fare_table"] == "lirr_station_fares"
              and row["origin_zone"] == 1 and row["destination_zone"] == 9
              and row["product"] in PRODUCTS]
    if len(prices) != 2 or {row["product"] for row in prices} != set(PRODUCTS):
        raise ValueError("The LIRR peak and off-peak price rows are missing or repeated")
    for row in prices:
        if (str(row["price_usd"]) != PRODUCTS[row["product"]]
                or row["effective_date"] != "2026-01-04"
                or row["source_url"] != SOURCE_URL
                or row["bronze_run_id"] != FARE_RUN):
            raise ValueError("A reviewed LIRR price, date, or source differs")
    if len({row["source_pdf_sha256"] for row in prices}) != 1:
        raise ValueError("The two fare rows came from different PDF files")

    return {
        "status": "passed",
        "scope": "One LIRR station pair; adult one-way published fare-table prices",
        "origin": {"station_code": "NYK", "station_name": origin["station_name"],
                   "fare_zone": origin["fare_zone"]},
        "destination": {"station_code": "BTA", "station_name": destination["station_name"],
                        "fare_zone": destination["fare_zone"]},
        "prices_usd": {"peak": PRODUCTS["one_way_peak"],
                       "off_peak": PRODUCTS["one_way_off_peak"]},
        "effective_date_printed_in_pdf": "2026-01-04",
        "source_url": SOURCE_URL,
        "source_pdf_sha256": prices[0]["source_pdf_sha256"],
        "fare_bronze_run_id": FARE_RUN,
        "station_reference_run_id": STATION_RUN,
        "display_note": ("These are adult one-way prices printed in the MTA fare table. "
                         "The selected train determines peak or off-peak eligibility; "
                         "check MTA TrainTime for the actual trip and ticket options."),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()

    s3 = s3_client(args.profile, args.region)
    stations = checked_parquet(s3, args.bucket, "references/rail-stations", STATION_RUN)
    fares = checked_parquet(s3, args.bucket, "fares/railroad-zone-prices", FARE_RUN + "-r2")
    example = build_example(stations, fares)
    print(f"PASS: {example['origin']['station_name']} to "
          f"{example['destination']['station_name']}; "
          f"adult one-way table prices: peak ${PRODUCTS['one_way_peak']}, "
          f"off-peak ${PRODUCTS['one_way_off_peak']}")
    if not args.publish:
        print("Checked only. Add --publish to save the limited Gold example.")
        return

    prefix = (f"gold/fares/lirr-table-example/fare_version={FARE_RUN}-r2/"
              f"station_version={STATION_RUN}")
    body = json_bytes(example)
    manifest = {"status": "passed", "scope": "one_lirr_adult_one_way_example",
                "data_file": "example.json", "data_sha256": hashlib.sha256(body).hexdigest(),
                "fare_bronze_run_id": FARE_RUN, "station_reference_run_id": STATION_RUN}
    put_immutable(s3, args.bucket, f"{prefix}/example.json", body, "application/json")
    put_immutable(s3, args.bucket, f"{prefix}/manifest.json", json_bytes(manifest),
                  "application/json")
    if hashlib.sha256(read_bytes(s3, args.bucket, f"{prefix}/example.json")).hexdigest() != manifest[
            "data_sha256"]:
        raise ValueError("Saved Gold example differs from its manifest")
    print(f"PASS: complete limited Gold example at s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
