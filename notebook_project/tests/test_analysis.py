from copy import deepcopy
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
import requests
from core.flags import evaluate
from core.forecast import fit_forecast
from core.metrics import calculate, percent_change
from core.statements import build_statements, _rolling
from data.price_client import attach_market, market_at
from data.sec_client import SecClient
from data.tag_map import ITEMS
from analysis import analyze, export, ROOT
from tests.fixtures.synthetic import companyfacts


class StatementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = companyfacts()
        cls.statements = build_statements(cls.payload, "2026-11-17")

    def test_consolidated_equity_and_real_interest_tag(self):
        payload = companyfacts()
        gaap = payload["facts"]["us-gaap"]
        gaap.pop("Liabilities")
        original = gaap["InterestExpenseNonoperating"]
        result = build_statements(payload, "2026-11-17")
        self.assertEqual(result.annual.loc["FY2023", "total_liabilities"], 600_000_000)
        self.assertTrue(pd.notna(result.annual.loc["FY2023", "interest_expense"]))
        gaap.pop("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
        self.assertTrue(build_statements(payload, "2026-11-17").annual.total_liabilities.isna().all())
        self.assertTrue(original["units"]["USD"])

    def test_ytd_cash_flow_is_not_summed_as_quarters(self):
        q = self.statements.quarters.set_index("period")
        self.assertEqual(q.loc["FY2025 Q2", "cfi"], -80_000_000)
        self.assertEqual(q.loc["FY2025 Q3", "cfi"], -120_000_000)
        self.assertEqual(q.loc["FY2025 Q4", "cfi"], -160_000_000)
        self.assertEqual(self.statements.annual.loc["FY2026 TTM", "cfi"], -400_000_000)

    def test_ttm_matches_dates_and_snapshot(self):
        ttm = self.statements.annual.loc["FY2026 TTM"]
        self.assertEqual(ttm.start, pd.Timestamp("2025-07-01"))
        self.assertEqual(ttm.end, pd.Timestamp("2026-06-30"))
        self.assertEqual(ttm.total_assets, 1_000_000_000)
        self.assertEqual(self.statements.prior_ttm.end, pd.Timestamp("2025-06-30"))
        expected = sum((1000 + 100 * (fy - 2021) + q * 20) * 1e6 for fy, q in [(2025, 4), (2026, 1), (2026, 2), (2026, 3)])
        self.assertEqual(ttm.revenue, expected)

    def test_q4_revenue_and_fallback_tags(self):
        q = self.statements.quarters.set_index("period")
        self.assertEqual(q.loc["FY2023 Q4", "revenue"], 1_280_000_000)
        audit = self.statements.provenance
        tag = audit[(audit.period == "FY2023") & (audit.metric == "revenue")].iloc[0].tags
        self.assertEqual(tag, "SalesRevenueNet")

    def test_latest_restated_value_and_as_of_filter(self):
        payload = deepcopy(self.payload)
        values = payload["facts"]["us-gaap"]["SalesRevenueNet"]["units"]["USD"]
        original = next(v for v in values if v["fp"] == "FY" and v["fy"] == 2023)
        values.append({**original, "filed": "2026-10-01", "form": "10-K/A", "val": 7_000_000_000})
        earlier = build_statements(payload, "2025-12-31")
        latest = build_statements(payload, "2026-11-17")
        self.assertNotEqual(earlier.annual.loc["FY2023", "revenue"], 7_000_000_000)
        self.assertEqual(latest.annual.loc["FY2023", "revenue"], 7_000_000_000)

    def test_missing_ttm_component_stays_missing(self):
        payload = deepcopy(self.payload)
        values = payload["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"]
        values[:] = [v for v in values if v["end"] != "2026-06-30"]
        result = build_statements(payload, "2026-11-17")
        self.assertTrue(pd.isna(result.annual.loc["FY2026 TTM", "capex"]))

    def test_no_relabeling_older_year_as_fy2026(self):
        result = build_statements(self.payload, "2025-12-31")
        self.assertTrue(pd.isna(result.annual.loc["FY2026 TTM", "revenue"]))
        self.assertTrue(any("unavailable" in n for n in result.notices))

    def test_ttm_source_audit_preserves_four_quarters(self):
        audit = self.statements.provenance
        row = audit[(audit.period == "FY2026 TTM") & (audit.metric == "revenue")].iloc[0]
        self.assertEqual(len(row.accessions.split("; ")), 5)  # Q4 uses FY and 9M
        self.assertIn("2026-06-30", row.fact_periods)

    def test_borrowed_debt_is_separate_from_liabilities(self):
        row = self.statements.annual.loc["FY2025"]
        self.assertEqual(row.total_debt, 260_000_000)
        self.assertEqual(row.total_liabilities, 600_000_000)

    def test_later_comparative_does_not_create_an_extra_quarter(self):
        payload = deepcopy(self.payload)
        rows = payload["facts"]["us-gaap"][ITEMS["revenue"].tags[0]]["units"]["USD"]
        original = next(r for r in rows if r["fy"] == 2025 and r["fp"] == "Q2" and r["start"] == "2025-01-01")
        rows.append({**original, "fp":"Q3", "filed":"2025-08-04", "accn":"0000000000-25-000003"})
        result = build_statements(payload,"2026-11-17")
        self.assertFalse(result.quarters.duplicated(["fy","quarter"]).any())
        lengths = (result.quarters.end - result.quarters.start).dt.days + 1
        self.assertTrue(lengths.between(80,100).all())
        ttm = result.annual.loc["FY2026 TTM"]
        self.assertTrue(350 <= (ttm.end-ttm.start).days+1 <= 380)
        self.assertEqual(ttm.revenue,self.statements.annual.loc["FY2026 TTM","revenue"])

    def test_missing_matching_anchor_does_not_use_an_older_ttm(self):
        payload = deepcopy(self.payload)
        for concept in payload["facts"]["us-gaap"].values():
            for rows in concept["units"].values():
                rows[:] = [r for r in rows if not (r["fy"] == 2025 and r["fp"] == "Q2")]
        result = build_statements(payload,"2026-11-17")
        self.assertTrue(pd.notna(result.annual.loc["FY2026 TTM","revenue"]))
        self.assertIsNone(result.prior_ttm)
        metrics = calculate(result.annual,result.prior_ttm)
        self.assertTrue(pd.isna(metrics["growth"].loc["FY2026 TTM","revenue"]))
        self.assertTrue(any("Matching prior-year TTM unavailable" in notice for notice in result.notices))

    def test_rolling_rejects_wrong_lengths_even_when_contiguous(self):
        quarters = self.statements.quarters.tail(4).copy().reset_index(drop=True)
        quarters.loc[0,"start"] -= pd.Timedelta(days=90)
        self.assertIsNone(_rolling(quarters,quarters.iloc[-1].end))
        quarters = self.statements.quarters.tail(4).copy().reset_index(drop=True)
        quarters.loc[0,"end"] = quarters.loc[0,"start"] + pd.Timedelta(days=10)
        quarters.loc[1,"start"] = quarters.loc[0,"end"] + pd.Timedelta(days=1)
        self.assertIsNone(_rolling(quarters,quarters.iloc[-1].end))

    def test_mismatched_fact_start_is_not_relabelled(self):
        payload = deepcopy(self.payload)
        rows = payload["facts"]["us-gaap"][ITEMS["capex"].tags[0]]["units"]["USD"]
        for row in rows:
            if row["fy"] == 2026 and row["fp"] == "Q1":
                row["start"] = "2025-10-02"
        result = build_statements(payload,"2026-11-17")
        self.assertTrue(pd.isna(result.annual.loc["FY2026 TTM","capex"]))
        self.assertEqual(result.annual.loc["FY2026 TTM","revenue"],self.statements.annual.loc["FY2026 TTM","revenue"])

    def test_week_based_calendar_retains_exact_prior_quarter(self):
        def nearest_saturday(day):
            return day + pd.Timedelta(days=(5-day.weekday()+3) % 7-3)

        payload = deepcopy(self.payload)
        for concept in payload["facts"]["us-gaap"].values():
            for rows in concept["units"].values():
                for row in rows:
                    if "start" in row:
                        row["start"] = str((nearest_saturday(pd.Timestamp(row["start"])-pd.Timedelta(days=1))+pd.Timedelta(days=1)).date())
                    row["end"] = str(nearest_saturday(pd.Timestamp(row["end"])).date())
        result = build_statements(payload,"2026-11-17")
        self.assertIsNotNone(result.prior_ttm)
        self.assertEqual((result.annual.loc["FY2026 TTM","end"]-result.prior_ttm.end).days,364)
        self.assertEqual(result.annual.loc["FY2026 TTM","revenue"],self.statements.annual.loc["FY2026 TTM","revenue"])

    def test_conflicting_endpoints_for_same_quarter_are_rejected(self):
        payload = deepcopy(self.payload)
        rows = payload["facts"]["us-gaap"][ITEMS["revenue"].tags[0]]["units"]["USD"]
        original = next(r for r in rows if r["fy"] == 2025 and r["fp"] == "Q2" and r["start"] == "2025-01-01")
        rows.append({**original,"end":"2025-04-05","filed":"2025-05-10"})
        with self.assertRaisesRegex(ValueError,"Conflicting period endpoints"):
            build_statements(payload,"2026-11-17")


class MetricsTests(unittest.TestCase):
    def test_invalid_ratios_and_valid_negative_accounting_values(self):
        annual = build_statements(companyfacts(), "2026-11-17").annual.copy()
        annual["price"], annual["cash_dps"] = 100., 2.
        annual.loc["FY2023", "total_assets"] = np.inf
        annual.loc["FY2024", "price"] = 0.
        annual.loc["FY2025", ["net_income", "equity", "cfo"]] = [-50., -100., -25.]
        result = calculate(annual)
        self.assertTrue(pd.isna(result["ratios"].loc["FY2023", "debt_to_assets"]))
        self.assertTrue(result["ratios"].loc["FY2024", ["pe", "dividend_yield"]].isna().all())
        self.assertLess(result["ratios"].loc["FY2025", "profit_margin"], 0.)
        self.assertLess(result["balance_common_size"].loc["FY2025", "equity"], 0.)
        self.assertEqual(result["values"].loc["FY2025", "cfo"], -25.)
        self.assertNotIn("eps", result["income_common_size"])
        self.assertNotIn("dps", result["income_common_size"])

    def test_against_hand_computed_apple_10k(self):
        fixture = json.loads((Path(__file__).parent / "fixtures" / "apple_2023.json").read_text())
        annual = pd.DataFrame(index=["FY2022", "FY2023"], columns=list(ITEMS), dtype=float)
        for year in ("2022", "2023"):
            for key, value in fixture[year].items():
                annual.loc[f"FY{year}", key] = value if key == "eps" else value * 1e6
        result = calculate(annual)
        actual = result["ratios"].loc["FY2023"]
        self.assertAlmostEqual(actual.current_ratio, 143566 / 145308)
        self.assertAlmostEqual(actual.debt_to_assets, 100 * 290437 / 352583)
        self.assertAlmostEqual(actual.gross_margin, 100 * 169148 / 383285)
        self.assertAlmostEqual(actual.profit_margin, 100 * 96995 / 383285)
        self.assertAlmostEqual(result["growth"].loc["FY2023", "revenue"], 100 * (383285 - 394328) / 394328)
        self.assertAlmostEqual(result["income_common_size"].loc["FY2023", "operating_expenses"], 100 * 54847 / 383285)
        self.assertAlmostEqual(result["balance_common_size"].loc["FY2023", "equity"], 100 * 62146 / 352583)

    def test_ttm_growth_uses_matching_ttm_not_annual(self):
        statements = build_statements(companyfacts(), "2026-11-17")
        result = calculate(statements.annual, statements.prior_ttm)
        now, prior = statements.annual.loc["FY2026 TTM", "revenue"], statements.prior_ttm.revenue
        self.assertAlmostEqual(result["growth"].loc["FY2026 TTM", "revenue"], 100 * (now - prior) / prior)

    def test_zero_baseline_and_loss_improvement(self):
        result = percent_change(pd.Series([5., -5.]), pd.Series([0., -10.]))
        self.assertTrue(pd.isna(result.iloc[0]))
        self.assertEqual(result.iloc[1], 50)

    def test_pe_yield_and_nonpositive_eps(self):
        statements = build_statements(companyfacts(), "2026-11-17")
        annual = statements.annual.copy()
        annual["price"], annual["cash_dps"] = 100., 2.
        annual.loc["FY2023", "eps"] = -1
        result = calculate(annual)
        self.assertTrue(pd.isna(result["ratios"].loc["FY2023", "pe"]))
        self.assertAlmostEqual(result["ratios"].loc["FY2025", "pe"], 100 / annual.loc["FY2025", "eps"])
        self.assertEqual(result["ratios"].loc["FY2025", "dividend_yield"], 2)


class FlagsTests(unittest.TestCase):
    def test_user_thresholds_are_relative_ten_percent(self):
        statements = build_statements(companyfacts(), "2026-11-17")
        signals = calculate(statements.annual, statements.prior_ttm)["signals"]
        signals.loc["FY2025", "debt_to_assets_yoy"] = 10.01
        signals.loc["FY2025", "gross_margin_yoy"] = -10.01
        flags = evaluate(signals).set_index(["period", "rule"])
        self.assertEqual(flags.loc[("FY2025", "debt_ratio_increase"), "status"], "flag")
        self.assertEqual(flags.loc[("FY2025", "gross_margin_decline"), "status"], "flag")
        signals.loc["FY2025", "debt_to_assets_yoy"] = 10
        flags = evaluate(signals).set_index(["period", "rule"])
        self.assertEqual(flags.loc[("FY2025", "debt_ratio_increase"), "status"], "clear")

    def test_missing_data_is_unavailable_not_clear(self):
        statements = build_statements(companyfacts(), "2026-11-17")
        signals = calculate(statements.annual, statements.prior_ttm)["signals"]
        signals.loc["FY2025", "cfo"] = np.nan
        flags = evaluate(signals).set_index(["period", "rule"])
        self.assertEqual(flags.loc[("FY2025", "nonpositive_cfo"), "status"], "unavailable")


    def test_strict_percent_thresholds_ignore_float_noise(self):
        statements = build_statements(companyfacts(), "2026-11-17")
        signals = calculate(statements.annual, statements.prior_ttm)["signals"]
        signals["cash_yoy"] = -30.
        for key, value in [("total_debt_yoy",10.000000000000004),("debt_to_assets_yoy",10.000000000000004),("gross_margin_yoy",-10.000000000000004),("current_ratio_yoy",-10.000000000000004)]:
            signals[key] = value
        names = ["cash_down_debt_up","debt_ratio_increase","gross_margin_decline","current_ratio_decline"]
        result = evaluate(signals)
        self.assertTrue(result[result.rule.isin(names)].status.eq("clear").all())
        signals["total_debt_yoy"] += 1e-7
        result = evaluate(signals)
        self.assertTrue(result[result.rule.eq("cash_down_debt_up")].status.eq("flag").all())
        signals["total_debt_yoy"] = np.inf
        result = evaluate(signals)
        self.assertTrue(result[result.rule.eq("cash_down_debt_up")].status.eq("unavailable").all())


class ForecastTests(unittest.TestCase):
    def test_known_trend_and_seasonality_are_recovered(self):
        quarters = build_statements(companyfacts(), "2026-11-17").quarters
        n = len(quarters)
        quarters["revenue"] = 1000 + 15 * np.arange(n) + quarters.quarter.map({1: 0, 2: 80, 3: -25, 4: 150})
        model = fit_forecast(quarters)
        expected = [1000 + 15 * (n + i) + {1: 0, 2: 80, 3: -25, 4: 150}[q] for i, q in enumerate([4, 1, 2, 3])]
        np.testing.assert_allclose(model["forecast"].predicted, expected)
        self.assertLess(model["mape"], 1e-8)
        self.assertTrue((model["forecast"].lower_95 <= model["forecast"].predicted).all())
        self.assertTrue((model["forecast"].upper_95 >= model["forecast"].predicted).all())
        self.assertEqual(model["forecast"].iloc[0].period, "FY2026 Q4")

    def test_holdout_does_not_leak_into_training(self):
        quarters = build_statements(companyfacts(), "2026-11-17").quarters
        first = fit_forecast(quarters)
        changed = quarters.copy()
        changed.loc[changed.index[-4:], "revenue"] *= 10
        np.testing.assert_allclose(first["backtest"].predicted, fit_forecast(changed)["backtest"].predicted)

    def test_rejects_gaps_short_history_and_missing_values(self):
        quarters = build_statements(companyfacts(), "2026-11-17").quarters
        for bad in (quarters.tail(12), quarters.drop(quarters.index[-5]), quarters.assign(revenue=np.nan)):
            with self.assertRaises(ValueError):
                fit_forecast(bad)

    def test_zero_actual_makes_mape_unavailable(self):
        quarters = build_statements(companyfacts(), "2026-11-17").quarters
        quarters.loc[quarters.index[-1], "revenue"] = 0
        self.assertTrue(np.isnan(fit_forecast(quarters)["mape"]))

    def test_newer_filing_outside_fixed_ttm_window_still_blocks_stale_forecast(self):
        payload = companyfacts()
        for concept in payload["facts"]["us-gaap"].values():
            for records in concept["units"].values():
                for record in list(records):
                    if record["form"] == "10-K" and record["end"] == "2025-09-30":
                        new = {**record, "fy":2026, "accn":"2026-annual"}
                        for key in ("start","end","filed"):
                            if key in new:
                                new[key] = str((pd.Timestamp(new[key])+pd.DateOffset(years=1)).date())
                        records.append(new)
        statements = build_statements(payload, "2026-11-17")
        self.assertEqual(statements.annual.loc["FY2026 TTM", "end"], pd.Timestamp("2026-06-30"))
        self.assertEqual(statements.quarters.attrs["latest_statement_end"], pd.Timestamp("2026-09-30"))
        with self.assertRaisesRegex(ValueError, "before the latest statement"):
            fit_forecast(statements.quarters)

    def test_forecast_stale_origin_and_week_based_dates(self):
        quarters = build_statements(companyfacts(), "2026-11-17").quarters
        with self.assertRaisesRegex(ValueError, "before the latest statement"):
            fit_forecast(quarters, latest_statement_date="2026-09-30")
        with self.assertRaisesRegex(ValueError, "missing"):
            invalid = quarters.copy()
            invalid.loc[invalid.index[-1], "revenue"] = np.inf
            fit_forecast(invalid)
        weeks = quarters.copy()
        weeks["end"] = pd.date_range(end="2026-10-03",periods=len(weeks),freq="13W-SAT")
        weeks["start"] = weeks.end - pd.Timedelta(days=90)
        self.assertEqual(fit_forecast(weeks)["forecast"].end_estimate.iloc[0], pd.Timestamp("2027-01-02"))
        monthly = fit_forecast(quarters)
        self.assertEqual(monthly["forecast"].end_estimate.iloc[0], pd.Timestamp("2026-09-30"))
        self.assertEqual(len(monthly["backtest"]), 4)
        self.assertTrue(np.isfinite(monthly["seasonal_naive_mae"]))

    def test_forecast_rejects_contiguous_but_invalid_quarter_lengths(self):
        quarters = build_statements(companyfacts(), "2026-11-17").quarters.copy()
        current, following = quarters.index[-2:]
        quarters.loc[current,"end"] = quarters.loc[current,"start"] + pd.Timedelta(days=10)
        quarters.loc[following,"start"] = quarters.loc[current,"end"] + pd.Timedelta(days=1)
        with self.assertRaisesRegex(ValueError,"invalid fiscal-quarter durations"):
            fit_forecast(quarters)


class ClientTests(unittest.TestCase):
    def test_prices_use_preceding_close_and_undo_future_split(self):
        history = pd.DataFrame({"Close": [45., 50., 51., 52.], "Dividends": [0., .25, 0., 0.], "Stock Splits": [0., 0., 0., 2.]},
                               index=pd.to_datetime(["2022-12-30", "2023-09-28", "2023-09-29", "2024-01-02"]))
        value = market_at(history, "2023-01-01", "2023-09-30")
        self.assertEqual(value["price"], 102)
        self.assertEqual(value["price_date"], pd.Timestamp("2023-09-29"))
        self.assertEqual(value["cash_dps"], .5)

    def test_partial_price_history_does_not_imply_zero_annual_dividends(self):
        history = pd.DataFrame({"Close": [100.], "Dividends": [0.], "Stock Splits": [0.]}, index=pd.to_datetime(["2023-09-29"]))
        value = market_at(history, "2023-01-01", "2023-09-30")
        self.assertEqual(value["price"], 100)
        self.assertTrue(pd.isna(value["cash_dps"]))

    def test_market_attachment_and_ttm_split_suppression(self):
        statements = build_statements(companyfacts(), "2026-11-17")
        dates = pd.bdate_range("2021-01-01", "2026-11-17")
        history = pd.DataFrame({"Close": 100., "Dividends": 0., "Stock Splits": 0.}, index=dates)
        annual, prior, _ = attach_market(statements, history)
        self.assertEqual(annual.loc["FY2023", "price_date"], pd.Timestamp("2023-09-29"))
        self.assertEqual(calculate(annual, prior)["ratios"].loc["FY2023", "pe"], 20)
        history.loc["2026-01-02", "Stock Splits"] = 2.
        annual, _, notices = attach_market(statements, history)
        self.assertTrue(pd.notna(annual.loc["FY2026 TTM", "eps"]))
        self.assertTrue(pd.isna(annual.loc["FY2026 TTM", "market_eps"]))
        self.assertTrue(pd.notna(annual.loc["FY2026 TTM", "dps"]))
        self.assertTrue(calculate(annual)["ratios"].loc["FY2026 TTM", ["pe", "dividend_yield"]].isna().all())
        self.assertTrue(any("split" in note for note in notices))

    def test_latest_eps_and_dps_restatements_are_separate_from_splits(self):
        cases = [
            # split, latest shares, latest EPS, normalized EPS
            (0., 100., 10., 10.),
            (0., None, 10., 10.),
            (2., 200., 2.5, 5.),
            (2., 200., 5., 10.),  # earnings also doubled; preserve that revision
            (.1, 10., 50., 5.),
            (2., 100., 10., 10.),  # latest filing retains original share basis
            (2., None, 2.5, None),
            (2., 150., 2.5, None),
            (0., 200., 2.5, None),  # unexplained same-period share-count jump
        ]
        for split, latest_shares, latest_eps, normalized in cases:
            with self.subTest(split=split, shares=latest_shares, eps=latest_eps):
                payload = companyfacts()
                gaap = payload["facts"]["us-gaap"]
                facts = gaap[ITEMS["eps"].tags[0]]["units"]["USD/shares"]
                original = next(r for r in facts if r["fy"] == 2023 and r["fp"] == "FY")
                revised = {**original, "val": latest_eps, "filed": "2025-11-04", "accn": "revised", "form": "10-K/A"}
                facts.append(revised)
                gaap["WeightedAverageNumberOfDilutedSharesOutstanding"] = {"units": {"shares": [
                    {**original, "val": 100.},
                    *([{**revised, "val": latest_shares}] if latest_shares is not None else [])]}}
                dps = gaap[ITEMS["dps"].tags[0]]["units"]["USD/shares"]
                original_dps = next(r for r in dps if r["fy"] == 2023 and r["fp"] == "FY")
                dps.append({**original_dps, "val": .8, "filed": "2025-11-04", "accn": "revised", "form": "10-K/A"})
                statements = build_statements(payload, "2026-11-17")
                self.assertEqual(statements.annual.loc["FY2023", "eps"], latest_eps)
                self.assertEqual(statements.annual.loc["FY2023", "dps"], .8)
                earlier = build_statements(payload, "2024-01-01")
                self.assertEqual(earlier.annual.loc["FY2023", "eps"], 5.)
                history = pd.DataFrame({"Close": 50., "Dividends": 0., "Stock Splits": 0.}, index=pd.bdate_range("2021-01-01", "2026-11-17"))
                history.loc["2024-06-03", "Stock Splits"] = split
                annual, _, notices = attach_market(statements, history)
                ratios = calculate(annual)["ratios"]
                self.assertEqual(annual.loc["FY2023", "eps"], latest_eps)
                if normalized is None:
                    self.assertTrue(ratios.loc["FY2023", ["pe", "dividend_yield"]].isna().all())
                    self.assertTrue(any("FY2023: split/share basis unverified" in n for n in notices))
                else:
                    self.assertAlmostEqual(annual.loc["FY2023", "market_eps"], normalized)
                    self.assertAlmostEqual(ratios.loc["FY2023", "pe"], 50 * (split or 1) / normalized)
                    self.assertEqual(ratios.loc["FY2023", "dividend_yield"], 0.)

    def test_dividend_coverage_requires_both_endpoints_independent_of_quote(self):
        history = pd.DataFrame({"Close": 50., "Dividends": [0., 1., 0., 1., 0.], "Stock Splits": 0.},
                               index=pd.to_datetime(["2024-12-31", "2025-01-02", "2025-12-29", "2025-12-30", "2025-12-31"]))
        complete = market_at(history, "2025-01-01", "2025-12-31")
        self.assertEqual(complete["cash_dps"], 2.)
        self.assertTrue(complete["dividend_history_complete"])
        truncated = market_at(history.iloc[:3], "2025-01-01", "2025-12-31")
        self.assertEqual(truncated["price"], 50.)
        self.assertFalse(truncated["dividend_history_complete"])
        self.assertTrue(pd.isna(truncated["cash_dps"]))
        missing = history.copy()
        missing.loc["2025-12-30", "Dividends"] = np.nan
        self.assertTrue(pd.isna(market_at(missing, "2025-01-01", "2025-12-31")["cash_dps"]))
        stale = history.copy()
        stale.loc[stale.index > "2025-01-02", "Close"] = np.nan
        value = market_at(stale, "2025-01-01", "2025-12-31")
        self.assertTrue(pd.isna(value["price"]))
        self.assertEqual(value["cash_dps"], 2.)
        missing_column = history.drop(columns="Dividends")
        self.assertFalse(market_at(missing_column, "2025-01-01", "2025-12-31")["dividend_history_complete"])

    def test_dividend_coverage_warning_reaches_analysis_inputs(self):
        statements = build_statements(companyfacts(), "2026-11-17")
        history = pd.DataFrame({"Close": 100., "Dividends": 0., "Stock Splits": 0.}, index=pd.bdate_range("2021-01-01", "2023-09-29"))
        annual, _, notices = attach_market(statements, history)
        self.assertEqual(annual.loc["FY2023", "price"], 100.)
        self.assertTrue(pd.isna(annual.loc["FY2023", "cash_dps"]))
        self.assertTrue(any("FY2023: dividend history does not cover" in n for n in notices))
        self.assertTrue(pd.isna(calculate(annual)["ratios"].loc["FY2023", "dividend_yield"]))

    def test_invalid_ticker_and_user_agent_fail_before_network(self):
        with tempfile.TemporaryDirectory() as directory:
            client = SecClient("not an email", directory)
            with self.assertRaises(ValueError):
                client.resolve("../../etc")
            with self.assertRaises(ValueError):
                client.resolve("AAPL")

    def test_ticker_lookup_cache_and_cik_padding(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "tickers.json").write_text(json.dumps({"0": {"ticker": "BRK-B", "cik_str": 1067983, "title": "BERKSHIRE"}}))
            with patch("data.sec_client.requests.get") as get:
                company = SecClient("test test@example.org", directory).resolve("brk.b")
            self.assertEqual(company["cik"], "0001067983")
            get.assert_not_called()

    def test_download_error_falls_back_visibly_to_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "tickers.json").write_text(json.dumps({"0": {"ticker": "AAPL", "cik_str": 320193, "title": "APPLE"}}))
            client = SecClient("test test@example.org", directory)
            with patch("data.sec_client.requests.get", side_effect=requests.ConnectionError("offline")):
                client.resolve("AAPL", refresh=True)
            self.assertIn("cached", client.notices[0])


