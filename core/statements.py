"""Build statements from period dates, never from the filing's `fy` label."""

from dataclasses import dataclass
import logging

import numpy as np
import pandas as pd

from data.tag_map import TAG_MAP, UNITS

logger = logging.getLogger(__name__)
ANNUAL_FORMS = {"10-K", "10-K/A"}
QUARTERLY_FORMS = ANNUAL_FORMS | {"10-Q", "10-Q/A"}
OTHER_FORMULAS = {
    "other_current_assets": ("current_assets", ["cash", "accounts_receivable", "inventory"]),
    "other_noncurrent_assets": ("total_assets", ["current_assets", "ppe_net", "goodwill"]),
    "other_current_liabilities": ("current_liabilities", ["accounts_payable", "current_debt"]),
    "other_noncurrent_liabilities": ("total_liabilities", ["current_liabilities", "long_term_debt_noncurrent"]),
}


@dataclass
class StatementResult:
    """Statement values and provenance; missing values remain NaN."""

    table: pd.DataFrame
    tags_used: dict
    missing: list


def _records(companyfacts, item, forms, days=None):
    kind, tags = TAG_MAP[item]
    concepts = companyfacts.get("facts", {}).get("us-gaap", {})
    for tag in tags:
        rows = []
        for fact in concepts.get(tag, {}).get("units", {}).get(UNITS.get(item, "USD"), []):
            if fact.get("form") not in forms or "end" not in fact:
                continue
            end = pd.Timestamp(fact["end"])
            start = pd.Timestamp(fact.get("start", pd.NaT))
            if kind == "duration" and (pd.isna(start) or days is not None and not days[0] <= (end - start).days + 1 <= days[1]):
                continue
            value = fact.get("val")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
                continue
            rows.append({"start": start, "end": end, "filed": fact.get("filed", ""), "value": fact["val"], "form": fact["form"]})
        if rows:
            frame = pd.DataFrame(rows).sort_values("filed", kind="stable").drop_duplicates("end", keep="last")
            return frame.sort_values("end"), tag
    return pd.DataFrame(columns=["start", "end", "filed", "value", "form"]), None


def _complete(table, tags):
    # Mixed TTM rows contain dates/booleans; restore numeric line-item dtypes.
    table[list(TAG_MAP)] = table[list(TAG_MAP)].apply(pd.to_numeric, errors="coerce").astype(float)
    formulas = {
        "gross_profit": ("net_sales", "cogs"),
        "operating_expenses": ("gross_profit", "operating_income"),
        "total_liabilities": ("total_assets", "consolidated_equity"),
        "consolidated_equity": ("total_assets", "total_liabilities"),
        "long_term_debt_noncurrent": ("long_term_debt", "current_debt"),
    }
    for item, (left, right) in formulas.items():
        calculated = table[left] - table[right]
        if f"{left}_start" in table and f"{right}_start" in table:
            same_period = table[f"{left}_start"].eq(table[f"{right}_start"]) & table[f"{left}_end"].eq(table[f"{right}_end"])
            calculated = calculated.where(same_period)
        filled = table[item].isna() & calculated.notna()
        table[item] = table[item].fillna(calculated)
        if f"{item}_start" in table:
            for suffix in ("start", "end"):
                table.loc[filled, f"{item}_{suffix}"] = table.loc[filled, f"{left}_{suffix}"]
        if filled.any():
            tags[item] = f"{tags.get(item) or ''}; computed: {left} - {right}".lstrip("; ")
    total_debt = table["long_term_debt_noncurrent"] + table["current_debt"]
    if (table["long_term_debt"].isna() & total_debt.notna()).any():
        tags["long_term_debt"] = f"{tags.get('long_term_debt') or ''}; computed: long_term_debt_noncurrent + current_debt".lstrip("; ")
    table["long_term_debt"] = table["long_term_debt"].fillna(total_debt)
    for item, (total, parts) in OTHER_FORMULAS.items():
        value = table[total] - table[parts].sum(axis=1, min_count=len(parts))
        if (value < 0).any():
            logger.warning("%s is negative for %s; retained for review. Check overlapping XBRL concepts.", item, list(table.index[value < 0]))
        table[item] = value
        tags[item] = f"computed: {total} - {' - '.join(parts)}"
    missing = [item for item in list(TAG_MAP) + list(OTHER_FORMULAS) if table[item].isna().all()]
    return StatementResult(table, tags, missing)


