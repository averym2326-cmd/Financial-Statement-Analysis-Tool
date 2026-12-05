"""Use actual fiscal dates; de-cumulate cash flows before building TTM."""
from dataclasses import dataclass
from datetime import date
import numpy as np
import pandas as pd
from data.tag_map import ITEMS

FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A"}


@dataclass
class Statements:
    annual: pd.DataFrame
    quarters: pd.DataFrame
    prior_ttm: pd.Series | None
    provenance: pd.DataFrame
    notices: list[str]


def _records(payload, as_of):
    records = {}
    shares = {}
    for fact in payload.get("facts", {}).get("us-gaap", {}).get("WeightedAverageNumberOfDilutedSharesOutstanding", {}).get("units", {}).get("shares", []):
        identity = tuple(fact.get(field) for field in ("start", "end", "filed", "accn"))
        if fact.get("form") in FORMS and isinstance(fact.get("val"), (int, float)) and not isinstance(fact["val"], bool) and np.isfinite(fact["val"]) and fact["val"] > 0:
            shares.setdefault(identity, set()).add(float(fact["val"]))
    for key, item in ITEMS.items():
        records[key] = []
        for priority, tag in enumerate(item.tags):
            for fact in payload.get("facts", {}).get("us-gaap", {}).get(tag, {}).get("units", {}).get(item.unit, []):
                if fact.get("form") not in FORMS or not fact.get("filed") or not fact.get("end"):
                    continue
                row = {**fact, "tag": tag, "priority": priority}
                counts = shares.get(tuple(fact.get(field) for field in ("start", "end", "filed", "accn")), set())
                row["basis_shares"] = next(iter(counts)) if len(counts) == 1 else np.nan
                for field in ("start", "end", "filed"):
                    row[field] = pd.Timestamp(row[field]) if row.get(field) else None
                if row["filed"] <= as_of and row["end"] <= as_of and isinstance(row.get("val"), (int, float)) and not isinstance(row["val"], bool) and np.isfinite(row["val"]):
                    records[key].append(row)
    return records


def _calendar(records):
    candidates = {}
    for key in ("revenue", "net_income"):
        for row in records[key]:
            if row["start"] is None or not row.get("fy"):
                continue
            lag = (row["filed"] - row["end"]).days
            days = (row["end"] - row["start"]).days + 1
            fp = row.get("fp", "")
            annual = row["form"].startswith("10-K") and fp == "FY" and 350 <= days <= 380
            quarter = row["form"].startswith("10-Q") and fp in ("Q1", "Q2", "Q3") and 60 <= days <= 300
            # Comparative facts carry the filing's fy/fp, not their own fiscal year.
            # shortcut: ordinary FYs and <=200-day filing lag, use a submissions calendar for transition/late filings.
            if 0 <= lag <= 200 and (annual or quarter):
                candidates.setdefault(row["end"], []).append(row)
    result, identities = [], set()
    for end, rows in candidates.items():
        filed = min(r["filed"] for r in rows)
        anchor = min((r for r in rows if r["filed"] == filed), key=lambda r: r["start"])
        q = 4 if anchor["form"].startswith("10-K") else int(anchor["fp"][-1])
        identity = (int(anchor["fy"]), q)
        if identity in identities:
            raise ValueError(f"Conflicting period endpoints for FY{identity[0]} Q{q}.")
        identities.add(identity)
        result.append({"fy": identity[0], "quarter": q, "end": end,
                       "fiscal_start": anchor["start"], "filed": filed, "accn": anchor.get("accn", "")})
    return sorted(result, key=lambda r: r["end"])


def _pick(records, key, start, end):
    item = ITEMS[key]
    matches = [r for r in records[key] if r["end"] == end and (
        item.kind == "instant" or (r["start"] is not None and start is not None and r["start"] == start))]
    if not matches:
        return np.nan, []
    chosen = min(matches, key=lambda r: (r["priority"], -r["filed"].value)).copy()
    reference = min((r for r in matches if r["tag"] == chosen["tag"]), key=lambda r: r["filed"])
    chosen["basis_reference_shares"] = reference["basis_shares"]
    chosen["basis_reference_filed"] = reference["filed"]
    return float(chosen["val"]), [chosen]


