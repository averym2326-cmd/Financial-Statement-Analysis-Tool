# Semantic correctness review — 2026-11-19

**Update 2026-11-20:** All **19 findings below have been addressed** with
regression coverage. Repairs include fiscal identities and matching-period
YoY; separate latest-filing selection and split-basis checks; independent
dividend coverage; consolidated equity and noncurrent debt; preserved reported
values with explicit residuals; validated chart compositions; tolerant strict
thresholds; finite inputs and positive prices; corrected interest tags; and
current forecast origins, fiscal date estimates and common backtest samples.
The review below is the original pre-repair snapshot, not a list of remaining
open findings. Provider omissions, future 53-week calendar adjustments and the
other documented modeling/data limits still require judgment.

What this change does: the current code turns SEC companyfacts and Yahoo prices
into statements, ratios, flags, charts, and quarterly forecasts. This review
covers the deterministic dashboard at the project root and the separate notebook
project; it does not cover the older sibling LLM project. Assumed use is a local,
single-user analysis tool.

**Result: 18 reproducible correctness/validation issues and one specification-driven
comparison-label issue.** These are conditional failure cases, not a claim that
every company's current output is wrong. No calculation code was changed.

The existing suites still pass: 86 root tests and 27 notebook tests. Additional
small counterexamples reproduced the findings below. Synthetic amounts are
explicitly test examples; the debt-classification example uses the local cached
Apple companyfacts, not a newly verified live filing.

## Must fix

