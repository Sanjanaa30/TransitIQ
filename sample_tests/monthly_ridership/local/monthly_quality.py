"""Check one monthly-ridership Silver run before it can feed Gold or SQL.

The report and decision are local files. A consumer must call
require_approval() and verify the current file hashes before using Silver.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sys

from monthly_silver import SERVICE_MAP, SOURCE_ID


ROOT = Path(__file__).resolve().parents[3]
QUALITY_ROOT = ROOT / "data" / "pilots" / "monthly_ridership" / "quality"
EXPECTED_SILVER_FIELDS = {
    "month_start", "year", "month_number", "service_id", "service_name",
    "source_agency", "ridership_estimate", "value_state", "source_id",
    "bronze_run_id",
}
FRESHNESS_REVIEW_DAYS = 45  # Project review threshold, not an MTA schedule.
SOURCE_URL = "https://data.ny.gov/resource/xfre-bxip.json"
MAX_FILE_BYTES = 2_000_000


def sha256(body: bytes) -> str:
    """Return a fingerprint used to detect a changed source or output file."""
    return hashlib.sha256(body).hexdigest()


def decimal_value(value: object, label: str) -> Decimal:
    """Preserve exact published decimal text and reject invalid counts."""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be source decimal text")
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{label} is not a decimal") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"{label} is negative or nonfinite")
    return number


def expected_keys(start: str, end: str) -> set[tuple[str, str]]:
    """Build the required service-month keys for a bounded date window."""
    try:
        first = datetime.strptime(start, "%Y-%m")
        last = datetime.strptime(end, "%Y-%m")
    except (TypeError, ValueError) as exc:
        raise ValueError("Requested months must use YYYY-MM") from exc
    if last < first:
        raise ValueError("Requested month range is reversed")
    result = set()
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        for service_id, _ in SERVICE_MAP.values():
            result.add((service_id, f"{year:04d}-{month:02d}-01"))
        if len(result) > 48:
            raise ValueError("Quality check is limited to 12 months per run")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return result


def read_bronze(folder: Path) -> tuple[dict, dict[tuple[str, str], str]]:
    """Read checked Bronze pages into a service-month-to-value lookup."""
    manifest = json.loads((folder / "manifest.json").read_bytes())
    run_id = folder.name.removeprefix("run_id=")
    if (folder.name != f"run_id={run_id}"
            or manifest.get("source_id") != SOURCE_ID
            or manifest.get("run_id") != run_id
            or manifest.get("source_url") != SOURCE_URL):
        raise ValueError("Bronze source ID or run ID does not match its folder")
    pages = manifest.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("Bronze manifest has no pages")
    values: dict[tuple[str, str], str] = {}
    file_names = set()
    count = 0
    for page in pages:
        if not isinstance(page, dict):
            raise ValueError("Bronze manifest has an invalid page entry")
        name = page.get("file")
        if (not isinstance(name, str) or Path(name).name != name
                or name in file_names or not name.endswith(".json")):
            raise ValueError("Bronze manifest has an unsafe or duplicate page name")
        file_names.add(name)
        body = (folder / name).read_bytes()
        if (page.get("http_status") != 200
                or len(body) > MAX_FILE_BYTES
                or len(body) != page.get("bytes")
                or sha256(body) != page.get("sha256")):
            raise ValueError(f"Bronze page size, status, or checksum differs: {name}")
        rows = json.loads(body)
        if not isinstance(rows, list) or len(rows) != page.get("row_count"):
            raise ValueError(f"Bronze page row count differs: {name}")
        count += len(rows)
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"month", "agency", "ridership"}:
                raise ValueError("Bronze row schema differs")
            agency = row["agency"]
            if agency not in SERVICE_MAP:
                raise ValueError(f"Unmapped Bronze agency: {agency!r}")
            month = row["month"]
            if not isinstance(month, str) or not month.endswith("-01T00:00:00.000"):
                raise ValueError(f"Invalid Bronze month label: {month!r}")
            month_start = month[:10]
            try:
                date.fromisoformat(month_start)
            except ValueError as exc:
                raise ValueError(f"Invalid Bronze month: {month!r}") from exc
            decimal_value(row["ridership"], "Bronze ridership")
            key = (SERVICE_MAP[agency][0], month_start)
            if key in values:
                raise ValueError(f"Duplicate Bronze service-month: {key}")
            values[key] = row["ridership"]
    if count != manifest.get("row_count"):
        raise ValueError("Bronze total row count differs from its manifest")
    required = expected_keys(manifest.get("requested_start_month"),
                             manifest.get("requested_end_month"))
    if set(values) != required:
        raise ValueError(f"Bronze coverage differs: missing={sorted(required - set(values))[:5]}")
    return manifest, values


def read_silver(folder: Path) -> tuple[dict, dict[tuple[str, str], str], bytes]:
    """Read checked Silver rows and confirm their mappings and grain."""
    manifest = json.loads((folder / "manifest.json").read_bytes())
    run_id = folder.name.removeprefix("run_id=")
    if (folder.name != f"run_id={run_id}"
            or manifest.get("source_id") != SOURCE_ID
            or manifest.get("bronze_run_id") != run_id
            or manifest.get("source_url") != SOURCE_URL
            or manifest.get("record_file") != "records.jsonl"):
        raise ValueError("Silver source ID or run ID does not match its folder")
    body = (folder / "records.jsonl").read_bytes()
    if len(body) > MAX_FILE_BYTES or sha256(body) != manifest.get("sha256"):
        raise ValueError("Silver file checksum differs from its manifest")
    values: dict[tuple[str, str], str] = {}
    rows = body.splitlines()
    if len(rows) != manifest.get("row_count"):
        raise ValueError("Silver row count differs from its manifest")
    for line in rows:
        row = json.loads(line)
        if not isinstance(row, dict) or set(row) != EXPECTED_SILVER_FIELDS:
            raise ValueError("Silver row schema differs")
        agency = row["source_agency"]
        if agency not in SERVICE_MAP:
            raise ValueError(f"Unmapped Silver agency: {agency!r}")
        service_id, service_name = SERVICE_MAP[agency]
        if row["service_id"] != service_id or row["service_name"] != service_name:
            raise ValueError(f"Incorrect Silver service mapping: {agency!r}")
        if (row["source_id"] != SOURCE_ID or row["bronze_run_id"] != run_id
                or row["value_state"] != "published_estimate"):
            raise ValueError("Silver row provenance or value state differs")
        month_start = row["month_start"]
        if not isinstance(month_start, str):
            raise ValueError("Silver month_start must be text")
        try:
            month = date.fromisoformat(month_start)
        except ValueError as exc:
            raise ValueError(f"Invalid Silver month: {month_start!r}") from exc
        if (month.day != 1 or row["year"] != month.year
                or row["month_number"] != month.month):
            raise ValueError(f"Silver month fields disagree: {month_start!r}")
        decimal_value(row["ridership_estimate"], "Silver ridership")
        key = (service_id, month_start)
        if key in values:
            raise ValueError(f"Duplicate Silver service-month: {key}")
        values[key] = row["ridership_estimate"]
    return manifest, values, body


def source_dates(bronze: dict, silver: dict, now: datetime) -> tuple[dict, list[str]]:
    """Confirm matching source dates; warn when the source looks old."""
    fields = ("source_url", "source_rows_updated_at_utc", "retrieved_at_utc")
    if any(bronze.get(field) != silver.get(field) for field in fields):
        raise ValueError("Silver source URL or refresh dates differ from Bronze")
    updated = datetime.fromisoformat(bronze["source_rows_updated_at_utc"])
    retrieved = datetime.fromisoformat(bronze["retrieved_at_utc"])
    if updated.tzinfo is None or retrieved.tzinfo is None:
        raise ValueError("Source refresh and retrieval times must have UTC offsets")
    if updated > retrieved or retrieved > now:
        raise ValueError("Source refresh, retrieval, and evaluation dates are out of order")
    age = (now - updated).days
    warnings = []
    if age > FRESHNESS_REVIEW_DAYS:
        warnings.append(
            f"Publisher last updated rows {age} days ago; review freshness "
            f"(project threshold: {FRESHNESS_REVIEW_DAYS} days)."
        )
    return {
        "source_url": bronze["source_url"],
        "source_rows_updated_at_utc": bronze["source_rows_updated_at_utc"],
        "retrieved_at_utc": bronze["retrieved_at_utc"],
        "source_update_age_days": age,
        "freshness_review_days": FRESHNESS_REVIEW_DAYS,
    }, warnings


def evaluate(bronze_dir: Path, silver_dir: Path, now: datetime | None = None) -> dict:
    """Run independent Bronze, Silver, reconciliation, and freshness checks."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Evaluation time must have a UTC offset")
    report: dict = {
        "source_name": "MTA Monthly Ridership / Traffic",
        "source_id": SOURCE_ID,
        "bronze_run_id": silver_dir.name.removeprefix("run_id="),
        "evaluated_at_utc": now.astimezone(timezone.utc).isoformat(),
        "status": "failed",
        "checks": [],
        "warnings": [],
    }

    def check(name: str, operation):
        try:
            value = operation()
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            report["checks"].append({"name": name, "status": "failed", "detail": str(exc)})
            return None
        report["checks"].append({"name": name, "status": "passed"})
        return value

    bronze_result = check("Bronze schema, checksum, keys, and coverage",
                          lambda: read_bronze(bronze_dir))
    silver_result = check("Silver schema, checksum, mappings, and unique keys",
                          lambda: read_silver(silver_dir))
    if bronze_result is not None and silver_result is not None:
        bronze_manifest, bronze_values = bronze_result
        silver_manifest, silver_values, silver_body = silver_result

        def reconcile():
            if bronze_manifest["run_id"] != silver_manifest["bronze_run_id"]:
                raise ValueError("Bronze and Silver run IDs disagree")
            if set(bronze_values) != set(silver_values):
                raise ValueError("Bronze and Silver service-month keys differ")
            if any(bronze_values[key] != silver_values[key] for key in bronze_values):
                raise ValueError("A Silver decimal differs from its Bronze source value")
            totals = {}
            for service_id, _ in SERVICE_MAP.values():
                amount = sum((Decimal(value) for (service, _), value in bronze_values.items()
                              if service == service_id), Decimal(0))
                totals[service_id] = str(amount)
            report["row_count"] = len(silver_values)
            report["coverage"] = {
                "first_month": bronze_manifest["requested_start_month"],
                "last_month": bronze_manifest["requested_end_month"],
                "service_count": len(SERVICE_MAP),
                "service_month_rows": len(silver_values),
            }
            report["totals_by_service"] = totals
            report["silver_sha256"] = sha256(silver_body)
            report["silver_manifest_sha256"] = sha256(
                (silver_dir / "manifest.json").read_bytes()
            )
            report["bronze_manifest_sha256"] = sha256(
                (bronze_dir / "manifest.json").read_bytes()
            )

        check("Bronze-to-Silver counts, keys, and exact totals", reconcile)
        dates = check("Source and retrieval dates",
                      lambda: source_dates(bronze_manifest, silver_manifest, now))
        if dates is not None:
            report["freshness"], report["warnings"] = dates

    report["status"] = ("passed" if all(item["status"] == "passed"
                                    for item in report["checks"]) and len(report["checks"]) == 4
                        else "failed")
    return report


