"""Shared offline analysis pipeline for the dashboard and notebooks."""

from core import metrics
from core.flags import evaluate_flags
from core.forecast import fit_forecast, seasonal_growth_forecast
from core.statements import matching_prior


def analyze(annual, quarterly, target="net_sales", previous=None):
    """Compute the dashboard's financial tables and model without any I/O."""
    ratio_table = metrics.ratios(annual)
    previous = matching_prior(annual, quarterly) if previous is None else previous
    previous_ratios = metrics.ratios(previous)
    return {
        "previous": previous,
        "horizontal": metrics.horizontal(annual, previous),
        "growth_index": metrics.growth_index(annual),
        "cagr": metrics.growth_cagr(annual),
        "vertical_income": metrics.vertical_income(annual),
        "vertical_balance": metrics.vertical_balance(annual),
        "ratios": ratio_table,
        "ratio_changes": metrics.ratio_changes(ratio_table, previous_ratios),
        "ratio_benchmark": previous_ratios,
        "income_bridge": metrics.income_bridge(annual),
        "income_composition": metrics.income_composition(annual),
        "assets": metrics.balance_composition(annual),
        "funding": metrics.balance_composition(annual, "funding"),
        "flags": evaluate_flags(annual, previous=previous),
        "forecast": fit_forecast(quarterly, target, annual.period_end.max()),
        "growth_forecast": seasonal_growth_forecast(quarterly, target, annual.period_end.max()),
    }