1. **The notebook can produce a 456-day TTM.**
   [Calendar construction](notebook_project/core/statements.py#L36),
   [quarter reconstruction](notebook_project/core/statements.py#L127),
   [rolling aggregation](notebook_project/core/statements.py#L103).
   - **What this is:** Fiscal-quarter anchors are inferred from revenue/income
     facts using the filing's `fp` and a filing-lag filter.
   - **Problem:** Add a prior-Q2 comparative to a Q3 filing, retaining its actual
     period dates but giving it the filing's Q3 metadata. Both Q2 and Q3 anchors
     are created for that endpoint; Q4 becomes April–September and the resulting
     April 2025–June 2026 “TTM” is 456 days, with synthetic sales 7.56B instead of 6.10B.
   - **Fix:** Resolve one actual fiscal-quarter identity per endpoint, reject
     duplicate `(fy, quarter)` anchors, and validate both reconstructed quarter
     lengths and total TTM duration before aggregation.
   - **If we skip it:** A subtotal of more than a year is presented as twelve-month
     sales, income, and cash flows. Date continuity alone does not detect this.

2. **The notebook can silently use the wrong prior-TTM comparison.**
   [Prior-window selection](notebook_project/core/statements.py#L176).
   - **What this is:** The previous TTM ends at the latest available quarter before
     the current TTM starts.
   - **Problem:** Removing FY2025 Q2 from the fixture leaves current TTM ending
     June 2026 valid, but selects a prior window ending December 2024 instead of
     June 2025. It then reports 10.91% growth as a comparable-period change.
   - **Fix:** Require the prior anchor to be the same fiscal quarter one year
     earlier. If it is absent, leave comparative growth unavailable.
   - **If we skip it:** A comparison over a longer interval is labeled YoY and also
     affects the notebook's growth-driven red flags.

3. **The dashboard does not establish a consistent stock-split basis for P/E.**
   [Price retrieval](data/price_client.py#L48),
   [P/E calculation](core/metrics.py#L100).
   - **What this is:** Yahoo Close is divided by SEC diluted EPS without checking
     which share basis either value uses.
   - **Problem:** Yahoo's Close is already split adjusted; `auto_adjust=False`
     does not make it a nominal pre-split price. A controlled two-for-one split
     example returns Close 50 and original-basis EPS 4, producing P/E 12.5x
     instead of the consistent-basis 25x.
   - **Fix:** Match split-adjusted price, EPS, and DPS to one basis using the facts'
     provenance and split history. Suppress affected market ratios when that
     basis cannot be established; fetching only the ten-day price window cannot
     identify later splits.
   - **If we skip it:** A valid-looking valuation ratio can be wrong by the split
     factor. This also exposes an incorrect “unadjusted Close” premise in the
     original specification and current documentation.

4. **The notebook discards legitimate EPS restatements.**
   [Per-share fact selection](notebook_project/core/statements.py#L66).
   - **What this is:** Per-share items preferentially use the original filing's
     accession, even when later eligible filings revise the same period.
   - **Problem:** Adding a no-split restatement changing annual EPS from 5 to 10
     still returns 5. Other monetary facts may use the restatement, so P/E and
     earnings can describe different versions of the accounts.
   - **Fix:** Separate earnings restatements from split-basis handling. Use the
     latest applicable earnings value and reconcile its share basis explicitly.
   - **If we skip it:** P/E can remain twice its correct value in this example,
     despite the revised EPS being present in the input.

5. **The dashboard liability fallback can count minority equity as liabilities.**
   [Equity priority](data/tag_map.py#L29),
   [liability fallback](core/statements.py#L56).
   - **What this is:** Missing liabilities are calculated as liabilities-and-equity
     minus the selected equity concept.
   - **Problem:** The preferred equity tag excludes noncontrolling interests.
     With consolidated assets/equity total 1,000, parent equity 300, and consolidated
     equity 400, the fallback returns liabilities 700 instead of 600.
   - **Fix:** Use consolidated equity for this consolidated residual, retaining
     parent equity separately when that is the requested shareholder measure.
   - **If we skip it:** Liabilities/assets and related flags are overstated even
     though the required consolidated equity value exists.

6. **The dashboard uses total long-term debt inside a noncurrent funding partition.**
   [Debt priority](data/tag_map.py#L28),
   [liability residual](core/statements.py#L17),
   [funding components](core/metrics.py#L142).
   - **What this is:** The funding chart stacks current liabilities with
     `LongTermDebt`, then computes other noncurrent liabilities as a residual.
   - **Problem:** `LongTermDebt` can include its current portion, which is already
     inside current liabilities. In the cached Apple FY2026 input, mapped debt is
     78.114B, noncurrent debt is 68.208B, and the difference is current debt 9.906B.
   - **Fix:** Use noncurrent debt in the disjoint funding partition. Keep total
     long-term debt as a separate measure if needed for the debt-growth rule.
   - **If we skip it:** The chart can still sum to 100%, while moving 9.906B from
     “other noncurrent liabilities” into an overlapping debt bucket in that example.

7. **Dashboard TTM accepts incomplete coverage hidden by shared period metadata.**
   [Shared start dates](core/statements.py#L136),
   [TTM continuity check](core/statements.py#L198).
   - **What this is:** All fields share one quarter start date, overwritten as tags
     are processed. TTM validates consecutive quarter numbers rather than each
     contributing flow's actual date coverage.
   - **Problem:** An eligible 80-day revenue fact starting January 10 is accepted
     as Q1, while metadata copied from another flow says January 1. Synthetic
     TTM sales become 6,450 although the reported YTD identity gives 6,550.
   - **Fix:** Require selected facts to match canonical quarter boundaries and
     preserve/check their own dates. Validate contiguous coverage before summing;
     test against independently reported YTD values when available.
   - **If we skip it:** Four consecutive labels can hide omitted or mismatched
     days, including incorrect weights for the diluted-share average.

8. **The dashboard can call already-past periods its next four forecast quarters.**
   [Observation filtering](core/forecast.py#L67),
   [forecast origin](core/forecast.py#L90).
   - **What this is:** Missing target observations are removed, and the forecast
     starts immediately after the last remaining observation.
   - **Problem:** With latest statement data at September 2026 but the last six
     target observations missing, the model fits through March 2025 and forecasts
     only through March 2026. No warning identifies the stale origin.
   - **Fix:** Compare the last usable target quarter with the dataset's latest
     quarter. Either forecast the requested future horizon from that reference
     or explicitly label/suppress stale-origin predictions.
   - **If we skip it:** A plausible chart can look forward-looking while all its
     “forecast” periods are already before the current statement endpoint.

## Should fix

9. **The dashboard income bridge hides disagreements by forcing reconciliation.**
   [Bridge construction](core/metrics.py#L119),
   [waterfall display](app.py#L120).
   - **What this is:** Operating expenses and net non-operating are inferred from
     other totals, rather than checked against reported values.
   - **Problem:** A test with reported OpEx 20 and non-operating income 5 displays
     bridge values 10 and 15. Other operating income, discontinued operations,
     or mismatched data can be absorbed into these inferred categories.
   - **Fix:** Preserve reported categories, show an explicitly named reconciliation
     residual, and flag discrepancies beyond rounding tolerance.
   - **If we skip it:** The waterfall's balance and a “sums to 100%” test are
     tautological; they cannot demonstrate that the categories are correct.

10. **The asset chart can show a normal treemap of more than 100% of assets.**
    [Residual clipping](core/statements.py#L64),
    [composition](core/metrics.py#L134), [treemap](app.py#L154).
    - **What this is:** Negative “other” buckets are clipped, but retained
      components are still charted without a total-size check.
    - **Problem:** The counterexample has total assets 200 and clipped components
      totaling 230, or 115%. Treemap geometry still fills a complete rectangle.
    - **Fix:** Preserve the required warning, validate component totals against
      the parent, and suppress/fall back to a total-only view when they overlap.
    - **If we skip it:** Clipping converts an accounting inconsistency into a
      visually well-formed but incorrect asset allocation.

11. **Strict flag thresholds trigger at equality because of floating-point noise.**
    [Dashboard comparisons](core/flags.py#L50),
    [notebook ratio calculations](notebook_project/core/metrics.py#L37),
    [notebook comparison](notebook_project/core/flags.py#L27).
    - **What this is:** Rules compare calculated binary floating-point changes
      directly with strict greater-than/less-than thresholds.
    - **Problem:** Exactly +5 pp leverage becomes `5.000000000000004` and triggers;
      exactly −3 pp margin also triggers. The notebook similarly flags exactly
      +10% because its computed value is `10.000000000000014`.
    - **Fix:** Define a small comparison tolerance in the rule's units and test
      equality plus values genuinely just above and below each boundary.
    - **If we skip it:** Some alerts contradict their configured “more than” wording.

12. **Estimated forecast dates can drift by a whole month for 52/53-week filers.**
    [Date projection](core/forecast.py#L95).
    - **What this is:** Future dates use the latest actual endpoint's month,
      add three months, then move to month end.
    - **Problem:** A September-calendar fiscal year ending October 3 produces
      FY2027 Q1 dated January 31, 2027, instead of approximately December 2026.
    - **Fix:** Derive projected months from fiscal-quarter identity and the
      company's usual year-end calendar, not an endpoint shifted across a month.
    - **If we skip it:** The displayed date and fiscal-quarter label disagree by
      much more than the documented few-day calendar approximation.

13. **The model and baseline MAPE can use different holdout samples.**
    [Backtest aggregation](core/forecast.py#L99), [side-by-side display](app.py#L219).
    - **What this is:** Each score independently removes missing pairs.
    - **Problem:** A reproduced gapped history reports model MAPE over four
      quarters and baseline MAPE over two, without displaying their sample counts.
    - **Fix:** Use the same valid quarter intersection for comparative scores,
      or show separate coverage counts and do not present them as an equal-sample test.
    - **If we skip it:** A model comparison can favor either method just because
      they were evaluated on different quarters.

14. **The common-size income table assigns percentages to share counts and EPS.**
    [Item selection](core/metrics.py#L9), [division](core/metrics.py#L77).
    - **What this is:** All mapped income entries, including shares, EPS, and DPS,
      are divided by total dollar revenue and formatted as percentages.
    - **Problem:** The fixture displays diluted shares as 1.83% of sales and EPS
      as 0.156% of sales. These are not dimensionless common-size income measures.
    - **Fix:** Limit common-size income to dollar amounts; display per-share and
      share-count information separately with its actual units.
    - **If we skip it:** Legitimate-looking percentages describe incompatible
      quantities. This narrows the original spec's overly broad “every line” wording.

15. **An incomplete income stack still claims its contributions sum to 100%.**
    [Component construction](core/metrics.py#L126), [chart and caption](app.py#L132).
    - **What this is:** Unlike the waterfall, the common-size stack has no
      complete-row requirement.
    - **Problem:** Missing net income in the fixture leaves visible segments
      totaling 84%, while the caption still says they sum to 100%.
    - **Fix:** Mask incomplete compositions or show a clearly marked unknown
      residual without inventing its accounting category.
    - **If we skip it:** Missing data can look like a complete expense/profit mix.

16. **Invalid numeric inputs can produce meaningful-looking zero ratios.**
    [Fact acceptance](core/statements.py#L43),
    [division](core/metrics.py#L17), [price acceptance](data/price_client.py#L71).
    - **What this is:** Root facts reject NaN but not infinity; prices drop NaN
      without requiring finite, strictly positive closes.
    - **Problem:** An infinite asset denominator yields a displayed leverage
      ratio of 0; an accepted Close of 0 yields P/E 0x. The existing ratio test
      explicitly accepts the latter mathematical result without checking price validity.
    - **Fix:** Validate finite numeric input at source/cache boundaries and
      positive market prices before ratios. Keep legitimate negative income,
      cash flows, and equity valid; do not apply a blanket nonnegative rule.
    - **If we skip it:** Invalid source data can masquerade as low leverage or a
      low valuation rather than becoming unavailable with a diagnostic.

17. **The notebook misses a valid interest-expense fallback because of case.**
    [Tag map](notebook_project/data/tag_map.py#L24).
    - **What this is:** The map asks for `InterestExpenseNonOperating`.
    - **Problem:** The canonical tag `InterestExpenseNonoperating` differs in
      capitalization. Renaming the synthetic input to that valid spelling makes
      its available interest expense disappear from the analysis.
    - **Fix:** Correct the spelling and use a fixture containing the canonical
      tag rather than copying the map's misspelling into the fixture.
    - **If we skip it:** Issuers using that tag alone appear to have missing
      interest data. This is a coverage error, not a fabricated expense value.

18. **The notebook can treat incomplete dividend history as a complete year.**
    [History-coverage check](notebook_project/data/price_client.py#L51).
    - **What this is:** Dividend coverage checks the history's beginning, while
      the quote can be up to seven days before the period end.
    - **Problem:** Truncating a known history at December 29 removes a December 31
      dividend. Both histories are accepted, but annual cash DPS falls from 2 to 1.
    - **Fix:** Establish action-history coverage through the requested endpoint
      independently of the last available trading close, or mark the dividend
      calculation incomplete when that coverage cannot be established.
    - **If we skip it:** Dividend yield can be understated without any missing-data
      indication. A valid weekend/holiday quote alone does not prove action coverage.

19. **Dashboard TTM changes are labeled YoY despite different ending periods.**
    [Prior-year alignment](core/metrics.py#L40),
    [growth calculation](core/metrics.py#L47), [label](app.py#L72).
    - **What this is:** FY2026 TTM is compared with FY2025 full-year values for
      growth, ratio changes, and prior-year flag rules.
    - **Problem:** The fixture reports 4.8% sales growth for September 2026 TTM
      versus December 2025 FY; comparison with September 2025 TTM gives 6.50%.
      Current balance snapshots are likewise compared with a different seasonal endpoint.
    - **Fix:** Use matching prior TTM/quarter snapshots for genuine YoY, or retain
      the formula and clearly label it “change versus prior full FY.” This is a
      specification/label decision: the implementation follows the original build instruction.
    - **If we skip it:** Users can interpret a mixed-endpoint comparison as a
      same-period annual growth rate, including when reading related alerts.

## Deliberate limits and unconfirmed cases

- First-eligible-tag selection, summed quarterly EPS approximations, exclusion of
  YTD-only cash-flow facts in the dashboard, and latest-restatement holdout data
  are already declared policies. I did not count them as newly discovered bugs
  merely because they have tradeoffs. They still constrain interpretation.
- Same-day price queries are cached by requested date. They can retain an
  intraday daily-bar value until another refresh; there is no check that the
  market session has finished. The README already discloses same-day caching,
  so this is listed as a known freshness limit, not another hidden arithmetic bug.
- Share-class basis is not verified either. The cached ticker map resolves
  BRK-A and BRK-B to the same CIK, and the code does not pass class identity into
  EPS selection. Berkshire discloses class-specific EPS and a 1,500:1 conversion
  ratio. I could not fetch its live companyconcept data to establish whether the
  current app returns missing EPS or a wrong-class EPS; no actual BRK valuation
  error is asserted here.
- No additional definite arithmetic errors were found in the tested negative-base
  change helper, zero-denominator guards, ordinary ratio formulas, normal complete
  quarter Q4 subtraction, or observation-versus-mean interval choice. This is not
  an exhaustive assurance for all issuers.

## Validation approach

The counterexamples were run in separate temporary Python scripts to avoid
changing source or mixing the root and notebook packages with the same names.
They used fresh copies of synthetic fixtures, controlled Yahoo responses, and
the two locally cached SEC payloads. No provider calls were made by the probes.
The existing test suites were rerun separately and passed.

Most failures above produce no Python exception. Broad `try/except` would not
detect them. Add explicit runtime checks for date coverage, comparable periods,
units, source basis, finite values, and reconciliation tolerances. Return a clear
unavailable/warning state or raise a meaningful `ValueError` where appropriate.
Use assertions in regression tests; do not rely solely on production `assert`
statements, which optimized Python execution can remove.

Sources used to verify external semantics:
[Yahoo historical-price column definitions](https://finance.yahoo.com/quote/NVDA/history/),
[Berkshire share-class disclosures](https://www.berkshirehathaway.com/2025ar/2025ar.pdf),
[SEC example of the canonical interest tag](https://www.sec.gov/Archives/edgar/data/1826011/000149315226052424/form10-q_htm.xml).
The cached SEC payload descriptions distinguish total/noncurrent debt and parent/consolidated equity.

**Verdict: fix 1–8 first, then add the smaller validation and presentation cases
as regressions.**

Not checked: a fresh live issuer-by-issuer reconciliation, live Berkshire EPS,
all multi-class/ADR share ratios, or every supported dependency/version/platform.
Calculation code remains unchanged, so these failure modes remain present.
