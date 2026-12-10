# Level 7: Subway station usage and forecasts

**Status on December 5, 2026:** Historical station-wide forecast comparisons and grouping checks are complete. A three-complex experimental baseline forecast and 316 named historical usage groups are saved in S3 Gold. The 330-complex CatBoost forecast remains a local preview. Regular refresh remains off.

## Questions

| Question | Method |
| --- | --- |
| How many estimated entries might a selected Subway complex have each hour next week? | Hourly forecast |
| Which future hours might be busiest, including our defined peak hours? | Compare those hourly forecasts |
| Might an hour be busier than usual? | Compare its forecast with the same complex's weekday-and-hour baseline |
| Which eligible complexes might be busiest at a selected future hour? | Rank their forecasts for the same hour |
| Which complexes have similar daily usage patterns? | Group normalized historical hourly profiles |
| How accurate have forecasts been? | Compare historical test-week forecasts with later published estimates |

The first four questions reuse one set of hourly forecasts. Ranking and peak comparisons do not require separate models. Station grouping is a separate unsupervised task. Live alerts and reinforcement learning are outside this level. A line information modal may show verified routes serving a complex, but entries cannot be assigned to individual Subway lines from the hourly source.

## Input boundary

Use the approved S3 Silver Parquet files. Where an `hourly_complex_hour` Glue partition exists, read its selected version; otherwise require exactly one saved Gold version for the month and verify its quality report and Silver hash. One row is one measured complex and local hour, with an **estimated fare-entry count**. It is not a count of unique riders or a live count. Saved history includes April–December 2019, all of 2020 and 2021, all of 2025, and January–October 2026. The 2022–2024 gap is deliberate. The other 2025 onward months retain an earlier source revision than the reviewed October 2026 partition, so every model run must record exact input versions and coverage.

## Actual forecast mechanism

The 424 Subway complexes found in the January–September 2026 screen are candidates, not 424 automatic forecasts. Read each needed monthly complex-hour Silver file once, check it against quality and Gold, then assess each complex's complete hour coverage and past forecast error. Forecast only complexes that pass a documented eligibility rule; report historical usage without a forecast for the others. The forecast target is a **complex's estimated entries in each future local hour**. Route information may label the complex, but this source cannot divide its entry count among the lines serving it.

Each forecast uses recent hours from that same complex. The current candidate predicts a usual hour from the median of the matching weekday and hour in eight earlier weeks; a tested holiday rule can substitute recent Sundays on specified holidays. Save a versioned Gold forecast with input versions, source-through date, issue time, horizon, error results, and uncertainty labels. The dashboard must show those dates. A coming-week forecast requires recent approved source data; the checked history currently ends in October 2026.

## Work order

1. **Screen station coverage.** Read the active hourly partition for each selected month and its checked Gold summary. Choose a complex that appears consistently. Then inspect its daily and local-hour gaps in Silver before training.
2. **Build the simple forecast.** Use the recent observed value for the same weekday and hour as the baseline. Test it on historical weeks, including a held-out October 2026 week.
3. **Compare supervised models.** Evaluate Ridge regression and histogram gradient boosting against the baseline using time-ordered splits. Use only features known when a forecast would have been made. Select the simplest model that improves held-out accuracy, or keep the baseline.
4. **Expand carefully.** Forecast only complexes that meet coverage and accuracy requirements. Derive busiest-hour, peak-window, above-usual, and cross-complex rankings from the same hourly predictions. Define peak windows as analysis windows, separate from fare rules.
5. **Group stations.** Cluster normalized weekday and weekend hourly profiles with K-means. Review group stability and give groups plain-language descriptions based on their observed patterns.
6. **Publish a checked version.** Save forecasts, baselines, model and input versions, evaluation metrics, eligible-complex list, source-through date, generation time, and station groups. A stale source, failed quality gate, or weak evaluation blocks a new publication; keep the previous approved version with its date.

New York daylight-saving changes can create missing or repeated local hours. Keep an unambiguous instant for each prediction and a separate local display label. Do not fill a missing observed hour with zero. A current-hour forecast is still a prediction, not a measured live count.

## First read-only step

From the project root, run this after your `transitiq` AWS profile is available:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.inspect_hourly_coverage --start-month 2026-01 --end-month 2026-09 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The command reads active Glue partition pointers where present, or a sole saved S3 version, and checks monthly Gold summaries. It prints candidate complex IDs and rough monthly observed-hour coverage. It does not query Athena, train a model, download detailed hours, or write to S3. The suggested ID is only a candidate; the next step must inspect its daily gaps before choosing a training period.

**First result:** The January–September 2026 screen found 424 Subway complexes present in all nine months. Complex `611` had at least 99.9% of nominal local-hour labels in each month and 36,338,515 estimated entries across the period. This is a coverage candidate, not a live count or a model result. The verified station reference connects complex `611` to Times Sq–42 St.

