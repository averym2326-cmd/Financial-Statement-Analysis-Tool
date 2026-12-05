"""Statement extraction and fiscal-period accounting tests."""

import numpy as np
import pandas as pd
import pytest

from core.statements import build_annual, build_quarterly, build_display_annual, fiscal_year_label, matching_prior


def test_annual_latest_filed_filter_fallback_and_missing(companyfacts):
    result = build_annual(companyfacts)
    table = result.table
    assert list(table.index) == [2021, 2022, 2023, 2024, 2025]
    assert table.loc[2023, "net_sales"] == 5450
    assert result.tags_used["net_sales"] == "Revenues"
    assert np.isnan(table.loc[2023, "rnd"])
    assert "rnd" in result.missing
    assert table.loc[2023, "eps_diluted"] == pytest.approx(table.loc[2023, "net_income"] / 100)
    assert table.loc[2023, "gross_profit"] == pytest.approx(5450 * .4)
    assert table.loc[2023, "operating_expenses"] == pytest.approx(5450 * .2)
    assert table.loc[2023, "total_liabilities"] == 6000
    assert table.loc[2023, "other_current_assets"] == 1000


def test_year_comes_from_end_not_fy_and_later_end_wins(companyfacts):
    concept = companyfacts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    concept.extend([
        {"start":"2022-01-30", "end":"2023-01-28", "val":1, "fy":2099, "form":"10-K", "filed":"2023-03-01"},
        {"start":"2025-02-01", "end":"2026-01-31", "val":2, "fy":2027, "form":"10-K", "filed":"2026-03-01"},
    ])
    table = build_annual(companyfacts).table
    assert table.loc[2023,"net_sales"] == 5450
    assert table.loc[2026,"net_sales"] == 2
    assert table.loc[2026,"period_end"] == pd.Timestamp("2026-01-31")


def test_other_negative_warns_and_is_retained(companyfacts, caplog):
    for fact in companyfacts["facts"]["us-gaap"]["InventoryNet"]["units"]["USD"]:
        fact["val"] = 10000
    result = build_annual(companyfacts)
    assert (result.table.other_current_assets < 0).all()
    assert "retained for review" in caplog.text


def test_empty_facts_remain_a_valid_empty_table():
    result = build_annual({})
    assert result.table.empty
    assert "net_sales" in result.missing


def test_quarterly_history_admits_new_fiscal_years(companyfacts):
    rows = companyfacts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    rows.append({"start":"2027-01-01","end":"2027-03-31","val":1900,
                 "form":"10-Q","filed":"2027-05-01"})
    assert build_quarterly(companyfacts).table.loc[(2027,1),"net_sales"] == 1900
    assert (2027,1) not in build_quarterly(companyfacts,end_year=2026).table.index


def test_quarters_exclude_ytd_derive_q4_and_shares(companyfacts):
    quarters = build_quarterly(companyfacts).table
    annual = build_annual(companyfacts).table
    assert quarters.loc[(2023, 2), "net_sales"] == 1400
    assert quarters.loc[(2023, 4), "net_sales"] == annual.loc[2023, "net_sales"] - quarters.loc[[(2023, q) for q in (1, 2, 3)], "net_sales"].sum()
    assert quarters.loc[(2023, 4), "is_derived"]
    assert "net_sales" in quarters.loc[(2023, 4), "derived_items"]
    assert quarters.loc[(2023, 4), "diluted_shares"] == pytest.approx(100)
    assert not quarters.loc[(2023, 2), "is_derived"]
    assert quarters.index.get_level_values("fiscal_year").min() == 2020


def test_q4_not_derived_with_missing_quarter(companyfacts):
    rows = companyfacts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    rows[:] = [r for r in rows if not (r.get("start") == "2023-04-01" and r["end"] == "2023-06-30")]
    table = build_quarterly(companyfacts).table
    assert pd.isna(table.loc[(2023, 4), "net_sales"])


