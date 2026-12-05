# Financial statement analysis · FY2023–2026

A **Python + Jupyter analysis project**, with reusable modules and a ticker-driven notebook. This folder preserves the user's explicit notebook requirement; the separate root `codex_prompt.md` is an app specification and has not been modified.

Recommended tools: **pandas for calculations, Plotly for notebook charts/HTML exports, statsmodels for OLS**, SEC Company Facts for financials and yfinance for prices. No app server, hosting, paid APIs or LLM calls.

## Run

From `notebook_project/`, using Python 3.11+:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m jupyter lab financial_analysis.ipynb
```

Edit `TICKER` in the notebook's parameter cell and select **Restart Kernel and Run All**. AAPL is the default; MSFT, NKE, TGT and BRK.B are other examples. `AS_OF` defaults to 2026-11-17. Leave `USE_TEST_DATA = False` for actual company analysis. Setting it to True explicitly selects a synthetic company, not fabricated Apple figures. A failed live request never silently selects the fixture.

Your contact identity is configured locally in `config/sec_user_agent.txt`, which is ignored by Git. Override it using `SEC_USER_AGENT` or `analyze(..., user_agent=...)`. SEC needs a name/project and contact email in the User-Agent header; no signup or API key is needed. Do not commit this contact file, caches or generated reports.

```python
from analysis import analyze, export
result = analyze("AAPL", as_of="2026-11-17")
export(result)  # reports/AAPL: CSV tables, sources, flags and model results
```

The notebook additionally exports standalone interactive HTML charts with embedded Plotly, requiring no CDN or hosting. Clear notebook outputs before sharing it as a reusable template.

## Analysis included

- Equity, net sales, operating/non-operating expense trends, gross/operating/net profit, current assets and current liabilities: values and comparable-period percentage changes.
- CFO, CFI, CFF, CFO > 0 check, PP&E spending, long/short-term borrowing/repayment, stock buybacks and cash dividends: values and percentage changes.
- Income common-size tables (each mapped line / net sales), waterfall and signed 100% stacked bars. R&D, SG&A and rent can overlap OpEx, so the charts use non-overlapping totals.
- Balance common-size tables (each mapped line / total assets), assets treemap and liabilities/equity bars. Subtotals and details are not added twice.
- Current ratio, liabilities/assets, gross margin, profit margin, P/E and cash dividend yield, with prior-period deltas and price dates.
- Editable red flags; coverage tables; tag, filing and derivation audit trails; quarterly regression, holdout validation and four-quarter predictions.

## Fiscal periods and accounting

The four displayed columns are FY2023, FY2024, FY2025 and **FY2026 TTM**. FY2022 is retained solely as the FY2023 growth baseline; older quarters support the model. Missing years remain empty so a multi-year change is never mislabeled YoY.

For the requested fixed window, TTM ends at the **latest available FY2026 10-Q**, even if a FY2026 10-K exists. A FY2027 quarter is outside this window. Dates are displayed explicitly, and unavailable FY2026 data is not replaced with an older year.

Fiscal years follow original reporting filings. Comparative facts carry the filing's `fy`/`fp`, so actual period dates and filing lag are checked before labeling. This version handles ordinary 12-month and 52/53-week fiscal years, not transition years or filing delays over 200 days.

Quarter cash flows are often cumulative: Q2 = 6M YTD − Q1; Q3 = 9M YTD − 6M YTD. Q4 = FY − 9M YTD, equivalent to FY − (Q1+Q2+Q3). TTM sums four contiguous discrete quarters and requires all four values. Balance sheets use the last snapshot, not a sum. TTM growth compares the matching preceding TTM; snapshot growth compares the same prior-year quarter.

Each `(fiscal year, quarter)` has one endpoint, identified from the earliest
eligible filing for that period. Later comparative facts do not create new
quarter identities. Conflicting endpoints are rejected. Each reconstructed
quarter must cover 80–100 inclusive days, and a TTM must cover 350–380 days
without gaps or overlaps. Fact selection checks each flow's own exact start/end;
one line's dates are not used to relabel another line.

Liability residuals subtract consolidated equity including noncontrolling interests, never parent-only equity. Parent equity remains separate; consolidated equity can also be derived from reported assets and liabilities. Missing both liabilities and consolidated equity leaves them unavailable. Waterfalls retain reported values and show explicit subtotal residuals. Incomplete income stacks are omitted; overlapping asset categories show only the total.

The prior TTM must end in the same fiscal quarter exactly one fiscal year earlier
(allowing the date shift of a 52/53-week calendar). If that anchor or its valid
four-quarter window is missing, the notebook reports the comparison unavailable.
It never silently substitutes an older quarter or a full fiscal year.

| Metric | Formula |
| --- | --- |
| Change % | `(current − prior) / abs(prior) × 100` |
| Current ratio | Current assets / current liabilities |
| Liabilities/assets % | Total liabilities / total assets × 100 |
| Gross margin % | (Sales − COGS) / sales × 100 |
| Profit margin % | Net income / sales × 100 |
| P/E | Endpoint closing price / diluted EPS |
| Cash dividend yield % | Paid cash dividends per share / endpoint close × 100 |

Nonfinite inputs and zero denominators are unavailable; market prices must be strictly positive. Negative income, equity and cash flows remain valid. Using an absolute prior value makes a loss narrowing from −10 to −5 a +50% change. Read signed values when interpreting losses or cash outflows. Heatmap colors encode increases/decreases, not good/bad judgments. Ratio delta tables show percentage points for percentage ratios and absolute changes for multiples; relative alert changes are calculated separately.

## Prices and per-share data

Annual prices use the final trading session on/before fiscal year-end. TTM uses its actual quarter-end; quotes older than seven calendar days are rejected. Yahoo `Close` and dividend actions are split adjusted; later splits are reversed together to put price and paid cash DPS on the endpoint share basis. Declared SEC DPS is displayed separately and is not used for cash dividend yield.

All reported facts, including EPS and declared DPS, use the latest eligible filing for the exact period (within tag priority and the analysis cutoff). A changed EPS alone is never treated as a split. For annual P/E, `market_eps` converts the latest EPS to the endpoint basis only when known split ratios agree with the change in diluted share counts for that **same historical period**, from the original and revised filings. This preserves genuine earnings restatements. Missing or conflicting evidence, a large unexplained same-period share-count jump, or a split inside the fiscal year makes P/E/yield unavailable. Raw latest-filed EPS/DPS remain visible and exported.

Dividend history must independently bracket the entire financial period, with no missing/nonfinite dividend actions in the window. A recent quote cannot establish that coverage. A list ending before the period end produces unavailable cash DPS/yield and a notice, including when the last quote is recent. For a weekend/holiday endpoint, a subsequent trading row proves coverage past that endpoint. A verified zero-dividend period returns zero. This detects truncated endpoints; a provider silently omitting an interior event still requires an independent source to discover.

**TTM EPS is approximate:** quarterly diluted EPS, including derived Q4, is summed. Rounding and changing weighted-average shares can differ from a separately computed annual EPS. TTM P/E/yield are suppressed for any split during or after the window because the quarter sum may mix share bases. P/E is unavailable for EPS ≤ 0. Complex recapitalizations and different share classes need manual reconciliation.

## Red flags

Edit `config/flags.yaml`. Conditions within a rule are ANDed; every rule has severity and a message. Status is flag, clear or **unavailable**; missing input never means clear.

Your two chosen thresholds are **10% relative changes**, not 10 percentage points: liabilities/assets 50% → 55% is +10%; gross margin 40% → 36% is −10%. Strict rules trigger beyond, not exactly at, those thresholds, with a 1e-9 absolute tolerance in the compared units.

Other rules cover cash falling over 20% while interest-bearing debt rises over 10%; declining equity; CFO ≤ 0 or below income; current ratio < 1 or down over 10%; OpEx growth exceeding revenue growth; and buybacks plus dividends exceeding CFO. Borrowed debt is current borrowings plus noncurrent debt, separate from the total-liabilities numerator of the requested leverage ratio. Missing components are not assumed zero.

Flags prompt investigation rather than establish causes. Payouts above CFO may use cash reserves, so they do not prove borrowing funded payouts. Industry context matters, particularly for banks/insurers.

## Regression and prediction

For each of revenue and net income, use the most recent 16–20 consecutive fiscal quarters. Fit `target = intercept + time + Q2 + Q3 + Q4`, with Q1 as reference. Hold out the last four quarters, train only on earlier rows, and report MAPE, MAE, RMSE plus seasonal-naive MAE (same quarter last year). MAPE is unavailable at zero and unstable near zero.

Forecasts are withheld if their history ends before the latest eligible filing period, including filings outside the fixed TTM display window. Future `end_estimate` dates follow month ends for month-end reporters or 13-week steps for week-based reporters; future 53-week adjustments remain uncertain. The complete consecutive history requirement gives the model and seasonal baseline the same four holdout quarters.

Refit all history and predict the next four quarters with **95% observation prediction intervals**, not confidence bands for the mean. Coefficients, p-values, confidence intervals and R² are exposed. Small samples, structural breaks, correlated errors and derived-Q4 restatement noise limit ordinary OLS inference. There are no macro predictors or stock-return forecasts.

The backtest uses facts available by the overall analysis cutoff, including restatements. It is not a vintage-data investment backtest; later restatements can appear in historical training values.

## Sources, cache and coverage

[SEC Company Facts](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) supplies standard company-wide facts, and the [ticker file](https://www.sec.gov/files/company_tickers.json) maps tickers to CIKs. [SEC access guidance](https://www.sec.gov/about/webmaster-frequently-asked-questions) describes identification/rate limits. Requests are serialized at up to four per second per process with bounded retries and a 24-hour JSON cache. Run one download process at a time; the rate limiter is not shared across processes.

[yfinance](https://ranaroussi.github.io/yfinance/reference/api/yfinance.Ticker.history.html) supplies unofficial price/dividend/split history, cached as CSV for 24 hours. Stale cache fallback is announced. SEC failure without a cache stops analysis; price failure leaves P/E/yield unavailable and lets accounting analysis continue.

`data/tag_map.py` contains ordered period-specific fallback tags. Missing standard items, custom taxonomies and segment disclosures stay unavailable; this is not an automatic parser of every line in every filing. Only US-GAAP USD facts are supported. Rent/lease cost can be annual-only or overlap SG&A. Net non-operating expense is operating income minus pretax income. Foreign currency/IFRS, complex restatements and fiscal transitions need extensions.

## Validation

```sh
python3 -m unittest discover -s tests -v
```

Tests cover hand-transcribed Apple FY2022/2023 totals and independent ratios from its [2023 10-K](https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm), synthetic quarter reconstruction, TTM alignment, missing data, cache behavior, splits, alerts, OLS recovery, holdout leakage, notebook code and exports.

Notebook code cells, CSV and standalone Plotly HTML exports are tested on the explicitly synthetic dataset. Schema and cell syntax are validated; Jupyter's visual rendering is not checked.

Live SEC/Yahoo downloads remain unverified in this network-restricted workspace. The notebook is saved without company outputs. Synthetic tests are explicitly labeled and do not represent a completed FY2023–26 Apple analysis. Install requirements and run with `USE_TEST_DATA = False` for company results.

## Layout

```text
financial_analysis.ipynb   main analysis and discussion
analysis.py                loading, calculation orchestration and CSV export
data/                      SEC client, prices and XBRL tag fallbacks
core/                      statements, metrics, flags, regression and charts
config/flags.yaml          editable screening thresholds
tests/                     historical and synthetic validation
reports/                   generated outputs (ignored)
```