Check its exact saved station-hour rows, including the approved October test month:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.inspect_station_hours --station 611 --start-month 2026-01 --end-month 2026-10 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

This second command downloads the active monthly Silver Parquet files, checks their hashes against quality reports, reconciles station totals to Gold, and prints days with a number of local-hour labels other than 24. It remains read-only and does not run Athena. October stays outside the initial training period so it can be used for historical testing.

**Station result:** Complex `611` passed this check for January–October 2026: 7,295 approved station-hour rows. Every ordinary day had 24 observed local-hour labels. March 8 had 23 because clocks moved forward. October has 744 observed hours and uses approved Bronze set `6169ed3b46c49e88`. This makes `611` suitable for the first complete-week baseline test; it does not establish model accuracy.

Test the simple baseline on October 1–7, 2026:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.backtest_hourly_baseline --station 611 --test-start 2026-10-01 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

For each test hour, this baseline predicts the median estimated entries from the same weekday and hour in the preceding eight weeks. The test week is excluded from every prediction. The command prints mean absolute error, weighted absolute percentage error, weekday and weekend errors, and the five predicted busiest hours. It reads only the needed approved Silver months and writes nothing. This is a **historical** test, not a forecast for the current week.

**First baseline result:** For complex `611`, October 1–7, 2026 had 168 tested hours. The same-weekday/hour median had a mean absolute error of 351.2 estimated entries per hour and weighted absolute percentage error of 5.9%. These figures use observations through September 30. They are a hindsight benchmark: the hourly source posts weekly, and we have not established that the September 30 observations or their present revisions were available when an October 1 forecast would have been issued.

Check four October weeks under an explicit **seven-day assumed availability gap**:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.backtest_hourly_baseline --station 611 --test-start 2026-10-01 --test-weeks 4 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

For the first test week, this uses July 30–September 23 observations; for each later week, the cutoff moves forward seven days. The seven-day gap is a sensitivity assumption, **not** proof of exact past publication timing. The saved dataset may also include later source corrections. Compare models against this same cutoff and source version before choosing one.

**Four-week result:** Complex `611` passed 672 tested hours, October 1–28, 2026. Overall mean absolute error was 449.8 estimated entries per hour and weighted absolute percentage error was 7.5%. Weekly WAPE rose from 6.2%, to 7.4%, 7.9%, and 8.3%; weekday MAE was 473.4 and weekend MAE was 391.0. The first week used observations only through September 23. This is the reference baseline for a model comparison under the same assumed availability gap and the same approved source versions; it is not a live forecast or verified historical publication snapshot.

Compare two fixed supervised models with that baseline:

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements-ml.txt
& .\.venv\Scripts\python.exe -m src.transitiq.ml.compare_hourly_models --station 611 --test-start 2026-10-01 --test-weeks 4 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The first command installs scikit-learn in the project virtual environment. The second reads the same four approved monthly Silver files and reports baseline, Ridge regression, and histogram gradient boosting errors for each week and overall. Both models use only the future hour's known weekday, hour, and date, with eight weeks of earlier observations for training. It writes no S3 objects. Select a model only after comparing its error and inspecting whether any gain holds across weeks; the seven-day source-availability gap remains an assumption.

**October model comparison:** On the 672 complex `611` hours, baseline MAE/WAPE was 449.8/7.5%; Ridge was 652.3/10.8%; histogram boosting was 395.5/6.6%. Histogram boosting beat the baseline in three of the four weeks but lost in October 8–14 (8.9% versus 7.4% WAPE). Ridge did not improve the baseline. No model has been selected or published from one station-month comparison.

Next, test the full available 2026 period with the same fixed models and seven-day assumed gap:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.compare_hourly_models --station 611 --test-start 2026-01-01 --test-end-exclusive 2026-11-01 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

This reads approved history beginning in late October 2025, trains a fresh model for each seven-day test period, and covers January 1–October 31, 2026. The final test period is October 29–31. It reports each period, monthly weighted errors, and overall errors without writing to S3. Some 2025 months have no Glue partition; the reader uses their sole saved S3 version after checking Gold, quality, and the Silver hash. If a month has multiple saved versions without a Glue pointer, it stops rather than guessing. March 8 has 23 local-hour labels because the clock skips 2 a.m.; the runner expects this exact gap and rejects other missing hours. The expected total is 7,295 observed local-hour labels if the saved station history remains unchanged. The seven-day publication gap is still an assumption; this run is a retrospective comparison, not a reconstruction of every historical source release.

**January–October result:** The complete run passed all 7,295 observed local-hour labels for complex `611`. Overall baseline MAE/WAPE was **529.6/9.5%**; Ridge was **749.4/13.4%**; histogram boosting was **617.3/11.0%**. The baseline had lower monthly WAPE than both trained models in eight months; August tied boosting at 7.0%, and boosting won October at 6.9% versus baseline 8.0%. January was difficult for all three (baseline 20.6%, Ridge 22.1%, boosting 25.7%). The October-only win does not justify selecting boosting for this station's year-round forecasts. Keep the baseline as the current candidate for complex `611`; no forecast has been published.

