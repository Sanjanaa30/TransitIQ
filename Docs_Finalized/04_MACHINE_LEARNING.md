# 4. Machine learning, in plain language

The project has **two prediction tasks** and **one grouping experiment**. They answer different questions and use different units. None of these models counts unique riders.

## A. Subway station entry forecast

**Question:** About how many estimated fare entries might an eligible station complex record in a future hour?

**Input:** Historical complex-hour entry estimates, calendar information, and recent patterns known before the forecast. The training data starts in 2025; the tested months are January–October 2026. A complex can have missing hours, so the program does not silently turn a gap into zero.

**Simple comparison:** For each weekday and clock hour, take the median of the previous eight matching observations. This is the baseline. For example, to estimate a Monday at 8 a.m., look at earlier Mondays at 8 a.m.

**Model tested:** CatBoost, a supervised learning model trained to predict an hourly number. The historical comparison used expanding, time-ordered training and an assumed seven-day data availability gap. The model saw earlier months before predicting later ones; the test target was not used for training at that origin.

| Historical test | Simple baseline | CatBoost |
| --- | ---: | ---: |
| January–October 2026, 3,046,012 matched station-hours | 13.54% WAPE | **12.78% WAPE** |

**WAPE** means total absolute prediction error divided by total observed entries. Lower is better. CatBoost improved the overall test by **0.76 percentage points of WAPE**, and the July–October review showed lower error at **404 of 424** scored complexes. That is a useful but modest gain, not “87.22% accuracy.” Errors on listed federal holidays were still much larger, about **28.2% WAPE** in the July–October review.

After this evaluation, a local CatBoost candidate was refit on **6,311,812 eligible hours** through October 2026. A **dated** preview covered **330 of 425** source complexes; 95 were unavailable under coverage/error rules. Its source data ended November 24, 2026. The website can show that preview as a demonstration, but it is not a fresh current-week forecast or a regularly published Gold forecast. An earlier three-complex Gold forecast uses the baseline, not CatBoost.

The same hourly predictions can be ranked to suggest likely busy hours or the busiest eligible complexes at a chosen hour. Those are views of the same model output, not separate models. Historical error does not guarantee the exact busiest hour will be right.

## B. SIR on-time forecast

**Question:** What might the published SIR 7-Day on-time percentage, **without boat-related holds**, be in a later month?

This is a monthly time series, so I compared simple prior-month and same-month-last-year rules with ARIMA and SARIMA. The model was chosen using 2024 validation data; 2025 through October 2026 was held out for review. **SARIMA** was selected by its combined one-, two-, and three-month validation error. Its held-out mean absolute error was **1.287 percentage points** across 66 horizon predictions. The same-month-last-year rule scored **1.268 points** on that later test, so SARIMA did not clearly beat that simple rule out of sample. I would say that openly in an interview.

The website has an **experimental** SIR forecast from a source ending October 2026. For example, its saved November 2026 prediction is **95.44%**. At the December 10 documentation date, November is already in the past but not present in that saved source, so this is an unverified estimate of an unpublished month, not a confirmed actual result. Actual publication lag was not simulated in backtests, and no uncertainty interval has been validated. The model is for SIR only; it is not a Subway, LIRR, or Metro-North on-time model.

## C. Grouping stations by daily shape

**Question:** Which Subway complexes have similar patterns of entries through a typical weekday and weekend day?

I normalized each eligible complex's hourly profile so the method groups **timing**, not total size. K-means is an **unsupervised** method: there is no known “correct” group label to train against. In the January–October 2026 study, **316 complexes** had enough complete days and were assigned to **two provisional groups**: 208 with a stronger morning pattern and 108 with a stronger evening pattern. The two-group silhouette score was **0.500** and half-year agreement was **0.937**. These are diagnostics, not classification accuracy. The result is saved for analysis; it does not need to dominate the rider-facing page.

## Which metrics belong here?

| Task | Useful metric | Why |
| --- | --- | --- |
| Hourly entry count | WAPE, mean absolute error, error by station/day type | The target is a number, not a class. |
| Monthly on-time percentage | Mean absolute error in **percentage points**, error by forecast horizon | It directly says how far the forecast was from the published rate. |
| Pattern grouping | Silhouette and stability across periods, plus readable profiles | No ground-truth group labels exist. |

Precision, recall, F1, and classification accuracy are for labeled categories. They would answer a different question, such as “did we correctly classify a station-hour as unusually busy?” That separate task has not been validated here.

## Where the recorded results are

The website's saved [CatBoost preview](../web/public/data/ridership-catboost-preview.json), [SIR model review](../web/public/data/sir-otp-review.json), and [SIR forecast](../web/public/data/sir-otp-forecast.json) are committed artifacts. The detailed CatBoost comparison, error review, final model manifest, and K-means diagnostics are under the local outputs/ml folder; that folder is generated output and is not part of the committed website. The numbers above are historical results from those saved runs, not promises of current accuracy.
