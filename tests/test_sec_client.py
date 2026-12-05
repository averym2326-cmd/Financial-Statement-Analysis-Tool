"""Identity, caching, and SEC response tests with stub HTTP responses."""

import json
import os
import time

import pytest
import requests

from data import sec_client


def test_identity_required(monkeypatch, tmp_path):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(ValueError, match="SEC_USER_AGENT"):
        sec_client.get_companyfacts("123", tmp_path)


def test_cache_identity_ticker_and_refresh(monkeypatch, tmp_path):
    monkeypatch.setenv("SEC_USER_AGENT", "Test Person test@example.com")
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"0": {"ticker":"AAPL", "cik_str":320193,"title":"Apple Inc."}}

    def get(url, headers, timeout):
        calls.append((url, headers))
        return Response()

    monkeypatch.setattr(sec_client.requests, "get", get)
    assert sec_client.ticker_to_cik(" aapl ", tmp_path) == ("0000320193", "Apple Inc.")
    assert sec_client.ticker_to_cik("AAPL", tmp_path)[0] == "0000320193"
    assert len(calls) == 1
    assert calls[0][1]["User-Agent"] == "Test Person test@example.com"
    path = tmp_path / "company_tickers.json"
    os.utime(path, (time.time() - 8*86400,) * 2)
    sec_client.ticker_to_cik("AAPL", tmp_path)
    assert len(calls) == 2
    with pytest.raises(ValueError, match="not found"):
        sec_client.ticker_to_cik("UNKNOWN", tmp_path)
    path.write_text("broken JSON")
    sec_client.ticker_to_cik("AAPL", tmp_path)
    assert len(calls) == 3


def test_companyfacts_one_day_ttl_and_network_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("SEC_USER_AGENT", "Test Person test@example.com")
    path = tmp_path / "companyfacts_0000000123.json"
    path.write_text(json.dumps({"cik":123}))
    assert sec_client.get_companyfacts("123", tmp_path)["cik"] == 123
    os.utime(path, (time.time() - 2*86400,) * 2)

    def fail(*args, **kwargs):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(sec_client.requests, "get", fail)
    with pytest.raises(RuntimeError, match="SEC download failed"):
        sec_client.get_companyfacts("123", tmp_path)
    with pytest.raises(ValueError, match="CIK"):
        sec_client.get_companyfacts("../invalid", tmp_path)


@pytest.mark.parametrize("ticker", ["A" * 16, "../.env", "https://example.com", "AA\nPL", "--AAPL"])
def test_invalid_ticker_rejected_before_download(ticker, tmp_path):
    with pytest.raises(ValueError, match="ticker"):
        sec_client.ticker_to_cik(ticker, tmp_path)


@pytest.mark.parametrize("identity", ["Person test@example.com\r\nX-Injected: value", "A" * 257 + " test@example.com"])
def test_invalid_identity_is_not_echoed(monkeypatch, tmp_path, identity):
    monkeypatch.setenv("SEC_USER_AGENT", identity)
    with pytest.raises(ValueError, match="SEC_USER_AGENT") as error:
        sec_client.get_companyfacts("123", tmp_path)
    assert identity not in str(error.value)


def test_network_error_does_not_expose_identity_or_internal_details(monkeypatch, tmp_path):
    monkeypatch.setenv("SEC_USER_AGENT", "Test Person test@example.com")
    detail = "private-transport-diagnostic"

    def fail(*args, **kwargs):
        raise requests.ConnectionError(detail)

    monkeypatch.setattr(sec_client.requests, "get", fail)
    with pytest.raises(RuntimeError) as error:
        sec_client.get_companyfacts("123", tmp_path)
    assert detail not in str(error.value)
    assert "test@example.com" not in str(error.value)


def test_cik_must_be_ascii_digits(tmp_path):
    with pytest.raises(ValueError, match="CIK"):
        sec_client.get_companyfacts("١٢٣", tmp_path)


@pytest.mark.parametrize("ticker,cik", [("MSFT",101),("NKE",102),("TGT",103)])
def test_other_tickers_use_same_resolution_path(monkeypatch, tmp_path, ticker, cik):
    from unittest.mock import Mock

    monkeypatch.setenv("SEC_USER_AGENT", "Test Person test@example.com")
    response = Mock()
    response.json.return_value = {"0":{"ticker":ticker,"cik_str":cik,"title":"Synthetic ticker-mapping fixture"}}
    monkeypatch.setattr(sec_client.requests,"get",lambda *args,**kwargs:response)
    assert sec_client.ticker_to_cik(f" {ticker.lower()} ",tmp_path) == (str(cik).zfill(10),"Synthetic ticker-mapping fixture")