Next, check whether the same conclusion holds for another high-coverage Subway complex, `607`, using the same dates and gap:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.compare_hourly_models --station 607 --test-start 2026-01-01 --test-end-exclusive 2026-11-01 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The reader validates all required monthly station-hour coverage before fitting each week. A missing hour or ambiguous saved version stops the comparison. This is still a retrospective check; the seven-day availability gap and current source revision are not historical publication snapshots.

**Second station result:** Complex `607` also passed 7,295 hourly comparisons for January–October 2026. Baseline MAE/WAPE was **318.8/10.4%**; Ridge was **473.1/15.4%**; histogram boosting was **350.7/11.4%**. The baseline had the lowest monthly WAPE in January–September; boosting won October (7.5% versus baseline 9.7%). January again had high error for every method (baseline 23.8%). Across the two checked complexes, the simple baseline remains the candidate; the trained models have not shown a consistent full-period improvement. Do not generalize this result to all complexes or publish a station ranking from only two evaluations.

Inspect the January baseline misses before changing the model:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.inspect_baseline_errors --stations 611 607 --month 2026-01 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

This reuses the same weekly cutoff and prints each station's five dates and five hours with the largest absolute misses. It reads approved S3 files without writing or fitting another model. High-error dates are clues to investigate, not evidence of a particular cause by themselves.

**January error inspection:** The read-only check reproduced baseline WAPE of 20.6% for complex `611` and 23.8% for `607`, each across 744 hours. Both stations' five largest-error days were January 1, 19, 24, 25, and 26, 2026 (in a different order). Together those five days contributed about 43% of `611`'s and 40% of `607`'s January absolute hourly error. The baseline predicted much more traffic than was later observed on these dates. [OPM lists January 1 and 19 as federal holidays](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/). [NWS documents a major NYC-area winter storm on January 25–26](https://www.weather.gov/okx/20260125_26), and [NYC Emergency Management issued a hazardous travel advisory for those days](https://www.nyc.gov/site/em/about/press-releases/20260123_pr_nycem_issues-hazardous-travel-advisory.page). These events plausibly explain much of the shared error, but the date match alone does not establish the cause of each station-hour change, particularly January 24.

Keep all these hours in overall accuracy. For evaluation, report ordinary days, known holidays, and disruption days separately. A future forecast may use a holiday calendar known in advance; it must not use the storm's observed outcome or later alert information as if it had been known at prediction time. Flag forecasts during unusual conditions as uncertain until a tested weather or alert input is available.

Test one simple, read-only holiday rule for the two checked complexes:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.compare_holiday_baseline --stations 611 607 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

This experiment uses the [2026 OPM federal holiday calendar](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/), whose dates can be known before a forecast is issued. On those dates only, it substitutes the median of recent Sunday values at the same hour; on all other dates it keeps the original weekday-hour median. It compares both rules on every January–October 2026 hour, reports all-day, holiday, other-day, January, and each-holiday errors, and writes nothing. The storm days remain in both overall scores. A Sunday pattern is only a hypothesis for holiday travel; no adjustment is selected until the results show whether it helps across multiple holidays and stations.

**2026 holiday experiment:** For `611`, overall WAPE changed from 9.5% to 9.0%; listed-holiday WAPE from 46.5% to 22.7%; other-day WAPE stayed 8.7%. For `607`, overall WAPE changed from 10.4% to 9.9%; listed-holiday WAPE from 45.8% to 24.4%; other-day WAPE stayed 9.6%. The Sunday proxy improved six of eight listed holidays at both stations, but worsened Juneteenth and Columbus Day at both. January improved to 17.9% at `611` and 20.7% at `607`; the storm-related errors remain. This rule is still an exploratory candidate, not a selected production forecast.

Check the same fixed rule on a different year, April–December 2025, using the [2025 OPM calendar](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/):

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.compare_holiday_baseline --stations 611 607 --test-start 2025-04-01 --test-end-exclusive 2026-01-01 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

January–March 2025 provide the first eight-week training windows; earlier 2024 hourly history is intentionally absent. The 2025 run reads approved Silver, reports holiday and overall errors, and writes nothing. A good 2026 result alone cannot establish that every federal holiday has Sunday-like Subway use.

**2025 run adjustment:** The first attempt stopped in a training window spanning the spring clock change: 1,344 saved labels appeared where the checker had assumed 1,343. The reader now accepts an extra saved 2 a.m. label on that spring-change date only; it still rejects other missing or unexpected hours. The complete rerun passed, confirming the saved extra label was the permitted one. The source label's interpretation remains uncertain; the saved data was not changed.

