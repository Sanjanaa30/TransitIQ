# Hourly fare-entry history

The full detailed hourly source is large. We ask the MTA source for two smaller summaries for each one-to-three-day window: **station complex by hour** for trends and forecasting, and **fare category** for payment charts. Each summary independently adds to the same estimated entry total. We never add the two summary totals together.

Every window saves its source response, source total, and completion manifest in S3 Bronze. The month manifest lists those approved windows. Checked Silver Parquet and Gold JSON use the same `bronze_set_id`. These objects form the durable month ledger.

On December 3, 2026, a read-only S3 audit passed **55 months and 56 saved versions** through Bronze, quality, Silver, and Gold. October 2026 has an earlier version and a revised candidate; Athena now reads the revised version.

| Year | Approved months | Coverage |
| --- | ---: | --- |
| 2019 | 9 | April–December; this source release begins in April |
| 2020 | 12 | January–December |
| 2021 | 12 | January–December |
| 2022–2024 | 0 | Intentionally deferred for the first release |
| 2025 | 12 | January–December |
| 2026 | 10 | January–October |

Before the December 3 October revision, the saved hourly aggregate objects occupied **2,769,192,160 bytes** across these years. That included date-window responses and manifests; S3 also held separate Silver and Gold files. The entire TransitIQ bucket then held **3,146,546,982 object bytes**. The revised version added objects, so these are historical measurements, not current storage totals or a bill.

The publisher revised the 2025 onward release on December 2. October 2026 was checked again in eleven small windows and saved as a separate version. The new version has the same 1,542,784 source rows, 313,401 station-hour groups, and 2,958 fare groups. Ten values changed in each summary view; the month total fell from 124,215,176 to **124,215,162** estimated entries. Both Athena tables passed SQL reconciliation after their October partitions switched. For the first release, the project will keep the other 21 months from this source at their earlier saved revision. Their charts and model inputs must identify that source vintage; do not describe them as updated to the December revision.

To recheck the saved chain without changing data, run:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.operations.audit_hourly --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

Charts and the forecast must state their actual year coverage. Do not interpolate across 2022–2024 or claim those years were loaded. Backfill them only if a specific dashboard or modeling question requires them and storage/compute cost remains acceptable.
