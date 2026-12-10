# TransitIQ interview guide

Start here if you need to explain the project to someone new. These notes describe the implementation and recorded results as of **December 10, 2026**. They use plain language first, then the technical detail an interviewer may ask for. The website is deployed at [transit-iq-chi.vercel.app](https://transit-iq-chi.vercel.app/).

## The 30-second answer

TransitIQ is an independent analytics website for New York transit. I collected selected public MTA data, checked it, stored reproducible versions in AWS, and turned it into interactive views for ridership, service performance, fares, alerts, and station usage. I also tested forecasting models for Subway station entries and SIR on-time performance. The main lesson was to keep each number tied to its source, unit, date, and limitations; attractive charts are useful only when the underlying comparison is valid.

## Read in this order

1. [Project and questions](01_PROJECT_AND_QUESTIONS.md) — what problem the site solves and what each page answers.
2. [Data and pipeline](02_DATA_AND_PIPELINE.md) — sources, AWS flow, and quality checks.
3. [Dashboard and results](03_DASHBOARD_AND_RESULTS.md) — what is actually visible and how to interpret it.
4. [Machine learning](04_MACHINE_LEARNING.md) — what was trained, how it was tested, and the real scores.
5. [Interview practice](05_INTERVIEW_QA.md) — short answers you can say aloud.

The [Vercel deployment guide](DEPLOYMENT_VERCEL.md) is a separate practical checklist. Code and full project setup are in the [root README](../README.md). Earlier research and proposals remain in the repository's docs folder, but this guide is the concise account of the implemented project.

## Words to know

| Word | Meaning here |
| --- | --- |
| Source data | Public MTA records, with their own reporting dates and definitions. |
| Bronze | A saved source response plus a manifest saying what was fetched. |
| Silver | Cleaned, typed records, often stored as compact Parquet. |
| Gold | Checked, versioned results ready to answer a specific question. |
| Website export | Small JSON files copied from reviewed results into the React site. |
| Station complex | A connected Subway station area. One complex can serve several lines. |
| Estimate | A modeled or published approximation; it is not a count of unique people. |
| Backtest | A prediction of past periods using only information available before each period, followed by comparison with what was later observed. |

**One rule throughout:** a missing value is not zero, and a saved snapshot is not live data.
