# 5. Practice explaining TransitIQ

These are short answers to practice aloud. Keep the distinction between a **recorded result** and a **future plan**.

### What did you personally build?

I built the Python ingestion and validation flow, stored versioned data in S3, checked results with Glue and Athena, exported small reviewed datasets, and built a React dashboard. I also tested forecasts and documented where they work and where they do not.

### Why use AWS if the website reads JSON?

AWS is the controlled data preparation layer. S3 keeps source, cleaned, and approved versions; Glue and Athena help inspect structured results. The public site reads small prepared files, which keeps page loads independent of a live Athena query and avoids putting AWS credentials in the browser.

### What are Bronze, Silver, and Gold?

Bronze is what the source returned. Silver is cleaned, typed data with quality checks. Gold is a reviewed result for a user question. A manifest and version path let me trace a website number back to the input used to make it.

### What was the hardest data problem?

Different sources use different units and definitions. Monthly rides, daily rides, hourly fare entries, on-time percentages, and onboard load cannot be mixed casually. I kept missing values distinct from zero, compared the same months across years, and checked revisions before promoting new results.

### Can you add Subway and SIR ridership totals?

No. The publisher's Subway monthly grouping already includes SIR. I display SIR separately to help users explore it, but adding it to the Subway value would double count.

### Can you forecast each line serving Times Square?

The hourly entry source is at the **station complex** level. Times Square serves several routes, but this source does not assign each entry to a route. I can forecast the complex total and list the routes; I cannot claim a line-specific count from that data.

### How are current alerts different from the historical charts?

Historical charts use saved, checked website exports. The current alerts and Subway arrivals panels request MTA feeds in the visitor's browser. They show a check time and a stale or unavailable state if the feed fails. A manual S3 snapshot exists for auditing but is not a continuously refreshed service.

### Why did you choose CatBoost?

I compared it with a simple median-of-past-hours baseline using time-ordered historical tests. Across 3,046,012 matched hours, CatBoost reduced WAPE from 13.54% to 12.78%. That supports it as a preferred candidate for complex-hour entries, while holiday errors and coverage gaps still limit what I can promise.

### Is the CatBoost forecast live for all stations?

No. A dated local preview covers 330 eligible complexes, based on source entries through November 24, 2026. The published three-complex Gold example uses the baseline. I would need a controlled refresh and validation path before describing CatBoost as a current production forecast.

### Why use SARIMA for SIR, and is it the best model?

SIR on-time performance is a monthly time series. SARIMA represented trend and yearly seasonality and won the 2024 validation selection used in this project. In the later test its error was 1.287 percentage points, while a simple same-month-last-year rule reached 1.268 points. That means the complex model is not a clear winner on the held-out period; the site labels its forecast experimental.

### What does K-means add?

It found two broad daily timing patterns among 316 Subway complexes with enough complete data. This is about **when** entries tend to occur, not how busy the station is or what will happen tomorrow. It is a technical analysis result, not a reliability or safety score.

### What would you improve next?

I would deploy the reviewed site, test browser feed behavior on its public URL, automate a checked refresh of historical exports, and evaluate fresher CatBoost forecasts by station and holiday. I would only add a public AI answer feature after it could cite approved data and distinguish unavailable results from facts.

## A one-minute project story

“TransitIQ started as a way to understand MTA data behind the scenes. I gathered public datasets for ridership, service performance, occupancy, fares, and live notices. I saved source versions in S3, validated and condensed them into checked outputs, and built a React site that explains the numbers with their dates and units. For ML, I tested CatBoost against a simple hourly baseline on about three million historical station-hours; CatBoost lowered total weighted error from 13.54% to 12.78%. I also tested SIR monthly on-time forecasting and found that a simple seasonal rule was competitive with SARIMA. The biggest engineering lesson was that correct definitions, missing-data handling, and honest model evaluation matter more than a sophisticated-looking chart.”