def _source(period, key, value, source, method):
    return {"period": period, "metric": key, "value": value, "method": method,
            "tags": "; ".join(dict.fromkeys(r["tag"] for r in source)),
            "filed": "; ".join(dict.fromkeys(r["filed"].date().isoformat() for r in source)),
            "accessions": "; ".join(dict.fromkeys(r.get("accn", "") for r in source)),
            "basis_shares": source[0].get("basis_shares", np.nan) if len(source) == 1 else np.nan,
            "basis_reference_shares": source[0].get("basis_reference_shares", np.nan) if len(source) == 1 else np.nan,
            "basis_reference_filed": source[0].get("basis_reference_filed", pd.NaT) if len(source) == 1 else pd.NaT,
            "fact_periods": "; ".join(dict.fromkeys(f"{r['start'].date() if r['start'] is not None else 'snapshot'} → {r['end'].date()}" for r in source))}


def _derive(row, sources, audit, period):
    for key, a, b in (("current_borrowings", "current_debt", "short_term_debt"), ("total_debt", "current_borrowings", "long_term_debt")):
        if pd.isna(row[key]) and pd.notna(row[a]) and pd.notna(row[b]):
            row[key] = row[a] + row[b]
            sources[key] = sources.get(a, []) + sources.get(b, [])
            audit.append(_source(period, key, row[key], sources[key], f"{a} + {b}"))
    formulas = {"gross_profit": ("revenue", "cogs"), "cogs": ("revenue", "gross_profit"),
                "operating_expenses": ("gross_profit", "operating_income"),
                "operating_income": ("gross_profit", "operating_expenses"),
                "nonoperating_net_expense": ("operating_income", "pretax_income"),
                "total_liabilities": ("total_assets", "equity_with_nci"),
                "equity_with_nci": ("total_assets", "total_liabilities")}
    for key, (a, b) in formulas.items():
        if pd.isna(row[key]) and pd.notna(row[a]) and pd.notna(row[b]):
            row[key] = row[a] - row[b]
            sources[key] = sources.get(a, []) + sources.get(b, [])
            audit.append(_source(period, key, row[key], sources[key], f"{a} − {b}"))


def _rolling(quarters, end):
    window = quarters[quarters.end <= end].tail(4)
    if len(window) != 4 or window.iloc[-1].end != end:
        return None
    lengths = (window.end - window.start).dt.days + 1
    serial = window.fy.to_numpy(dtype=int) * 4 + window.quarter.to_numpy(dtype=int)
    if window.duplicated(["fy", "quarter"]).any() or not np.all(np.diff(serial) == 1):
        return None
    if not lengths.between(80, 100).all() or not 350 <= (end - window.iloc[0].start).days + 1 <= 380:
        return None
    if not all((window.iloc[i].start - window.iloc[i - 1].end).days == 1 for i in range(1, 4)):
        return None
    row = {"start": window.iloc[0].start, "end": end}
    # shortcut: TTM EPS sums rounded quarters, reconcile weighted shares when exact diluted EPS is needed.
    for key, item in ITEMS.items():
        row[key] = window.iloc[-1][key] if item.kind == "instant" else window[key].sum(min_count=4)
    return pd.Series(row)


