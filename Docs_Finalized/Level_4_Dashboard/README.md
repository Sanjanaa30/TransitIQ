# Level 4: dashboard questions and visuals

**Status:** Design only. No website or AWS Gold feed is deployed. A visual appears only after its family passes the relevant source, mapping, coverage, and quality checks. All charts show measure, unit, period, source, and freshness. The examples below explain the intended display; they are not live dashboard values.

| Page | Question and simple example | Family | What the visitor sees | Gate |
| --- | --- | --- | --- | --- |
| Home | Which service should I explore? Choose Subway or LIRR. | Navigation | Four service tiles | Initial site |
| Home | What is the latest published ridership for each service? | Monthly ridership | Four separate snapshot cards with reporting month | Monthly quality; no combined Subway-plus-SIR total |
| Home | Are current notices available? | Current alerts | Small alert ribbon with capture time and stale state | Feed and mapping verified |
| Home | How current is each result? | Gold metadata | Coverage and freshness timeline | Manifest available |
| Operations & Disruptions | What notice currently affects a service? | Current alerts | Searchable/filterable notice list with exact capture time | Alert snapshot verified; no invented incident count |
| Operations & Disruptions | Which notices affect a trip from one station to another? | Current alerts, station/complex reference, and current GTFS route/stop patterns | From/to station selectors; viable route options with agency and ordered stops; click a stop for confirmed stop notices, with route-wide advisories shown separately | Route and transfer graph verified for the selected time; alert stop IDs matched to that graph; stale state enforced |
| Operations & Disruptions | What was the latest published on-time result? | Service-specific reliability | Bullet gauge with named measure and month | Complete source-specific check |
| Operations & Disruptions | Did reliability change? Trace SIR `7-Day` OTP. | Service-specific reliability | **Line chart** over reported months | Same definition across points |
| Operations & Disruptions | Which LIRR branches performed better in a month? | LIRR OTP | **Horizontal bar chart** within one service | Branch coverage verified |
| Operations & Disruptions | Did Subway journey performance differ by period? | Subway customer journeys | Paired-dot plot for peak and off-peak | Journey data checked; distinct from terminal OTP |
| Rider & Ridership Explorer | How did Subway monthly demand change since 2019? | Monthly ridership | **Line chart** with one point per reporting month | Monthly quality; partial 2026 label |
| Rider & Ridership Explorer | How does Jan–Sep 2026 compare with Jan–Sep 2019? | Monthly ridership | Dumbbell comparison with matched-month percent change | Same months and source definition |
| Rider & Ridership Explorer | Which days were busiest or missing? | Daily ridership | Calendar heatmap; missing days left blank | Daily coverage and null check |
| Rider & Ridership Explorer | What was the average valid day? | Daily ridership | Two values for weekday/weekend with valid-day counts | Coverage gate; older SIR gaps disclosed |
| Rider & Ridership Explorer | When was a measured Subway complex busiest? | Hourly entries | **Column chart** by local hour, with peak-window shading and gaps | Complex mapping, time and coverage checks |
| Rider & Ridership Explorer | Which measured complexes had most entries? | Hourly entries and references | Ranked dot plot | Same date range and measured-location scope |
| Rider & Ridership Explorer | Which supported LIRR trips exceeded 80% occupancy? | LIRR trip occupancy | Scatterplot with 80% reference line | Trip grain and missing-load checks |
| Rider & Ridership Explorer | Where along one supported trip was onboard load highest? | LIRR stop occupancy | Stop-by-stop load strip with estimate/missing flags | Trip-stop join checked |
| Rider & Ridership Explorer | How many entries might a Subway complex see each hour next week? | Checked hourly history and later model | Predicted **line chart** beside usual-hour baseline | Forecast evaluated in later level; label as prediction |
| Rider & Ridership Explorer | Where is that forecast less accurate? | Later evaluation | Hour-by-day-type accuracy matrix with sample counts | Held-out time evaluation available |
| General Service Overview | What are this service's supported facts? | Reused monthly/daily/reliability Gold | Short fact sheet with linked detail and coverage | Same approved metrics as other tabs |
| General Service Overview | Where are checked stations? | Station/complex/branch references | Zoomable map with reference date | IDs and coverage verified; no invented branch count |
| General Service Overview | Is there a current notice? | Current alerts | Status chip linking to Operations | Freshness gate |
| Fare Intelligence | What share of entries used OMNY vs MetroCard? | Hourly fare groups | **Pie chart** with two payment categories and eligible total | Category comparability checked |
| Fare Intelligence | How did payment mix change over months? | Hourly fare groups | **100% stacked area chart** | Category changes and release boundaries checked |
| Fare Intelligence | Which fare categories contributed entries? | Hourly fare groups | Treemap sized by eligible estimated entries | Unsupported category stays absent |
| Fare Intelligence | Which measured complex had most fare entries? | Hourly entries and references | **Horizontal bar chart** with shared date scope | Location joins checked |
| Fare Intelligence | What does the published LIRR fare table show for Penn Station–Babylon? | Checked LIRR fare PDF and station zones | Small example card comparing adult one-way peak and off-peak table prices, with source link | Fixed reviewed pair only; no automatic train-specific ticket quote |
| Ask TransitIQ AI Assistant | Why is a result partial, or what does an approved document say? | Approved documents and validated Gold | Answer with citations, source dates, and a clear unsupported state | Later AI level; evidence and cost controls pass |

## Display rules

- Never label a row count as riders. Hourly fare entries are estimated validations; LIRR occupancy is onboard load; railroad fare table prices are not fare-entry revenue.
- A partial year, missing day, stale alert, unpublished hour, and unresolved reliability value must be visibly different from zero.
- The checked Metro-North punctuality source has East/West-of-Hudson summaries, so name the territory instead of inventing a whole-network result.
- Reuse one approved calculation across tabs. A Home value and an Explorer value for the same filter must agree.
- Historical charts use prepared Gold files. Forecasts and AI answers enter only after their own later-level validation.
