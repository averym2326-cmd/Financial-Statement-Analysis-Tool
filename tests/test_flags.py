"""Each configured rule must trigger, clear, and tolerate missing inputs."""

import numpy as np
import pandas as pd
import pytest
import yaml

from core.flags import evaluate_flags, load_rules
from core.statements import build_display_annual

CASES = {
    "cash_down_debt_up": ({"cash":50,"long_term_debt":150,"total_equity":90}, {"cash":100,"long_term_debt":100,"total_equity":100}, "cash"),
    "cfo_not_positive": ({"cfo":0}, {"cfo":100}, "cfo"),
    "cfo_below_net_income": ({"cfo":50,"net_income":100}, {"cfo":100,"net_income":50}, "cfo"),
    "current_ratio_low": ({"current_assets":50,"current_liabilities":100}, {"current_assets":200,"current_liabilities":100}, "current_assets"),
    "current_ratio_drop": ({"current_assets":100,"current_liabilities":100}, {"current_assets":200,"current_liabilities":100}, "current_assets"),
    "debt_to_assets_rise": ({"total_liabilities":70,"total_assets":100}, {"total_liabilities":50,"total_assets":100}, "total_assets"),
    "gross_margin_drop": ({"cogs":70,"net_sales":100}, {"cogs":50,"net_sales":100}, "cogs"),
    "expenses_outpace_revenue": ({"cogs":80,"operating_expenses":40,"net_sales":110}, {"cogs":50,"operating_expenses":20,"net_sales":100}, "cogs"),
    "payout_exceeds_cfo": ({"buybacks":70,"dividends_paid":40,"cfo":100}, {"buybacks":20,"dividends_paid":10,"cfo":100}, "buybacks"),
}


@pytest.mark.parametrize("rule_id", CASES)
@pytest.mark.parametrize("state", ["trigger", "clear", "missing"])
def test_all_rule_outcomes(companyfacts, rule_id, state):
    table = build_display_annual(companyfacts).table.loc[[2023,2024]].copy()
    trigger, clear, missing = CASES[rule_id]
    for item, value in clear.items():
        table.loc[:,item] = value
    if state != "clear":
        for item, value in trigger.items():
            table.loc[2024,item] = value
    if state == "missing":
        table.loc[2024,missing] = np.nan
    rule = next(rule for rule in load_rules() if rule["id"] == rule_id)
    row = evaluate_flags(table,[rule]).query("year == 2024").iloc[0]
    assert bool(row.triggered) == (state == "trigger")
    assert row.status == {"trigger":"triggered","clear":"clear","missing":"insufficient data"}[state]


def test_cash_debt_fallback_and_escalation(companyfacts):
    table = build_display_annual(companyfacts).table.loc[[2023,2024]].copy()
    table["long_term_debt"] = np.nan
    table["cash"] = [100.,50.]
    table["total_liabilities"] = [100.,150.]
    table["total_equity"] = [100.,90.]
    result = evaluate_flags(table)
    row = result.query("year == 2024 and rule_id == 'cash_down_debt_up'").iloc[0]
    assert row.triggered
    assert "possible financial distress" in row.message
    assert len(result.query("year == 2023")) == 4


def test_config_changes_threshold_and_rejects_unknown(tmp_path, companyfacts):
    rules = load_rules()
    rule = next(rule for rule in rules if rule["id"] == "current_ratio_low")
    rule["params"]["min"] = 10
    assert evaluate_flags(build_display_annual(companyfacts).table,[rule]).triggered.all()
    rule["condition"] = "arbitrary_python"
    path = tmp_path / "flags.yaml"
    path.write_text(yaml.safe_dump({"rules":[rule]}))
    with pytest.raises(ValueError, match="Invalid"):
        load_rules(path)


@pytest.mark.parametrize("rule_id,field,prior,boundary,direction", [
    ("debt_to_assets_rise","total_liabilities",50.,55.,1),
    ("gross_margin_drop","cogs",50.,53.,1),
    ("current_ratio_drop","current_assets",100.,90.,-1),
])
def test_strict_thresholds_have_float_tolerance(companyfacts,rule_id,field,prior,boundary,direction):
    table = build_display_annual(companyfacts).table.loc[[2023,2024]].copy()
    table[["total_assets","net_sales","current_liabilities"]] = 100.
    table[field] = [prior,boundary]
    rule = next(r for r in load_rules() if r["id"] == rule_id)
    assert not evaluate_flags(table,[rule]).query("year == 2024").iloc[0].triggered
    table.loc[2024,field] += direction * 1e-7
    assert evaluate_flags(table,[rule]).query("year == 2024").iloc[0].triggered


def test_debt_growth_boundary_ignores_representation_noise(companyfacts):
    table = build_display_annual(companyfacts).table.loc[[2023,2024]].copy()
    table["cash"] = [100.,50.]
    table["long_term_debt"] = [100.,110.00000000000001]
    rule = next(r for r in load_rules() if r["id"] == "cash_down_debt_up")
    assert not evaluate_flags(table,[rule]).query("year == 2024").iloc[0].triggered
    table.loc[2024,"long_term_debt"] += 1e-7
    assert evaluate_flags(table,[rule]).query("year == 2024").iloc[0].triggered


def test_nonfinite_cashflow_is_insufficient_data(companyfacts):
    table = build_display_annual(companyfacts).table
    table.loc[2024,"cfo"] = np.inf
    rule = next(r for r in load_rules() if r["id"] == "cfo_not_positive")
    assert evaluate_flags(table,[rule]).query("year == 2024").iloc[0].status == "insufficient data"
