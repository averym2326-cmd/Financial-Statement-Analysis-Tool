"""Pure financial comparisons; amounts stay in dollars and ratios in decimals."""

import numpy as np
import pandas as pd

from data.tag_map import TAG_MAP, UNITS
from core.statements import OTHER_FORMULAS

INCOME_ITEMS = [item for item in list(TAG_MAP)[:15] if item not in UNITS]
BALANCE_ITEMS = [item for item, (kind, _) in TAG_MAP.items() if kind == "instant"] + list(OTHER_FORMULAS)
LINE_ITEMS = list(TAG_MAP) + list(OTHER_FORMULAS)
OPERATING_EXPENSES = ["cogs", "sga", "rnd", "operating_lease_cost", "operating_expenses"]
NONOPERATING_EXPENSES = ["interest_expense", "nonoperating_income", "income_tax"]
PERCENT_RATIOS = ["gross_margin", "profit_margin", "operating_margin", "debt_to_assets", "dividend_yield", "payout_vs_cfo"]


def safe_divide(numerator, denominator):
    """Divide finite inputs; zero divisors/overflow are unavailable, negatives valid."""
    if isinstance(denominator, (pd.Series, pd.DataFrame)):
        denominator = denominator.where(np.isfinite(denominator) & denominator.ne(0))
    elif pd.isna(denominator) or not np.isfinite(denominator) or denominator == 0:
        denominator = np.nan
    if isinstance(numerator, (pd.Series, pd.DataFrame)):
        numerator = numerator.where(np.isfinite(numerator))
    elif pd.isna(numerator) or not np.isfinite(numerator):
        numerator = np.nan
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        result = numerator / denominator
    return result.where(np.isfinite(result)) if isinstance(result, (pd.Series, pd.DataFrame)) else result if np.isfinite(result) else np.nan


def pct_change(curr, prior):
    """Return (current − prior) / abs(prior) × 100, or NaN for zero/NaN bases.

    The absolute base preserves the meaning of improvement from a loss: a loss
    shrinking from −100 to −50 is +50%, rather than a negative growth rate.
    """
    return safe_divide(curr - prior, abs(prior)) * 100


def pp_change(curr, prior):
    """Subtract prior from current; percentage inputs yield percentage points."""
    return safe_divide(curr - prior, 1)


def prior_year(table):
    """Align full FYs; TTM comparisons need an explicit matching-period baseline."""
    previous = table.reindex(table.index - 1)
    previous.index = table.index
    ttm_years = table.index[table["is_ttm"].eq(True)] if "is_ttm" in table else table.attrs.get("ttm_years", [])
    previous.loc[table.index.intersection(ttm_years)] = np.nan
    return previous


def horizontal(annual, previous=None):
    """Return YoY changes; pass matching_prior for TTM, otherwise it stays unavailable."""
    values = annual.reindex(columns=LINE_ITEMS)
    previous = prior_year(annual) if previous is None else previous
    result = pct_change(values, previous.reindex(index=annual.index, columns=LINE_ITEMS))
    result["cfo_positive"] = annual["cfo"].gt(0).astype("boolean").where(np.isfinite(annual["cfo"]))
    return result


def growth_index(annual, base_year=2023):
    """Return line-item indexes with FY2023 = 100; unavailable/zero bases are NaN."""
    values = annual.reindex(columns=LINE_ITEMS)
    base = values.loc[base_year] if base_year in values.index else pd.Series(np.nan, index=values.columns)
    return safe_divide(values, base) * 100


def growth_cagr(annual, base_year=2023, end_year=2026):
    """Return annualized sales and income growth (%); nonpositive endpoints are n/m.

    A TTM endpoint is an indicative comparison, not a completed fiscal year.
    """
    result = pd.DataFrame(np.nan, index=annual.index, columns=["net_sales", "net_income"])
    if base_year not in annual.index or end_year not in annual.index or end_year <= base_year:
        return result
    for item in result:
        base, end = annual.loc[base_year, item], annual.loc[end_year, item]
        if np.isfinite(base) and np.isfinite(end) and base > 0 and end > 0:
            result.loc[end_year, item] = ((end / base) ** (1 / (end_year - base_year)) - 1) * 100
    return result


def vertical_income(annual):
    """Express each income line as a percentage of sales; totals overlap details."""
    return safe_divide(annual.reindex(columns=INCOME_ITEMS).T, annual["net_sales"]).T * 100


def vertical_balance(annual):
    """Express every balance line as a percentage of total assets."""
    return safe_divide(annual.reindex(columns=BALANCE_ITEMS).T, annual["total_assets"]).T * 100