def _align_facts(table, extracted):
    for item, records in extracted.items():
        facts = records.set_index("end", drop=False).reindex(table["period_end"])
        table[item] = facts["value"].to_numpy()
        if TAG_MAP[item][0] == "duration":
            for suffix in ("start", "end"):
                table[f"{item}_{suffix}"] = pd.to_datetime(facts[suffix]).to_numpy()
            valid = table[f"{item}_start"].eq(table["period_start"]) & table[f"{item}_end"].eq(table["period_end"])
            table[item] = table[item].where(valid)
    return table


def build_annual(companyfacts, start_year=2020, end_year=2026):
    """Extract full-year 10-K facts; latest filed wins and end-date year labels FY.

    Duration facts must span 350–380 days. Instant facts are restricted to
    observed full-year endpoints so a comparative interim balance cannot become
    an annual balance sheet. Missing concepts stay NaN, including for banks.
    """
    extracted, tags = {}, {}
    annual_ends, starts = set(), {}
    for item, (kind, _) in TAG_MAP.items():
        records, tag = _records(companyfacts, item, ANNUAL_FORMS, (350, 380))
        extracted[item] = records
        tags[item] = tag
        if kind == "duration":
            annual_ends.update(records["end"])
            for row in records.itertuples():
                starts.setdefault(row.end, []).append(row.start)
    ends = sorted(end for end in annual_ends if start_year <= end.year <= end_year)
    # A changed fiscal year can produce two year ends; the later date wins.
    by_year = {end.year: end for end in ends}
    table = pd.DataFrame(index=pd.Index(sorted(by_year), name="fiscal_year"))
    table["period_end"] = pd.to_datetime([by_year[year] for year in table.index])
    table["period_start"] = pd.to_datetime([pd.Series(starts[end]).mode().iloc[0] for end in table["period_end"]])
    table["is_ttm"] = False
    return _complete(_align_facts(table, extracted), tags)


def fiscal_year_end_month(annual):
    """Infer the usual year-end month from full-year statement endpoints."""
    if annual.empty:
        raise ValueError("No full-year 10-K periods found; fiscal year-end cannot be inferred.")
    months = annual["period_end"].dt.month
    modes = months.mode()
    return int(next(month for month in reversed(months.tolist()) if month in modes.values))


def _quarter_key(end, annual, month):
    candidates = []
    for year in range(end.year - 1, end.year + 2):
        anchor = annual.loc[year, "period_end"] if year in annual.index else pd.Timestamp(year, month, 1) + pd.offsets.MonthEnd()
        for quarter in range(1, 5):
            expected = anchor - pd.DateOffset(months=3 * (4 - quarter))
            candidates.append((abs((end - expected).days), year, quarter))
    distance, year, quarter = min(candidates)
    return (year, quarter) if distance <= 20 else None


