"""Quarterly linear trend and fiscal-seasonality models with a holdout backtest."""

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

LIMITATIONS = (
    "Few observations make estimates unstable. A linear trend can miss turning "
    "points; the model has no macro variables. Derived Q4 values carry "
    "restatement noise. Historical facts use latest restatements, so this is a "
    "holdout exercise, not a point-in-time investment backtest. Week-based future "
    "dates are 13-week estimates; the next 53-week adjustment is not known."
)
GROWTH_WEIGHT = 0.5


@dataclass
class ForecastResult:
    """Model diagnostics, four-quarter projections, and holdout evaluation."""

    fitted_model: Any = None
    coef_table: pd.DataFrame = field(default_factory=pd.DataFrame)
    fitted_values: pd.DataFrame = field(default_factory=pd.DataFrame)
    forecast: pd.DataFrame = field(default_factory=pd.DataFrame)
    backtest: pd.DataFrame = field(default_factory=pd.DataFrame)
    mape: float = np.nan
    baseline_mape: float = np.nan
    n_scored: int = 0
    warnings: list = field(default_factory=list)
    r_squared: float = np.nan
    adjusted_r_squared: float = np.nan


@dataclass
class GrowthForecastResult:
    """Fixed-weight seasonal experiment; eight quarters determine its inputs."""

    growth_estimate: float = np.nan
    inputs: pd.DataFrame = field(default_factory=pd.DataFrame)
    forecast: pd.DataFrame = field(default_factory=pd.DataFrame)
    warning: str = ""


