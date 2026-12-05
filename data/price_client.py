"""Yahoo closes and explicit share-basis checks for market ratios."""

from dataclasses import dataclass
import logging
from pathlib import Path
import re
import tempfile
import json

import numpy as np
import pandas as pd
import yfinance as yf

from data.sec_client import CACHE_DIR

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PriceQuote:
    """A closing price and its actual trading date; unavailable quotes have NaT."""

    price: float = np.nan
    date: pd.Timestamp = pd.NaT


def quote_on_or_before(ticker, date, cache_dir=CACHE_DIR):
    """Return Yahoo Close within ten days on/before a date, or an empty quote.

    Historical queries are cached indefinitely; a latest-price query naturally
    refreshes on a new day. Close still includes split adjustments, so callers
    must check share basis before combining it with SEC per-share facts.
    """
    ticker = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,14}", ticker):
        raise ValueError("Invalid price ticker.")
    day = pd.Timestamp(date).tz_localize(None).normalize()
    start, end = day - pd.Timedelta(days=10), day + pd.Timedelta(days=1)
    path = Path(cache_dir) / f"prices_{ticker}.parquet"
    cached = pd.DataFrame(columns=["Close"], index=pd.DatetimeIndex([], name="Date"))
    requested = []
    try:
        if path.exists():
            cached = pd.read_parquet(path)
            requested = cached.attrs.get("requested_dates", [])
    except (OSError, ValueError):
        logger.warning("Could not read cached prices for %s; requesting fresh data.", ticker)
    if day.date().isoformat() not in requested:
        try:
            prices = yf.Ticker(ticker).history(start=start.date().isoformat(), end=end.date().isoformat(), auto_adjust=False, actions=False, timeout=15)
            if prices.empty or "Close" not in prices:
                return PriceQuote()
            prices = prices[["Close"]].copy()
            prices.index = pd.to_datetime(prices.index).tz_localize(None).normalize()
            cached = pd.concat([cached, prices]) if not cached.empty else prices
            cached = cached.loc[~cached.index.duplicated(keep="last")].sort_index()
            cached.attrs["requested_dates"] = sorted(set(requested + [day.date().isoformat()]))
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".parquet", delete=False) as output:
                    temporary = Path(output.name)
                try:
                    cached.to_parquet(temporary)
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
            except (OSError, ValueError):
                logger.warning("Could not cache prices for %s.", ticker)
        except Exception as exc:
            # yfinance exposes multiple transport-specific exception types.
            logger.warning("Price unavailable for %s: %s", ticker, exc)
            return PriceQuote()
    available = cached.loc[(cached.index >= start) & (cached.index <= day), "Close"]
    available = available.where(np.isfinite(available) & available.gt(0)).dropna()
    return PriceQuote(float(available.iloc[-1]), available.index[-1]) if not available.empty else PriceQuote()


def close_on_or_before(ticker, date):
    """Return a closing price on/before the fiscal endpoint, or NaN on failure."""
    return quote_on_or_before(ticker, date).price


def get_split_history(ticker, start, cache_dir=CACHE_DIR, as_of=None):
    """Return dated split ratios through as_of, or None when coverage is unknown."""
    ticker = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,14}", ticker):
        raise ValueError("Invalid price ticker.")
    start = pd.Timestamp(start).normalize()
    as_of = pd.Timestamp.today().normalize() if as_of is None else pd.Timestamp(as_of).normalize()
    expected_end = pd.offsets.BDay().rollback(as_of)
    path = Path(cache_dir) / f"splits_{ticker}.json"
    try:
        payload = json.loads(path.read_text())
        if payload["as_of"] == str(as_of.date()) and pd.Timestamp(payload["start"]) <= start and pd.Timestamp(payload["end"]) >= expected_end:
            events = pd.Series(payload["ratios"], index=pd.to_datetime(payload["dates"]), dtype=float)
            if np.isfinite(events).all() and events.gt(0).all() and not events.index.has_duplicates and (events.index <= as_of).all():
                return events.sort_index()
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        history = yf.Ticker(ticker.replace(".", "-")).history(
            start=(start-pd.Timedelta(days=10)).date().isoformat(),
            end=(as_of+pd.Timedelta(days=1)).date().isoformat(),
            auto_adjust=False, actions=True, timeout=15)
        if history.empty or "Stock Splits" not in history:
            return None
        history.index = pd.to_datetime(history.index).tz_localize(None).normalize()
        ratios = history["Stock Splits"]
        # Conservatively unavailable on weekday holidays/pre-open until a row
        # covers the endpoint; quote recency alone cannot prove action coverage.
        if history.index.has_duplicates or history.index.min() > start or history.index.max() < expected_end or ratios.isna().any() or not np.isfinite(ratios).all() or (ratios < 0).any():
            return None
        events = ratios.loc[ratios.ne(0) & (ratios.index <= as_of)].sort_index()
        payload = {"start":str(start.date()), "end":str(history.index.max().date()), "as_of":str(as_of.date()),
                   "dates":[str(day.date()) for day in events.index], "ratios":events.tolist()}
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
        try:
            temporary.write_text(json.dumps(payload))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return events
    except Exception as exc:
        logger.warning("Split history unavailable for %s: %s", ticker, exc)
        return None


def check_share_basis(annual, ticker, cache_dir=CACHE_DIR, today=None):
    """Hide market ratios when splits or unknown coverage prevent a common basis.

    Raw SEC EPS/DPS remain intact. Any split since a row's period start can
    affect reported per-share values or Yahoo's retrospective Close series.
    """
    result = annual.copy()
    result["market_basis_safe"] = False
    result["market_basis_note"] = "Split history or statement dates unavailable; P/E and yield unavailable."
    starts = result.get("period_start", pd.Series(pd.NaT,index=result.index)).dropna()
    events = get_split_history(ticker, starts.min(), cache_dir, today) if not starts.empty else None
    if events is not None:
        for year, row in result.iterrows():
            start = row.get("period_start",pd.NaT)
            if pd.isna(start):
                continue
            affected = (events.index >= start).any()
            result.loc[year,"market_basis_safe"] = not affected
            result.loc[year,"market_basis_note"] = "Split affects this period/share basis; P/E and yield unavailable." if affected else "No split since period start; share basis unchanged."
    return result


def add_prices(annual, ticker, cache_dir=CACHE_DIR, today=None):
    """Copy annual statements and attach each price/date; TTM uses today's latest close."""
    result = annual.copy()
    today = pd.Timestamp.today().normalize() if today is None else pd.Timestamp(today)
    quotes = [quote_on_or_before(ticker, today if row.is_ttm else row.period_end, cache_dir) for _, row in result.iterrows()]
    result["price"] = [quote.price for quote in quotes]
    result["price_date"] = pd.to_datetime([quote.date for quote in quotes])
    return check_share_basis(result, ticker, cache_dir, today)
