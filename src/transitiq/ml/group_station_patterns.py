"""Explore Subway complexes with similar weekday and weekend entry patterns.

Only complete observed days contribute to a station's normalized hourly shape.
This is a local clustering review, not a published station grade.
"""

import argparse
from collections import defaultdict
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path

import boto3
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score

from src.transitiq.ml.backtest_hourly_baseline import validated_local_hours
from src.transitiq.ml.inspect_hourly_coverage import months_between
from src.transitiq.ml.screen_all_stations import read_month


def empty_profile():
    """Keep sums and counts instead of retaining every day in memory."""
    return {kind: {"hours": [0.0] * 24, "days": 0}
            for kind in ("weekday", "weekend")}


def hourly_shape(profile):
    """Return each hour's average share of a complete day's entries."""
    values = []
    for kind in ("weekday", "weekend"):
        days = profile[kind]["days"]
        if not days:
            raise ValueError(f"No complete {kind} days")
        values.extend(value / days for value in profile[kind]["hours"])
    return values


def add_month(profiles, stations, split: str):
    """Use a day only when its source has every expected local-hour label."""
    for station, rows in stations.items():
        by_day = defaultdict(list)
        for label, estimate in rows:
            hour = datetime.fromisoformat(label)
            by_day[hour.date()].append((hour, estimate))
        for day, observed in by_day.items():
            labels = [hour for hour, _ in observed]
            if len(labels) != len(set(labels)):
                raise ValueError(f"Repeated local hour for complex {station} on {day}")
            try:
                validated_local_hours(labels, day, 1)
            except ValueError:
                continue
            total = sum((estimate for _, estimate in observed), Decimal(0))
            if total <= 0:
                continue
            kind = "weekend" if day.weekday() >= 5 else "weekday"
            shares = [0.0] * 24
            for hour, estimate in observed:
                shares[hour.hour] += float(estimate / total)
            for section in ("all", split):
                target = profiles[station][section][kind]
                target["days"] += 1
                target["hours"] = [a + b for a, b in zip(target["hours"], shares)]
            profiles[station]["complete_days"] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-month", default="2026-01")
    parser.add_argument("--end-month", default="2026-10")
    parser.add_argument("--min-complete-day-pct", type=float, default=90.0)
    parser.add_argument("--bucket", default=os.getenv("TRANSITIQ_S3_BUCKET"))
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE", "transitiq"))
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "us-east-1"))
    args = parser.parse_args()
    months = list(months_between(args.start_month, args.end_month))
    first = date.fromisoformat(months[0] + "-01")
    last = date.fromisoformat(months[-1] + "-01")
    if (not args.bucket or len(months) < 4 or last >= date.today().replace(day=1)
            or not 0 < args.min_complete_day_pct <= 100):
        parser.error("Provide a bucket, four or more completed months, and a valid coverage mark")
    midpoint = date.fromisoformat(months[len(months) // 2] + "-01")
    end = date(last.year + (last.month == 12), last.month % 12 + 1, 1)
    days_in_period = (end - first).days

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3, glue = session.client("s3"), session.client("glue")
    profiles = defaultdict(lambda: {"all": empty_profile(), "first": empty_profile(),
                                "second": empty_profile(), "complete_days": 0})
    source_sets = {}
    for month in months:
        stations, set_id = read_month(s3, glue, args.bucket, month)
        add_month(profiles, stations, "first" if month < midpoint.strftime("%Y-%m")
                  else "second")
        source_sets[month] = set_id
        print(f"Approved {month}: {len(stations)} complexes; set {set_id}")

    eligible = []
    excluded = []
    for station in sorted(profiles, key=int):
        info = profiles[station]
        coverage = info["complete_days"] * 100 / days_in_period
        enough_days = all(info[part][kind]["days"] >= minimum
                          for part in ("first", "second")
                          for kind, minimum in (("weekday", 30), ("weekend", 12)))
        if coverage >= args.min_complete_day_pct and enough_days:
            eligible.append(station)
        else:
            excluded.append(station)
    if len(eligible) < 7:
        raise ValueError(f"Only {len(eligible)} complexes meet the profile coverage screen")

    full = [hourly_shape(profiles[station]["all"]) for station in eligible]
    first_half = [hourly_shape(profiles[station]["first"]) for station in eligible]
    second_half = [hourly_shape(profiles[station]["second"]) for station in eligible]
    candidates = []
    for groups in range(2, min(6, len(eligible) - 1) + 1):
        overall = KMeans(n_clusters=groups, random_state=42, n_init=20).fit(full)
        early = KMeans(n_clusters=groups, random_state=42, n_init=20).fit(first_half)
        late = KMeans(n_clusters=groups, random_state=42, n_init=20).fit(second_half)
        sizes = [int(sum(label == group for label in overall.labels_))
                 for group in range(groups)]
        candidates.append({"groups": groups,
                           "silhouette": round(float(silhouette_score(full, overall.labels_)), 4),
                           "half_year_ari": round(float(adjusted_rand_score(
                               early.labels_, late.labels_)), 4),
                           "smallest_group": min(sizes)})
    reviewed = [row for row in candidates if row["smallest_group"] >= 5]
    if not reviewed:
        raise ValueError("Every group count produced a cluster with fewer than five complexes")
    chosen = int(max(reviewed, key=lambda row: row["silhouette"])["groups"])
    model = KMeans(n_clusters=chosen, random_state=42, n_init=20).fit(full)

    folder = Path("outputs/ml")
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"station_groups_{args.start_month}_to_{args.end_month}"
    rows = []
    for station, group in zip(eligible, model.labels_):
        info = profiles[station]
        rows.append({"station_complex_id": station, "group_id": int(group) + 1,
                     "complete_days": info["complete_days"],
                     "expected_days": days_in_period,
                     "complete_day_pct": round(info["complete_days"] * 100 / days_in_period, 2),
                     "weekday_days": info["all"]["weekday"]["days"],
                     "weekend_days": info["all"]["weekend"]["days"]})
    csv_path = folder / f"{stem}.csv"
    diagnostics = {"status": "exploratory_not_published",
                   "period": [args.start_month, args.end_month],
                   "source_sets": source_sets,
                   "complete_day_threshold_pct": args.min_complete_day_pct,
                   "included_complexes": len(eligible),
                   "excluded_complexes": len(excluded),
                   "excluded_ids": excluded,
                   "candidate_scores": candidates,
                   "chosen_groups_for_review": chosen,
                   "centroids_weekday_weekend": [list(map(float, center))
                                                 for center in model.cluster_centers_]}
    json_path = folder / f"{stem}_diagnostics.json"
    diagnostics_body = json.dumps(diagnostics, indent=2) + "\n"
    with csv_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    json_path.write_text(diagnostics_body, encoding="utf-8")

    print(f"\n{len(eligible)} of {len(profiles)} complexes have enough complete days")
    for row in candidates:
        print(f"{row['groups']} groups: silhouette {row['silhouette']:.3f}; "
              f"half-year agreement {row['half_year_ari']:.3f}; "
              f"smallest group {row['smallest_group']}")
    print(f"PASS: {len(eligible)} stations assigned to {chosen} provisional groups")
    print(f"Assignments: {csv_path.resolve()}")
    print(f"Diagnostics: {json_path.resolve()}")
    print("Group numbers are arbitrary. Inspect their profiles before naming or publishing them.")


if __name__ == "__main__":
    main()