def _future_periods(observed):
    year, quarter = observed.index[-1]
    ordinal = year * 4 + quarter
    index = pd.MultiIndex.from_tuples([
        ((value - 1) // 4, (value - 1) % 4 + 1)
        for value in range(ordinal + 1, ordinal + 5)
    ], names=["fiscal_year", "quarter"])
    last_end = observed.period_end.iloc[-1]
    month_based = observed.period_end.tail(8).dt.is_month_end.all()
    dates = [last_end + pd.DateOffset(months=3 * step) + pd.offsets.MonthEnd(0)
             if month_based else last_end + pd.Timedelta(weeks=13 * step)
             for step in range(1, 5)]
    return index, dates


def seasonal_growth_forecast(quarterly, target="net_sales", latest_statement_date=None):
    """Predict last year's matching quarter + 0.5 × mean latest four YoY changes.

    Require eight consecutive finite fiscal quarters. Dollar changes preserve
    zero and negative income; missing quarters cannot compress the window.
    """
    if target not in {"net_sales", "net_income"}:
        raise ValueError("Forecast target must be net_sales or net_income.")
    if quarterly.index.has_duplicates:
        raise ValueError("Quarterly model input must have unique fiscal year/quarter keys.")
    result = GrowthForecastResult()
    ordered = quarterly.sort_values("period_end")
    if ordered.empty:
        result.warning = "Growth experiment unavailable: eight consecutive usable quarters are required."
        return result
    latest = ordered.period_end.iloc[-1]
    if pd.isna(latest) or latest_statement_date is not None and latest < pd.Timestamp(latest_statement_date):
        result.warning = "Growth experiment unavailable: quarterly history does not reach the latest statement."
        return result
    year, quarter = ordered.index[-1]
    ordinal = year * 4 + quarter
    keys = pd.MultiIndex.from_tuples([((value - 1) // 4, (value - 1) % 4 + 1)
                                     for value in range(ordinal - 7, ordinal + 1)], names=ordered.index.names)
    window = ordered.reindex(keys)[["period_end", target]]
    if not np.isfinite(window[target]).all() or window.period_end.isna().any() or not window.period_end.is_monotonic_increasing:
        result.warning = "Growth experiment unavailable: eight consecutive usable quarters are required."
        return result
    values = window[target].to_numpy(dtype=float)
    growth = float(np.mean(values[4:] - values[:4]))
    predictions = values[4:] + GROWTH_WEIGHT * growth
    if not np.isfinite(growth) or not np.isfinite(predictions).all():
        result.warning = "Growth experiment unavailable: calculation produced nonfinite values."
        return result
    index, dates = _future_periods(window)
    result.inputs = window
    result.growth_estimate = growth
    result.forecast = pd.DataFrame({"period_end": dates, "baseline": values[4:],
                                   "growth_adjustment": GROWTH_WEIGHT * growth,
                                   "predicted": predictions}, index=index)
    return result


def mean_absolute_percentage_error(actual, predicted):
    """Return MAPE (%) over finite pairs with nonzero actuals; no pairs means NaN.

    Absolute actuals allow negative net income; observations at zero have no
    defined percentage error and must be interpreted separately.
    """
    actual, predicted = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    valid = np.isfinite(actual) & np.isfinite(predicted) & (actual != 0)
    return float(np.mean(np.abs((actual[valid] - predicted[valid]) / actual[valid])) * 100) if valid.any() else np.nan


def _design(index, first_ordinal):
    frame = pd.DataFrame(index=index)
    quarters = index.get_level_values("quarter")
    frame["t"] = [year * 4 + quarter - first_ordinal for year, quarter in index]
    for q in (2, 3, 4):
        frame[f"Q{q}"] = (quarters == q).astype(int)
    return frame


def fit_forecast(quarterly, target="net_sales", latest_statement_date=None):
    """Fit y ~ t + Q2 + Q3 + Q4 and forecast four fiscal quarters with 95% PIs.

    At least twelve finite quarterly observations are required. Fit on all
    available observations, but train the backtest excluding its last four.
    Few observations, a linear trend assumption, no macro variables, and
    restatement noise in derived Q4 values limit inference and prediction.
    Missing quarters keep their real time spacing rather than compressing time.
    """
    if target not in {"net_sales", "net_income"}:
        raise ValueError("Forecast target must be net_sales or net_income.")
    result = ForecastResult()
    observed = quarterly.loc[np.isfinite(quarterly[target])].sort_values("period_end")
    latest = quarterly.period_end.max()
    if latest_statement_date is not None:
        latest = max(latest, pd.Timestamp(latest_statement_date))
    if not observed.empty and observed.period_end.iloc[-1] < latest:
        result.warnings.append(f"Forecast unavailable: usable {target} history ends {observed.period_end.iloc[-1]:%Y-%m-%d}, before the latest statement {latest:%Y-%m-%d}.")
        return result
    if len(observed) < 12:
        result.warnings.append(f"Only {len(observed)} usable quarters; at least 12 are required. No model fitted.")
        return result
    if observed.index.has_duplicates:
        raise ValueError("Quarterly model input must have unique fiscal year/quarter keys.")
    ordinals = np.array([year * 4 + quarter for year, quarter in observed.index])
    first = ordinals[0]
    frame = _design(observed.index, first)
    frame["y"] = observed[target].astype(float)
    train, holdout = frame.iloc[:-4], frame.iloc[-4:]
    if np.linalg.matrix_rank(np.column_stack([np.ones(len(train)), train[["t", "Q2", "Q3", "Q4"]]])) < 5:
        result.warnings.append("Training history does not cover all fiscal seasons; no identifiable seasonal model fitted.")
        return result
    if not np.all(np.diff(ordinals) == 1):
        result.warnings.append("History has missing quarters; time spacing is preserved and the seasonal baseline may be unavailable.")
    model = smf.ols("y ~ t + Q2 + Q3 + Q4", data=frame).fit()
    result.fitted_model = model
    result.r_squared = float(model.rsquared)
    result.adjusted_r_squared = float(model.rsquared_adj)
    confidence = model.conf_int(alpha=.05)
    result.coef_table = pd.DataFrame({"coef":model.params,"std_err":model.bse,"p_value":model.pvalues,"ci_lower":confidence[0],"ci_upper":confidence[1]})
    result.fitted_values = pd.DataFrame({"actual":frame.y,"fitted":model.fittedvalues,"period_end":observed.period_end})
    future_index, dates = _future_periods(observed)
    future = _design(future_index, first)
    predictions = model.get_prediction(future).summary_frame(alpha=.05)
    result.forecast = pd.DataFrame({"predicted":predictions["mean"].to_numpy(),"lower":predictions["obs_ci_lower"].to_numpy(),"upper":predictions["obs_ci_upper"].to_numpy()},index=future_index)
    result.forecast["period_end"] = dates
    holdout_model = smf.ols("y ~ t + Q2 + Q3 + Q4", data=train).fit()
    backtest = pd.DataFrame({"actual":holdout.y,"predicted":holdout_model.predict(holdout),"period_end":observed.period_end.iloc[-4:]})
    baseline_history = observed[target].iloc[:-4]
    backtest["baseline"] = [baseline_history.get((year - 1, quarter), np.nan) for year, quarter in holdout.index]
    for predicted, error in (("predicted","ape_pct"),("baseline","baseline_ape_pct")):
        backtest[error] = (backtest.actual - backtest[predicted]).abs().div(backtest.actual.abs().where(backtest.actual.ne(0))) * 100
    result.backtest = backtest
    scored = np.isfinite(backtest[["actual", "predicted", "baseline"]]).all(axis=1) & backtest.actual.ne(0)
    backtest["scored"] = scored
    result.n_scored = int(scored.sum())
    result.mape = mean_absolute_percentage_error(backtest.actual[scored], backtest.predicted[scored])
    result.baseline_mape = mean_absolute_percentage_error(backtest.actual[scored], backtest.baseline[scored])
    if result.n_scored < len(backtest):
        result.warnings.append(f"Both MAPE scores use the same {result.n_scored} of {len(backtest)} holdout quarters with a finite seasonal baseline and nonzero actual.")
    if backtest.actual.eq(0).any():
        result.warnings.append("MAPE excludes zero actuals; inspect the backtest table for those quarters.")
    result.warnings.append(LIMITATIONS)
    return result