def test_ttm_matches_ytd_formula_and_latest_balance(companyfacts):
    annual = build_annual(companyfacts)
    quarters = build_quarterly(companyfacts)
    display = build_display_annual(companyfacts, annual, quarters).table
    row = display.loc[2026]
    reported = companyfacts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    current_ytd = next(r["val"] for r in reported if r.get("start") == "2026-01-01" and r["end"] == "2026-09-30")
    prior_ytd = next(r["val"] for r in reported if r.get("start") == "2025-01-01" and r["end"] == "2025-09-30")
    assert row.net_sales == annual.table.loc[2025,"net_sales"] + current_ytd - prior_ytd
    assert row.net_sales == quarters.table.tail(4).net_sales.sum()
    assert row.eps_diluted == pytest.approx(quarters.table.tail(4).eps_diluted.sum())
    assert row.dividends_per_share == pytest.approx(.8)
    assert row.diluted_shares == pytest.approx(100)
    assert row.total_assets == 13300
    assert row.is_ttm
    assert fiscal_year_label(2026,row) == "FY2026 (TTM through 2026-09-30)"


def test_missing_2026_not_fabricated_and_empty_quarters(companyfacts):
    for concept in companyfacts["facts"]["us-gaap"].values():
        for rows in concept["units"].values():
            rows[:] = [r for r in rows if r["end"] < "2026-01-01"]
    assert 2026 not in build_display_annual(companyfacts).table.index
    assert build_quarterly({}).table.empty
    assert build_display_annual({}).table.empty


@pytest.mark.parametrize("months", [3, 4, 9, 11])
def test_non_december_fiscal_quarters(companyfacts, months):
    # Shift the entire fixture's calendar, including a January year end.
    for concept in companyfacts["facts"]["us-gaap"].values():
        for rows in concept["units"].values():
            for row in rows:
                for field in ("start", "end", "filed"):
                    if field in row:
                        original = pd.Timestamp(row[field])
                        shifted = original - pd.DateOffset(months=months)
                        if field == "end" and original.is_month_end:
                            shifted += pd.offsets.MonthEnd(0)
                        row[field] = str(shifted.date())
    quarters = build_quarterly(companyfacts).table
    assert quarters.loc[(2023,1), "net_sales"] == 1300
    assert quarters.loc[(2023,4), "net_sales"] == 1500


def test_ttm_does_not_sum_across_missing_quarter(companyfacts):
    for concept in companyfacts["facts"]["us-gaap"].values():
        for rows in concept["units"].values():
            rows[:] = [r for r in rows if r["end"] != "2026-06-30"]
    result = build_display_annual(companyfacts).table
    assert result.loc[2026,"is_ttm"]
    assert pd.isna(result.loc[2026,"net_sales"])


def test_ttm_flows_survive_missing_balance_concepts(companyfacts):
    from data.tag_map import TAG_MAP

    concepts = companyfacts["facts"]["us-gaap"]
    for kind, tags in TAG_MAP.values():
        if kind == "instant":
            for tag in tags:
                concepts.pop(tag, None)
    result = build_display_annual(companyfacts).table
    assert result.loc[2026,"is_ttm"]
    assert pd.notna(result.loc[2026,"net_sales"])
    assert pd.isna(result.loc[2026,"total_assets"])


def test_each_flow_keeps_its_dates_and_invalid_flow_does_not_poison_peers(companyfacts):
    original = build_display_annual(companyfacts).table
    for fact in companyfacts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        if fact.get("start") == "2026-01-01" and fact["end"] == "2026-03-31":
            fact["start"] = "2026-01-10"
            fact["val"] -= 100
    quarters = build_quarterly(companyfacts)
    row = quarters.table.loc[(2026,1)]
    assert row.period_start == pd.Timestamp("2026-01-01")
    assert row.net_sales_start == pd.Timestamp("2026-01-10")
    assert pd.isna(row.net_sales)
    assert pd.notna(row.net_income)
    display = build_display_annual(companyfacts,quarterly=quarters).table
    assert pd.isna(display.loc[2026,"net_sales"])
    assert display.loc[2026,"net_income"] == original.loc[2026,"net_income"]