def build_statements(payload, as_of=None):
    """Build annual, quarterly and FY2026 TTM tables with fact-level provenance."""
    records = _records(payload, pd.Timestamp(as_of or date.today()).normalize())
    calendar = _calendar(records)
    if not calendar:
        raise ValueError("No usable annual/quarterly revenue or net-income periods found in standard USD tags.")
    audit, annual, quarters = [], [], []
    for period in calendar:
        fy, q, end = period["fy"], period["quarter"], period["end"]
        if not 2020 <= fy <= 2026:
            continue
        prior = next((p for p in calendar if p["fy"] == fy and p["quarter"] == q - 1), None)
        fiscal_start = period["fiscal_start"]
        if q != 4:
            first = next((p for p in calendar if p["fy"] == fy and p["quarter"] == 1), None)
            if first:
                fiscal_start = first["fiscal_start"]
        start = fiscal_start if q == 1 else prior["end"] + pd.Timedelta(days=1) if prior else None
        if q == 4:
            annual_row = {"period": f"FY{fy}", "fy": fy, "start": fiscal_start, "end": end}
            sources = {}
            for key in ITEMS:
                value, source = _pick(records, key, fiscal_start, end)
                annual_row[key], sources[key] = value, source
                if source:
                    audit.append(_source(annual_row["period"], key, value, source, "reported annual / snapshot"))
            _derive(annual_row, sources, audit, annual_row["period"])
            annual.append(annual_row)
        if start is None or not 80 <= (end - start).days + 1 <= 100:
            continue
        row = {"period": f"FY{fy} Q{q}", "fy": fy, "quarter": q, "start": start, "end": end}
        sources = {}
        for key, item in ITEMS.items():
            value, source = _pick(records, key, start, end)
            method = "reported quarter / snapshot"
            if pd.isna(value) and item.kind != "instant" and prior is not None:
                ytd, ys = _pick(records, key, fiscal_start, end)
                previous_ytd, ps = _pick(records, key, fiscal_start, prior["end"])
                if pd.notna(ytd) and pd.notna(previous_ytd):
                    value, source = ytd - previous_ytd, ys + ps
                    method = "FY − 9M YTD" if q == 4 else "YTD − prior YTD"
            row[key], sources[key] = value, source
            if source:
                audit.append(_source(row["period"], key, value, source, method))
        _derive(row, sources, audit, row["period"])
        quarters.append(row)
    qt, at = pd.DataFrame(quarters), pd.DataFrame(annual)
    if at.empty or qt.empty:
        raise ValueError("Insufficient standard annual and quarterly data to build the analysis.")
    qt = qt.sort_values("end").reset_index(drop=True)
    at = at.sort_values("end").set_index("period")
    notices, prior_ttm, ttm = [], None, None
    eligible = [p for p in calendar if p["fy"] == 2026 and p["quarter"] < 4]
    if eligible:
        anchor = max(eligible, key=lambda p: p["end"])
        ttm = _rolling(qt, anchor["end"])
        if ttm is not None:
            ttm["fy"] = 2026
            at = pd.concat([at, pd.DataFrame([ttm], index=["FY2026 TTM"])])
            qt = qt[qt.end <= anchor["end"]].reset_index(drop=True)
            comparable = qt[(qt.fy == anchor["fy"] - 1) & (qt.quarter == anchor["quarter"])]
            if not comparable.empty:
                prior_ttm = _rolling(qt, comparable.iloc[0].end)
                if prior_ttm is not None and not 350 <= (anchor["end"] - prior_ttm.end).days <= 380:
                    prior_ttm = None
            if prior_ttm is None:
                notices.append("Matching prior-year TTM unavailable; YoY comparisons are unavailable.")
            for key, item in ITEMS.items():
                if pd.notna(ttm[key]):
                    window = qt.tail(1 if item.kind == "instant" else 4).period.tolist()
                    components = [a for a in audit if a["period"] in window and a["metric"] == key]
                    source = _source("FY2026 TTM", key, ttm[key], [], "latest quarter snapshot" if item.kind == "instant" else "sum of four discrete fiscal quarters")
                    for field in ("tags", "filed", "accessions", "fact_periods"):
                        source[field] = "; ".join(dict.fromkeys(part for a in components for part in a[field].split("; ") if part))
                    audit.append(source)
            notices.append("FY2026 TTM ends at the latest available FY2026 10-Q; balance sheets use that snapshot. YoY uses the matching prior TTM/snapshot, not FY2025.")
            notices.append("TTM EPS sums quarterly diluted EPS and is approximate because of rounding/changing share counts; P/E/yield are suppressed for split-affected or unverified share bases.")
    if ttm is None:
        notices.append("FY2026 TTM unavailable: no FY2026 10-Q anchor or four contiguous fiscal quarters. No older period has been relabeled FY2026.")
    wanted = [f"FY{y}" for y in (2022, 2023, 2024, 2025)] + ["FY2026 TTM"]
    qt.attrs["latest_statement_end"] = max(p["end"] for p in calendar)
    return Statements(at.reindex(wanted), qt, prior_ttm, pd.DataFrame(audit), notices)