**2025 holiday result:** Both stations passed 6,600 tested hours from April–December. For `611`, overall WAPE changed from **8.1% to 7.5%** and listed-holiday WAPE from **50.4% to 25.2%**. For `607`, overall WAPE changed from **8.9% to 8.4%** and listed-holiday WAPE from **53.8% to 29.3%**. Other-day scores were unchanged at 7.1% and 7.9%, respectively. Memorial Day, Independence Day, Labor Day, Thanksgiving, and Christmas improved substantially at both stations. Columbus Day and Veterans Day worsened at both; Juneteenth improved slightly at `611` but worsened at `607`.

Across the two stations and two tested periods, using recent Sundays on every listed federal holiday improves aggregate error, but some named holidays clearly do not follow a Sunday pattern. Keep the weekday-hour baseline for ordinary days. Treat the Sunday holiday adjustment as a candidate with a high-uncertainty label, rather than assuming it is reliable for every holiday. The next implementation step is a versioned forecast builder for a small eligible station set; a current-week forecast also requires a checked source-through date close enough to the forecast issue date.

Start the all-complex screen with the approved July–October 2026 files:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.screen_all_stations --test-month 2026-10 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The script downloads each needed monthly Silver file **once** and reconciles every Subway complex with Gold. It scores the October baseline in five rolling periods, including October 29–31, for every complex with complete input hours. It reports how many complexes fall below illustrative 10%, 15%, and 20% error marks, and writes every result to local `outputs/ml/station_screen_2026-10.csv` (ignored by Git). These marks are descriptive, not an eligibility decision. No S3 file, Athena table, or public forecast changes.

**October all-complex screen:** The four approved monthly files contained 425 distinct Subway complex IDs in their union. Of these, **180** had every required historical and October local-hour label for the baseline comparison and received a score. Among the 180, 24 scored at most 10% WAPE, 127 at most 15%, and 167 at most 20%. Complex `611` scored 8.00% and `607` 9.66%, matching their prior October checks. The local CSV records **244 `coverage_gap` results** and **one `missing_month` result**. Of the 244 gaps across all four loaded months, 29 complexes missed 1–2 hours, 88 missed 3–24, and 127 missed more than 24. In the October test month itself, 169 of these complexes missed at least one hour; the other 75 had complete October hours but gaps in earlier training data. Complex `501` lacked July, August, and October. Twenty scored complexes also had a gap elsewhere in the four full calendar months, outside the hours needed by their strict rolling comparison. A missing source hour is unknown, not a recorded zero. The 245 unscored complexes are not yet judged ineligible. October alone is not sufficient to set a year-round accuracy threshold.

The screen now writes exact `expected_hours`, `observed_hours`, `missing_hours`, `extra_hours`, and `test_missing_hours` counts to the same CSV. Rerun the command above to replace the local report and see how many complexes have small versus large gaps. These counts cover all four loaded calendar months; the strict baseline may require only part of July. Do not substitute zero for a missing source hour or score incomplete test months as if they were complete.

For a broader historical check, screen January–September 2026 in one run:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.screen_station_history --start-month 2026-01 --end-month 2026-09 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

This reuses each approved monthly Silver file across rolling tests and writes two local reports: one station-month row for every attempted comparison and one station summary. The summary's WAPE covers **scored months only**; `months_scored` must equal nine before treating it as a January–September result. October remains a separate previously reviewed check. This command reads S3 and Glue but writes nothing to either.

**January–September 2026 screen:** The read-only run inspected 425 complexes across the approved monthly files. Only **44** had complete baseline comparisons in every one of the nine test months. The number scored by month was 177, 171, 64, 61, 59, 155, 178, 190, and 188. The sharp March–May decline reflects the strict no-missing-hour requirement; the report shows many March failures with missing source-hour labels around March 28, but it does not establish why those source labels are absent. Of the 44 fully scored complexes, 42 also passed October's complete-hour test. Using **15% WAPE as an illustrative review mark**, 35 of those 42 were at or below the mark in both January–September overall and October. This is a preliminary shortlist, not an eligibility threshold or a public forecast. Complex `611` scored 9.64% over January–September and 8.00% in October; `607` scored 10.45% and 9.66%, respectively. Monthly error spikes, including January, still matter. Do not treat a partial-period WAPE as if it covered missing months.

Build a **local historical preview** for November 2–8 using three fully screened complexes:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.forecast_preview --forecast-start 2026-11-02 --stations 611 607 612 --availability-gap-days 7 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The command checks the approved August–October Silver files once each, requires all eight weeks of training labels for every selected complex, and writes `outputs/ml/forecast_preview_2026-11-02.json`. Each predicted hour has both a New York local label and an unambiguous UTC hour, so autumn's repeated 1 a.m. can be represented separately. It uses the ordinary weekday-hour baseline; the experimental holiday rule is not applied. The output is labeled `historical_preview`, records exact source set IDs and the training cutoff, and writes nothing to S3. It does not establish what was available on the historical issue date and must not be shown as a current forecast. A live coming-week forecast needs newer approved data and a checked freshness rule.

