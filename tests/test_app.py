"""Shared-pipeline and headless Streamlit smoke checks, entirely offline."""

import numpy as np
import pandas as pd
from pathlib import Path
import streamlit as st
import pytest

from core.analysis import analyze
from core.statements import build_annual, build_quarterly, build_display_annual

APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture(autouse=True)
def offline_split_history(monkeypatch):
    monkeypatch.setattr("data.price_client.get_split_history", lambda *args, **kwargs: pd.Series(dtype=float, index=pd.DatetimeIndex([])))


def test_analysis_smoke(companyfacts):
    annual = build_annual(companyfacts)
    quarterly = build_quarterly(companyfacts)
    display = build_display_annual(companyfacts,annual,quarterly)
    display.table["price"] = 50.
    result = analyze(display.table,quarterly.table)
    assert list(display.table.index) == [2023,2024,2025,2026]
    assert display.table.loc[2026,"is_ttm"]
    assert len(result["forecast"].forecast) == 4
    assert len(result["growth_forecast"].forecast) == 4
    assert len(result["flags"]) == 31
    assert np.allclose(result["income_composition"].sum(axis=1),100)
    assert np.allclose(result["assets"].sum(axis=1),display.table.total_assets)
    assert np.allclose(result["funding"].sum(axis=1),display.table.total_assets)


def test_streamlit_all_tabs(companyfacts, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from data.price_client import PriceQuote

    st.cache_data.clear()
    price_dates = []

    def quote(ticker, date, cache_dir=None):
        price_dates.append(pd.Timestamp(date))
        return PriceQuote(50.,pd.Timestamp(date))

    monkeypatch.setattr("data.sec_client.ticker_to_cik",lambda ticker:("0000123456","Fixture Manufacturing Inc."))
    monkeypatch.setattr("data.sec_client.get_companyfacts",lambda cik:companyfacts)
    monkeypatch.setattr("data.price_client.quote_on_or_before",quote)
    at = AppTest.from_file(APP_PATH,default_timeout=30).run()
    assert not at.exception
    at.button[0].click().run()
    assert not at.exception
    assert len(at.tabs) == 7
    assert len(at.metric) == 10
    assert len(at.get("plotly_chart")) >= 20
    assert any("growth estimate" in entry.value and "Weight 0.5" in entry.value for entry in at.info)
    assert "TTM through 2026-09-30" in at.info[0].value
    assert pd.Timestamp.today().normalize() - pd.DateOffset(years=1) in price_dates
    at.radio[0].set_value("net_income").run()
    assert not at.exception
    at.text_input[0].set_value("MSFT")
    at.button[0].click().run()
    assert not at.exception
    assert "MSFT" in at.header[0].value
    st.cache_data.clear()


def test_app_shows_unavailable_for_missing_prior_anchor(companyfacts,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from data.price_client import PriceQuote

    st.cache_data.clear()
    for concept in companyfacts["facts"]["us-gaap"].values():
        for rows in concept["units"].values():
            rows[:] = [r for r in rows if r["end"] != "2025-09-30"]
    monkeypatch.setattr("data.sec_client.ticker_to_cik",lambda ticker:("0000123456","Fixture"))
    monkeypatch.setattr("data.sec_client.get_companyfacts",lambda cik:companyfacts)
    monkeypatch.setattr("data.price_client.quote_on_or_before",lambda ticker,date,cache_dir=None:PriceQuote(50.,pd.Timestamp(date)))
    at = AppTest.from_file(APP_PATH,default_timeout=30).run()
    at.button[0].click().run()
    assert not at.exception
    assert any("Matching prior-year quarter unavailable" in warning.value for warning in at.warning)
    st.cache_data.clear()


def test_friendly_load_error(monkeypatch):
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()

    def fail(ticker):
        raise ValueError("Set SEC_USER_AGENT to your name and email.")

    monkeypatch.setattr("data.sec_client.ticker_to_cik",fail)
    at = AppTest.from_file(APP_PATH,default_timeout=30).run()
    at.button[0].click().run()
    assert not at.exception
    assert "SEC_USER_AGENT" in at.error[0].value
    st.cache_data.clear()


def test_filesystem_error_hides_internal_path(monkeypatch):
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()

    def fail(ticker):
        raise OSError("private-cache-path")

    monkeypatch.setattr("data.sec_client.ticker_to_cik",fail)
    at = AppTest.from_file(APP_PATH,default_timeout=30).run()
    at.button[0].click().run()
    assert not at.exception
    assert "directory permissions" in at.error[0].value
    assert "private-cache-path" not in at.error[0].value
    st.cache_data.clear()


def test_app_explains_split_affected_ratios(companyfacts, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from data.price_client import PriceQuote

    st.cache_data.clear()
    monkeypatch.setattr("data.sec_client.ticker_to_cik", lambda ticker: ("0000123456", "Fixture"))
    monkeypatch.setattr("data.sec_client.get_companyfacts", lambda cik: companyfacts)
    monkeypatch.setattr("data.price_client.quote_on_or_before", lambda ticker, date, cache_dir=None: PriceQuote(50., pd.Timestamp(date)))
    monkeypatch.setattr("data.price_client.get_split_history", lambda *args: pd.Series([2.], index=pd.to_datetime(["2026-10-01"])))
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.button[0].click().run()
    assert not at.exception
    assert any("split or unverified share basis" in warning.value for warning in at.warning)
    tables = [element.value for element in at.dataframe]
    ratio_table = next(table for table in tables if "Share basis" in table)
    assert ratio_table["P/E"].eq("n/m").all()
    assert ratio_table["Dividend yield"].eq("n/m").all()
    assert ratio_table["Share basis"].str.contains("Split affects").all()
    st.cache_data.clear()
