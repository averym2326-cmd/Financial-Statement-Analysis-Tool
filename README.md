# accfsa

Financial statement analysis for US-listed stocks, built with Python and
Streamlit. Enter a ticker to explore FY2023–FY2026 statements, growth,
common-size analysis, ratios, configurable red flags, and a seasonal quarterly
regression. Calculations are deterministic: no AI calls, paid APIs, or API keys.

To analyze another company, enter its ticker and select **Run**; `MSFT`, `NKE`,
and `TGT` work through the same pipeline as `AAPL`. Coverage depends on each
issuer's reported tags. The separate [notebook project](notebook_project/README.md)
also has a configurable `TICKER`; use its own setup and methodology.

For GitHub preparation, see [PUBLISHING.md](PUBLISHING.md),
[the security policy](SECURITY.md), and [the security review](SECURITY_REVIEW.md).
Known calculation findings and their repair status are tracked in
[SEMANTIC_REVIEW.md](SEMANTIC_REVIEW.md).

## Screenshots

_Placeholder: add an Overview screenshot and a Forecast screenshot after running
the dashboard with live company data._

## Setup

Requires Python 3.11+ and internet access for installation and live data.
From this repository:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

SEC requires a real name and contact email in every request. Set this in the
same terminal that launches the app:

```sh
export SEC_USER_AGENT="Your Name your.email@example.com"
streamlit run app.py
```

Alternatively, copy `.env.example` to `.env` **if you do not already have one**,
edit its contact information, and load it before launching:

```sh
set -a
source .env
set +a
.venv/bin/streamlit run app.py
```

`.env` is ignored by Git and is not loaded automatically by Python. Do not put
your actual contact information in tracked source files. The supplied local
environment may already have `.env` configured.

## Using the dashboard

1. Enter a ticker (default `AAPL`) and select **Run**.
2. Read the company name, CIK, fiscal year-end month, and any TTM notice.
3. Choose a statement year. Change the forecast target between sales and net income.
4. Explore the seven tabs: Overview, Income Statement, Balance Sheet, Cash Flow,
   Ratios, Forecast, and Data. The Data tab includes raw values, provenance,
   missing concepts, and CSV downloads. The sidebar can also expose XBRL tags.

Money is displayed in dollars, millions, or billions with one decimal;
percentages use one decimal and multiples use two. Chart dollar axes use $B.
Annual labels always identify a TTM row and its endpoint.

The supplied Streamlit configuration binds to localhost. Publishing the source
on GitHub does not deploy the app. Public hosting needs the access, TLS, and
resource controls described in the security policy.

Unknown tickers, missing SEC identity, and network errors appear as messages.
Missing prices do not stop the rest of the analysis. If the terminal says
“no such file or directory,” first `cd` into the repository containing `app.py`
and `.venv`.

## Data and cache

- SEC ticker mapping: `https://www.sec.gov/files/company_tickers.json`.
- SEC company facts: `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`.
- Prices: Yahoo Finance through `yfinance`, with `auto_adjust=False` and the
  **Close** column, never Adj Close. Close is still split adjusted.
- SEC requests have a name/email User-Agent, a timeout, and a lock with at least
  0.15 seconds between request starts. Ticker JSON refreshes after 7 days;
  companyfacts JSON refreshes after 1 day.
- Price queries look back 10 days, choose the last available close on or before
  the requested date, and store `cache/prices_<TICKER>.parquet`. A TTM row uses
  the latest available close, with its actual date shown separately. Split history
  is queried from the earliest statement start through today and cached daily
  in `cache/splits_<TICKER>.json`. Missing action coverage is unknown, not “no splits.”
- Streamlit caches company loads for one hour. Clear its cache through its
  menu to recalculate after changing flag configuration. To force fresh source
  downloads, also remove the relevant files in `cache/`.

`cache/`, `.env`, `.venv`, and Python/test caches are ignored by Git.

## Accounting methodology

### Annual and quarterly extraction

`data/tag_map.py` lists US-GAAP tag fallbacks in priority order. The first tag
with eligible data is selected for each series; provenance is retained. The
units are USD, USD/shares for EPS and dividends per share, and shares for diluted
share counts. Unavailable concepts remain NaN, not zero.

Annual duration observations must come from 10-K or 10-K/A and span 350–380
days. The latest **filed** value wins for each endpoint, including restatements.
Fiscal year means the **calendar year of the period end**, never the JSON `fy`
field: a January 2026 year end is labeled FY2026. If two annual endpoints fall
in one year, the later endpoint wins. Annual balance sheets align with full-year
endpoints, avoiding interim comparatives found in annual filings.