def write_report(report: dict, silver_dir: Path, quality_root: Path = QUALITY_ROOT) -> Path:
    """Save the decision beside a hash of the exact report and Silver files."""
    target = quality_root / silver_dir.name
    target.mkdir(parents=True, exist_ok=True)
    report_bytes = (json.dumps(report, indent=2) + "\n").encode("utf-8")
    decision = {
        "approved": report["status"] == "passed",
        "bronze_run_id": report["bronze_run_id"],
        "source_id": SOURCE_ID,
        "silver_sha256": report.get("silver_sha256"),
        "silver_manifest_sha256": report.get("silver_manifest_sha256"),
        "report_sha256": sha256(report_bytes),
    }
    report_temp = target / ".report.json.partial"
    decision_temp = target / ".decision.json.partial"
    report_temp.write_bytes(report_bytes)
    report_temp.replace(target / "report.json")
    decision_temp.write_bytes((json.dumps(decision, indent=2) + "\n").encode("utf-8"))
    decision_temp.replace(target / "decision.json")
    return target


def require_approval(silver_dir: Path, quality_root: Path = QUALITY_ROOT) -> dict:
    """Block Gold when the approval or the approved Silver bytes changed."""
    target = quality_root / silver_dir.name
    decision = json.loads((target / "decision.json").read_bytes())
    report_bytes = (target / "report.json").read_bytes()
    report = json.loads(report_bytes)
    silver_bytes = (silver_dir / "records.jsonl").read_bytes()
    silver_manifest_bytes = (silver_dir / "manifest.json").read_bytes()
    silver_manifest = json.loads(silver_manifest_bytes)
    if (decision.get("approved") is not True or report.get("status") != "passed"
            or decision.get("source_id") != SOURCE_ID
            or decision.get("bronze_run_id") != silver_dir.name.removeprefix("run_id=")
            or decision.get("report_sha256") != sha256(report_bytes)
            or decision.get("silver_sha256") != sha256(silver_bytes)
            or decision.get("silver_manifest_sha256") != sha256(silver_manifest_bytes)
            or silver_manifest.get("sha256") != sha256(silver_bytes)):
        raise ValueError("Silver has no valid quality approval for its current contents")
    return report


def main() -> None:
    """Write a quality report and exit with an error when checks fail."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze-run", type=Path, required=True)
    parser.add_argument("--silver-run", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(args.bronze_run, args.silver_run)
    folder = write_report(report, args.silver_run)
    print(f"Quality status: {report['status'].upper()}")
    for item in report["checks"]:
        print(f"  {item['status']}: {item['name']}")
        if "detail" in item:
            print(f"    {item['detail']}")
    for warning in report["warnings"]:
        print(f"  warning: {warning}")
    print(f"Report: {folder / 'report.json'}")
    print(f"Decision: {folder / 'decision.json'}")
    if report["status"] != "passed":
        sys.exit(1)


if __name__ == "__main__":
    main()
