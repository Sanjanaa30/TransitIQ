# TransitIQ — Phase 4 final review

**Status (2026-11-11): Design review updated for live alerts.** The user selected GTFS-Realtime current service alerts for the first alert feature instead of archived-alert trends. This reviews definitions and source fit; it does not claim that the GTFS-Realtime integration, other pipelines or dashboard metrics have passed validation.

Read this in order: [01 — scope and decisions](01_scope_and_decisions.md) says what we agreed to build; [02 — sources by tab](02_data_sources_by_tab.md) identifies the source for each feature; [03 — metrics and data model](03_metrics_and_data_model.md) defines row grains, relationships, calculations and safeguards. This file checks whether those definitions support the first four analytics tabs.

## 1. Phase 4 completion checklist

| Subphase | Review finding | Design status |
| --- | --- | --- |
| 4.1 — One-row meaning | Monthly service-month, daily mode-day, hourly mode-complex-hour-payment-fare, alert update/thread/event candidates, published OTP groups, LIRR trip/stop occupancy, fare-table entries, and current station/branch records are described in 03. | **Defined for selected sources.** Candidate keys and full-period coverage still need pipeline checks. |
| 4.2 — References | Service labels, physical station versus complex, railroad `(railroad, code)`, branch crosswalk need, and month/day/local-hour rules are described. | **Defined with coverage limits.** Current Metro-North station reference omits West-of-Hudson stations; passenger-branch count remains conditional. |
| 4.3 — Events and revisions | Archived modern `(agency, event_id)` and legacy `(agency, status_id)` relationships remain research. The first alert feature instead needs GTFS-Realtime feed/entity, route/service and timestamp checks. | **Historical model deferred.** Live feed parsing, mapping, snapshot hosting and freshness are planned, not implemented. |
| 4.4 — Formulas and denominators | Monthly growth/recovery, observed-day averages, hourly entry shares, service-specific OTP, occupancy and checked fare lookups have calculation rules. Other metrics are explicitly conditional or unsupported below. | **Defined for initial metrics; gates recorded for the rest.** |
| 4.5 — Value states | Published estimate, actual zero, missing, later forecast, possible projection and unsupported are distinct. Estimated LIRR stop loads have their own quality state. | **Defined.** Never replace missing with zero or label a forecast as observed. |
| 4.6 — Bronze/Silver/Gold | Each selected family has raw preservation, checked/typed transformation and publishable-output responsibilities in 03. | **Designed.** Delta Lake and Databricks remain later implementation choices. |

**Review conclusion:** Phase 4 has a workable *design* for the first dashboard if the conditional and unsupported features below are hidden or labelled exactly as stated. The November 11 decision replaces the archived-alert fallback with a planned latest-alerts snapshot. Source validation during ingestion is still required before any output is published. Other Phase 4 design details remain subject to their documented checks.

## 2. Tab 1 — Operations & Disruptions

| Planned output | Phase 4 decision | What can appear in the first dashboard |
| --- | --- | --- |
| Latest service alerts | Fetch and decode the MTA GTFS-Realtime Service Alerts feed in a scheduled backend job; verify route/service mapping and feed timestamps; serve a snapshot from our hosting. | **First alert feature, planned.** Show notice text, supported service, capture time and stale/unavailable state after launch checks. No completed feed integration yet. |
| Historical alert trend and total | Archived alert rows and revisions cannot be treated as distinct disruptions. Earlier source checks remain documented in 03. | **Outside the first dashboard.** No archived-alert trend, update-count fallback or “Total Disruptions” card. |
| Planned versus unplanned, cause, average/longest duration, peak-hour disruptions | Status text can change within an event; cause and resolved duration need separate validation. | **Outside the first dashboard.** Reconsider only with a reviewed source and method. |
| Most affected line/branch and affected-station map | A current notice may name several routes, but the feed-to-reference mapping is unverified. | **Outside the first dashboard.** The initial panel may show affected routes only after the identifiers are checked. |
| Current reliability/OTP, best/worst line, reliability trend | Use each service's published OTP at its own line/territory and month grain. Subway terminal OTP differs from rider-journey performance; Metro-North has territory totals, not a checked whole-network total. | **Initial candidate after source quality checks.** Label it **latest published** month and exact measure, not live status or a cross-service score. |
| Estimated passengers affected, normalized disruption rate, weather association | No verified affected-passenger measure, matched scheduled-trip denominator or weather alignment exists. | **Outside the first dashboard.** |