**Preview result:** The checked local JSON has 168 unique hourly timestamps for each of complexes `611`, `607`, and `612` on November 2–8. It records the approved August–October set IDs, training dates August 31–October 25, and `historical_preview` status. The predicted busiest hour for `611` and `607` is November 4 at 5 p.m.; for `612` it is November 3 at 5 p.m. These are model outputs, not observed November entries or a forecast for the present week.

## Build the first actual forecast output

The forecast command now has a `--publish` mode. It accepts only the three reviewed initial complexes (`611`, `607`, `612`), a forecast beginning within seven days, and a training cutoff no more than ten days old. It verifies the approved Silver input, writes a local copy, then saves an immutable Gold `forecast.json` and completion `manifest.json` in S3. The manifest records the model, input set IDs, source cutoff, row count, and SHA-256. The dashboard should read only versions with a passed completion manifest and display their generation and source-through dates. The output is marked **experimental** because unusual days can produce large misses.

The backend reader in `src/transitiq/ml/read_hourly_forecast.py` finds the latest completed version for a forecast start date. It checks the manifest hash, station IDs, every UTC and New York hourly label, nonnegative estimates, and the source cutoff. It refuses an expired forecast by default. After a fresh Gold version exists, use it to show the forecast and its source date; a failed read should display no current prediction.

As of December 4, the approved hourly history ends in October, so the publisher correctly blocks a current-week forecast. The next backend action is to load and approve November 2026 hourly summaries using the existing monthly Bronze-to-Gold workflow. If November source data is complete and its Silver checks pass, a December 7 forecast can use observations through November 29 under the seven-day availability-gap assumption. The new `--publish` switch is the real output step; the historical November preview must stay local. Hourly scheduling remains off until the dashboard is ready.

**December 4 source check:** The first eight November three-day Bronze windows (November 1–24) were saved. The next window returned no grouped rows because the official hourly source's latest published timestamp was November 24 at 11 p.m. The November month completion manifest was not written, so November Silver, Gold, and a current forecast remain blocked by source availability. The monthly loader now checks the source's latest day before starting an upload and reports an incomplete month clearly. Rerun the November load only after the source reaches November 30; a new publisher revision may require re-collecting earlier windows for a consistent version.

**Immediate limited forecast path:** The forecast publisher can read the eight already saved November Bronze windows directly, recheck their manifests, hashes, both summary totals, and the independent source totals, and record each input manifest. This uses the **partial** November source through November 24, so the normal November Silver/Gold month remains unfinished. On December 4 only, a December 5–11 forecast with a ten-day assumed source gap has a source-through date of November 24 and meets the temporary ten-day freshness gate. It remains an experimental forecast with a clearly displayed source date; it cannot be presented as observed current station entries. This bounded path avoids waiting for November 30 while retaining the complete-month pipeline for later refresh.

**First published forecast:** On December 4, the bounded path saved a versioned Gold forecast for December 5–11 at `gold/ml/hourly-station-forecast/forecast_start=2026-12-05/version=20261204T164539984585Z-4c8cb956/`. It has 168 hourly predictions each for Subway complexes `611`, `607`, and `612` (504 rows total). The input set IDs are September `370dffd2cc4d184c`, October `6169ed3b46c49e88`, and partial November `06a26d627642242e` from eight saved Bronze windows. The model trained on September 30–November 24 and records November 24 as its latest used source day. Both local validation and a **live S3 read-back through the backend reader passed**. The read-back found the predicted busiest hours at 5 p.m. on December 9 for complex `611` (17,781.50 estimated entries), and at 5 p.m. on December 8 for `607` (13,948.50) and `612` (11,277.00). These are estimated fare entries, not live rider counts. The forecast is experimental and must display its source-through and generation dates.

## Train across all Subway complexes

The first published forecast uses a historical median, which is a baseline rather than a fitted supervised model. The earlier Ridge and histogram-boosting comparisons were limited to two complexes and did not beat that baseline across the full checked period. They do not answer whether a **shared** model trained across the network can improve forecasts. The compact approved Silver station-hour data already includes roughly 425 Subway complexes; reloading all 158 million detailed fare rows is unnecessary for this question. The current model experiment uses recent history from October 2025 through October 2026, not the pandemic-era years or the intentionally omitted 2022–2024 hourly releases.

Run the station-wide training job once:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.train_stationwide_model --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The job reads each approved Silver month once, considers every Subway complex, and builds features using only each station's earlier hours before an assumed seven-day source gap. It fits one shared histogram-boosting residual model on a deterministic sample of up to 400,000 eligible January–September 2026 hours to keep laptop memory and training time bounded. It scores **all available October hours** for which at least four earlier matching weekday/hour values exist, and reports stations with no score explicitly. The local report compares network-wide and per-station WAPE with the baseline and records input set IDs; the trained model stays in a local `joblib` file. Missing source hours are never set to zero. This is an actual supervised model training run, but it does **not** automatically replace the working baseline or publish a new forecast. That choice depends on October results and station coverage.

