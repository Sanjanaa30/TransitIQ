"""Join five reviewed station pairs to checked zone fares; flag unknown dates."""

import argparse
from collections import defaultdict
import hashlib
from io import BytesIO
import json
import os

import pyarrow.parquet as pq

from src.transitiq.s3_store import put_immutable, read_bytes, s3_client


PAIRS = (
    ("LIRR", "NYK", "BTA", "lirr_station_fares"),
    ("MNR", "0NY", "1WP", "mnr_hudson_harlem_terminal"),
    ("MNR", "0NY", "2SM", "mnr_new_haven_terminal"),
    ("MNR", "1WP", "1MK", "mnr_hudson_harlem_intermediate"),
    ("MNR", "2SM", "2SN", "mnr_new_haven_intermediate"),
)
REVIEWED_PRICES = {
    ("LIRR", "NYK", "BTA"): ("one_way_peak", "18.25"),
    ("MNR", "0NY", "1WP"): ("one_way_peak", "13.75"),
    ("MNR", "0NY", "2SM"): ("one_way_peak", "17.75"),
    ("MNR", "1WP", "1MK"): ("one_way", "6.50"),
    ("MNR", "2SM", "2SN"): ("one_way", "3.50"),
}
FARE_RUN = "20261202T143055Z-d6ca692d"
STATION_RUN = "20261202T151346Z-c6c55b65"


def checked_parquet(client, bucket: str, name: str, version: str) -> list[dict]:
    """Read one Silver table only if its stored bytes match its quality report."""
    key = f"silver/mta/{name}/version={version}/records.parquet"
    report_key = f"quality/mta/{name}/version={version}/report.json"
    report = json.loads(read_bytes(client, bucket, report_key))
    body = read_bytes(client, bucket, key)
    if report.get("status") != "passed" or hashlib.sha256(body).hexdigest() != report["silver_sha256"]:
        raise ValueError(f"Silver file lacks a matching quality approval: {key}")
    rows = pq.read_table(BytesIO(body)).to_pylist()
    if len(rows) != report["row_count"]:
        raise ValueError(f"Silver row count differs from report: {key}")
    return rows


def build_quotes(stations: list[dict], fares: list[dict]) -> dict:
    """Only quote named pairs whose code, branch, zone, and fare row are known."""
    by_station = {(row["railroad"], row["station_code"]): row for row in stations}
    prices = defaultdict(dict)
    for row in fares:
        key = row["fare_table"], row["origin_zone"], row["destination_zone"]
        if row["product"] in prices[key]:
            raise ValueError(f"Duplicate fare product for {key}")
        prices[key][row["product"]] = row

    quotes = []
    for railroad, origin_code, destination_code, table in PAIRS:
        origin = by_station[railroad, origin_code]
        destination = by_station[railroad, destination_code]
        if table.endswith("intermediate") and origin["branch"] != destination["branch"]:
            raise ValueError(f"Intermediate pair crosses branches: {origin_code}, {destination_code}")
        zone_pair = (table, origin["fare_zone"], destination["fare_zone"])
        products = prices.get(zone_pair)
        expected = {"monthly", "weekly", "one_way"} if table.endswith("intermediate") else {
            "monthly", "weekly", "one_way_peak", "one_way_off_peak"}
        if not products or set(products) != expected:
            raise ValueError(f"Missing fare products for {zone_pair}")
        product, reviewed_price = REVIEWED_PRICES[railroad, origin_code, destination_code]
        if str(products[product]["price_usd"]) != reviewed_price:
            raise ValueError(f"Reviewed station-pair price changed: {origin_code}, {destination_code}")
        source_urls = {row["source_url"] for row in products.values()}
        effective_dates = {row["effective_date"] for row in products.values()}
        if len(source_urls) != 1 or len(effective_dates) != 1:
            raise ValueError(f"Mixed fare sources or dates for {zone_pair}")
        effective_date = next(iter(effective_dates))
        quotes.append({
            "railroad": railroad,
            "origin": {"code": origin_code, "name": origin["station_name"],
                       "branch": origin["branch"], "zone": origin["fare_zone"]},
            "destination": {"code": destination_code, "name": destination["station_name"],
                            "branch": destination["branch"], "zone": destination["fare_zone"]},
            "fare_table": table,
            "adult_prices_usd": {name: str(products[name]["price_usd"])
                                 for name in sorted(products)},
            "effective_date": effective_date,
            "date_status": "printed_in_pdf" if effective_date else "unconfirmed",
            "source_url": next(iter(source_urls)),
            "ready_for_publication": effective_date is not None,
        })
    return {"status": "review_required" if any(not q["ready_for_publication"] for q in quotes) else "ready",
            "scope": "Five reviewed railroad station pairs; adult printed table prices only",
            "note": "Peak/off-peak are ticket products, not a determination that a selected train or travel time qualifies. Prices are not fare revenue or a ticket recommendation.",
            "fare_bronze_run_id": FARE_RUN,
            "station_reference_run_id": STATION_RUN,
            "quotes": quotes}


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    client = s3_client(args.profile, args.region)
    stations = checked_parquet(client, args.bucket, "references/rail-stations", STATION_RUN)
    terminal = checked_parquet(client, args.bucket, "fares/railroad-zone-prices", FARE_RUN + "-r2")
    intermediate = checked_parquet(client, args.bucket, "fares/railroad-intermediate-zone-prices", FARE_RUN)
    quotes = build_quotes(stations, terminal + intermediate)
    blocked = [q["fare_table"] for q in quotes["quotes"] if not q["ready_for_publication"]]
    print(f"PASS: {len(quotes['quotes'])} reviewed station pairs joined to checked zone prices")
    print(f"Publication status: {quotes['status']}; unconfirmed-date tables: {blocked}")
    if not args.publish:
        print("Preview only. Add --publish to save an internal Gold draft with the publication flag.")
        return
    prefix = (f"gold/fares/railroad-reviewed-pairs/fare_version={FARE_RUN}/"
              f"station_version={STATION_RUN}")
    body = json_bytes(quotes)
    manifest = {"status": quotes["status"], "quote_count": len(quotes["quotes"]),
                "ready_quote_count": len(quotes["quotes"]) - len(blocked),
                "quotes_file": "quotes.json", "quotes_sha256": hashlib.sha256(body).hexdigest(),
                "fare_bronze_run_id": FARE_RUN, "station_reference_run_id": STATION_RUN}
    put_immutable(client, args.bucket, f"{prefix}/quotes.json", body, "application/json")
    put_immutable(client, args.bucket, f"{prefix}/manifest.json", json_bytes(manifest),
                  "application/json")
    print(f"PASS: s3://{args.bucket}/{prefix}/manifest.json")


if __name__ == "__main__":
    main()