def test_q4_not_derived_from_gapped_fact_periods(companyfacts):
    for fact in companyfacts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        if fact.get("start") == "2025-04-01" and fact["end"] == "2025-06-30":
            fact["start"] = "2025-04-10"
    quarters = build_quarterly(companyfacts).table
    assert pd.isna(quarters.loc[(2025,4),"net_sales"])
    assert pd.notna(quarters.loc[(2025,4),"net_income"])


def test_ttm_rechecks_fact_dates_even_if_values_are_present(companyfacts):
    quarters = build_quarterly(companyfacts)
    quarters.table.loc[(2026,2),"net_sales_start"] += pd.Timedelta(days=1)
    display = build_display_annual(companyfacts,quarterly=quarters).table
    assert pd.isna(display.loc[2026,"net_sales"])
    assert pd.notna(display.loc[2026,"net_income"])


def test_duplicate_quarter_identities_rejected(companyfacts):
    quarters = build_quarterly(companyfacts)
    quarters.table = pd.concat([quarters.table,quarters.table.loc[[(2026,1)]]])
    with pytest.raises(ValueError,match="unique fiscal year/quarter"):
        build_display_annual(companyfacts,quarterly=quarters)


def test_matching_prior_requires_exact_year_and_quarter(companyfacts):
    quarters = build_quarterly(companyfacts)
    annual = build_display_annual(companyfacts,quarterly=quarters).table
    previous = matching_prior(annual,quarters.table)
    assert previous.loc[2026,"period_end"] == pd.Timestamp("2025-09-30")
    assert previous.loc[2026,"net_sales"] == quarters.table.loc[[(2024,4),(2025,1),(2025,2),(2025,3)],"net_sales"].sum()
    without_anchor = quarters.table.drop(index=(2025,3))
    previous = matching_prior(annual,without_anchor)
    assert pd.isna(previous.loc[2026,"net_sales"])
    assert pd.isna(previous.loc[2026,"period_end"])
    # A missing flow quarter does not erase a valid matching balance snapshot.
    previous = matching_prior(annual,quarters.table.drop(index=(2025,2)))
    assert pd.isna(previous.loc[2026,"net_sales"])
    assert previous.loc[2026,"total_assets"] == quarters.table.loc[(2025,3),"total_assets"]


def test_week_based_years_keep_valid_ttm_and_prior_anchor(companyfacts):
    def nearest_saturday(day):
        return day + pd.Timedelta(days=(5-day.weekday()+3) % 7-3)

    for concept in companyfacts["facts"]["us-gaap"].values():
        for rows in concept["units"].values():
            for row in rows:
                for field in ("start","end"):
                    if field not in row:
                        continue
                    day = pd.Timestamp(row[field]) - pd.DateOffset(months=3)
                    if field == "start":
                        day = nearest_saturday(day-pd.Timedelta(days=1))+pd.Timedelta(days=1)
                    else:
                        day = nearest_saturday(day+pd.offsets.MonthEnd(0))
                    row[field] = str(day.date())
    quarters = build_quarterly(companyfacts)
    annual = build_display_annual(companyfacts,quarterly=quarters).table
    previous = matching_prior(annual,quarters.table)
    assert pd.notna(annual.loc[2026,"net_sales"])
    assert pd.notna(previous.loc[2026,"net_sales"])
    assert (annual.loc[2026,"period_end"]-previous.loc[2026,"period_end"]).days == 364
    lengths = (quarters.table.period_end-quarters.table.period_start).dt.days+1
    assert lengths.between(80,100).all()
    assert 98 in lengths.values


