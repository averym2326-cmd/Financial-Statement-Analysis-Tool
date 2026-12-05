"""Replay the audited AAPL origins with fixed growth weight 0.5; no provider calls."""

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.forecast import GROWTH_WEIGHT, seasonal_growth_forecast
from core.statements import build_quarterly
from data.growth_experiment import MODEL_VERSION, record_growth_update


def main():
    source = ROOT / "validation/aapl_2026-11-23"
    output = ROOT / "validation/aapl_growth_05"
    output.mkdir(parents=True, exist_ok=True)
    raw = (ROOT / "cache/companyfacts_0000320193.json").read_bytes()
    facts = json.loads(raw)
    original = pd.read_csv(source / "rolling_predictions.csv")
    rows = []
    summaries = []
    for filed, group in original.groupby("origin_filed", sort=True):
        snapshot = {"facts": {ns: {tag: {**concept, "units": {
            unit: [row for row in records if row.get("filed", "9999") <= filed]
            for unit, records in concept["units"].items()}}
            for tag, concept in concepts.items()} for ns, concepts in facts["facts"].items()}}
        quarters = build_quarterly(snapshot).table
        for target, targets in group.groupby("target"):
            result = seasonal_growth_forecast(quarters, target)
            if result.forecast.empty:
                raise ValueError(f"{filed} {target}: {result.warning}")
            summaries.append(dict(origin_filed=filed,target=target,
                growth_estimate=result.growth_estimate,adjustment=GROWTH_WEIGHT*result.growth_estimate))
            for row in targets.to_dict("records"):
                key = (row["fiscal_year"],row["quarter"])
                prediction = result.forecast.loc[key]
                assert row["actual_filed"] > filed
                assert prediction.baseline == row["seasonal"]
                rows.append({**row,"growth_0.5":prediction.predicted,"growth_estimate":result.growth_estimate})
    predictions = pd.DataFrame(rows)
    predictions.to_csv(output / "rolling_predictions.csv",index=False)
    pd.DataFrame(summaries).to_csv(output / "historical_growth_updates.csv",index=False)
    scores = []
    for (target,horizon),group in predictions.groupby(["target","horizon"]):
        for method in ("growth_0.5","model","seasonal","latest"):
            error = group[method] - group.actual
            assert np.isfinite(error).all()
            nonzero = group.actual.ne(0)
            scores.append(dict(target=target,horizon=horizon,method=method,n=len(group),
                mae_usd=error.abs().mean(),rmse_usd=np.sqrt((error**2).mean()),
                bias_usd=error.mean(),mase=(error.abs()/group.scale).mean(),
                mape_pct=(error[nonzero].abs()/group.actual[nonzero].abs()).mean()*100))
    scores = pd.DataFrame(scores)
    scores.to_csv(output / "rolling_scores.csv",index=False)
    quarters = build_quarterly(facts).table
    for target in ("net_sales","net_income"):
        result = seasonal_growth_forecast(quarters,target)
        update = record_growth_update("AAPL",target,result)
        print(update["summary"])
        print(result.forecast.to_string())
        result.forecast.assign(recorded_at=update["recorded_at"],model_version=MODEL_VERSION,
                               input_hash=update["input_hash"]).to_csv(output / f"{target}_forecasts.csv")
    metadata = dict(recorded_at=datetime.now(timezone.utc).isoformat(),model_version=MODEL_VERSION,
        growth_weight=GROWTH_WEIGHT,source_sha256=hashlib.sha256(raw).hexdigest(),
        comparison_source=str(source.relative_to(ROOT)),n_pairs_per_target=int(len(predictions)/2),
        target="First 10-Q/10-K actuals frozen in original audit; earlier releases excluded",
        evaluation="All inputs filtered by filed date before extraction; identical audited pairs for all methods",
        limitations=["Exploratory evaluation on previously inspected history, not an untouched test", "No calibrated intervals for the growth experiment", "Weight remains 0.5; no automatic tuning"])
    (output / "manifest.json").write_text(json.dumps(metadata,indent=2)+"\n")
    print(scores.pivot_table(index=["target","horizon"],columns="method",values="mae_usd").div(1e9).round(3).to_string())


if __name__ == "__main__":
    main()
