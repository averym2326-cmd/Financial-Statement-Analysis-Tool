"""Offline, read-only AAPL audit. Run: .venv/bin/python validation/aapl_2026-11-23/run_audit.py"""

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from core.forecast import fit_forecast
from core.statements import build_annual, build_quarterly, build_display_annual

OUT = Path(__file__).resolve().parent
TARGETS = ("net_sales", "net_income")


def as_of(facts, filed):
    """Retain original metadata and exclude every later-filed fact before extraction."""
    return {"facts": {ns: {tag: {**concept, "units": {
        unit: [r for r in rows if r.get("filed", "9999") <= filed]
        for unit, rows in concept["units"].items()}}
        for tag, concept in concepts.items()}
        for ns, concepts in facts["facts"].items()}}


def scores(rows):
    output = []
    for (target, horizon), group in rows.groupby(["target", "horizon"]):
        # Dollar metrics include zero actuals. Every method uses identical pairs.
        assert np.isfinite(group[["actual", "model", "seasonal", "latest"]]).all().all()
        for method in ("model", "seasonal", "latest"):
            error = group[method] - group.actual
            nonzero = group.actual.ne(0)
            output.append(dict(target=target, horizon=int(horizon), method=method,
                n=len(group), mae_usd=error.abs().mean(), rmse_usd=np.sqrt((error**2).mean()),
                bias_usd=error.mean(), mase=(error.abs()/group.scale).mean(),
                mape_pct=(error[nonzero].abs()/group.actual[nonzero].abs()).mean()*100,
                coverage95_pct=group.covered.mean()*100 if method == "model" else np.nan,
                width95_usd=(group.upper-group.lower).mean() if method == "model" else np.nan,
                winkler95_usd=group.winkler.mean() if method == "model" else np.nan))
    return pd.DataFrame(output)