Quarterly duration observations from 10-Q, 10-Q/A, 10-K, or 10-K/A must span
80–100 days. Six- and nine-month YTD values are excluded. History starts at
FY2020 and admits new fiscal years as filings arrive; the annual dashboard
remains focused on FY2023–FY2026. Fiscal quarters follow the modal annual year-end month; matching allows
20 days around expected endpoints for 52/53-week fiscal calendars. This is a
practical heuristic; fiscal calendar changes need careful review.

Each quarter has a unique `(fiscal_year, quarter)` identity. Every flow retains
its own `<line_item>_start` and `<line_item>_end` columns; a mismatched fact is
unavailable rather than relabeled using another line's dates. Durations count
both the first and last day. Derived subtotals require matching source dates.

Where a direct Q4 value is absent:

```text
Q4 = full fiscal year − Q1 − Q2 − Q3
```

All three earlier quarters must be present for that line item. `is_derived`
marks rows and `derived_items` identifies affected fields. A reported
three-month Q4 is retained. Weighted-average diluted shares are an exception to
addition: the annual average and quarter lengths imply Q4's weighted average.
EPS and dividends per share follow the specified quarterly sum convention.

### FY2026 TTM

An available FY2026 10-K takes precedence. Otherwise, an observed FY2026 interim
endpoint produces **FY2026 (TTM through YYYY-MM-DD)** with `is_ttm=True`:

```text
TTM flows = last four consecutive fiscal quarters
          = prior full FY + current YTD − prior-year matching YTD
```

The equality is tested on the synthetic fixture. Each flow needs four nonmissing
values. EPS and dividends per share are summed; diluted shares are time weighted.
Balances come from the latest matching 10-Q endpoint, not a sum or average.
Missing quarters leave affected TTM flows unavailable. No FY2026 observations
means no invented FY2026 row.

TTM requires four distinct, contiguous 80–100-day quarters covering 350–380 days.
YoY compares TTM with the same fiscal quarter one fiscal year earlier, using its
own preceding four quarters. Balance snapshots use that matching prior quarter.
If the exact prior quarter is absent, YoY is unavailable; an older quarter or the
previous full fiscal year is never substituted. If only prior flow history is
incomplete, comparable balance snapshots can still be used.

### Subtotals and common-size charts

Missing gross profit is sales minus COGS; missing operating expenses are gross
profit minus operating income. Reported values take precedence. Missing
liabilities are assets minus **consolidated equity including noncontrolling
interests**. Parent equity remains separate; it is never used as consolidated
equity merely because the consolidated tag is absent. Consolidated equity can
also be derived from assets minus reported liabilities. If neither side is
known, the residual stays unavailable.

Long-term debt including its current portion remains available for the debt
red flag. Funding charts use **LongTermDebtNoncurrent**, or total long-term debt
minus its separately reported current portion. Other noncurrent liabilities
subtract current liabilities and noncurrent debt; current debt is not counted
twice. Other asset/liability residuals remain signed in Data. Negative residuals
are retained with a warning so overlapping concepts can be investigated.

Income common-size tables contain dollar amounts only: share counts, EPS and
DPS keep their own units in the statement table. The income waterfall retains
reported expenses, non-operating items and subtotals; explicit residual bars
show gaps at gross profit, operating income and net income. The signed income
stack includes an explicit reconciliation residual and omits incomplete years.
Complete bars sum to 100%; negative contributions extend below zero.

Asset/funding charts include unallocated amounts for missing details. If mapped
categories overlap, overrun total assets, or contain an invalid negative asset
residual, the chart shows only total assets with a warning. Funding charts
preserve legitimate negative consolidated equity.

### Changes and growth

```text
Percent change = (current − prior) / abs(prior) × 100
Percentage-point change = current percentage − prior percentage
Base-year index = value / FY2023 value × 100
CAGR (%) = [(FY2026 / FY2023)^(1/3) − 1] × 100
```

The absolute prior base makes a loss shrinking from −100 to −50 a +50%
improvement. A zero or missing denominator yields NaN. Missing years are not
silently compared with a different year. CAGR requires positive endpoints; a
TTM endpoint is an indicative comparison rather than a completed fiscal year.
Rate comparisons are percentage points; multiples compare in x. The separately
configured current-ratio-drop flag deliberately uses a relative percent decline.

The matching baseline is shared by growth rates, ratio changes, chart benchmarks,
and prior-year red flags. The Data tab exposes the values and actual dates used.
The current TTM row retains the specified latest-close policy. Its market-ratio
benchmark uses the close on/before the current quote's date one calendar year
earlier, with financial denominators from the matching prior TTM. Both quote
dates are shown in Data. A missing prior price leaves market-ratio deltas unavailable.