def test_liability_fallback_uses_consolidated_equity(companyfacts):
    from core.metrics import balance_composition

    gaap = companyfacts["facts"]["us-gaap"]
    gaap.pop("Liabilities", None)
    template = gaap["Assets"]["units"]["USD"]
    gaap["Assets"]["units"]["USD"] = [{**r, "val":1000.} for r in template]
    gaap["StockholdersEquity"]["units"]["USD"] = [{**r, "val":300.} for r in template]
    gaap["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"] = {"units":{"USD":[{**r,"val":400.} for r in template]}}
    for tag, amount in [("LiabilitiesCurrent",200.),("LongTermDebt",400.),("LongTermDebtCurrent",100.)]:
        gaap[tag] = {"units":{"USD":[{**r,"val":amount} for r in template]}}
    table = build_annual(companyfacts).table
    assert table.loc[2023,"total_equity"] == 300.
    assert table.loc[2023,"consolidated_equity"] == 400.
    assert table.loc[2023,"total_liabilities"] == 600.
    assert balance_composition(table,"funding").loc[2023,"consolidated_equity"] == 400.
    gaap.pop("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
    assert build_annual(companyfacts).table.total_liabilities.isna().all()


def test_noncurrent_debt_is_separate_from_total(companyfacts):
    from core.metrics import balance_composition
    gaap = companyfacts["facts"]["us-gaap"]
    template = gaap["LongTermDebt"]["units"]["USD"]
    gaap["LongTermDebt"]["units"]["USD"] = [{**r,"val":78.114e9} for r in template]
    gaap["LongTermDebtCurrent"]["units"]["USD"] = [{**r,"val":9.906e9} for r in template]
    gaap["LongTermDebtNoncurrent"] = {"units":{"USD":[{**r,"val":68.208e9} for r in template]}}
    for tag, amount in [("Assets",100e9),("LiabilitiesCurrent",10e9),("Liabilities",80e9),("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",20e9)]:
        gaap[tag] = {"units":{"USD":[{**r,"val":amount} for r in template]}}
    table = build_annual(companyfacts).table
    funding = balance_composition(table,"funding")
    assert table.loc[2023,"long_term_debt"] == 78.114e9
    assert funding.loc[2023,"long_term_debt_noncurrent"] == 68.208e9
    assert "long_term_debt" not in funding
    gaap.pop("LongTermDebtNoncurrent")
    assert build_annual(companyfacts).table.loc[2023,"long_term_debt_noncurrent"] == pytest.approx(68.208e9)
    gaap.pop("LongTermDebtCurrent")
    assert pd.isna(build_annual(companyfacts).table.loc[2023,"long_term_debt_noncurrent"])


def test_real_interest_expense_tag(companyfacts):
    gaap = companyfacts["facts"]["us-gaap"]
    gaap.pop("InterestExpense",None)
    template = gaap["Revenues"]["units"]["USD"]
    gaap["InterestExpenseNonoperating"] = {"units":{"USD":[{**r,"val":7.} for r in template]}}
    result = build_annual(companyfacts)
    assert result.table.loc[2023,"interest_expense"] == 7.
    assert result.tags_used["interest_expense"] == "InterestExpenseNonoperating"


@pytest.mark.parametrize("invalid", [float('inf'),float('-inf'),None,True,"not a number"])
def test_invalid_facts_are_rejected_without_rejecting_losses(companyfacts,invalid):
    gaap = companyfacts["facts"]["us-gaap"]
    gaap["Assets"]["units"]["USD"] = [{**r,"val":invalid} for r in gaap["Assets"]["units"]["USD"]]
    gaap["NetIncomeLoss"]["units"]["USD"] = [{**r,"val":-50.} for r in gaap["NetIncomeLoss"]["units"]["USD"]]
    result = build_annual(companyfacts).table
    assert result.total_assets.isna().all()
    assert result.net_income.eq(-50.).all()
