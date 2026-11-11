"""Failure checks for the monthly Silver publication gate."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))  # Import the pilot code beside this test.
from monthly_quality import evaluate, require_approval, write_report  # noqa: E402
from monthly_silver import SERVICE_MAP  # noqa: E402


SOURCE_URL = "https://data.ny.gov/resource/xfre-bxip.json"
EVALUATED_AT = datetime(2026, 11, 7, tzinfo=timezone.utc)


def dump(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8")


def fixture(root: Path, run_id: str) -> tuple[Path, Path]:
    bronze = root / "bronze" / f"run_id={run_id}"
    silver = root / "silver" / f"run_id={run_id}"
    bronze.mkdir(parents=True)
    silver.mkdir(parents=True)
    published = {"Subway": "10.5", "SIR": "2.0", "LIRR": "3.25", "MNR": "4"}
    source_rows = [{
        "month": "2019-01-01T00:00:00.000", "agency": agency, "ridership": value
    } for agency, value in published.items()]
    source_bytes = dump(source_rows)
    (bronze / "response.json").write_bytes(source_bytes)
    common = {
        "source_id": "xfre-bxip",
        "source_url": SOURCE_URL,
        "source_rows_updated_at_utc": "2026-11-01T00:00:00+00:00",
        "retrieved_at_utc": "2026-11-01T01:00:00+00:00",
        "row_count": 4,
    }
    (bronze / "manifest.json").write_bytes(dump({
        **common,
        "run_id": run_id,
        "requested_start_month": "2019-01",
        "requested_end_month": "2019-01",
        "pages": [{
            "file": "response.json", "bytes": len(source_bytes), "row_count": 4,
            "http_status": 200, "sha256": hashlib.sha256(source_bytes).hexdigest(),
        }],
    }))
    clean_rows = []
    for agency, value in published.items():
        service_id, service_name = SERVICE_MAP[agency]
        clean_rows.append({
            "month_start": "2019-01-01", "year": 2019, "month_number": 1,
            "service_id": service_id, "service_name": service_name,
            "source_agency": agency, "ridership_estimate": value,
            "value_state": "published_estimate", "source_id": "xfre-bxip",
            "bronze_run_id": run_id,
        })
    silver_bytes = b"".join(dump(row) for row in clean_rows)
    (silver / "records.jsonl").write_bytes(silver_bytes)
    (silver / "manifest.json").write_bytes(dump({
        **common, "bronze_run_id": run_id, "record_file": "records.jsonl",
        "sha256": hashlib.sha256(silver_bytes).hexdigest(),
    }))
    return bronze, silver


class MonthlyQualityTest(unittest.TestCase):
    def test_valid_run_is_approved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bronze, silver = fixture(root, "run-a")
            report = evaluate(bronze, silver, EVALUATED_AT)
            self.assertEqual("passed", report["status"])
            self.assertEqual({"subway": "10.5", "sir": "2.0", "lirr": "3.25", "mnr": "4"},
                             report["totals_by_service"])
            write_report(report, silver, root / "quality")
            self.assertEqual("passed", require_approval(silver, root / "quality")["status"])

    def test_changed_value_blocks_new_run_and_preserves_prior_approval(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old_bronze, old_silver = fixture(root, "run-a")
            write_report(evaluate(old_bronze, old_silver, EVALUATED_AT),
                         old_silver, root / "quality")
            bronze, silver = fixture(root, "run-b")
            lines = (silver / "records.jsonl").read_bytes().splitlines()
            changed = json.loads(lines[0])
            changed["ridership_estimate"] = "11.5"
            lines[0] = dump(changed).rstrip(b"\n")
            changed_bytes = b"\n".join(lines) + b"\n"
            (silver / "records.jsonl").write_bytes(changed_bytes)
            manifest = json.loads((silver / "manifest.json").read_bytes())
            manifest["sha256"] = hashlib.sha256(changed_bytes).hexdigest()
            (silver / "manifest.json").write_bytes(dump(manifest))
            report = evaluate(bronze, silver, EVALUATED_AT)
            self.assertEqual("failed", report["status"])
            self.assertIn("decimal differs", str(report["checks"]))
            write_report(report, silver, root / "quality")
            with self.assertRaises(ValueError):
                require_approval(silver, root / "quality")
            self.assertEqual("passed", require_approval(old_silver, root / "quality")["status"])

    def test_changed_file_after_approval_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bronze, silver = fixture(root, "run-a")
            write_report(evaluate(bronze, silver, EVALUATED_AT),
                         silver, root / "quality")
            with (silver / "records.jsonl").open("ab") as file:
                file.write(b"\n")
            with self.assertRaises(ValueError):
                require_approval(silver, root / "quality")

    def test_old_publisher_update_is_warning(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bronze, silver = fixture(root, "run-a")
            for folder in (bronze, silver):
                manifest_path = folder / "manifest.json"
                manifest = json.loads(manifest_path.read_bytes())
                manifest["source_rows_updated_at_utc"] = "2026-01-01T00:00:00+00:00"
                manifest_path.write_bytes(dump(manifest))
            report = evaluate(bronze, silver, EVALUATED_AT)
            self.assertEqual("passed", report["status"])
            self.assertEqual(1, len(report["warnings"]))

    def test_duplicate_service_month_blocks_approval(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bronze, silver = fixture(root, "run-a")
            record_path = silver / "records.jsonl"
            lines = record_path.read_bytes().splitlines()
            duplicate_bytes = b"\n".join([*lines, lines[0]]) + b"\n"
            record_path.write_bytes(duplicate_bytes)
            manifest_path = silver / "manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["row_count"] = 5
            manifest["sha256"] = hashlib.sha256(duplicate_bytes).hexdigest()
            manifest_path.write_bytes(dump(manifest))
            report = evaluate(bronze, silver, EVALUATED_AT)
            self.assertEqual("failed", report["status"])
            self.assertIn("Duplicate Silver service-month", str(report["checks"]))


if __name__ == "__main__":
    unittest.main()
