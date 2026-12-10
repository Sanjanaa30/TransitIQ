# Level 7: simple ML summary

**Status on December 5, 2026:** Historical model checks are complete. CatBoost is our preferred forecast model. Its large-station preview is saved locally. Named station usage groups are saved in S3 Gold; the dashboard is still to be built.

## First, what are we counting?

We use the MTA's **estimated fare entries at each Subway station complex, hour by hour**. A station complex can serve several lines. An entry is not a unique person, and this data cannot tell us how many riders used each line. A missing hour is unknown, not zero.

## What questions are we answering?

| Simple question | How we answer it | End result so far |
| --- | --- | --- |
| **How many entries might my station have each hour next week?** | **CatBoost** learns from earlier station hours, the station ID, day and hour, recent changes, and known holidays. | A local preview has **168 hourly predictions each for 330 stations** for December 5–11. It used source data through November 24. These are predictions, not live counts. |
| **How has my station's usage changed, and what might happen next?** | Show its earlier hourly entries beside the **same CatBoost forecast**. | The history and predictions are prepared; the combined dashboard view is still to be made. |
| **Which coming hours might be busiest?** | Rank the hours from the **same CatBoost forecast**. No second model is needed. | The preview's highest predicted hour for complex `611` is December 9 at 5 p.m., with **16,844 estimated entries**. This is a predicted rank, not a certain peak. |
| **Will an hour be busier than usual?** | Compare the forecast with that station's usual value for the same weekday and hour. | The local preview now includes both numbers and their difference for every forecast hour. For complex `611` on December 9 at 5 p.m., the forecast is about **937 entries below** its usual value. |
| **Which stations might be busiest at a chosen future hour?** | Rank the available stations' predictions for that hour. | The 330-station preview supplies the numbers. The dashboard ranking is still to be made. |
| **Which stations have similar daily usage patterns?** | **K-means** groups stations by how entries are spread across weekday and weekend hours. | **316 stations** were assigned to two useful groups: 208 with a morning-entry pattern and 108 with an evening-entry pattern. Checked station names and groups are saved in S3 Gold. |
| **How much can we trust the forecast?** | Test old forecasts against the entries later observed. | CatBoost's historical error was **12.78%**, versus **13.54%** for the simple baseline. It did better in 8 of 10 tested months. Holiday error was still **28.2%**. |

## How accurate are the predictions?

We checked this by pretending we were in the past: train on earlier months, predict later months, then compare each predicted station-hour with the published estimate for that hour. The main test covered **January–October 2026 and 3,046,012 matched station-hours** across the source complexes.

| Forecast method | Overall error (WAPE) | What it tells us |
| --- | ---: | --- |
| Simple baseline | 13.54% | Our comparison point. |
| CatBoost | 12.78% | A little better overall; better in 8 of 10 months. |

**WAPE** adds up all the absolute prediction misses and divides by all the observed entries. For a simple example, if the real total were 10,000 entries and the combined misses were 1,278, WAPE would be 12.78%. **Smaller is better. This does not mean every prediction is 87.22% accurate.** One hour or station can have a much larger error.

CatBoost was **worse in January and February**. In a separate July–October review it improved results at **404 of 424 scored stations**, but **20 got worse**. For weekday mornings, error fell from **13.52% to 10.91%**; for weekday evenings, from **10.81% to 9.17%**. On the listed federal holidays it fell from **47.56% to 28.20%**, so holiday predictions still need care. We will show past error and mark weak-data stations unavailable instead of promising equal accuracy everywhere.

The December 5–11 CatBoost forecast is a **preview**: its future values cannot be scored yet. The percentages above come from historical tests, not from that future week.

### Can it identify the busiest hour?

We also checked past **complete** days and seven-day station windows. This is a separate question from how close the entry counts were.

| Past period | Exact busiest hour correctly picked | Real busiest hour appeared in predicted top three |
| --- | ---: | ---: |
| One day, 47,632 station-days | **66.93%** | **88.66%** |
| Seven days, 5,243 station-weeks | **38.13%** | **78.81%** |

The weekly result supports showing **several likely busy hours**. It does **not** support promising that one predicted hour will certainly be the busiest. These tests used a model trained through June and later July–October observations; they are not a score for the unpublished December preview.

## What do the two station groups mean?

Imagine 100 entries during a typical weekday at a station in each group:

| Group | 7–9 a.m. | 4–7 p.m. | Stations |
| --- | ---: | ---: | ---: |
| Morning-entry pattern | About 32 | About 19 | 208 |
| Evening-entry pattern | About 17 | About 36 | 108 |

These are **shares of entries across the day**, not predictions of 100 actual riders. Two groups separated the patterns better than the other group counts we tried. Their agreement score across the first and second halves of 2026 was **0.937 out of 1**, suggesting the groups are fairly stable. This is a *consistency check*, not forecast accuracy. Stations without enough complete days were left unassigned. The patterns describe *when people entered*, not why they travelled.

## Which models did we choose?

- **Simple baseline:** The middle value from recent matching weekdays and hours. It is our comparison point and powers the existing three-station experimental Gold forecast.
- **CatBoost:** Our preferred model for the next hourly forecast release. It learned from **6,311,812 eligible historical station-hours** through October 2026. In the July–October review, it improved the error at **404 of 424** scored stations. A local forecast preview passed for **330 of 425** source complexes; the other 95 are marked unavailable because of coverage, past error, or missing review.
- **K-means:** Our chosen method to describe similar station usage patterns. It produced the two groups above. It does not predict future entries.

## What is the actual end result today?

**In S3 Gold:** an experimental baseline forecast for **three** complexes, plus named historical usage groups for **316** complexes. **On the laptop:** the checked CatBoost model and its **330-station** seven-day forecast preview. The dashboard and automatic hourly schedule are still to be built.

**Forecast backend status:** The CatBoost Gold writer and reader are prepared. A current CatBoost forecast is still blocked because the latest saved source day is November 24, which is more than ten days before the December 5 forecast run. The local preview is kept as an experiment and is not shown as a current forecast.

**What "usual" means:** It is the middle value from recent observations at that same station, weekday, and hour. For the complex `611` example above, the forecast is **16,844**, the usual value is **17,782**, and the difference is about **-937 estimated entries**. This compares two estimates; it is not an observed future count.

**Next work:** show the groups in the dashboard, then show predictions with station names and publish a new CatBoost forecast when its source and freshness checks pass. Stations with weak data need an unavailable message or a separately reviewed fallback.

For exact source versions, tests, and commands, see the [detailed Level 7 notes](README.md).