def build_quarterly(companyfacts, start_year=2020, end_year=None):
    """Extract 80–100-day quarters and derive Q4 only when Q1–Q3 exist.

    Fiscal quarters follow the annual year end (including 52/53-week calendars).
    YTD facts never masquerade as individual quarters. Weighted-average shares
    are time weighted rather than added; EPS and dividends per share are additive.
    `derived_items` identifies each imputed field, while `is_derived` marks its row.
    By default new fiscal years are admitted; an explicit end_year limits history.
    """
    annual = build_annual(companyfacts, start_year - 1, 9999 if end_year is None else end_year).table
    extracted, tags, endpoints, starts = {}, {}, set(), {}
    for item, (kind, _) in TAG_MAP.items():
        records, tag = _records(companyfacts, item, QUARTERLY_FORMS, (80, 100))
        extracted[item], tags[item] = records, tag
        if kind == "duration":
            endpoints.update(records["end"])
            for row in records.itertuples():
                starts.setdefault(row.end, []).append(row.start)
    endpoints.update(annual["period_end"])
    by_quarter = {}
    if not annual.empty:
        month = fiscal_year_end_month(annual)
        for end in sorted(endpoints):
            key = _quarter_key(end, annual, month)
            if key and start_year <= key[0] and (end_year is None or key[0] <= end_year):
                by_quarter[key] = end
    index = pd.MultiIndex.from_tuples(sorted(by_quarter), names=["fiscal_year", "quarter"])
    table = pd.DataFrame(index=index)
    table["period_end"] = pd.to_datetime([by_quarter[key] for key in index])
    boundaries = {}
    for (year, quarter), end in by_quarter.items():
        previous = (year, quarter - 1) if quarter > 1 else (year - 1, 4)
        if previous in by_quarter:
            start = by_quarter[previous] + pd.Timedelta(days=1)
        elif quarter == 1 and year in annual.index:
            start = annual.loc[year, "period_start"]
        elif quarter == 1 and year - 1 in annual.index:
            start = annual.loc[year - 1, "period_end"] + pd.Timedelta(days=1)
        else:
            start = pd.Series(starts[end]).mode().iloc[0] if end in starts else pd.NaT
        boundaries[(year, quarter)] = start if pd.notna(start) and 80 <= (end - start).days + 1 <= 100 else pd.NaT
    table["period_start"] = pd.to_datetime([boundaries[key] for key in index])
    table = _align_facts(table, extracted)
    table = _complete(table, tags).table
    derived = {key: [] for key in index}
    for year in annual.index:
        keys = [(year, q) for q in (1, 2, 3, 4)]
        if not all(key in table.index for key in keys):
            continue
        prior = table.loc[keys[:3]]
        if pd.isna(table.loc[(year, 4), "period_start"]) or prior["period_start"].isna().any():
            continue
        for item, (kind, _) in TAG_MAP.items():
            if kind != "duration" or pd.notna(table.loc[(year, 4), item]) or prior[item].isna().any() or pd.isna(annual.loc[year, item]):
                continue
            value = annual.loc[year, item] - prior[item].sum()
            starts_for_item = prior[f"{item}_start"]
            ends_for_item = prior[f"{item}_end"]
            if starts_for_item.isna().any() or not starts_for_item.eq(prior["period_start"]).all() or not ends_for_item.eq(prior["period_end"]).all():
                continue
            if (
                starts_for_item.iloc[0] != annual.loc[year, f"{item}_start"]
                or annual.loc[year, f"{item}_end"] != table.loc[(year, 4), "period_end"]
                or any(starts_for_item.iloc[i] != ends_for_item.iloc[i - 1] + pd.Timedelta(days=1) for i in (1, 2))
            ):
                continue
            if item == "diluted_shares":
                # Share counts are averages over time, not annual cash flows.
                days = (ends_for_item - starts_for_item).dt.days + 1
                q4_days = (table.loc[(year, 4), "period_end"] - table.loc[(year, 4), "period_start"]).days + 1
                value = (annual.loc[year, item] * (days.sum() + q4_days) - (prior[item] * days).sum()) / q4_days
            table.loc[(year, 4), item] = value
            table.loc[(year, 4), f"{item}_start"] = table.loc[(year, 4), "period_start"]
            table.loc[(year, 4), f"{item}_end"] = table.loc[(year, 4), "period_end"]
            derived[(year, 4)].append(item)
    table["derived_items"] = [", ".join(derived[key]) for key in table.index]
    table["is_derived"] = table["derived_items"].ne("")
    return _complete(table.sort_values("period_end"), tags)


