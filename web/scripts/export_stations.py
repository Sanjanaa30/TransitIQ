"""Save a small, checked Subway and SIR station map from MTA Open Data."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.request import urlopen


SOURCE = "https://data.ny.gov/resource/5f5g-n3cz.json?$limit=500"
OUTPUT = Path("web/public/data/stations.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-file", type=Path, help="Use an already downloaded MTA response")
    args = parser.parse_args()

    body = args.source_file.read_bytes() if args.source_file else urlopen(SOURCE, timeout=30).read()
    rows = json.loads(body)
    if not isinstance(rows, list) or len(rows) < 400:
        raise ValueError("Station response is missing or unexpectedly short")

    stations = []
    seen = set()
    for row in rows:
        station_id = int(row["complex_id"])
        lat, lon = float(row["latitude"]), float(row["longitude"])
        if station_id in seen or not (40.4 < lat < 41 and -74.3 < lon < -73.6):
            raise ValueError(f"Duplicate or invalid location: {station_id}")
        seen.add(station_id)
        stations.append({
            "id": station_id,
            "name": row["stop_name"],
            "borough": row["borough"],
            "routes": row["daytime_routes"],
            "lat": lat,
            "lon": lon,
        })

    output = {
        "sourceUrl": "https://data.ny.gov/d/5f5g-n3cz",
        "checkedAtUtc": datetime.now(timezone.utc).isoformat(),
        "stationCount": len(stations),
        "stations": sorted(stations, key=lambda station: station["id"]),
    }
    OUTPUT.write_text(json.dumps(output, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"PASS: {len(stations)} Subway and SIR complexes -> {OUTPUT}")


if __name__ == "__main__":
    main()