### Ratios

Core results store rate ratios as decimals; the dashboard converts them to %.

| Ratio | Formula |
|---|---|
| Gross margin | (Net sales − COGS) / Net sales |
| Profit margin | Net income / Net sales |
| Operating margin | Operating income / Net sales |
| Current ratio | Current assets / Current liabilities |
| Debt-to-assets | Total liabilities / Total assets |
| P/E | Endpoint price / Diluted EPS |
| Dividend yield | Dividends per share / Endpoint price |
| Payout vs CFO | (Buybacks + Dividends paid) / CFO |

Facts and ratios require finite numeric inputs; zero denominators are unavailable.
Prices must also be strictly positive. Losses, negative equity and negative cash
flows remain valid accounting values. EPS ≤ 0 makes P/E n/m.
Explicit zero dividends produce zero yield when a price is available; absent
dividend facts remain unknown. TTM market ratios use the latest close even if
its trading date is later than the statement endpoint, and display that date.

The dashboard retains latest-filed SEC EPS/DPS, but hides P/E and dividend yield
for any period with a split during or after its start. These ratios are also
unavailable when split-history coverage or statement dates cannot be verified.
This conservative policy avoids combining Yahoo split-adjusted Close with SEC
per-share facts on an uncertain basis. The Ratios tab explains each row. A
weekday holiday or pre-open query can temporarily leave coverage unverified;
rerun after the next session. Other accounting ratios remain available.

## Red flags

Edit `config/flags.yaml` to change thresholds or wording. Conditions map to named
Python functions, with no arbitrary expression evaluation. Results retain
triggered, clear, and insufficient-data rows. Prior-year rules run FY2024–2026;
rules needing no prior run FY2023 as well. Thresholds use strict comparisons
except the nonpositive-CFO rule.

| Rule | Severity | Default condition |
|---|---|---|
| Falling cash + rising debt | High | Cash change < −20% and debt change > 10% |
| Operating cash flow ≤ 0 | High | CFO ≤ 0 |
| Earnings quality | Medium | CFO < net income |
| Current ratio below floor | High | Current ratio < 1.0x |
| Current ratio falling | Medium | Relative YoY decline > 10% |
| Debt-to-assets rising | Medium | YoY increase > 5 pp (placeholder) |
| Gross margin falling | Medium | YoY decline > 3 pp (placeholder) |
| Expenses outpace revenue | Medium | COGS + operating expense growth > sales growth |
| Payouts exceed CFO | High | Buybacks + dividends paid > CFO |

Debt uses long-term debt when both years are available, otherwise total
liabilities for both years. The first rule adds a distress warning if equity is
also shrinking. The 5 pp and 3 pp thresholds are explicitly placeholders for
industry tuning. Strict threshold comparisons use a 1e-9 absolute tolerance
in the compared units, so floating-point noise at equality does not trigger.
Each result includes an explanation of its accounting concern.

## Forecast and backtest

The selectable target is quarterly sales or net income. At least twelve usable
quarters and identifiable fiscal seasons are required. Statsmodels OLS fits:

```text
y = intercept + trend × t + seasonal_Q2 + seasonal_Q3 + seasonal_Q4 + error
```

Q1 is the baseline. Missing quarters retain their actual time spacing. The
coefficient table reports estimates, standard errors, p-values, and 95%
coefficient confidence intervals. The full summary includes R² and adjusted R².
A forecast is withheld if the last usable target observation precedes the
latest statement date; old fitted history is not presented as a current forecast.
Month-end reporters retain month-end dates; week-based reporters advance by
13 weeks, with dates explicitly treated as estimates because future 53-week
adjustments are unknown. The next four quarters have **95% observation prediction intervals**, using
`obs_ci_lower` and `obs_ci_upper`, not the narrower mean confidence interval.

The backtest excludes the last four observations from training, predicts them,
and compares them with a naive “same fiscal quarter last year” baseline:

```text
MAPE (%) = mean(abs(actual − predicted) / abs(actual)) × 100
```

Both displayed MAPE scores use exactly the same finite, nonzero-actual
holdout quarters with a seasonal baseline. The common sample count is shown
and the backtest marks scored rows. If none qualify, both scores are unavailable.
Individual errors remain visible; zero actuals are excluded with a warning.
Negative or near-zero net income can make MAPE hard to interpret. The final
forecast refits on all usable observations; the backtest does not.

## Fixed growth-weight experiment

The Forecast tab also shows a separate seasonal growth experiment for either
target. It requires eight consecutive finite quarters and keeps the growth
weight fixed at **0.5**:

