"""Horizontal/vertical analysis with comparable prior TTM and explicit NA."""
import numpy as np
import pandas as pd
from data.tag_map import BALANCE, INCOME, ITEMS

RATIO_LABELS = {"current_ratio": "Current ratio (×)", "debt_to_assets": "Liabilities / assets (%)",
                "gross_margin": "Gross margin (%)", "profit_margin": "Profit margin (%)",
                "pe": "Price / diluted EPS (×)", "dividend_yield": "Cash dividend yield (%)"}


def divide(a, b):
    """Divide finite series; zero denominators/overflow are unavailable."""
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        result = a.where(np.isfinite(a)) / b.where(np.isfinite(b) & b.ne(0))
    return result.where(np.isfinite(result))


def percent_change(current, previous):
    """Return change / abs(prior) × 100; narrowing losses count as improvement."""
    return 100 * divide(current - previous, previous.abs())


def calculate(annual, prior_ttm=None):
    """Return values, growth, common-size tables, ratios and alert inputs."""
    values = annual.copy()
    numeric = [key for key in [*ITEMS, "price", "cash_dps", "market_eps"] if key in values]
    values[numeric] = values[numeric].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)
    previous = values.shift(1)
    if "FY2026 TTM" in values.index:
        previous.loc["FY2026 TTM", :] = np.nan
        if prior_ttm is not None:
            for key in previous.columns.intersection(prior_ttm.index):
                previous.loc["FY2026 TTM", key] = prior_ttm[key]
    previous[numeric] = previous[numeric].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)
    growth = percent_change(values[numeric], previous[numeric])

    def ratios(table):
        result = pd.DataFrame(index=table.index)
        result["current_ratio"] = divide(table.current_assets, table.current_liabilities)
        result["debt_to_assets"] = 100 * divide(table.total_liabilities, table.total_assets)
        result["gross_margin"] = 100 * divide(table.revenue - table.cogs, table.revenue)
        result["profit_margin"] = 100 * divide(table.net_income, table.revenue)
        price = table.get("price", pd.Series(np.nan, index=table.index))
        price = price.where(np.isfinite(price) & price.gt(0))
        eps = table.get("market_eps", table.eps)
        result["pe"] = divide(price, eps.where(eps > 0))
        result["dividend_yield"] = 100 * divide(table.get("cash_dps", pd.Series(np.nan, index=table.index)), price.where(price > 0))
        if "market_basis_safe" in table:
            result[["pe", "dividend_yield"]] = result[["pe", "dividend_yield"]].where(table.market_basis_safe.eq(True), axis=0)
        return result

    ratio_table, previous_ratios = ratios(values), ratios(previous)
    signals = {}
    for key in numeric:
        signals[f"{key}_yoy"] = growth[key]
        signals[key] = values[key]
    for key in ratio_table:
        signals[key] = ratio_table[key]
        signals[f"{key}_yoy"] = percent_change(ratio_table[key], previous_ratios[key])
        signals[f"{key}_delta"] = ratio_table[key] - previous_ratios[key]
    signals["cfo_less_income"] = values.cfo - values.net_income
    signals["expense_growth_gap"] = growth.operating_expenses - growth.revenue
    signals["shareholder_payout_gap"] = values.buybacks + values.dividends - values.cfo
    signals["cfo_positive"] = values.cfo.gt(0).where(values.cfo.notna())
    return {"values": values, "previous": previous, "growth": growth,
            "income_common_size": divide(values[INCOME].T, values.revenue).T * 100,
            "balance_common_size": divide(values[BALANCE].T, values.total_assets).T * 100,
            "ratios": ratio_table, "ratio_changes": ratio_table - previous_ratios,
            "signals": pd.DataFrame(signals, index=values.index)}
