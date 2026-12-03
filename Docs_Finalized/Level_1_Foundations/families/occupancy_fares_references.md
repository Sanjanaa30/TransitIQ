# Occupancy, fares, and reference data

## LIRR onboard occupancy

| Source | What one row means | Checked example and limit |
| --- | --- | --- |
| [Trip-level occupancy (`73th-g5ad`)](https://data.ny.gov/d/73th-g5ad) | One supported revenue train trip, with its maximum onboard load and occupancy | A checked trip showed 736 passengers / 868 capacity = **84.8%**. A range check found 1,024,788 rows from July 10, 2022–September 30, 2026, without proving complete coverage or current key uniqueness |
| [Stop-level occupancy (`hb2b-cimm`)](https://data.ny.gov/d/hb2b-cimm) | Onboard load at one stop on a supported loadweigh train | Some rows have missing car loads; published stop totals can be estimated when a car is missing, and some become null. Check the publisher's flags and trip/stop joins |

Occupancy is how full a train is **while onboard**. A stop's onboard load is not the number of people who boarded there. Show measured-trip coverage and distinguish reported, estimated, and missing values. These sources do not establish a Subway occupancy measure.

## Railroad fares

Use the [official railroad fare policy](https://www.mta.info/fares-tolls/lirr-metro-north), supported fare PDFs, and a checked station-to-zone mapping. Prices and policies can change; a sample is a design check, not a promise of today's fare.

| Checked pair and source | Example table values | Condition |
| --- | --- | --- |
| [LIRR Penn Station to Babylon, Zones 1–9](https://www.mta.info/document/194866) | Peak one-way **$18.25**; off-peak **$13.50**; weekly **$126.75**; monthly **$356.50** | PDF states January 4, 2026 effective date; check the rule and version before display |
| [Metro-North Grand Central to White Plains, Zone 4](https://www.mta.info/document/194931) | Peak **$13.75**; off-peak **$10.25**; weekly **$96.50**; monthly **$271.50** | The checked PDF did not print an effective date; retain access date and recheck current applicability |
| [Metro-North Grand Central to Stamford, Connecticut Zone 16](https://www.mta.info/document/194941) | Peak **$17.75**; off-peak **$13.25**; weekly **$124.25**; monthly **$349.50** | Connecticut section states July 1, 2026; New York section can use a different date |
| [Harlem/Hudson intermediate, Zones 4–6](https://www.mta.info/document/194936) | One-way **$6.50**; weekly **$39.50**; monthly **$114.50** | Intermediate-trip table; do not invent a peak price where the rule has one ordinary fare |
| [New Haven intermediate, Zones 16–17](https://www.mta.info/document/194946) | One-way **$3.50**; weekly **$24.00**; monthly **$69.50** | Intermediate-trip table; effective date and applicable rule need checking |

The proposed calculator must show only supported origin/destination and fare products, with the exact source and effective or access date. Ticket recommendations and historical prices require more evidence. Fare **entries** from the hourly family are counts of validations, not these ticket prices or revenue.

## Stations, branches, and calendar

Sources: [Subway stations and complexes](https://data.ny.gov/d/5f5g-n3cz), [physical stations](https://data.ny.gov/d/39hk-dx4f), [rail stations](https://data.ny.gov/d/wxmd-5cpm), and [rail branch map](https://data.ny.gov/d/2vcb-zrh4).

A checked reference snapshot had **472 distinct Subway station IDs, 21 SIR IDs, 126 LIRR station codes, and 112 Metro-North station codes**. These are reference counts with a date and scope, not verified full-network passenger counts. The checked Metro-North station list omits West-of-Hudson lines; the branch map also contains non-passenger groupings. Do not show an unqualified network or branch total from those rows.

Keep source-specific identifiers and record the reference snapshot. Check every join before publishing a mapped station or branch. Interpret travel and payment dates in **America/New_York**, including daylight-saving missing and repeated hours. Fare peak rules, entry-analysis peak windows, and punctuality day types are separate definitions.

The planned LIRR occupancy history has been reported complete on AWS; the [Level 5 occupancy record](../../Level_5_Operations/lirr_occupancy.md) lists its coverage and measured checkpoints. The five fare PDFs have an AWS Bronze snapshot, and terminal and intermediate zone-price Silver tables have been checked. Rail stations and the [other planned network references](../../Level_5_Operations/network_references.md) now have AWS Bronze and Silver snapshots. See the [fare progress record](../../Level_5_Operations/railroad_fares.md).
