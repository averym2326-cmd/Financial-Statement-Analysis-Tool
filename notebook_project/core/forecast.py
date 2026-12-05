"""OLS trend plus fiscal-quarter seasonality with a last-four-quarter holdout."""
import numpy as np
import pandas as pd
import statsmodels.api as sm


def _design(t, quarters):
    return pd.DataFrame({"intercept": np.ones(len(t)), "time": t,
                         "Q2": (np.asarray(quarters) == 2).astype(float),
                         "Q3": (np.asarray(quarters) == 3).astype(float),
                         "Q4": (np.asarray(quarters) == 4).astype(float)})


def fit_forecast(quarters, target="revenue", latest_statement_date=None):
    """Fit 16–20 fiscal quarters; return backtest and observation intervals.

    Small samples, restatement noise, linear trend and correlated errors limit
    ordinary OLS inference; the model has no macroeconomic predictors.
    """
    if target not in ("revenue", "net_income"):
        raise ValueError("Forecast target must be revenue or net_income.")
    history = quarters.sort_values("end").tail(20).copy().reset_index(drop=True)
    latest = max(quarters.end.max(), quarters.attrs.get("latest_statement_end", quarters.end.max()))
    if latest_statement_date is not None:
        latest = max(latest, pd.Timestamp(latest_statement_date))
    if not history.empty and history.end.iloc[-1] < latest:
        raise ValueError(f"Forecast history ends {history.end.iloc[-1]:%Y-%m-%d}, before the latest statement {latest:%Y-%m-%d}.")
    if len(history) < 16 or not np.isfinite(history[target]).all():
        raise ValueError("Forecast needs 16–20 consecutive, nonmissing fiscal quarters; missing values are not filled.")
    if not ((history.end-history.start).dt.days+1).between(80,100).all():
        raise ValueError("Forecast history contains invalid fiscal-quarter durations.")
    if not all((history.iloc[i].start - history.iloc[i - 1].end).days == 1 for i in range(1, len(history))):
        raise ValueError("Forecast history has gaps in fiscal quarters.")
    serial = history.fy.to_numpy(dtype=int) * 4 + history.quarter.to_numpy(dtype=int) - 1
    if not np.all(np.diff(serial) == 1):
        raise ValueError("Fiscal year/quarter labels are not consecutive.")
    design = _design(np.arange(len(history), dtype=float), history.quarter)
    train = sm.OLS(history[target].iloc[:-4].to_numpy(dtype=float), design.iloc[:-4]).fit()
    holdout = history[["period", "end", target]].iloc[-4:].copy()
    holdout["predicted"] = train.predict(design.iloc[-4:]).to_numpy()
    actual = holdout[target].to_numpy(dtype=float)
    errors = holdout.predicted.to_numpy() - actual
    mape = float(np.mean(np.abs(errors / actual)) * 100) if np.all(actual != 0) else np.nan
    model = sm.OLS(history[target].to_numpy(dtype=float), design).fit()
    future_serial = serial[-1] + np.arange(1, 5)
    future_q, future_fy = future_serial % 4 + 1, future_serial // 4
    future_design = _design(np.arange(len(history), len(history) + 4, dtype=float), future_q)
    prediction = model.get_prediction(future_design).summary_frame(alpha=.05)
    forecast = pd.DataFrame({"period": [f"FY{y} Q{q}" for y, q in zip(future_fy, future_q)],
                             "predicted": prediction["mean"].to_numpy(),
                             "lower_95": prediction["obs_ci_lower"].to_numpy(),
                             "upper_95": prediction["obs_ci_upper"].to_numpy()})
    last_end = history.end.iloc[-1]
    month_based = history.end.tail(8).dt.is_month_end.all()
    forecast["end_estimate"] = [last_end + pd.DateOffset(months=3 * step) + pd.offsets.MonthEnd(0) if month_based else last_end + pd.Timedelta(weeks=13 * step) for step in range(1,5)]
    coefficients = pd.DataFrame({"coefficient": model.params, "p_value": model.pvalues,
                                 "lower_95": model.conf_int()[0], "upper_95": model.conf_int()[1]})
    return {"history": history, "forecast": forecast, "backtest": holdout, "mape": mape,
            "mae": float(np.mean(np.abs(errors))), "rmse": float(np.sqrt(np.mean(errors ** 2))),
            "seasonal_naive_mae": float(np.mean(np.abs(actual - history[target].iloc[-8:-4].to_numpy(dtype=float)))),
            "coefficients": coefficients, "r_squared": model.rsquared, "model": model}