SIR mapping in the GTFS-Realtime feed is not yet verified. An absent or stale notice is **not** evidence of zero SIR disruptions. Tab 1 can still show the separately published SIR OTP trend. The [MTA feed terms](https://www.mta.info/developers/terms-and-conditions) require our own hosted copy and a lag notice when displayed real-time data trails the MTA data by more than one minute.

## 3. Tab 2 — Rider & Ridership Explorer

| Planned output | Phase 4 decision | What can appear in the first dashboard |
| --- | --- | --- |
| Total ridership, year-over-year growth, 2019 recovery and monthly trend | Use the **monthly published estimate** for complete-month selections. Compare the same months and service scope; the published Subway grouping includes SIR. | **Defined; validate refreshed source before publication.** Label Subway scope; never add its total to the separate SIR estimate. |
| Arbitrary-date total, average daily, busiest day, weekday/weekend trend and weekend share | Use **daily estimates** from March 2020 onward. Divide by eligible non-null days and show coverage. A partial-date total is labelled `Estimated ridership over observed days`, not the published monthly total. | **Initial candidate after quality checks.** SIR comparisons including its 32 older blank weekend days remain conditional or use a stated complete-date subset. |
| Peak share, busiest hour, busiest station, latest station demand | The hourly source measures estimated fare entries at **station complexes**, not unique passengers or line boardings. Peak share uses the confirmed entry-analysis clock windows and the same observed-hour denominator. | **Initial candidate for measured Subway complexes.** SIR views must say **St George/Tompkinsville fare-control locations only**; no all-SIR station ranking. Say **latest published**, never live count. |
| LIRR highest-occupancy trip/stop, maximum rate and trips over 80% | Trip maxima and onboard stop loads have different grains. Rank only supported measured trips/stops and separate fully reported, estimated and unavailable loads. | **Initial candidate after key/coverage/quality checks.** A crowded onboard stop is not a high-boarding station. Stop-level history begins 2024; trip-level begins July 2022. |
| Metro-North peak/off-peak ridership, LIRR peak/off-peak system ridership | Selected monthly/daily railroad ridership lacks hour or an eligible peak split. OTP and LIRR onboard occupancy cannot supply a system ridership split. | **Unsupported by selected sources; hide.** Calendar weekday/weekend ridership is available from daily data. |
| Coming-week hourly entry forecasts and “busier than usual” comparisons | Forecasting belongs to Level 7. Use supported Subway complex-hour entries, a defined same-complex/weekday/hour baseline, and time-ordered evaluation. The weekly source does not support a live next-hour forecast by itself. | **Not in first dashboard.** Publish only after the [Level 7 plan](../Level_7_Forecasting/README.md) passes its coverage and accuracy checks; SIR-wide forecasts remain unsupported. |

## 4. Tab 3 — General Service Overview

| Planned card or highlight | Phase 4 decision | What can appear in the first dashboard |
| --- | --- | --- |
| Total, average daily, year-over-year growth, recovery versus 2019 | Reuse Tab 2's exact source, time grain, unit and coverage rule. | **Initial candidates.** A 2026 comparison uses matching 2019 months, never full-year 2019 against partial-year 2026. |
| Number of stations and network map | Current reference gives **472 distinct Subway station IDs** and **21 SIR station IDs**. LIRR has **126 listed station codes**; the **112 Metro-North codes omit West-of-Hudson** stations. | Show only a **reference-date-labelled, accurately scoped** count/map. Do not label 112 a complete Metro-North network total. |
| Number of lines/branches | Station `branch` labels and the 20 rail-map records include non-passenger groupings; their codes do not directly match every metric source. | **Conditional; hide** the networkwide count until each service's passenger-line definition and crosswalk are approved. |
| Latest reliability, reliability trend and line/branch highlights | Reuse Tab 1's service-specific official measure and reporting month. Metro-North East/West territory rows are separate; the selected source lacks a checked 2019 Metro-North OTP baseline. | **Initial candidates after source checks**, with explicit service/territory and measure labels. |
| Current alerts | Reuse Tab 1's hosted GTFS-Realtime snapshot and freshness state. | **Planned status/link only.** No historical disruption count or alert-record fallback. |
| Subway busiest line and Wait Assessment; SIR-wide busiest station and Mean Distance Between Failures | Complex entries cannot identify a busiest line; Wait Assessment and SIR failure-distance have no selected source; checked SIR entries cover two locations only. | **Unsupported by selected sources; hide** these highlights. Subway Customer Journey Time Performance is a separate selected metric. |
| LIRR occupancy and Metro-North late-train highlights | LIRR trip/stop coverage and load quality must be shown. Metro-North trains over 15 minutes late are countable where a unique territory-month exists; August 2026 has conflicting values. The average-delay field's unit is unverified. | **Conditional.** Hide August 2026 Metro-North reliability values and average-delay card until resolved. |

## 5. Tab 4 — Fare Intelligence

| Planned output | Phase 4 decision | What can appear in the first dashboard |
| --- | --- | --- |
| Subway/SIR total fare entries, OMNY and MetroCard, adoption rate, fare-category shares, top entry location | Sum eligible hourly `ridership` estimates at measured complexes; transfers are already included. OMNY share uses OMNY ÷ (OMNY + MetroCard) within the same dates/mode/locations. Category labels must be checked across releases. | **Initial candidate for Subway; measured-location-only candidate for SIR.** Label entries as estimated, not unique riders or fare revenue. Hide categories not supported for a selected service/date. |
| Current LIRR/Metro-North station-pair fare, peak/off-peak one-way, premium, weekly/monthly and zone | Use a checked station-zone pair, applicable official table section and ticket rule. Peak premium is subtraction only when both fares apply; an intermediate one-way fare may have no peak premium. | **Only checked station pairs and ticket types** may appear. A missing printed effective date remains missing; show source/access date. West-of-Hudson pairs remain conditional. |
| Break-even trips and recommended ticket | Requires dated trip frequency, mixed peak/off-peak prices, validity period, eligibility, discounts and exceptions. | **Conditional; hide** until those assumptions and rules are tested. |
| Historical 2019–2026 fare lookup | A current table does not establish historical prices. | **Not in first dashboard.** Hide the analytics year/date filter on the current fare calculator; show its own fare-table version. |

## 6. Filter and normalization rules shared by the tabs

| Source grain | Filters it can support | Filters it cannot create |
| --- | --- | --- |
| Monthly service estimate | Service, complete month, year | Day, weekday/weekend, hour, station, peak share |
| Daily mode estimate | Service, travel date, weekday/weekend | Hour, station, peak share |
| Hourly complex entry | Subway or measured SIR mode, date/hour, confirmed entry-analysis period, measured complex, payment/fare category | Unique passengers, line boardings, all SIR stations, live count |
| GTFS-Realtime alert snapshot | Verified service/route, current notice text and feed/capture time | Historical incident counts, durations or a 2019–2026 trend |
| Published OTP or journey metric | Its published month, line/branch/territory and source period | Arbitrary day/hour or a different source's period definition |
| LIRR occupancy | Supported trip, stop, branch, service date and scheduled time where validated | Station boardings or systemwide peak ridership |
| Current railroad fare table | Covered railroad, origin/destination, zone, ticket type and applicable current fare version | Automatic historical price from a 2019–2026 dashboard date filter |

Every Gold metric will carry its **source, unit, service/geography, coverage dates, calculation rule, eligible row count or denominator, and refresh/extraction date**. Raw row count is not ridership, distinct disruptions or trains. Missing values are not zero. Cross-service OTP percentages are not a single comparable reliability score. A forecast or projection is never presented as an observed value.

## 7. Sign-off decision

The Phase 4 **data-model design** now includes a planned live-alert panel alongside validated monthly/daily ridership, supported hourly entries, service-specific published reliability, quality-labelled LIRR occupancy and checked current fare pairs. The alert panel requires feed parsing, hosted publication, service mapping and freshness checks. Historical alert analysis is outside the first dashboard. Conditional and unsupported cards above stay hidden until their evidence gates pass. Full-period source quality, joins, publisher revisions and clock-change behavior are checked during pipeline construction, not assumed complete from the small Phase 4 samples.

The November 11 live-alert decision is recorded. Other Phase 4 metric decisions remain subject to their documented evidence gates. No bulk source download, Azure resource or website deployment is part of this review.
