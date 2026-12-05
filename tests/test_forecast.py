"""Recover a known seasonal trend and verify prediction and holdout accounting."""

import numpy as np
import pandas as pd
import pytest

from core.forecast import fit_forecast, mean_absolute_percentage_error


@pytest.fixture
def synthetic_quarters():
    """Twenty-eight quarters with known trend, seasonality, and small noise."""
    index = pd.MultiIndex.from_product([range(2020,2027),range(1,5)],names=["fiscal_year","quarter"])
    t = np.arange(len(index))
    q = index.get_level_values("quarter").to_numpy()
    values = 100 + 5*t + np.select([q==2,q==3,q==4],[20,-10,40],default=0) + np.random.default_rng(7).normal(0,.1,len(t))
    return pd.DataFrame({"net_sales":values,"net_income":values*.2,"period_end":pd.date_range("2020-03-31",periods=len(t),freq="QE-DEC")},index=index)


def test_coefficients_intervals_and_future_quarters(synthetic_quarters):
    result = fit_forecast(synthetic_quarters)
    expected = {"Intercept":100,"t":5,"Q2":20,"Q3":-10,"Q4":40}
    for term,value in expected.items():
        assert result.coef_table.loc[term,"coef"] == pytest.approx(value,abs=.3)
    assert len(result.forecast) == 4
    assert list(result.forecast.index) == [(2027,q) for q in range(1,5)]
    assert (result.forecast.lower < result.forecast.predicted).all()
    assert (result.forecast.predicted < result.forecast.upper).all()
    assert result.r_squared > .999
    assert result.adjusted_r_squared > .999
    assert result.fitted_model.summary().as_text()
    assert len(fit_forecast(synthetic_quarters,"net_income").forecast) == 4
    prediction = result.fitted_model.get_prediction(pd.DataFrame({"t":[28],"Q2":[0],"Q3":[0],"Q4":[0]})).summary_frame()
    assert result.forecast.iloc[0].lower == pytest.approx(prediction.iloc[0].obs_ci_lower)
    assert result.forecast.iloc[0].lower < prediction.iloc[0].mean_ci_lower


def test_backtest_mape_and_no_training_leakage(synthetic_quarters):
    result = fit_forecast(synthetic_quarters)
    b = result.backtest
    assert result.mape == pytest.approx(np.mean(np.abs((b.actual-b.predicted)/b.actual))*100)
    assert result.baseline_mape == pytest.approx(np.mean(np.abs((b.actual-b.baseline)/b.actual))*100)
    assert result.mape < result.baseline_mape
    assert np.allclose(b.baseline, synthetic_quarters.net_sales.iloc[-8:-4])
    changed = synthetic_quarters.copy()
    changed.iloc[-4:,changed.columns.get_loc("net_sales")] += 1000
    assert np.allclose(fit_forecast(changed).backtest.predicted, b.predicted)


def test_small_sample_gaps_and_zero_actuals(synthetic_quarters):
    result = fit_forecast(synthetic_quarters.iloc[:11])
    assert result.fitted_model is None
    assert "at least 12" in result.warnings[0]
    assert mean_absolute_percentage_error([100,-100,0,np.nan],[90,-80,3,1]) == pytest.approx(15)
    assert pd.isna(mean_absolute_percentage_error([0],[2]))
    gapped = synthetic_quarters.drop(index=(2023,2))
    assert any("missing quarters" in warning for warning in fit_forecast(gapped).warnings)
    zero = synthetic_quarters.copy()
    zero.iloc[-1,zero.columns.get_loc("net_sales")] = 0
    assert any("excludes zero" in warning for warning in fit_forecast(zero).warnings)
    with pytest.raises(ValueError,match="target"):
        fit_forecast(synthetic_quarters,"cash")


def test_gapped_baseline_cannot_use_holdout_actuals(synthetic_quarters):
    gapped = synthetic_quarters.drop(index=[(2025,4),(2026,1),(2026,4)])
    result = fit_forecast(gapped)
    assert result.backtest.loc[(2026,2),"baseline"] is np.nan or pd.isna(result.backtest.loc[(2026,2),"baseline"])
    assert pd.isna(result.backtest.loc[(2026,3),"baseline"])


def test_forecast_requires_latest_statement_origin(synthetic_quarters):
    stale = fit_forecast(synthetic_quarters, latest_statement_date="2027-03-31")
    assert stale.fitted_model is None
    assert stale.forecast.empty
    assert "before the latest statement" in stale.warnings[0]
    missing = synthetic_quarters.copy()
    missing.iloc[-1, missing.columns.get_loc("net_sales")] = np.nan
    assert fit_forecast(missing).forecast.empty
    assert not fit_forecast(missing, "net_income").forecast.empty


def test_week_based_future_dates_do_not_follow_incidental_month(synthetic_quarters):
    weeks = synthetic_quarters.copy()
    weeks["period_end"] = pd.date_range(end="2026-10-03",periods=len(weeks),freq="13W-SAT")
    forecast = fit_forecast(weeks).forecast
    assert forecast.period_end.iloc[0] == pd.Timestamp("2027-01-02")
    weeks["period_end"] -= pd.Timedelta(days=7)
    assert fit_forecast(weeks).forecast.period_end.iloc[0] == pd.Timestamp("2026-12-26")
    assert (forecast.period_end.diff().dropna().dt.days == 91).all()
    assert fit_forecast(synthetic_quarters).forecast.period_end.iloc[0] == pd.Timestamp("2027-03-31")


def test_model_and_baseline_scores_use_identical_quarters(synthetic_quarters):
    gapped = synthetic_quarters.drop(index=[(2025,2),(2025,3)])
    result = fit_forecast(gapped)
    scored = result.backtest.scored
    assert result.n_scored == 2
    assert scored.tolist() == [True,False,False,True]
    assert result.mape == pytest.approx(mean_absolute_percentage_error(result.backtest.actual[scored], result.backtest.predicted[scored]))
    assert result.baseline_mape == pytest.approx(mean_absolute_percentage_error(result.backtest.actual[scored], result.backtest.baseline[scored]))
    none = fit_forecast(synthetic_quarters.drop(index=[(2025,q) for q in range(1,5)]))
    assert none.n_scored == 0
    assert np.isnan(none.mape) and np.isnan(none.baseline_mape)