def ratios(annual):
    """Calculate guarded ratios; margins/yields are decimals and multiples are x.

    P/E is not meaningful when EPS is nonpositive. An explicitly reported zero
    dividend is zero yield; a missing dividend concept remains unknown (NaN).
    """
    result = pd.DataFrame(index=annual.index)
    result["gross_margin"] = safe_divide(annual.net_sales - annual.cogs, annual.net_sales)
    result["profit_margin"] = safe_divide(annual.net_income, annual.net_sales)
    result["operating_margin"] = safe_divide(annual.operating_income, annual.net_sales)
    result["current_ratio"] = safe_divide(annual.current_assets, annual.current_liabilities)
    result["debt_to_assets"] = safe_divide(annual.total_liabilities, annual.total_assets)
    price = annual.get("price", pd.Series(np.nan, index=annual.index))
    price = price.where(np.isfinite(price) & price.gt(0))
    result["pe"] = safe_divide(price, annual.eps_diluted.where(annual.eps_diluted.gt(0)))
    result["dividend_yield"] = safe_divide(annual.dividends_per_share, price)
    if "market_basis_safe" in annual:
        safe = annual["market_basis_safe"].eq(True)
        result[["pe","dividend_yield"]] = result[["pe","dividend_yield"]].where(safe, axis=0)
    result["payout_vs_cfo"] = safe_divide(annual.buybacks + annual.dividends_paid, annual.cfo)
    result.attrs["ttm_years"] = annual.index[annual["is_ttm"].eq(True)].tolist() if "is_ttm" in annual else []
    return result


def ratio_changes(ratio_table, previous=None):
    """Compare matched ratio tables in pp/x; unknown prior TTM ratios stay unavailable."""
    result = pp_change(ratio_table, prior_year(ratio_table) if previous is None else previous)
    result[PERCENT_RATIOS] *= 100
    return result


def income_bridge(annual):
    """Keep reported amounts and expose gaps at each statement subtotal."""
    result = annual[["net_sales", "cogs", "gross_profit", "operating_expenses", "operating_income", "nonoperating_income", "income_tax", "net_income"]].copy()
    result["gross_profit_residual"] = result.gross_profit - (result.net_sales - result.cogs)
    result["operating_residual"] = result.operating_income - (result.gross_profit - result.operating_expenses)
    result["net_income_residual"] = result.net_income - (result.operating_income + result.nonoperating_income - result.income_tax)
    return result


def income_composition(annual):
    """Return signed reported components plus an explicit reconciliation gap."""
    parts = annual[["cogs", "operating_expenses", "income_tax", "net_income"]].copy()
    parts["nonoperating_cost"] = -annual.nonoperating_income
    parts["reconciliation_residual"] = annual.net_sales - parts.sum(axis=1, min_count=len(parts.columns))
    complete = np.isfinite(parts).all(axis=1) & np.isfinite(annual.net_sales) & annual.net_sales.ne(0)
    return safe_divide(parts.T, annual.net_sales.where(complete)).T * 100


def balance_composition(annual, side="assets"):
    """Return disjoint dollar components, explicitly retaining unallocated amounts.

    Missing detailed concepts are not asserted to be zero: the unallocated
    bucket captures the part of total assets that cannot be assigned to them.
    """
    if side not in {"assets", "funding"}:
        raise ValueError("Balance composition side must be assets or funding.")
    columns = ["cash", "accounts_receivable", "inventory", "other_current_assets", "ppe_net", "goodwill", "other_noncurrent_assets"] if side == "assets" else ["current_liabilities", "long_term_debt_noncurrent", "other_noncurrent_liabilities", "consolidated_equity"]
    result = annual.reindex(columns=columns).copy()
    result = result.where(np.isfinite(result))
    known = result.sum(axis=1)
    remainder = annual.total_assets - known
    invalid = (known > annual.total_assets) & ~np.isclose(known, annual.total_assets, rtol=1e-9, atol=1e-6)
    invalid |= result.lt(0).any(axis=1) if side == "assets" else result.other_noncurrent_liabilities.lt(0)
    invalid |= ~np.isfinite(annual.total_assets)
    if side == "assets":
        invalid |= annual.total_assets.le(0)
    result["unallocated_assets" if side == "assets" else "unallocated_funding"] = remainder.where(remainder.ge(0), 0.)
    result.loc[invalid] = np.nan
    result["total_assets_only"] = annual.total_assets.where(invalid & np.isfinite(annual.total_assets))
    result.attrs["invalid_years"] = list(result.index[invalid])
    return result
