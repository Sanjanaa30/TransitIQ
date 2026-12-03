# Network reference snapshots on AWS

## Saved on December 2, 2026

The `network_references.py` job saved three public MTA source responses in compressed S3 Bronze and four typed Silver Parquet tables. All files share reference version `20261202T192729Z-43911a62` and have hashes in the [quality report](https://s3.console.aws.amazon.com/s3/object/transitiq-data-3847-2026-830460571487-us-east-1-an?prefix=quality/mta/references/network/version%3D20261202T192729Z-43911a62/report.json).

| Source or table | Rows | Meaning |
| --- | ---: | --- |
| [Subway stations and complexes](https://data.ny.gov/d/5f5g-n3cz) | 445 | One current complex ID per row; 21 are in Staten Island |
| [Physical Subway stations](https://data.ny.gov/d/39hk-dx4f) | 496 | One station-line record; 493 distinct station IDs, including three IDs on two lines |
| Silver complex-to-station membership | 493 | One distinct complex ID and station ID pair |
| [Rail branch map](https://data.ny.gov/d/2vcb-zrh4) | 20 | Map features, including non-passenger groupings and West-of-Hudson lines |

The raw branch-map response includes geometry and is about 4.96 MB before compression and 1.39 MB stored as gzip. Silver keeps its compact route attributes; the original geometry stays in Bronze for a future map. The latest source revision timestamps recorded in the manifest are December 2, 2026 for the two Subway sources and September 29, 2025 for the branch map.

## Checks that passed

- Every physical station points to a listed complex, and every complex's station ID list is represented by physical-station rows. The three duplicated station IDs are legitimate records on separate lines.
- The four saved Silver Parquet row counts and SHA-256 hashes match the quality report. Athena registered all four tables and returned the same counts.
- The approved hourly Silver months **2019-04, 2020-04, 2025-04, and 2026-07** had **no unmatched complex IDs** against this snapshot. This is a four-month coverage check, not proof for every historical month.
- Athena's April 2025 SQL join matched all **295,423 complex-hour rows** to a reference complex; the join scanned **22,394 bytes**.

## Limits and next use

The branch-map table is a set of geometry features, not a count of passenger branches. LIRR `CITY TERMINAL ZONE` and `CENTRAL` are labeled as non-passenger groupings. The map also contains two Metro-North West-of-Hudson lines absent from the saved rail-station list. Station branch labels such as Belmont, Greenport, and Wassaic do not have a one-to-one map feature here; do not force those joins. Historical station changes may also require a dated crosswalk before labeling every hourly result.

To rebuild, run `python -m src.transitiq.processing.network_references --bucket <TransitIQ bucket> --profile transitiq --region us-east-1 --publish`. To check SQL, run `python -m src.transitiq.processing.verify_network_references_athena --bucket <TransitIQ bucket> --profile transitiq --region us-east-1`.
