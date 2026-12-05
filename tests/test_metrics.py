"""Formula and missing-data checks independent of the network and UI."""

import numpy as np
import pandas as pd
import pytest

from core.statements import build_display_annual, build_quarterly, matching_prior
from core.analysis import analyze
from core.metrics import pct_change, pp_change, horizontal, growth_index, growth_cagr, vertical_income, vertical_balance, ratios, ratio_changes


@pytest.mark.parametrize("curr,prior,expected", [(-50,-100,50),(-150,-100,-50),(120,100,20),(10,0,np.nan),(10,np.nan,np.nan)])
def test_percent_change(curr, prior, expected):
    actual = pct_change(curr, prior)
    assert pd.isna(actual) if pd.isna(expected) else actual == expected
    assert pp_change(15,10) == 5


def test_common_size_and_growth(companyfacts):
    table = build_display_annual(companyfacts).table
    income, balance = vertical_income(table), vertical_balance(table)
    assert np.allclose(income.net_sales, 100)
    assert np.allclose(income.cogs + income.operating_expenses + income.operating_income, 100)
    assets = ["cash","accounts_receivable","inventory","other_current_assets","ppe_net","goodwill","other_noncurrent_assets"]
    assert np.allclose(balance[assets].sum(axis=1), 100)
    assert np.allclose(balance.total_liabilities + balance.total_equity, 100)
    assert growth_index(table).loc[2023,"net_sales"] == 100
    assert growth_cagr(table).loc[2026,"net_sales"] == pytest.approx(((table.loc[2026,"net_sales"]/table.loc[2023,"net_sales"])**(1/3)-1)*100)
    changes = horizontal(table)
    assert changes.loc[2024,"net_sales"] == pytest.approx(pct_change(table.loc[2024,"net_sales"],table.loc[2023,"net_sales"]))
    assert changes.cfo_positive.all()
    assert pd.isna(horizontal(table.drop(index=2024)).loc[2025,"net_sales"])


def test_every_ratio_and_change(companyfacts):
    table = build_display_annual(companyfacts).table
    table["price"] = 50.
    r = ratios(table)
    row = table.loc[2023]
    expected = {
        "gross_margin":(row.net_sales-row.cogs)/row.net_sales,
        "profit_margin":row.net_income/row.net_sales,
        "operating_margin":row.operating_income/row.net_sales,
        "current_ratio":row.current_assets/row.current_liabilities,
        "debt_to_assets":row.total_liabilities/row.total_assets,
        "pe":50/row.eps_diluted,
        "dividend_yield":row.dividends_per_share/50,
        "payout_vs_cfo":(row.buybacks+row.dividends_paid)/row.cfo,
    }
    for item,value in expected.items():
        assert r.loc[2023,item] == pytest.approx(value)
    changes = ratio_changes(r)
    assert changes.loc[2024,"debt_to_assets"] == pytest.approx((r.loc[2024,"debt_to_assets"]-r.loc[2023,"debt_to_assets"])*100)
    table.loc[2023,"eps_diluted"] = -2
    table.loc[2023,"dividends_per_share"] = 0
    table.loc[2024,["net_sales","current_liabilities","total_assets","cfo","price"]] = 0
    r = ratios(table)
    assert pd.isna(r.loc[2023,"pe"])
    assert r.loc[2023,"dividend_yield"] == 0
    assert r.loc[2024].isna().all()
    assert vertical_income(table).loc[2024].isna().all()
    assert vertical_balance(table).loc[2024].isna().all()


def test_cagr_nonpositive_or_missing_and_missing_cfo(companyfacts):
    table = build_display_annual(companyfacts).table
    table.loc[2023,"net_income"] = -10
    table.loc[2024,"cfo"] = np.nan
    assert pd.isna(growth_cagr(table).loc[2026,"net_income"])
    assert growth_cagr(table.drop(index=2023)).isna().all().all()
    assert pd.isna(horizontal(table).loc[2024,"cfo_positive"])


def test_true_ttm_yoy_used_for_growth_ratios_and_flags(companyfacts):
    for tag, value in [("CashAndCashEquivalentsAtCarryingValue",2000),("LongTermDebt",2000)]:
        for fact in companyfacts["facts"]["us-gaap"][tag]["units"]["USD"]:
            if fact["end"] == "2025-09-30":
                fact["val"] = value
    quarters = build_quarterly(companyfacts).table
    annual = build_display_annual(companyfacts).table
    result = analyze(annual,quarters)
    previous = result["previous"]
    old_sales = quarters.loc[[(2024,4),(2025,1),(2025,2),(2025,3)],"net_sales"].sum()
    expected = (annual.loc[2026,"net_sales"]-old_sales)/abs(old_sales)*100
    assert result["horizontal"].loc[2026,"net_sales"] == pytest.approx(expected)
    assert expected != pytest.approx(pct_change(annual.loc[2026,"net_sales"],annual.loc[2025,"net_sales"]))
    assert result["horizontal"].loc[2026,"cash"] == -50
    assert previous.loc[2026,"period_end"] == pd.Timestamp("2025-09-30")
    prior_ratio = ratios(previous).loc[2026,"debt_to_assets"]
    assert result["ratio_benchmark"].loc[2026,"debt_to_assets"] == prior_ratio
    assert result["ratio_changes"].loc[2026,"debt_to_assets"] == pytest.approx((ratios(annual).loc[2026,"debt_to_assets"]-prior_ratio)*100)
    flag = result["flags"].query("year == 2026 and rule_id == 'cash_down_debt_up'").iloc[0]
    assert flag.triggered
    assert flag["values"]["cash_change"] == -50
    assert flag["values"]["debt_change"] == 50