def main():
    cache = ROOT / "cache/companyfacts_0000320193.json"
    raw = cache.read_bytes()
    facts = json.loads(raw)
    reference = json.loads((OUT / "reference.json").read_text())
    annual = build_annual(facts).table
    quarterly = build_quarterly(facts).table
    checks = []

    def check(period, item, actual, expected, source):
        equal = actual == expected if isinstance(expected, str) else bool(np.isclose(actual, expected, rtol=0, atol=1e-4))
        checks.append(dict(period=period, item=item, app_value=actual,
                           reference_value=expected, match=equal, source=source))

    for row in reference["annual"]:
        for item, expected in row.items():
            if item in annual:
                actual = annual.loc[row["year"], item]
                check(str(row["year"]), item, actual.strftime("%Y-%m-%d") if item.startswith("period_") else actual,
                      expected if item.startswith("period_") else expected*1e6, row["source"])
    for row in reference["quarters"]:
        for item in TARGETS + ("period_end",):
            actual = quarterly.loc[(row["year"], row["quarter"]), item]
            check(f'{row["year"]}Q{row["quarter"]}', item,
                  actual.strftime("%Y-%m-%d") if item == "period_end" else actual,
                  row[item] if item == "period_end" else row[item]*1e6, row["source"])
    for row in reference["q4_eps"]:
        check(f'{row["year"]}Q4', "eps_diluted", quarterly.loc[(row["year"],4),"eps_diluted"], row["value"], row["source"])
    split = reference["split_year"]
    for item in TARGETS + ("eps_diluted",):
        check("2020",item,annual.loc[2020,item],split[item]*(1 if item == "eps_diluted" else 1e6),split["source"])
    last = reference["quarters"][-1]
    for target, ytd in (("net_sales","sales_ytd"),("net_income","income_ytd")):
        expected = annual.loc[2026,target] - last[ytd]*1e6
        check("2026Q4",target,quarterly.loc[(2026,4),target],expected,last["source"])
    # Exercise the actual display's interim/TTM path with a historical cutoff.
    interim = as_of(facts,"2026-07-31")
    ttm = build_display_annual(interim).table.loc[2026]
    for target, ytd in (("net_sales","sales_ytd"),("net_income","income_ytd")):
        expected = annual.loc[2025,target] + (last[ytd]-last["prior_"+ytd])*1e6
        check("TTM 2026-06-27",target,ttm[target],expected,last["source"])
    # Cash flow YTD subtraction is independently calculable even though the app omits it.
    cfo = [reference["quarters"][0]["cfo_ytd"]]
    cfo += [reference["quarters"][i]["cfo_ytd"]-reference["quarters"][i-1]["cfo_ytd"] for i in (1,2)]
    cfo += [annual.loc[2026,"cfo"]/1e6-last["cfo_ytd"]]
    for quarter, expected in enumerate(cfo,1):
        check(f"2026Q{quarter}","cfo",quarterly.loc[(2026,quarter),"cfo"],expected*1e6,last["source"])
    check("TTM 2026-06-27","cfo",ttm.cfo,annual.loc[2025,"cfo"]+(last["cfo_ytd"]-last["prior_cfo_ytd"])*1e6,last["source"])
    pd.DataFrame(checks).to_csv(OUT / "reference_comparison.csv",index=False)
    classifications = []
    for row in reference["annual"]:
        year = row["year"]
        for item, app_value, comparable, meaning in (
            ("current_debt",annual.loc[year,"current_debt"],row["current_debt"]+row["commercial_paper"],"App is current term debt only; comparator includes commercial paper"),
            ("long_term_debt",annual.loc[year,"long_term_debt"],row["current_debt"]+row["long_term_debt_noncurrent"]+row["commercial_paper"],"App is total term debt; comparator is term debt plus commercial paper, excluding leases"),
            ("other_current_assets",annual.loc[year,"other_current_assets"],row["reported_other_current_assets"],"App is a broad residual including securities and vendor receivables; comparator is the filing's narrower line")):
            classifications.append(dict(year=year,item=item,app_usd=app_value,
                comparator_usd=comparable*1e6,interpretation=meaning,source=row["source"]))
    pd.DataFrame(classifications).to_csv(OUT / "classification_comparison.csv",index=False)

    filings = {}
    for target, tag in (("net_sales","RevenueFromContractWithCustomerExcludingAssessedTax"),("net_income","NetIncomeLoss")):
        for row in facts["facts"]["us-gaap"][tag]["units"]["USD"]:
            if row.get("form") in {"10-Q","10-K","10-Q/A","10-K/A"} and row["filed"] >= "2020-01-01":
                key = (row["filed"],row["accn"])
                filings[key] = max(filings.get(key,""),row["end"])
    snapshots = []
    first_actual = {}
    for (filed, accession), endpoint in sorted(filings.items()):
        snapshot = as_of(facts,filed)
        assert all(r.get("filed", "9999") <= filed for ns in snapshot["facts"].values()
                   for concept in ns.values() for rows in concept["units"].values() for r in rows)
        q = build_quarterly(snapshot).table
        if q.empty:
            continue
        for key, row in q.iterrows():
            for target in TARGETS:
                if np.isfinite(row[target]):
                    first_actual.setdefault((target,*key),(row[target],filed))
        snapshots.append((filed, accession, q))

    predictions = []
    revisions = []
    holdout = []
    prospective = []
    for target in TARGETS:
        result = fit_forecast(quarterly,target)
        bt = result.backtest.reset_index()
        bt["target"] = target
        holdout.append(bt)
        fc = result.forecast.reset_index()
        fc["target"] = target
        prospective.append(fc)
        for key, value in quarterly[target].items():
            original, first_filed = first_actual[(target,*key)]
            if value != original:
                revisions.append(dict(target=target, fiscal_year=key[0], quarter=key[1],
                                      first_actual=original, latest_actual=value, first_filed=first_filed))
        for filed, accession, q in snapshots:
            result = fit_forecast(q,target)
            if result.fitted_model is None:
                continue
            series = q[target].dropna()
            # Seasonal MASE denominator is calculated only from this origin's training observations.
            scale = np.mean([abs(value-series.loc[(year-1,quarter)]) for (year,quarter),value in series.items() if (year-1,quarter) in series.index])
            assert scale > 0
            for horizon, (key, forecast) in enumerate(result.forecast.iterrows(),1):
                if (target,*key) not in first_actual:
                    continue
                actual, actual_filed = first_actual[(target,*key)]
                assert actual_filed > filed
                seasonal = series.get((key[0]-1,key[1]),np.nan)
                if not np.isfinite(seasonal):
                    continue
                lower, upper = forecast.lower, forecast.upper
                winkler = upper-lower+40*max(lower-actual,0)+40*max(actual-upper,0)
                predictions.append(dict(target=target,origin_filed=filed,origin_accession=accession,
                    train_end=series.index[-1],horizon=horizon,fiscal_year=key[0],quarter=key[1],
                    actual_filed=actual_filed,actual=actual,latest_actual=quarterly.loc[key,target],
                    model=forecast.predicted,seasonal=seasonal,latest=series.iloc[-1],scale=scale,
                    lower=lower,upper=upper,covered=lower <= actual <= upper,winkler=winkler))
    rows = pd.DataFrame(predictions)
    rows.to_csv(OUT / "rolling_predictions.csv",index=False)
    summary = scores(rows)
    summary.to_csv(OUT / "rolling_scores.csv",index=False)
    pd.concat(holdout).to_csv(OUT / "app_holdout.csv",index=False)
    pd.concat(prospective).to_csv(OUT / "prospective_forecasts.csv",index=False)
    pd.DataFrame(revisions,columns=["target","fiscal_year","quarter","first_actual","latest_actual","first_filed"]).to_csv(OUT / "target_revisions.csv",index=False)
    metadata = dict(recorded_at_utc=datetime.now(timezone.utc).isoformat(),
        cache_sha256=hashlib.sha256(raw).hexdigest(),
        source_sha256={path:hashlib.sha256((ROOT/path).read_bytes()).hexdigest() for path in ("core/statements.py","core/forecast.py","data/tag_map.py")},
        scoring_target="First available 10-Q/10-K-derived actual in cached SEC facts; excludes earlier 8-K/earnings announcements",
        eligibility="At least 12 finite quarters, as required by fit_forecast; all cached facts filtered to filed <= origin; predictions made after filing day",
        error_sign="forecast minus actual; positive bias means overprediction",
        training_start="FY2020, matching app",scored_target_years=sorted(rows.fiscal_year.unique().tolist()),
        origin_count=rows.origin_filed.nunique(),target_revision_count=len(revisions),
        limitations=["Date-only filed metadata, not SEC acceptance timestamps", "Reconstruction from today's cache is not an archived historical API snapshot", "Reference dataset is a sample, not every original quarterly statement", "Overlapping rolling errors are dependent", "No historical period can be claimed untouched after inspection", "App source and cache are unchanged"])
    (OUT / "manifest.json").write_text(json.dumps(metadata,indent=2)+"\n")
    # Small self-checks for the audit's nontrivial scoring and cutoff logic.
    tiny = pd.DataFrame([dict(target="test",horizon=1,actual=2.,model=3.,seasonal=2.,latest=1.,scale=2.,lower=1.,upper=4.,covered=True,winkler=3.)])
    test = scores(tiny).set_index("method").loc["model"]
    assert test.mae_usd == test.rmse_usd == test.bias_usd == 1 and test.mase == .5 and test.coverage95_pct == 100
    assert as_of({"facts":{"x":{"y":{"units":{"USD":[{"filed":"2021-01-02"}]}}}}},"2021-01-01")["facts"]["x"]["y"]["units"]["USD"] == []
    print(pd.DataFrame(checks).loc[lambda d: ~d.match,["period","item","app_value","reference_value"]].to_string(index=False))
    print(summary.round(4).to_string(index=False))
    print(json.dumps(metadata,indent=2))


if __name__ == "__main__":
    main()
