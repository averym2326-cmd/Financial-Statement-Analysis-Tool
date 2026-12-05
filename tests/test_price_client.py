"""Price dates, split basis, and disk cache checks using fake Yahoo data."""

import numpy as np
import pandas as pd
import pytest

from data.price_client import quote_on_or_before, add_prices


def test_weekend_close_and_cache(monkeypatch, tmp_path):
    calls = []

    class Ticker:
        def __init__(self, ticker):
            self.ticker = ticker

        def history(self, **kwargs):
            calls.append(kwargs)
            return pd.DataFrame({"Close":[101.,102.,200.],"Adj Close":[50.,51.,100.]}, index=pd.to_datetime(["2026-09-24","2026-09-25","2026-09-28"]).tz_localize("America/New_York"))

    monkeypatch.setattr("data.price_client.yf.Ticker", Ticker)
    quote = quote_on_or_before(" aapl ", "2026-09-27", tmp_path)
    assert quote.price == 102
    assert quote.date == pd.Timestamp("2026-09-25")
    assert calls[0]["auto_adjust"] is False
    assert quote_on_or_before("AAPL", "2026-09-27", tmp_path).price == 102
    assert len(calls) == 1
    assert (tmp_path / "prices_AAPL.parquet").exists()


def test_failure_returns_nan(monkeypatch, tmp_path):
    def fail(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr("data.price_client.yf.Ticker", fail)
    assert np.isnan(quote_on_or_before("AAPL","2026-09-27",tmp_path).price)


def test_ttm_uses_latest_price_date(monkeypatch):
    from data.price_client import PriceQuote

    dates = []

    def quote(ticker, date, cache_dir):
        dates.append(date)
        return PriceQuote(100, pd.Timestamp(date))

    monkeypatch.setattr("data.price_client.quote_on_or_before", quote)
    table = pd.DataFrame({"period_end":pd.to_datetime(["2025-12-31","2026-09-30"]),"is_ttm":[False,True]},index=[2025,2026])
    result = add_prices(table,"AAPL",today="2026-11-18")
    assert dates == [pd.Timestamp("2025-12-31"),pd.Timestamp("2026-11-18")]
    assert result.loc[2026,"price_date"] == pd.Timestamp("2026-11-18")


@pytest.mark.parametrize("ticker", ["A" * 16, "../.env", "https://example.com", "AA\nPL"])
def test_price_input_rejected_before_io(ticker, tmp_path):
    with pytest.raises(ValueError, match="ticker"):
        quote_on_or_before(ticker,"2026-09-27",tmp_path)


def test_failed_cache_write_preserves_previous_prices(monkeypatch, tmp_path):
    from pathlib import Path
    from unittest.mock import Mock

    path = tmp_path / "prices_AAPL.parquet"
    old = pd.DataFrame({"Close":[100.]},index=pd.to_datetime(["2026-09-24"]))
    old.to_parquet(path)
    original_bytes = path.read_bytes()
    ticker = Mock()
    ticker.history.return_value = pd.DataFrame({"Close":[102.]},index=pd.to_datetime(["2026-09-25"]))
    monkeypatch.setattr("data.price_client.yf.Ticker", lambda value:ticker)

    def fail_write(frame, destination):
        Path(destination).write_bytes(b"partial file")
        raise OSError("disk full")

    monkeypatch.setattr(pd.DataFrame,"to_parquet",fail_write)
    assert quote_on_or_before("AAPL","2026-09-27",tmp_path).price == 102
    assert path.read_bytes() == original_bytes
    assert list(tmp_path.iterdir()) == [path]


def test_split_history_full_range_and_cache(monkeypatch, tmp_path):
    from data.price_client import get_split_history
    from unittest.mock import Mock

    ticker = Mock()
    ticker.history.return_value = pd.DataFrame(
        {"Stock Splits": [0., 2., .1, 0.]},
        index=pd.to_datetime(["2022-12-30", "2023-06-01", "2024-06-03", "2026-11-20"]))
    monkeypatch.setattr("data.price_client.yf.Ticker", lambda value: ticker)
    splits = get_split_history("TEST", "2023-01-01", tmp_path, "2026-11-20")
    assert splits.tolist() == [2., .1]
    assert ticker.history.call_args.kwargs["actions"] is True
    assert ticker.history.call_args.kwargs["start"] == "2022-12-22"
    pd.testing.assert_series_equal(get_split_history("TEST", "2024-01-01", tmp_path, "2026-11-20"), splits, check_names=False)
    assert ticker.history.call_count == 1
    get_split_history("TEST", "2023-01-01", tmp_path, "2026-11-21")
    assert ticker.history.call_count == 2


@pytest.mark.parametrize("bad", ["missing_column", "missing_start", "truncated_end", "recent_but_truncated_end", "nan", "negative", "duplicate"])
def test_incomplete_split_history_is_unknown(monkeypatch, tmp_path, bad):
    from data.price_client import get_split_history
    from unittest.mock import Mock

    frame = pd.DataFrame({"Stock Splits": [0., 0.]}, index=pd.to_datetime(["2022-12-30", "2026-11-20"]))
    if bad == "missing_column":
        frame = frame.rename(columns={"Stock Splits": "Close"})
    elif bad == "missing_start":
        frame = frame.iloc[1:]
    elif bad == "truncated_end":
        frame = frame.iloc[:1]
    elif bad == "recent_but_truncated_end":
        frame.index = pd.to_datetime(["2022-12-30", "2026-11-19"])
    elif bad == "duplicate":
        frame = pd.concat([frame, frame.iloc[:1]])
    else:
        frame.iloc[0, 0] = np.nan if bad == "nan" else -2.
    ticker = Mock()
    ticker.history.return_value = frame
    monkeypatch.setattr("data.price_client.yf.Ticker", lambda value: ticker)
    assert get_split_history("TEST", "2023-01-01", tmp_path, "2026-11-20") is None


@pytest.mark.parametrize("events, expected", [
    (pd.Series([2.], index=pd.to_datetime(["2024-06-03"])), [False, True]),
    (pd.Series([.1], index=pd.to_datetime(["2025-06-03"])), [False, False]),
    (pd.Series(dtype=float, index=pd.DatetimeIndex([])), [True, True]),
    (None, [False, False]),
])
def test_share_basis_masks_only_market_ratios(companyfacts, monkeypatch, events, expected):
    from core.statements import build_annual
    from core.metrics import ratios
    from data.price_client import check_share_basis

    annual = build_annual(companyfacts).table.loc[[2023, 2025]].copy()
    annual["period_start"] = pd.to_datetime(["2023-01-01", "2025-01-01"])
    annual["price"] = 100.
    monkeypatch.setattr("data.price_client.get_split_history", lambda *args: events)
    guarded = check_share_basis(annual, "TEST")
    assert guarded.market_basis_safe.tolist() == expected
    actual, baseline = ratios(guarded), ratios(annual)
    pd.testing.assert_series_equal(actual.gross_margin, baseline.gross_margin)
    for year, safe in zip(annual.index, expected):
        if safe:
            assert actual.loc[year, "pe"] == baseline.loc[year, "pe"]
            assert actual.loc[year, "dividend_yield"] == baseline.loc[year, "dividend_yield"]
        else:
            assert actual.loc[year, ["pe", "dividend_yield"]].isna().all()
    pd.testing.assert_series_equal(guarded.eps_diluted, annual.eps_diluted)


@pytest.mark.parametrize("invalid", [0.,-1.,np.inf,-np.inf,np.nan])
def test_invalid_market_prices_rejected_fresh_and_cached(monkeypatch,tmp_path,invalid):
    from unittest.mock import Mock
    ticker = Mock()
    ticker.history.return_value = pd.DataFrame({"Close":[invalid]},index=pd.to_datetime(["2026-09-25"]))
    monkeypatch.setattr("data.price_client.yf.Ticker",lambda value:ticker)
    for _ in range(2):
        quote = quote_on_or_before("TEST","2026-09-27",tmp_path)
        assert pd.isna(quote.price) and pd.isna(quote.date)
    assert ticker.history.call_count == 1