def test_missing_prior_quarter_never_uses_fy_or_older_quarter(companyfacts):
    quarters = build_quarterly(companyfacts).table.drop(index=(2025,3))
    annual = build_display_annual(companyfacts).table
    result = analyze(annual,quarters)
    assert pd.isna(result["horizontal"].loc[2026,"net_sales"])
    assert result["ratio_changes"].loc[2026].isna().all()
    assert result["ratio_benchmark"].loc[2026].isna().all()
    prior_flags = result["flags"].query("year == 2026 and rule_id == 'cash_down_debt_up'").iloc[0]
    assert prior_flags.status == "insufficient data"
    # Annual-only callers cannot infer a prior TTM from a year label.
    assert pd.isna(horizontal(annual).loc[2026,"net_sales"])
    assert ratio_changes(ratios(annual)).loc[2026].isna().all()
    # Subsetting a ratio table must not leave an out-of-range TTM metadata key.
    subset = ratio_changes(ratios(annual).loc[[2023,2024]])
    assert list(subset.index) == [2023,2024]
    assert pd.notna(subset.loc[2024,"gross_margin"])


def test_income_bridge_preserves_reported_values_and_shows_residuals():
    from core.metrics import income_bridge, income_composition
    table = pd.DataFrame({"net_sales":[100.],"cogs":[60.],"gross_profit":[40.],"operating_expenses":[20.],"operating_income":[30.],"nonoperating_income":[5.],"income_tax":[5.],"net_income":[20.]})
    bridge = income_bridge(table).iloc[0]
    assert bridge.operating_expenses == 20.
    assert bridge.nonoperating_income == 5.
    assert bridge.operating_residual == 10.
    assert bridge.net_income_residual == -10.
    assert bridge.gross_profit - bridge.operating_expenses + bridge.operating_residual == bridge.operating_income
    assert bridge.operating_income + bridge.nonoperating_income - bridge.income_tax + bridge.net_income_residual == bridge.net_income
    composition = income_composition(table)
    assert composition.operating_expenses.iloc[0] == 20.
    assert composition.nonoperating_cost.iloc[0] == -5.
    assert composition.reconciliation_residual.iloc[0] == 0.
    table.loc[0,"net_income"] = 17.
    assert income_composition(table).reconciliation_residual.iloc[0] == 3.


def test_overlapping_assets_show_only_total_and_negative_equity_survives(companyfacts):
    from core.metrics import balance_composition
    table = build_display_annual(companyfacts).table
    table.loc[2023,["total_assets","cash","accounts_receivable","inventory","other_current_assets","ppe_net","goodwill","other_noncurrent_assets"]] = [200.,100.,80.,50.,0.,0.,0.,0.]
    result = balance_composition(table)
    assert result.loc[2023].dropna().to_dict() == {"total_assets_only":200.}
    assert 2023 in result.attrs["invalid_years"]
    assert table.loc[2023,"inventory"] == 50.
    table.loc[2024,["total_assets","total_liabilities","current_liabilities","long_term_debt_noncurrent","other_noncurrent_liabilities","consolidated_equity"]] = [200.,250.,100.,100.,50.,-50.]
    funding = balance_composition(table,"funding")
    assert funding.loc[2024,"consolidated_equity"] == -50.
    assert funding.loc[2024].sum() == 200.
    assert 2024 not in funding.attrs["invalid_years"]


def test_common_size_excludes_share_units_and_hides_incomplete_stack(companyfacts):
    from core.metrics import income_composition
    from data.tag_map import UNITS
    table = build_display_annual(companyfacts).table
    assert not set(UNITS).intersection(vertical_income(table).columns)
    original = income_composition(table)
    assert np.allclose(original.sum(axis=1),100.)
    table.loc[2023,"net_income"] = np.nan
    actual = income_composition(table)
    assert actual.loc[2023].isna().all()
    pd.testing.assert_frame_equal(actual.drop(index=2023),original.drop(index=2023))
    assert pd.isna(table.loc[2023,"net_income"])


@pytest.mark.parametrize("invalid", [np.inf,-np.inf,np.nan])
def test_nonfinite_ratio_inputs_are_unavailable(companyfacts,invalid):
    from core.metrics import safe_divide
    table = build_display_annual(companyfacts).table
    table["price"] = 50.
    table.loc[2023,"total_assets"] = invalid
    table.loc[2024,"total_liabilities"] = invalid
    table.loc[2025,"price"] = invalid
    actual = ratios(table)
    assert pd.isna(actual.loc[2023,"debt_to_assets"])
    assert pd.isna(actual.loc[2024,"debt_to_assets"])
    assert actual.loc[2025,["pe","dividend_yield"]].isna().all()
    assert pd.isna(safe_divide(1.,invalid))
    assert pd.isna(safe_divide(invalid,1.))
    assert safe_divide(-10.,2.) == -5.


def test_negative_values_are_valid_but_nonpositive_prices_are_not(companyfacts):
    table = build_display_annual(companyfacts).table
    table.loc[2023,["net_income","total_equity","consolidated_equity","cfo"]] = [-50.,-100.,-100.,-25.]
    table["price"] = [0.,-1.,50.,np.inf]
    actual = ratios(table)
    assert actual.loc[2023,"profit_margin"] < 0
    assert actual.loc[2023,"payout_vs_cfo"] < 0
    assert actual.loc[[2023,2024,2026],["pe","dividend_yield"]].isna().all().all()
    assert vertical_balance(table).loc[2023,"total_equity"] < 0
    assert not horizontal(table).loc[2023,"cfo_positive"]
