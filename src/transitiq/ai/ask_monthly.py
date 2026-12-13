"""Ask Nova about exact months in the approved website ridership export.

This is a local experiment. It does not expose a public API or publish answers.
Run without --invoke to inspect the evidence without making a paid model call.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from decimal import Decimal
from pathlib import Path


EXPORT = Path(__file__).resolve().parents[3] / "web/public/data/ridership.json"
MODEL_ID = "global.amazon.nova-2-lite-v1:0"
SOURCE_URL = "https://data.ny.gov/resource/xfre-bxip.json"
SERVICES = {"subway": "Subway", "sir": "SIR", "lirr": "LIRR", "mnr": "MNR"}
MONTH = re.compile(r"20\d\d-(0[1-9]|1[0-2])\Z")
NUMBER = re.compile(r"(?<![\w.])(?:\d{1,3}(?:,\d{3})+|\d{4,})(?:\.\d+)?(?![\w.])")


def evidence_for(export: dict, service: str, months: list[str]) -> dict:
    if export.get("status") != "approved":
        raise ValueError("Monthly export is not marked approved")
    source = export.get("monthlySource", {})
    if source.get("url") != SOURCE_URL or not source.get("runId"):
        raise ValueError("Monthly export has no approved source identity")
    if service not in SERVICES.values():
        raise ValueError("Unsupported service")
    if not 1 <= len(months) <= 3 or len(months) != len(set(months)):
        raise ValueError("Choose one to three distinct months")
    if any(not MONTH.fullmatch(month) for month in months):
        raise ValueError("Months must use YYYY-MM")

    rows = {}
    for row in export.get("monthly", []):
        if row.get("service") != service or row.get("month") not in months:
            continue
        if row["month"] in rows:
            raise ValueError(f"Duplicate approved estimate for {row['month']}")
        rows[row["month"]] = row["estimate"]
    facts = []
    for month in months:
        value = rows.get(month)
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"Invalid approved estimate for {month}")
        facts.append({"month": month, "estimated_rides": value})
    return {
        "service": service,
        "unit": "estimated rides",
        "coverage_start": source["coverageStart"],
        "coverage_end": source["coverageEnd"],
        "source_revision_utc": source["revisionUtc"],
        "source_url": source["url"],
        "approved_run_id": source["runId"],
        "facts": facts,
    }


def prompt_for(evidence: dict) -> str:
    return (
        "Answer the question using only the JSON evidence below. "
        "Use 'estimated rides', not unique riders. "
        "For a null value, say 'not available in the approved export'; do not guess. "
        "Cite the source_url for any numeric estimate. Keep the answer brief.\n\n"
        f"Question: What were {evidence['service']}'s estimated rides in "
        f"{', '.join(item['month'] for item in evidence['facts'])}?\n"
        f"Evidence: {json.dumps(evidence, separators=(',', ':'))}"
    )


def validate_answer(answer: str, evidence: dict) -> None:
    """Reject omitted facts, an invented large count, or an unsupported citation."""
    expected = {
        Decimal(str(item["estimated_rides"])).quantize(Decimal("0.01"))
        for item in evidence["facts"] if item["estimated_rides"] is not None
    }
    found = {
        Decimal(match.group().replace(",", "")).quantize(Decimal("0.01"))
        for match in NUMBER.finditer(answer)
    }
    years = {Decimal(item["month"][:4]) for item in evidence["facts"]}
    if not expected.issubset(found):
        raise ValueError("Model omitted an approved estimate or changed its value")
    if found - expected - years:
        raise ValueError("Model added a number absent from the approved evidence")
    if any(item["estimated_rides"] is None for item in evidence["facts"]):
        if "not available" not in answer.lower():
            raise ValueError("Model did not identify missing approved data")
    if expected and evidence["source_url"] not in answer:
        raise ValueError("Model did not cite the approved source")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", choices=SERVICES, required=True)
    parser.add_argument("--months", nargs="+", required=True)
    parser.add_argument("--export", type=Path, default=EXPORT)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--profile", default="transitiq")
    parser.add_argument("--invoke", action="store_true", help="Make one billable Bedrock call")
    args = parser.parse_args()

    export = json.loads(args.export.read_text(encoding="utf-8"))
    evidence = evidence_for(export, SERVICES[args.service], args.months)
    prompt = prompt_for(evidence)
    print(prompt)
    if not args.invoke:
        print("\nDRY RUN: no Bedrock call or AWS charge")
        return

    import boto3

    client = boto3.Session(profile_name=args.profile, region_name=args.region).client(
        "bedrock-runtime"
    )
    result = client.converse(
        modelId=MODEL_ID,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={"maxTokens": 256, "temperature": 0},
    )
    answer = "\n".join(
        part["text"] for part in result["output"]["message"]["content"]
        if "text" in part
    )
    print("\nTOKEN USAGE: " + json.dumps(result.get("usage", {}), sort_keys=True))
    validate_answer(answer, evidence)
    print("\nMODEL ANSWER:\n" + answer)


if __name__ == "__main__":
    main()