```text
growth estimate = mean(latest four quarters − their matching quarters one year earlier)
next-quarter forecast = matching quarter last year + 0.5 × growth estimate
```

The same dollar adjustment applies to each of the next four quarters. Zero and
negative income are retained. Missing quarters withhold the experiment instead
of substituting older observations. Its dates follow the original forecast's
month/week calendar convention. Its prediction intervals are not yet calibrated.

Each changed eight-quarter input window creates a timestamped record in
`cache/growth_experiment.sqlite`, including the input values/dates, model version,
four frozen forecasts and a short growth-change summary. The Forecast tab shows
the latest saved summary and provides a forecast CSV download. Reopening or
rerunning unchanged inputs does not add a duplicate; new quarters and revisions
do. Sales and income have separate records. Persistence errors show a warning
while leaving the calculation available.

Updates occur when the app loads changed filing data, subject to the existing
one-hour app cache and one-day SEC cache. There is no background polling or
automatic weight selection. For the recorded AAPL comparison, run:

```sh
.venv/bin/python scripts/run_growth_experiment.py
```

This replays the filing-date origins and first-filed targets from
`validation/aapl_2026-11-23/rolling_predictions.csv`, filters cached SEC facts
before extraction, and saves paired metrics and current forecasts in
`validation/aapl_growth_05/`. Earlier earnings releases are excluded. This is an
exploratory experiment on already-inspected history, not an untouched test.

## Notebook usage

The data and core packages do not import Streamlit. With SEC_USER_AGENT set:

```python
from data.sec_client import ticker_to_cik, get_companyfacts
from data.price_client import add_prices
from core.statements import build_annual, build_quarterly, build_display_annual
from core.analysis import analyze

cik, name = ticker_to_cik("AAPL")
facts = get_companyfacts(cik)
annual = build_annual(facts)
quarterly = build_quarterly(facts)
display = build_display_annual(facts, annual, quarterly)
priced = add_prices(display.table, "AAPL")
results = analyze(priced, quarterly.table, target="net_sales")
results["ratios"]
results["forecast"].coef_table
results["previous"][["period_start", "period_end"]]
```

For an entirely offline example, load `tests/fixtures/companyfacts.json` with
`json.load`, omit `add_prices`, and call the same statement/analysis functions.
Market ratios then remain NaN.

## Tests and live validation

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -c "import app"
```

Tests use synthetic companyfacts with five annual periods, quarterly history,
restatements, YTD distractors, fallback tags, missing facts, and a December FYE
without a FY2026 10-K. Socket connections are blocked in tests. Coverage includes
statement extraction, Q4, TTM/YTD equivalence, non-December fiscal calendars,
prices, every ratio and flag, known regression coefficients, prediction
intervals, backtest isolation, and headless Streamlit interactions across seven
tabs and both targets.

Live check (requires internet and SEC_USER_AGENT):

```sh
.venv/bin/python scripts/validate_company.py AAPL
# Or validate Apple first, then print another company's full report:
.venv/bin/python scripts/validate_company.py NKE
```

The script checks Apple's FY2023 sales ($383.285B), COGS ($214.137B), net income
($96.995B), assets ($352.583B), liabilities ($290.437B), and CFO ($110.543B),
then prints the requested company's annual values, tags, missing items, and
flag evaluations. The build environment could not resolve SEC hosts, so live
Apple validation remains unverified; offline tests are independent of it.

## Limitations

- XBRL concepts vary by issuer. Company-specific extensions and non-US-GAAP
  reporting are not mapped. A fallback is selected per series, so a change of
  revenue tags across years can leave gaps rather than silently splicing tags.
- Banks and other financial companies often lack COGS, inventory, or current
  classifications; affected charts and ratios remain unavailable.
- Many cash-flow concepts appear only as cumulative YTD values after Q1. This
  implementation excludes those periods rather than treating them as quarters;
  Q4 and TTM cash-flow metrics can therefore be unavailable. Annual cash flows
  still use full-year reported values.
- Changes of fiscal calendar, overlapping concepts, acquisitions, and
  restatements can impair cross-year comparability. Latest-filed facts introduce
  hindsight into historical analysis. Summed quarterly EPS can differ from
  annual EPS because share denominators and rounding differ.
- yfinance is unofficial and can fail, be rate limited, or return revised data.
  Historical quotes are cached; remove price cache files to force a refresh.
  Same-day latest-close queries are cached until the next day or cache clearing.
- Small-sample linear regressions have no macro variables and assume a stable
  linear trend and seasonality. Derived Q4 values inherit restatement noise.
  Future quarter dates approximate 52/53-week calendars. R² and prediction bands
  do not establish that the model will outperform a seasonal baseline.