class ProjectTests(unittest.TestCase):
    def test_analysis_and_export_with_price_source_unavailable(self):
        company = {"ticker": "SYNTHETIC", "cik": "0000000000", "title": "TEST DATA"}
        with patch.object(SecClient, "resolve", return_value=company), patch.object(SecClient, "companyfacts", return_value=companyfacts()), patch("analysis.fetch_history", side_effect=RuntimeError("Yahoo offline")):
            result = analyze("SYNTHETIC", as_of="2026-11-17")
        self.assertEqual(result["source"], "SEC companyfacts")
        self.assertIn("Yahoo offline", result["notices"])
        self.assertTrue(result["metrics"]["ratios"].pe.isna().all())
        self.assertEqual(set(result["models"]), {"revenue", "net_income"})
        with tempfile.TemporaryDirectory() as directory:
            output = export(result, directory)
            self.assertTrue((output / "revenue_forecast.csv").exists())
            self.assertTrue((output / "balance_common_size.csv").exists())
            audit = pd.read_csv(output / "provenance.csv")
            ttm = audit[(audit.period == "FY2026 TTM") & (audit.metric == "revenue")].iloc[0]
            self.assertIn("-index.html", ttm.filing_links)

    def test_notebook_cells_execute_on_explicit_test_data(self):
        notebook = json.loads((ROOT / "financial_analysis.ipynb").read_text())
        namespace = {"__name__": "__notebook_validation__"}
        with contextlib.redirect_stdout(io.StringIO()):
            for cell in notebook["cells"]:
                if cell["cell_type"] != "code":
                    continue
                source = "".join(cell["source"])
                if "USE_TEST_DATA = False" in source:
                    source = source.replace("USE_TEST_DATA = False", "USE_TEST_DATA = True").replace("EXPORT_RESULTS = True", "EXPORT_RESULTS = False")
                exec(compile(source, "financial_analysis.ipynb", "exec"), namespace)
                namespace["display"] = lambda *args, **kwargs: None
        self.assertEqual(namespace["result"]["company"]["ticker"], "SYNTHETIC")
        self.assertEqual(len(namespace["values"]), 4)
        self.assertEqual(len(namespace["result"]["models"]["revenue"]["forecast"]), 4)

    @unittest.skipUnless(importlib.util.find_spec("plotly"), "Plotly unavailable")
    def test_charts_preserve_reports_and_reject_incomplete_compositions(self):
        from core.charts import figures
        annual = build_statements(companyfacts(), "2026-11-17").annual.copy()
        annual.loc["FY2023", ["revenue","cogs","gross_profit","operating_expenses","operating_income","nonoperating_net_expense","income_tax","net_income"]] = [100.,60.,40.,20.,30.,5.,5.,20.]
        annual.loc["FY2023", ["total_assets","cash","receivables","inventory","ppe","goodwill","intangibles"]] = [200.,100.,80.,50.,0.,0.,0.]
        annual.loc["FY2024", "net_income"] = np.nan
        charts = figures(calculate(annual), "FY2023")
        waterfall = charts["income_waterfall"].data[0]
        self.assertEqual(waterfall.y[list(waterfall.x).index("OpEx")], -20/1e9)
        self.assertEqual(waterfall.y[list(waterfall.x).index("Operating residual")], 10/1e9)
        tree = charts["assets_treemap"].data[0]
        self.assertEqual(list(tree.values), [200.])
        self.assertIn("overlap", tree.labels[0])
        for trace in charts["income_common_size"].data:
            index = list(trace.x).index("FY2024")
            self.assertTrue(pd.isna(trace.y[index]))

    @unittest.skipUnless(importlib.util.find_spec("plotly"), "Plotly is not installed in this offline workspace")
    def test_charts_reconcile_and_export_to_html(self):
        from core.charts import figures, forecast_figures
        statements = build_statements(companyfacts(), "2026-11-17")
        charts = figures(calculate(statements.annual, statements.prior_ttm))
        self.assertIn("income_waterfall", charts)
        self.assertAlmostEqual(sum(charts["assets_treemap"].data[0].values), 1_000_000_000)
        totals = np.sum([np.asarray(trace.y, dtype=float) for trace in charts["income_common_size"].data], axis=0)
        np.testing.assert_allclose(totals, 100)
        charts.update(forecast_figures(fit_forecast(statements.quarters), "revenue"))
        with tempfile.TemporaryDirectory() as directory:
            for name, fig in charts.items():
                path = Path(directory) / f"{name}.html"
                fig.write_html(path, include_plotlyjs=True, full_html=True)
                self.assertIn("Plotly.newPlot", path.read_text())


if __name__ == "__main__":
    unittest.main()
