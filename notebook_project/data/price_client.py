"""Cached Yahoo prices using the closing session on/before a fiscal endpoint."""
from datetime import date, timedelta
from pathlib import Path
import re
import time
import numpy as np
import pandas as pd
from data.sec_client import TTL, atomic_write


def fetch_history(ticker, cache_dir=".cache/prices", refresh=False):
    """Fetch/cached close, dividends and splits; announce stale fallback."""
    if not re.fullmatch(r"[A-Za-z0-9.\-]{1,15}", ticker):
        raise ValueError("Invalid price ticker.")
    directory = Path(cache_dir)
    path = directory / f"{ticker.upper()}.csv"
    cached = None
    if path.exists():
        try:
            cached = pd.read_csv(path, index_col=0, parse_dates=True)
        except (ValueError, OSError):
            pass
    if cached is not None and not refresh and time.time() - path.stat().st_mtime < TTL:
        return cached, []
    try:
        import yfinance as yf
        yf.set_tz_cache_location(str(directory / "yfinance"))
        history = yf.Ticker(ticker.replace(".", "-")).history(
            start="2021-01-01", end=(date.today() + timedelta(days=1)).isoformat(),
            auto_adjust=False, back_adjust=False, actions=True, raise_errors=True)
        required = ["Close", "Dividends", "Stock Splits"]
        if history.empty or any(key not in history for key in required):
            raise ValueError("Yahoo returned no complete price/action history.")
        history = history[required].copy()
        history.index = history.index.tz_localize(None).normalize()
        if history.index.has_duplicates:
            raise ValueError("Yahoo returned duplicate trading dates.")
        history = history.sort_index()
        atomic_write(path, history.to_csv())
        return history, []
    except Exception as exc:
        if cached is not None:
            stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(path.stat().st_mtime))
            return cached, [f"Yahoo unavailable; using prices cached at {stamp}."]
        raise RuntimeError("Yahoo price download failed. Statement analysis can continue; P/E and cash dividend yield remain unavailable.") from exc


def market_at(history, start, end):
    """Return endpoint-basis close/DPS; verify dividend coverage independently."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    result = {"price": np.nan, "price_date": pd.NaT, "cash_dps": np.nan,
              "dividend_history_complete": False}
    if history.empty:
        return result
    splits = history.get("Stock Splits")
    if splits is None or not np.isfinite(splits).all() or (splits < 0).any():
        return result
    # Yahoo Close and cash actions are split adjusted. Reverse later splits
    # together so both amounts use shares outstanding at this endpoint.
    later_splits = splits.loc[splits.index > end]
    factor = later_splits[later_splits != 0].prod()
    closes = history.loc[history.index <= end, "Close"]
    eligible = closes.where((closes > 0) & np.isfinite(closes)).dropna()
    if not eligible.empty and (end - eligible.index[-1]).days <= 7:
        result.update(price=float(eligible.iloc[-1] * factor), price_date=eligible.index[-1])
    if "Dividends" in history:
        payments = history.loc[(history.index >= start) & (history.index <= end), "Dividends"]
        # shortcut: bracketing catches truncated endpoints, not omitted interior
        # provider events; use a second action feed if independent proof is needed.
        complete = history.index.min() <= start and history.index.max() >= end and not payments.empty and np.isfinite(payments).all()
        result["dividend_history_complete"] = bool(complete)
        if complete:
            result["cash_dps"] = float(payments.sum() * factor)
    return result


def _endpoint_eps(row, source, history, ttm=False):
    """Use latest EPS; reverse only split recasts confirmed by same-period shares."""
    splits = history.get("Stock Splits")
    if history.empty or splits is None or not np.isfinite(splits).all() or (splits < 0).any() or history.index.min() > row.start or history.index.max() < row.end:
        return np.nan, False
    events = splits[splits.ne(0)]
    if ((events.index >= row.start) & (events.index <= row.end)).any():
        return np.nan, False
    if ttm:
        # Quarter sums can combine several share bases; retain raw EPS for audit.
        safe = not (events.index > row.end).any()
        return (row.eps if safe else np.nan), safe
    if source.empty:
        return np.nan, False
    source = source.iloc[0]
    filed = pd.Timestamp(source.filed)
    if history.index.max() < filed:
        return np.nan, False
    later = events[(events.index > row.end) & (events.index <= filed)]
    old, new = source.basis_reference_shares, source.basis_shares
    ratio = new / old if pd.notna(old) and pd.notna(new) and old > 0 else np.nan
    if later.empty:
        # A large same-period denominator revision also signals an unexplained
        # recapitalization; an EPS change alone is never evidence of a split.
        safe = pd.isna(ratio) or 2/3 < ratio < 1.5
        return (row.eps if safe else np.nan), safe
    if pd.isna(ratio) or pd.isna(source.basis_reference_filed) or source.basis_reference_filed >= later.index.min():
        return np.nan, False
    factor = later.prod()
    if np.isclose(ratio, factor, rtol=.01):
        return row.eps * factor, True
    if np.isclose(ratio, 1, rtol=.01):
        return row.eps, True
    return np.nan, False


def attach_market(statements, history):
    """Keep reported facts; attach comparable market inputs and explicit notices."""
    annual, notices = statements.annual.copy(), []

    def attach(period, row):
        row = row.copy()
        if pd.isna(row.start) or pd.isna(row.end):
            return row
        for key, value in market_at(history, row.start, row.end).items():
            row[key] = value
        source = statements.provenance[(statements.provenance.period == period) & (statements.provenance.metric == "eps")]
        row["market_eps"], row["market_basis_safe"] = _endpoint_eps(row, source, history, ttm="TTM" in period)
        if not row.market_basis_safe:
            notices.append(f"{period}: split/share basis unverified; P/E and dividend yield unavailable. Reported EPS/DPS retained.")
        elif pd.notna(row.market_eps) and not np.isclose(row.market_eps, row.eps):
            notices.append(f"{period}: latest EPS converted to endpoint share basis using confirmed splits and same-period diluted share counts.")
        if not row.dividend_history_complete:
            notices.append(f"{period}: dividend history does not cover the full period or has missing actions; annual cash DPS/yield unavailable.")
        return row

    annual = pd.DataFrame([attach(period, row) for period, row in annual.iterrows()], index=annual.index)
    prior = attach("Prior TTM", statements.prior_ttm) if statements.prior_ttm is not None else None
    return annual, prior, notices