def _ttm_row(quarters, key):
    if quarters.index.has_duplicates:
        raise ValueError("Quarterly statements require unique fiscal year/quarter identities.")
    if key not in quarters.index:
        return None
    year, quarter = key
    serial = year * 4 + quarter
    keys = [((value - 1) // 4, (value - 1) % 4 + 1) for value in range(serial - 3, serial + 1)]
    window = quarters.reindex(pd.MultiIndex.from_tuples(keys, names=quarters.index.names))
    lengths = (window["period_end"] - window["period_start"]).dt.days + 1
    complete = lengths.between(80, 100).all()
    complete = complete and all(window["period_start"].iloc[i] == window["period_end"].iloc[i - 1] + pd.Timedelta(days=1) for i in (1, 2, 3))
    complete = complete and 350 <= (window["period_end"].iloc[-1] - window["period_start"].iloc[0]).days + 1 <= 380
    row = {"period_start": window["period_start"].iloc[0] if complete else pd.NaT, "period_end": quarters.loc[key, "period_end"], "is_ttm": True}
    for item, (kind, _) in TAG_MAP.items():
        if kind == "instant":
            row[item] = quarters.loc[key, item]
            continue
        valid = complete and window[item].notna().all()
        valid = valid and window[f"{item}_start"].eq(window["period_start"]).all() and window[f"{item}_end"].eq(window["period_end"]).all()
        row[item] = window[item].sum() if valid else np.nan
        row[f"{item}_start"] = row["period_start"] if valid else pd.NaT
        row[f"{item}_end"] = row["period_end"] if valid else pd.NaT
        if valid and item == "diluted_shares":
            days = (window[f"{item}_end"] - window[f"{item}_start"]).dt.days + 1
            row[item] = (window[item] * days).sum() / days.sum()
    return pd.Series(row)


def matching_prior(annual, quarterly):
    """Align FY comparators, using the exact prior-year fiscal quarter for TTM.

    Missing matching anchors leave all comparisons unavailable. A present anchor
    can supply its balance snapshot even when four valid flow quarters are absent.
    """
    previous = annual.reindex(annual.index - 1).copy()
    previous.index = annual.index
    for year in annual.index[annual["is_ttm"].eq(True)]:
        previous.loc[year] = np.nan
        anchors = quarterly.loc[quarterly["period_end"].eq(annual.loc[year, "period_end"])]
        if len(anchors) != 1:
            continue
        fy, quarter = anchors.index[0]
        row = _ttm_row(quarterly, (fy - 1, quarter))
        if row is not None and 350 <= (annual.loc[year, "period_end"] - row["period_end"]).days <= 380:
            previous.loc[year] = row.reindex(previous.columns)
    return _complete(previous, {}).table


def build_display_annual(companyfacts, annual=None, quarterly=None):
    """Return FY2023–2026, adding FY2026 TTM when its 10-K is unavailable.

    Additive flows require four consecutive fiscal quarters with no missing
    values. Balance sheets use the latest 10-Q endpoint. Weighted-average
    diluted shares use quarter lengths; per-share flows use the specified sum.
    No FY2026 observation means no fabricated FY2026 row.
    """
    annual = annual if annual is not None else build_annual(companyfacts)
    quarterly = quarterly if quarterly is not None else build_quarterly(companyfacts)
    table, tags = annual.table.copy(), annual.tags_used.copy()
    quarters = quarterly.table
    if 2026 not in table.index and not quarters.empty and 2026 in quarters.index.get_level_values("fiscal_year"):
        current = quarters.xs(2026, level="fiscal_year")
        # Require an actual interim filing date, even if its balance tags are absent.
        interim_ends = set()
        for item, (kind, _) in TAG_MAP.items():
            records, _ = _records(companyfacts, item, {"10-Q", "10-Q/A"}, (80, 100) if kind == "duration" else None)
            interim_ends.update(records["end"])
        observed_interims = current.loc[current["period_end"].isin(interim_ends), "period_end"]
        if not observed_interims.empty:
            latest_end = observed_interims.max()
            key = quarters.index[quarters["period_end"].eq(latest_end)][0]
            row = _ttm_row(quarters, key)
            for item, (kind, _) in TAG_MAP.items():
                if kind == "instant":
                    records, tag = _records(companyfacts, item, {"10-Q", "10-Q/A"})
                    row[item] = records.set_index("end")["value"].get(latest_end, np.nan)
                else:
                    tag = quarterly.tags_used.get(item)
                if tag:
                    tags[item] = tag
            table = pd.concat([table, pd.DataFrame([row], index=pd.Index([2026], name="fiscal_year"))])
    return _complete(table.loc[table.index.isin(range(2023, 2027))].copy(), tags)


def fiscal_year_label(year, row):
    """Use an explicit as-of label for every displayed TTM observation."""
    return f"FY{year} (TTM through {row['period_end']:%Y-%m-%d})" if row["is_ttm"] else f"FY{year}"
