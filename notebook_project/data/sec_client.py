"""Rate-limited SEC downloads, atomic disk cache and visible stale fallback."""
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import requests

_LOCK = threading.Lock()
_LAST_REQUEST = 0.0
TTL = 86400


def atomic_write(path, content):
    """Replace a cache file only after its complete new content is written."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        temporary = out.name
        out.write(content)
    try:
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class SecClient:
    """Fetch SEC ticker mappings and companyfacts with a contact User-Agent."""
    def __init__(self, user_agent, cache_dir=".cache/sec"):
        self.user_agent = user_agent.strip()
        self.cache_dir = Path(cache_dir)
        self.notices = []

    def _json(self, url, filename, refresh=False):
        global _LAST_REQUEST
        path = self.cache_dir / filename
        cached = None
        if path.exists():
            try:
                cached = json.loads(path.read_text())
            except (ValueError, OSError):
                pass
        if cached is not None and not refresh and time.time() - path.stat().st_mtime < TTL:
            return cached
        if not re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", self.user_agent) or any(c in self.user_agent for c in "\r\n"):
            raise ValueError("Enter a SEC User-Agent containing your name/project and contact email.")
        try:
            for attempt in range(3):
                with _LOCK:
                    time.sleep(max(0, .25 - (time.monotonic() - _LAST_REQUEST)))
                    response = requests.get(url, headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"}, timeout=30)
                    _LAST_REQUEST = time.monotonic()
                if response.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                    response.raise_for_status()
                    break
                time.sleep(2 ** attempt)
            payload = response.json()
            atomic_write(path, json.dumps(payload))
            return payload
        except (requests.RequestException, ValueError) as exc:
            if cached is not None:
                stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(path.stat().st_mtime))
                self.notices.append(f"SEC unavailable; using cached {filename} from {stamp}.")
                return cached
            raise RuntimeError(f"SEC download failed ({filename}). Check network access and your User-Agent; SEC may restrict this IP.") from exc

    def resolve(self, ticker, refresh=False):
        """Resolve a case-insensitive ticker to company metadata and padded CIK."""
        ticker = ticker.strip().upper().replace("-", ".")
        if not re.fullmatch(r"[A-Z0-9.]{1,15}", ticker):
            raise ValueError("Enter a US-listed ticker such as AAPL, MSFT or BRK.B.")
        lookup = self._json("https://www.sec.gov/files/company_tickers.json", "tickers.json", refresh)
        for company in lookup.values():
            if company["ticker"].upper().replace("-", ".") == ticker:
                return {**company, "cik": str(company["cik_str"]).zfill(10), "ticker": company["ticker"]}
        raise ValueError(f"Ticker {ticker} was not found in the SEC ticker-to-CIK file.")

    def companyfacts(self, cik, refresh=False):
        """Fetch standard US-GAAP facts for a ten-digit CIK."""
        if not re.fullmatch(r"\d{10}", cik):
            raise ValueError("CIK must be a ten-digit number.")
        payload = self._json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", f"CIK{cik}.json", refresh)
        if "us-gaap" not in payload.get("facts", {}):
            raise ValueError("This version requires US-GAAP USD facts; IFRS filers need an extension.")
        return payload
