"""Register checked railroad fares and stations in Athena; verify five SQL joins."""

import argparse
from decimal import Decimal
import hashlib
import json
import os

import boto3

from src.transitiq.athena_store import run_query
from src.transitiq.processing.railroad_fare_quotes import FARE_RUN, STATION_RUN, PAIRS
from src.transitiq.s3_store import read_bytes


FARE_COLUMNS = """
    railroad string, fare_table string, origin_zone int, destination_zone int,
    product string, price_usd decimal(10,2), effective_date string,
    source_url string, source_pdf_sha256 string, bronze_run_id string,
    retrieved_at_utc string"""
STATION_COLUMNS = """
    railroad string, station_code string, station_name string, branch string,
    fare_zone int, latitude double, longitude double"""
TABLES = (
    ("railroad_fares_terminal", "fares/railroad-zone-prices", FARE_RUN + "-r2", FARE_COLUMNS),
    ("railroad_fares_intermediate", "fares/railroad-intermediate-zone-prices", FARE_RUN,
     FARE_COLUMNS),
    ("rail_stations", "references/rail-stations", STATION_RUN, STATION_COLUMNS),
)


def result_rows(client, execution: dict) -> list[list[str]]:
    response = client.get_query_results(QueryExecutionId=execution["QueryExecutionId"])
    if response.get("NextToken"):
        raise ValueError("Athena fare result unexpectedly needs another page")
    return [[cell.get("VarCharValue", "") for cell in row["Data"]]
            for row in response["ResultSet"]["Rows"][1:]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue, athena = (session.client(name) for name in ("s3", "glue", "athena"))
    results = f"s3://{args.bucket}/athena-results/railroad-fares/"
    run_query(athena, "CREATE DATABASE IF NOT EXISTS transitiq_dev", results)

    for table, family, version, columns in TABLES:
        folder = f"s3://{args.bucket}/silver/mta/{family}/version={version}/"
        report = json.loads(read_bytes(s3, args.bucket,
                                      f"quality/mta/{family}/version={version}/report.json"))
        body = read_bytes(s3, args.bucket,
                          f"silver/mta/{family}/version={version}/records.parquet")
        if report.get("status") != "passed" or hashlib.sha256(body).hexdigest() != report["silver_sha256"]:
            raise ValueError(f"Silver file lacks matching approval: {table}")
        run_query(athena, f"""CREATE EXTERNAL TABLE IF NOT EXISTS transitiq_dev.{table}
            ({columns}) STORED AS PARQUET LOCATION '{folder}'""", results)
        registered = glue.get_table(DatabaseName="transitiq_dev", Name=table)["Table"]
        if registered["StorageDescriptor"]["Location"].rstrip("/") != folder.rstrip("/"):
            raise ValueError(f"Athena table points to another version: {table}")

    gold_prefix = (f"gold/fares/railroad-reviewed-pairs/fare_version={FARE_RUN}/"
                   f"station_version={STATION_RUN}")
    manifest = json.loads(read_bytes(s3, args.bucket, gold_prefix + "/manifest.json"))
    gold_body = read_bytes(s3, args.bucket, gold_prefix + "/quotes.json")
    gold = json.loads(gold_body)
    if (manifest.get("status") != "review_required" or gold.get("status") != "review_required"
            or manifest.get("quote_count") != len(PAIRS)
            or hashlib.sha256(gold_body).hexdigest() != manifest.get("quotes_sha256")):
        raise ValueError("Gold draft does not match its manifest")
    expected = {(quote["railroad"], quote["origin"]["code"],
                 quote["destination"]["code"], product, Decimal(price))
                for quote in gold["quotes"]
                for product, price in quote["adult_prices_usd"].items()}
    pair_values = ", ".join("('" + "', '".join(pair) + "')" for pair in PAIRS)
    sql = f"""
        WITH pairs (railroad, origin_code, destination_code, fare_table) AS (
            VALUES {pair_values}
        ), fares AS (
            SELECT * FROM transitiq_dev.railroad_fares_terminal
            UNION ALL
            SELECT * FROM transitiq_dev.railroad_fares_intermediate
        )
        SELECT p.railroad, p.origin_code, p.destination_code,
               f.product, f.price_usd
        FROM pairs p
        JOIN transitiq_dev.rail_stations origin
          ON origin.railroad = p.railroad AND origin.station_code = p.origin_code
        JOIN transitiq_dev.rail_stations destination
          ON destination.railroad = p.railroad
         AND destination.station_code = p.destination_code
        JOIN fares f ON f.fare_table = p.fare_table
         AND f.railroad = CASE WHEN p.railroad = 'MNR' THEN 'Metro-North' ELSE p.railroad END
         AND f.origin_zone = origin.fare_zone
         AND f.destination_zone = destination.fare_zone
    """
    execution = run_query(athena, sql, results)
    rows = result_rows(athena, execution)
    actual = {(railroad, origin, destination, product, Decimal(price))
              for railroad, origin, destination, product, price in rows}
    if actual != expected or len(rows) != len(expected):
        raise ValueError(f"Athena fare joins differ from Gold: {len(rows)} SQL rows")
    print(f"PASS: Athena joins {len(PAIRS)} checked station pairs to {len(rows)} adult fare prices")
    print(f"Gold publication status: {gold['status']}")
    print(f"Data scanned: {execution['Statistics'].get('DataScannedInBytes', 0):,} bytes")


if __name__ == "__main__":
    main()
