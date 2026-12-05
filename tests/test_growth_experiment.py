"""Fixed-weight arithmetic, missing periods, and immutable update recording."""

import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from core.forecast import seasonal_growth_forecast
from data.growth_experiment import record_growth_update


@pytest.fixture
def history():
    index = pd.MultiIndex.from_product([[2024,2025],[1,2,3,4]],names=["fiscal_year","quarter"])
    sales = np.array([100.,80,70,90,120,90,90,100])
    return pd.DataFrame({"period_end":pd.date_range("2024-03-31",periods=8,freq="QE-DEC"),
                         "net_sales":sales,"net_income":sales-100},index=index)


@pytest.mark.parametrize("target",["net_sales","net_income"])
def test_half_weight_uses_four_matching_annual_changes(history,target):
    result = seasonal_growth_forecast(history,target)
    assert result.growth_estimate == 15
    assert list(result.forecast.index) == [(2026,q) for q in range(1,5)]
    assert np.allclose(result.forecast.baseline,history[target].iloc[-4:])
    assert np.allclose(result.forecast.predicted,history[target].iloc[-4:]+7.5)
    assert result.forecast.period_end.iloc[0] == pd.Timestamp("2026-03-31")
    older = history.iloc[:4].copy()
    older.index = pd.MultiIndex.from_product([[2023],[1,2,3,4]],names=history.index.names)
    older.period_end -= pd.DateOffset(years=1)
    older[target] = 1e12
    assert seasonal_growth_forecast(pd.concat([older,history]).iloc[::-1],target).growth_estimate == 15


def test_missing_stale_and_invalid_history_is_unavailable(history):
    assert seasonal_growth_forecast(history.drop(index=(2024,2))).forecast.empty
    assert seasonal_growth_forecast(history.iloc[:0]).forecast.empty
    for value in (np.nan,np.inf):
        changed = history.copy()
        changed.loc[(2025,4),"net_sales"] = value
        assert seasonal_growth_forecast(changed).forecast.empty
    assert seasonal_growth_forecast(history,latest_statement_date="2026-03-31").forecast.empty
    with pytest.raises(ValueError,match="unique"):
        seasonal_growth_forecast(pd.concat([history,history.iloc[-1:]]))
    with pytest.raises(ValueError,match="target"):
        seasonal_growth_forecast(history,"cash")


def test_week_calendar_and_year_rollover(history):
    history.period_end = pd.date_range(end="2026-09-26",periods=8,freq="13W-SAT")
    history.index = pd.MultiIndex.from_product([[2025,2026],[1,2,3,4]],names=history.index.names)
    result = seasonal_growth_forecast(history)
    assert result.forecast.period_end.iloc[0] == pd.Timestamp("2026-12-26")
    assert list(result.forecast.index) == [(2027,q) for q in range(1,5)]


def test_ledger_retains_original_forecasts_and_ignores_unchanged_reruns(history,tmp_path):
    original = seasonal_growth_forecast(history)
    first = record_growth_update("AAPL","net_sales",original,tmp_path)
    assert record_growth_update("AAPL","net_sales",original,tmp_path) == first
    revised = history.copy()
    revised.loc[(2025,4),"net_sales"] += 40
    second = record_growth_update("AAPL","net_sales",seasonal_growth_forecast(revised),tmp_path)
    assert second["id"] != first["id"]
    assert second["growth_estimate"] == 25
    assert "Change" in second["summary"] and "Initial estimate" not in second["summary"]
    # Returning to a previous input version is another update, not a deleted revision.
    third = record_growth_update("AAPL","net_sales",original,tmp_path)
    assert third["id"] > second["id"]
    with sqlite3.connect(tmp_path/"growth_experiment.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM growth_updates").fetchone()[0] == 3
        stored = connection.execute("SELECT forecasts_json FROM growth_updates WHERE id=?",(first["id"],)).fetchone()[0]
    frozen = json.loads(stored)
    assert frozen["index"] == [[2026,q] for q in range(1,5)]
    prediction_column = frozen["columns"].index("predicted")
    assert [row[prediction_column] for row in frozen["data"]] == original.forecast.predicted.tolist()
    assert record_growth_update("AAPL","net_sales",seasonal_growth_forecast(history.iloc[:0]),tmp_path) is None


def test_new_quarter_and_target_get_distinct_update_summaries(history,tmp_path):
    first = record_growth_update("AAPL","net_sales",seasonal_growth_forecast(history),tmp_path)
    index = pd.MultiIndex.from_tuples([(2026,1)],names=history.index.names)
    new = pd.DataFrame({"period_end":[pd.Timestamp("2026-03-31")],"net_sales":[160.],"net_income":[60.]},index=index)
    updated = seasonal_growth_forecast(pd.concat([history,new]))
    saved = record_growth_update("AAPL","net_sales",updated,tmp_path)
    assert saved["id"] != first["id"]
    assert "FY2026 Q1" in saved["summary"] and "Weight 0.5" in saved["summary"]
    income = record_growth_update("AAPL","net_income",seasonal_growth_forecast(history,"net_income"),tmp_path)
    assert "Initial estimate" in income["summary"]
