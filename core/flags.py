"""Transparent named accounting checks with thresholds and wording from YAML."""

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from core.metrics import pct_change, pp_change, ratios, prior_year

TOLERANCE = 1e-9
DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config/flags.yaml"
PRIOR_REQUIRED = {"cash_down_debt_up", "current_ratio_drop", "debt_to_assets_rise", "gross_margin_drop", "expenses_outpace_revenue"}


def _outcome(triggered, **values):
    if any(pd.isna(value) or not np.isfinite(value) for value in values.values()):
        return False, values, "insufficient data"
    return bool(triggered), values, "triggered" if triggered else "clear"


def check_cash_down_debt_up(curr, prior, params):
    """Compare liquidity and debt growth, using one consistent debt basis."""
    debt = "long_term_debt" if pd.notna(curr["long_term_debt"]) and pd.notna(prior["long_term_debt"]) else "total_liabilities"
    cash_change = pct_change(curr["cash"], prior["cash"])
    debt_change = pct_change(curr[debt], prior[debt])
    return _outcome(cash_change < params["cash_change_pct_below"] - TOLERANCE and debt_change > params["debt_change_pct_above"] + TOLERANCE, cash_change=cash_change, debt_change=debt_change)


def check_cfo_not_positive(curr, prior, params):
    """Identify operations consuming cash or breaking even."""
    return _outcome(curr["cfo"] <= 0, cfo=curr["cfo"])


def check_cfo_below_net_income(curr, prior, params):
    """Compare operating cash generation with reported earnings."""
    return _outcome(curr["cfo"] < curr["net_income"] - TOLERANCE, cfo=curr["cfo"], net_income=curr["net_income"])


def check_current_ratio_low(curr, prior, params):
    """Test the configured short-term coverage floor."""
    return _outcome(curr["current_ratio"] < params["min"] - TOLERANCE, current_ratio=curr["current_ratio"])


def check_current_ratio_drop(curr, prior, params):
    """Test the rule's relative YoY liquidity decline threshold."""
    change = pct_change(curr["current_ratio"], prior["current_ratio"])
    return _outcome(change < -params["pct_drop_more_than"] - TOLERANCE, current_ratio_change=change)


def check_debt_to_assets_rise(curr, prior, params):
    """Compare liability/assets percentages in percentage points."""
    change = pp_change(curr["debt_to_assets"], prior["debt_to_assets"]) * 100
    return _outcome(change > params["pp_increase_more_than"] + TOLERANCE, debt_to_assets_change=change)


def check_gross_margin_drop(curr, prior, params):
    """Compare gross margins in percentage points."""
    change = pp_change(curr["gross_margin"], prior["gross_margin"]) * 100
    return _outcome(change < -params["pp_drop_more_than"] - TOLERANCE, gross_margin_change=change)


def check_expenses_outpace_revenue(curr, prior, params):
    """Compare growth in COGS plus operating expenses with revenue growth."""
    expense = pct_change(curr["cogs"] + curr["operating_expenses"], prior["cogs"] + prior["operating_expenses"])
    sales = pct_change(curr["net_sales"], prior["net_sales"])
    return _outcome(expense > sales + TOLERANCE, expense_change=expense, sales_change=sales)


def check_payout_exceeds_cfo(curr, prior, params):
    """Identify shareholder distributions above operating cash generation."""
    payout = curr["buybacks"] + curr["dividends_paid"]
    return _outcome(payout > curr["cfo"] + TOLERANCE, payout=payout, cfo=curr["cfo"])


CHECKS = {
    "cash_down_debt_up": check_cash_down_debt_up,
    "cfo_not_positive": check_cfo_not_positive,
    "cfo_below_net_income": check_cfo_below_net_income,
    "current_ratio_low": check_current_ratio_low,
    "current_ratio_drop": check_current_ratio_drop,
    "debt_to_assets_rise": check_debt_to_assets_rise,
    "gross_margin_drop": check_gross_margin_drop,
    "expenses_outpace_revenue": check_expenses_outpace_revenue,
    "payout_exceeds_cfo": check_payout_exceeds_cfo,
}
REQUIRED_PARAMS = {
    "cash_down_debt_up": {"cash_change_pct_below", "debt_change_pct_above"},
    "current_ratio_low": {"min"},
    "current_ratio_drop": {"pct_drop_more_than"},
    "debt_to_assets_rise": {"pp_increase_more_than"},
    "gross_margin_drop": {"pp_drop_more_than"},
}


def load_rules(path=DEFAULT_CONFIG):
    """Read safe YAML and reject unknown checks, duplicate IDs, or bad thresholds."""
    config = yaml.safe_load(Path(path).read_text())
    if not isinstance(config, dict) or not isinstance(config.get("rules"), list):
        raise ValueError("Flag configuration must contain a rules list.")
    seen = set()
    for rule in config["rules"]:
        if not isinstance(rule, dict) or not {"id", "name", "severity", "condition", "message", "explanation"}.issubset(rule):
            raise ValueError("Every flag rule needs id, name, severity, condition, message, and explanation.")
        condition = rule["condition"]
        if rule["id"] in seen or condition not in CHECKS or rule["severity"] not in {"high", "medium", "low"}:
            raise ValueError(f"Invalid or duplicate flag rule: {rule['id']}")
        seen.add(rule["id"])
        params = rule.get("params", {})
        if not isinstance(params, dict) or not REQUIRED_PARAMS.get(condition, set()).issubset(params):
            raise ValueError(f"Missing thresholds for {rule['id']}")
        if any(not isinstance(value, (int, float)) or not np.isfinite(value) for value in params.values()):
            raise ValueError(f"Thresholds must be finite numbers: {rule['id']}")
    return config["rules"]


def evaluate_flags(annual, rules=None, previous=None):
    """Evaluate each applicable FY2023–2026 rule, preserving insufficient-data rows."""
    rules = load_rules() if rules is None else rules
    table = annual.join(ratios(annual))
    previous = prior_year(annual) if previous is None else previous
    previous = previous.join(ratios(previous))
    rows = []
    for year, current in table.iterrows():
        if year not in range(2023, 2027):
            continue
        prior = previous.loc[year]
        for rule in rules:
            condition = rule["condition"]
            if year == 2023 and condition in PRIOR_REQUIRED:
                continue
            triggered, values, status = CHECKS[condition](current, prior, rule.get("params", {}))
            try:
                message = rule["message"].format(**values) if triggered else ("Insufficient data to evaluate this rule." if status == "insufficient data" else "Rule not triggered.")
            except (KeyError, ValueError) as exc:
                raise ValueError(f"Invalid message template for {rule['id']}") from exc
            if triggered and condition == "cash_down_debt_up" and pct_change(current["total_equity"], prior["total_equity"]) < 0:
                message += " Equity also shrinking — possible financial distress."
            rows.append({"year":year, "rule_id":rule["id"], "name":rule["name"], "severity":rule["severity"], "triggered":triggered, "values":values, "status":status, "message":message, "explanation":rule["explanation"]})
    return pd.DataFrame(rows, columns=["year", "rule_id", "name", "severity", "triggered", "values", "status", "message", "explanation"])