**First station-wide training result:** The job considered 425 source complexes; 424 contributed eligible training hours and all 424 present in October received a score. It reviewed 2,734,371 eligible January–September observed hours, fit on a bounded 400,000-row sample, and scored 311,641 October hours. Network-weighted WAPE was 13.70% for the baseline and 13.56% for the shared model. The model improved 286 of 424 scored complexes, but the overall gain is only 0.14 percentage points. Of the 424, 395 had at least 95% of October's nominal 744 hours scored; 254 had every hour scored. Complex `611` worsened from 8.00% baseline WAPE to 9.26% with the shared model, while `607` improved from 9.66% to 9.37% and `612` from 10.70% to 9.52%. This October result does not justify a blanket switch to the trained model. Keep the published three-complex baseline forecast as-is while establishing broader station coverage and checking model behavior on another period. The saved `joblib` model is local, not a published production artifact.

The user also requested a fit on **every eligible January–September 2026 station-hour**, rather than a 400,000-row sample. Use `--all-training-rows` with the same job to fit all 2,734,371 currently eligible rows. The code stores training features in compact float32 arrays to avoid millions of Python lists and writes separate `_all_rows` model and report files, leaving the sampled result available for comparison. This covers every available eligible row across all nine training months and all station IDs represented there; it does not fabricate missing hours or include the deliberately unloaded 2022–2024 hourly history. Fitting all rows may take longer and use more memory, and its October result still needs comparison before any model switch.

**All-row training result:** The full fit passed on all 2,734,371 eligible January–September hours from 424 contributing complexes; the source union contained 425. It scored the same 311,641 October hours across 424 complexes. Network WAPE was **13.60%** for the all-row shared model versus **13.70%** for the baseline and **13.56%** for the earlier sampled model. The full model improved 270 of 424 station scores relative to the baseline. At complex `611`, baseline/model WAPE was 8.00%/9.30%; at `607`, 9.66%/9.56%; at `612`, 10.70%/9.50%. More training rows did not improve the network-wide result over the 400,000-row sample. Keep the published baseline forecast until a stronger multi-period case exists for switching. The all-row model and report remain local review artifacts.

## Broaden forecasts and test useful model inputs

The forecast builder can now consider the complexes in the checked all-row October report. Its preliminary marks require at least 95% of October hours scored and no more than 25% October baseline WAPE; 378 complexes pass in the saved report. It checks each station's recent eight-week history again. A station missing too much recent data or having fewer than four earlier observations for a future weekday/hour is listed as unavailable, with a reason. The Gold forecast records the source-through day, input versions, each available station's October error and coverage, and unavailable stations. October error is not a year-round accuracy guarantee.

