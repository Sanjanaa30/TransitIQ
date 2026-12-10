"""Validate comparable fare categories and build the website category view.

Run from the repository root after exporting the checked fare summaries.
"""

import argparse
import json
from pathlib import Path


SOURCE = Path("web/public/data/fares.json")
OUTPUT = Path("web/public/data/fare-insights.json")
COMPARABLE = ("Full Fare", "Fair Fare", "Seniors & Disability", "Students")
EXCLUDED = ("Other", "Unlimited 7-Day", "Unlimited 30-Day")
METHODS = ("OMNY", "Metrocard")
KNOWN = {f"{method} - {category}" for method in METHODS
         for category in (*COMPARABLE, *EXCLUDED)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    source = json.loads(args.source.read_text(encoding="utf-8"))
    if source.get("status") != "approved":
        raise ValueError("Fare source export is not approved")
    months_by_service = {"subway": set(), "sir": set()}
    output = []
    for row in source["monthly"]:
        service, month = row["service"], row["month"]
        if service not in months_by_service or month in months_by_service[service]:
            raise ValueError(f"Unknown or repeated service month: {service} {month}")
        months_by_service[service].add(month)
        total = row["entryEstimate"]
        payment = {item["name"].lower(): item["entries"] for item in row["payment"]}
        categories = {item["name"]: item["entries"] for item in row["categories"]}
        if (len(categories) != len(row["categories"]) or
                not set(categories) <= KNOWN or
                set(payment) != {"omny", "metrocard"} or
                abs(sum(payment.values()) - total) > .05 or
                abs(sum(categories.values()) - total) > .05):
            raise ValueError(f"Unreconciled or unknown fare groups: {service} {month}")
        comparable = []
        for category in COMPARABLE:
            omny = categories.get(f"OMNY - {category}", 0)
            metrocard = categories.get(f"Metrocard - {category}", 0)
            if omny + metrocard <= 0:
                raise ValueError(f"Missing comparable fare category: {service} {month} {category}")
            comparable.append({"category": category, "omnyEntries": omny,
                               "metrocardEntries": metrocard,
                               "omnySharePct": round(omny / (omny + metrocard) * 100, 2)})
        output.append({"service": service, "month": month, "categories": comparable,
                       "sourceRevisionUtc": row["sourceRevisionUtc"],
                       "bronzeSetId": row["bronzeSetId"]})
    expected = set(row["month"] for row in source["monthly"] if row["service"] == "subway")
    if (months_by_service["subway"] != months_by_service["sir"] or
            expected != months_by_service["sir"] or
            min(expected) != source["startMonth"] or max(expected) != source["endMonth"]):
        raise ValueError("Subway and SIR month coverage differs")
    report = {"status": "approved_derived", "sourceStartMonth": source["startMonth"],
              "sourceEndMonth": source["endMonth"], "sourceMeasure": source["measure"],
              "comparableCategories": list(COMPARABLE), "excludedCategories": list(EXCLUDED),
              "rows": sorted(output, key=lambda item: (item["service"], item["month"]))}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"PASS: {len(output)} checked service-month category views -> {args.output}")


if __name__ == "__main__":
    main()
