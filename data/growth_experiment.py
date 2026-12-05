"""Append experiment updates and frozen inputs/forecasts to a local SQLite ledger."""

import hashlib
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from core.forecast import GROWTH_WEIGHT
from data.sec_client import CACHE_DIR

MODEL_VERSION = "seasonal_growth_0.5_v1"


def record_growth_update(ticker, target, result, cache_dir=None):
    """Record changed inputs once; retain the most recent summary on reruns.

    Serializing the check and insert prevents duplicate updates across sessions.
    Revisions of the same fiscal quarter create another immutable record.
    """
    if result.forecast.empty:
        return None
    inputs = result.inputs.to_json(orient="split", date_format="iso", double_precision=15)
    fingerprint = hashlib.sha256(inputs.encode()).hexdigest()
    path = Path(CACHE_DIR if cache_dir is None else cache_dir) / "growth_experiment.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        connection.execute("""CREATE TABLE IF NOT EXISTS growth_updates (
            id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, target TEXT NOT NULL,
            model_version TEXT NOT NULL, recorded_at TEXT NOT NULL,
            input_hash TEXT NOT NULL, growth_estimate REAL NOT NULL,
            summary TEXT NOT NULL, inputs_json TEXT NOT NULL, forecasts_json TEXT NOT NULL
        )""")
        connection.execute("BEGIN IMMEDIATE")
        previous = connection.execute("""SELECT * FROM growth_updates
            WHERE ticker = ? AND target = ? AND model_version = ? ORDER BY id DESC LIMIT 1""",
            (ticker, target, MODEL_VERSION)).fetchone()
        if previous is not None and previous["input_hash"] == fingerprint:
            return dict(previous)
        growth = result.growth_estimate
        year, quarter = result.inputs.index[-1]
        change = "Initial estimate" if previous is None else f"Change {((growth - previous['growth_estimate'])/1e9):+.3f}B"
        summary = (f"{ticker} {target.replace('_', ' ')} through FY{year} Q{quarter}: "
                   f"growth estimate {growth/1e9:+.3f}B USD per quarter; {change}. "
                   f"Weight {GROWTH_WEIGHT:g} adds {GROWTH_WEIGHT*growth/1e9:+.3f}B USD "
                   "to each matching prior-year quarter.")
        recorded_at = datetime.now(timezone.utc).isoformat()
        forecasts = result.forecast.to_json(orient="split", date_format="iso", double_precision=15)
        cursor = connection.execute("""INSERT INTO growth_updates
            (ticker,target,model_version,recorded_at,input_hash,growth_estimate,summary,inputs_json,forecasts_json)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (ticker,target,MODEL_VERSION,recorded_at,fingerprint,growth,summary,inputs,forecasts))
        return dict(id=cursor.lastrowid, ticker=ticker, target=target, model_version=MODEL_VERSION,
                    recorded_at=recorded_at, input_hash=fingerprint, growth_estimate=growth,
                    summary=summary, inputs_json=inputs, forecasts_json=forecasts)