On December 4, the expanded December 5 forecast can use the saved November 1–24 partial Bronze windows and the ten-day assumed source gap:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.forecast_preview --forecast-start 2026-12-05 --expand-from-report .\outputs\ml\stationwide_model_2026-10_all_rows_report.json --availability-gap-days 10 --partial-bronze-through 2026-11-24 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1 --publish
```

**December 5 update:** The publisher still reports November 24 as its latest November source day. That cutoff is now 11 days old, so the ten-day publication gate blocks a new expanded Gold forecast. Run the same command without `--publish` to inspect a local expanded preview; keep the previously published three-complex December 5 version as the last completed Gold version. Refresh the source windows and publish a newly dated forecast when later dates are available. The multi-month model comparison below does not depend on a current forecast.

The new historical model check fits one shared model on **all eligible January–June 2026 hours** and scores the same available hours as the baseline in **July, August, September, and October**. It adds two inputs known before the forecast: whether the date is on the fixed federal holiday calendar and whether the station's recent matching hours are rising or falling compared with older matching hours. It never fills missing hours with zero. The model and comparison stay local until the monthly results show a consistent benefit:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.compare_stationwide_features --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

**Completed comparison:** After a JSON count conversion fix, the rerun saved a local report and model. It fit 1,811,288 eligible January–June hours. On July–October matched hours, combined WAPE was **13.83% for the baseline** and **13.65% for the enhanced model**, a small 0.18 percentage-point gain. Monthly baseline/model WAPE was July 14.16%/12.69%, August 11.17%/10.77%, September 16.16%/16.47%, and October 13.70%/14.38%. The model improved July and August but worsened September and October, so it should not replace the published baseline. The report and model are local review artifacts; no new Gold forecast was published.

### CatBoost with expanding historical splits

The next comparison uses **every approved 2025 month and January–October 2026**. It fits on all eligible observed station-hours, without sampling or inventing missing hours. January and early February 2025 may have too few earlier matching hours because 2024 hourly history was intentionally omitted. Station ID is treated as a category; the other inputs are earlier station baselines, recent change, hour, weekday, month, and known federal holidays. CatBoost's [categorical feature support](https://catboost.ai/docs/en/features/categorical-features) lets the model learn differences between stations.

The time splits are: train through December 2025 and test January–March 2026; expand training through March and test April–June; expand training through June and test July–October. Each test month is compared with the baseline on exactly the same observed hours. This uses 2025–2026 history for honest evaluation; the final saved evaluation model is trained through June 2026. Refitting through October for a future forecast is a later decision after we review the test scores.

Install the Level 7 dependencies, then run the local comparison:

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements-ml.txt
& .\.venv\Scripts\python.exe -m src.transitiq.ml.compare_catboost --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The script reads approved Silver and Gold inputs once per month and writes only a local report and model under `outputs/ml/`. It does not replace the published baseline or publish to S3. The CatBoost fit can take several minutes and use substantial laptop memory. Compare the monthly and combined WAPE, station improvements, and coverage before deciding whether a final model is warranted.

**First CatBoost result:** The December 5 local run passed with 425 source complexes and 3,046,012 matched historical test hours. Combined January–October 2026 WAPE was **13.54% for the baseline** and **12.78% for CatBoost**. The three expanding folds were 15.83%/15.60% on January–March (trained through December 2025), 11.07%/10.58% on April–June (trained through March), and 13.83%/12.49% on July–October (trained through June). CatBoost improved eight of ten individual months; it was worse in January (20.86%/21.19%) and February (15.75%/15.80%). April improved slightly in network WAPE (10.80%/10.72%) but only 144 of 424 scored complexes improved, showing that the network total can hide station-level regressions. The saved `.cbm` model was trained through June 2026 and is a historical evaluation artifact. Review peak-hour and station-level errors, then decide whether to refit through October and publish a model-based forecast. The existing Gold forecast continues to use the baseline.

To review the saved model without another fit, run:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.inspect_catboost_errors --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

This reads approved April–October Silver hours, reproduces the saved model's July–October monthly errors, and writes one local CSV row per scored station plus a summary of weekday mornings (7–9 a.m.), weekday evenings (4–7 p.m.), other hours, and listed federal holidays. Morning/evening are fixed analysis windows; they are not claims about every station's actual busiest hour. Only observed hours enter the scores. No retraining or S3 write occurs.

**July–October error review:** The saved through-June CatBoost model reproduced all four monthly scores. It reduced error at **404 of 424** scored complexes. WAPE changed from 13.52% to 10.91% in weekday mornings (7–9 a.m.), 10.81% to 9.17% in weekday evenings (4–7 p.m.), and 15.23% to 14.40% at other hours. On the listed federal holidays, error fell from 47.56% to 28.20%, which is still high. Twenty complexes worsened, 41 scored under 95% of July–October's nominal hours, and 32 had model WAPE above 20%. These numbers support CatBoost as a candidate, with explicit station coverage and uncertainty limits. The `.cbm` file is still the model trained through June; a future model-based forecast would require a refit using the latest approved history and a separate current-source freshness check.

To create a **local candidate trained through October** from the same approved source versions, run:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.fit_final_catboost --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The refit reads 2025–October 2026 approved hours and trains on every eligible row. It saves a local model and provenance manifest under `outputs/ml/`; it does not publish to S3. The held-out comparison above remains the evidence for the approach. A later model-based Gold forecast still needs a recent source-through date and explicit treatment of weak or missing station history.

**Local candidate refit:** The December 5 run passed on **6,311,812** eligible observed hours from **425** source complexes. Its saved manifest records the model hash and all approved monthly source set IDs. The model has 200 trees and was saved only on the laptop. A repeated identical refit is unnecessary.

The forecast builder can now make a **local CatBoost preview** from that candidate. It provisionally considers stations with at least 95% scored July–October hours, CatBoost WAPE at most 20%, and a lower error than the baseline; 340 of the 424 reviewed stations meet those marks before the recent-history check. The other stations and any later recent-history failures are recorded as unavailable. The preview uses the same checked hourly source inputs and holiday calendar as the model features. The calendar now includes the remaining [2026 and 2027 OPM federal holidays](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/).

With the saved source still through November 24, inspect December 5–11 locally:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.forecast_preview --forecast-start 2026-12-05 --catboost-manifest .\outputs\ml\catboost_candidate_through_2026-10_manifest.json --availability-gap-days 10 --partial-bronze-through 2026-11-24 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

The CatBoost publisher now applies the same future-date and ten-day source-freshness gate as the baseline publisher. It carries the reviewed model hash, each available station's historical error and coverage, and the unavailable station list in its versioned Gold manifest. The Gold reader verifies those fields before serving a CatBoost version. A fresh future run still needs newer approved hourly source dates.

**First CatBoost preview:** The local December 5–11 run passed using September and October approved Silver plus eight checked partial November Bronze windows through November 24. It produced **55,440 hourly estimates for 330 stations** (168 each). The remaining **95** stations were marked unavailable: 84 failed the preliminary historical review marks, one lacked a July–October station review, and ten failed the recent-hour check. Together the available and unavailable IDs cover all 425 source complexes. All saved estimates were finite and nonnegative; they ranged from 1.38 to 21,300.13 entries per hour. This is an experimental local preview using source data through November 24, not observed current station entries or a published Gold forecast.

**Usual-hour comparison added:** The local preview now carries `usual_entry_estimate` and signed `difference_from_usual` beside each CatBoost `entry_estimate`. The usual value is the checked eight-week same-weekday/hour median used by the model. All **55,440** differences were checked as forecast minus usual. For complex `611` on December 9 at 5 p.m., forecast **16,844.39** minus usual **17,781.50** equals **-937.11** estimated entries. The Gold reader checks this arithmetic for future CatBoost versions. This is a local preview until source freshness permits publication.

**Busiest-hour accuracy:** `inspect_busiest_hour_accuracy.py` reproduced the saved CatBoost model's July–October count-error totals before ranking hours. It used the model trained through June, the approved source set IDs, and only station periods with every expected hour scored. Across **47,632 complete station-days**, CatBoost selected the exact busiest hour on **66.93%** and included the actual busiest hour in its predicted top three on **88.66%**. Across **5,243 complete seven-day station windows** within those months, the corresponding results were **38.13%** and **78.81%**. The baseline reached **36.94%** and **78.31%** on the seven-day windows. Therefore, a weekly frontend should show a ranked set of likely busy hours with a forecast label; it should not promise one exact peak hour. This is a historical review over all complete scored station periods, not a separate held-out ranking score for the 330 stations in the December preview. The local report is `outputs/ml/busiest_hour_review_2026-07_to_2026-10.json`; no S3 object was written.

**Model decision:** CatBoost is the preferred candidate for the next forecast release because it beat the baseline across the expanding historical tests and improved 404 of 424 stations in the July–October review. The 330-station local preview shows preliminary coverage. The existing published Gold forecast uses the baseline; CatBoost forecasts remain local until a future source-through date and publication checks are ready.

Explore the second ML question, similar station usage patterns, with complete observed days from January–October 2026:

```powershell
& .\.venv\Scripts\python.exe -m src.transitiq.ml.group_station_patterns --start-month 2026-01 --end-month 2026-10 --min-complete-day-pct 90 --bucket transitiq-data-3847-2026-830460571487-us-east-1-an --profile transitiq --region us-east-1
```

For each complex, the script turns each complete day's 24 hourly estimates into shares of that day's total, then averages the shapes separately for weekdays and weekends. It skips incomplete days and requires at least 90% complete-day coverage plus minimum weekday and weekend days in both halves of the period. K-means compares two to six provisional groups; silhouette describes how distinct the groups are, and half-year adjusted Rand index describes whether the groups are similar across the two halves. Local CSV assignments and JSON diagnostics retain source set IDs. Group numbers are arbitrary and require profile review before public names or grades. No S3 write or public ranking occurs.

**Completed grouping review:** After fixing a NumPy count conversion in the JSON writer, the January–October run passed and saved both assignments and diagnostics. It assigned **316** complexes with at least 90% complete days to two groups of **208** and **108**. Another 108 had a partial profile below the screen, and source complex `501` had no complete-day profile. Two groups scored silhouette **0.500**, higher than the tested three-to-six-group alternatives (0.348 or less). Their first-half versus second-half adjusted Rand agreement was **0.937**, indicating nearly the same station grouping across both halves. The centroid shares also reconcile to 100% for weekdays and weekends.

For this saved version, group 1 is a **morning-entry pattern**: its average weekday profile puts 31.9% of entries at 7–9 a.m. and 18.9% at 4–7 p.m. Group 2 is an **evening-entry pattern**: 16.8% at 7–9 a.m. and 35.9% at 4–7 p.m. These labels describe measured fare-entry timing only; they do not identify a station as residential or commercial or explain why passengers travel. The grouping is a useful historical result for eligible stations, but the local IDs need to be joined to station names and exported as a versioned dashboard result before public display.

**Complete when:** A baseline and chosen model have reproducible historical evaluations, eligible complexes have checked coming-week forecasts and plain-language station groups, and the versioned outputs carry coverage and freshness limits.

**Named usage groups saved:** `publish_station_groups.py` joined all 316 assignments to the approved Subway complex reference version `20261202T192729Z-43911a62`. It checked the reference Parquet against its quality report, confirmed that all IDs were unique Subway complexes, and checked the two group labels against their hourly profiles. The dashboard JSON and its checksum manifest are at `s3://transitiq-data-3847-2026-830460571487-us-east-1-an/gold/ml/station-usage-groups/period=2026-01_to_2026-10/version=4113c75c131d/`. The groups describe historical entry timing. They do not contain a live count or future prediction. The 108 partial profiles remain unassigned; source complex `501` had no complete-day profile.
