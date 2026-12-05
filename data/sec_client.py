"""SEC EDGAR JSON downloads with identity, throttling, and disk caching."""

import json
import os
from pathlib import Path
import re
import threading
import tempfile
import time

import requests

CACHE_DIR = Path(__file__).resolve().parents[1] / "cache"
_lock = threading.Lock()
_last_request = 0.0


def _download_json(url, filename, max_age_days, cache_dir):
    user_agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if len(user_agent) > 256 or any(char in user_agent for char in "\r\n") or not re.search(r"\S+@\S+\.\S+", user_agent) or " " not in user_agent:
        raise ValueError('Set SEC_USER_AGENT to your name and email, e.g. export SEC_USER_AGENT="Your Name you@example.com".')
    path = Path(cache_dir) / filename
    if path.exists() and time.time() - path.stat().st_mtime < max_age_days * 86400:
        try:
            return json.loads(path.read_text())
        except (ValueError, OSError):
            pass
    global _last_request
    # Serialize requests so concurrent callers also stay below SEC's rate limit.
    with _lock:
        time.sleep(max(0, 0.15 - (time.monotonic() - _last_request)))
        _last_request = time.monotonic()
        try:
            response = requests.get(url, headers={"User-Agent": user_agent}, timeout=30)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise RuntimeError(f"SEC download failed for {filename}. Check network access and SEC availability.") from exc
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
        try:
            temporary.write_text(json.dumps(payload))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return payload


def ticker_to_cik(ticker, cache_dir=CACHE_DIR):
    """Return a zero-padded CIK and company name for a case-insensitive ticker."""
    ticker = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,14}", ticker):
        raise ValueError("Enter a US-listed stock ticker, for example AAPL.")
    companies = _download_json("https://www.sec.gov/files/company_tickers.json", "company_tickers.json", 7, cache_dir)
    for company in companies.values():
        if company["ticker"].upper() == ticker:
            return str(company["cik_str"]).zfill(10), company["title"]
    raise ValueError(f"Ticker {ticker!r} was not found in SEC's company list. Check its exchange symbol.")


def get_companyfacts(cik, cache_dir=CACHE_DIR):
    """Download companyfacts for a numeric CIK, cached for one day."""
    cik = str(cik)
    if not re.fullmatch(r"[0-9]{1,10}", cik):
        raise ValueError("CIK must contain at most 10 digits.")
    cik = cik.zfill(10)
    return _download_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", f"companyfacts_{cik}.json", 1, cache_dir)
