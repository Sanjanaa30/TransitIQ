"""Check every website station against both MTA station reference datasets."""

import json
from collections import defaultdict
from pathlib import Path
from urllib.request import urlopen


COMPLEX_SOURCE = "https://data.ny.gov/resource/5f5g-n3cz.json?%24limit=1000"
STATION_SOURCE = "https://data.ny.gov/resource/39hk-dx4f.json?%24limit=1000"
CATALOG = Path("web/public/data/stations.json")


def fetch(url: str) -> list[dict]:
    with urlopen(url, timeout=30) as response:
        rows = json.load(response)
    if not isinstance(rows, list) or len(rows) < 400:
        raise ValueError(f"Unexpectedly short MTA response: {url}")
    return rows


def routes(value: str) -> set[str]:
    return set(value.split())


def main() -> None:
    saved = json.loads(CATALOG.read_text(encoding="utf-8"))
    local = saved["stations"]
    complexes = fetch(COMPLEX_SOURCE)
    stations = fetch(STATION_SOURCE)
    errors = []

    if saved["stationCount"] != len(local) or len(local) != len(complexes):
        errors.append(f"Row count: local {len(local)}, complex source {len(complexes)}")
    local_by_id = {row["id"]: row for row in local}
    complex_by_id = {int(row["complex_id"]): row for row in complexes}
    if len(local_by_id) != len(local) or len(complex_by_id) != len(complexes):
        errors.append("Duplicate complex ID")
    if local_by_id.keys() != complex_by_id.keys():
        errors.append(f"Complex IDs differ: local only {sorted(local_by_id.keys() - complex_by_id.keys())}; MTA only {sorted(complex_by_id.keys() - local_by_id.keys())}")

    station_routes = defaultdict(set)
    for row in stations:
        station_routes[int(row["complex_id"])].update(routes(row["daytime_routes"]))

    for complex_id in sorted(local_by_id.keys() & complex_by_id.keys()):
        row = local_by_id[complex_id]
        source = complex_by_id[complex_id]
        for local_field, source_field in (("name", "stop_name"), ("borough", "borough")):
            if row[local_field] != source[source_field]:
                errors.append(f"{complex_id}: {local_field} differs from MTA complex source")
        if routes(row["routes"]) != routes(source["daytime_routes"]):
            errors.append(f"{complex_id}: route set differs from MTA complex source: {row['routes']} / {source['daytime_routes']}")
        if routes(row["routes"]) != station_routes[complex_id]:
            errors.append(f"{complex_id}: route set differs from MTA constituent stations: {row['routes']} / {' '.join(sorted(station_routes[complex_id]))}")
        if not routes(row["routes"]):
            errors.append(f"{complex_id}: no listed weekday daytime routes")
        for local_field, source_field in (("lat", "latitude"), ("lon", "longitude")):
            if abs(row[local_field] - float(source[source_field])) > 0.000001:
                errors.append(f"{complex_id}: {local_field} differs from MTA complex source")
    if station_routes.keys() != local_by_id.keys():
        errors.append("MTA constituent station coverage differs from the website catalog")

    if errors:
        raise ValueError("Station audit failed:\n" + "\n".join(errors[:30]))
    same_name = defaultdict(list)
    for row in local:
        same_name[(row["borough"], row["name"])].append(row["id"])
    ambiguous = {key: ids for key, ids in same_name.items() if len(ids) > 1}
    print(f"PASS: all {len(local)} website complexes match MTA complex records")
    print(f"PASS: routes match the {len(stations)} MTA constituent station records")
    print(f"Same-name groups within a borough: {len(ambiguous)}; distinct IDs remain separate")
    for complex_id in (316, 162):
        row = local_by_id[complex_id]
        print(f"50 St #{complex_id}: {row['routes']} at {row['lat']}, {row['lon']}")


if __name__ == "__main__":
    main()
