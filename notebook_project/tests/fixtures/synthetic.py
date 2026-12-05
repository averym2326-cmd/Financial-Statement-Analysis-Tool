"""Deterministic test company. NOT actual company data or estimates."""
import calendar
import pandas as pd
from data.tag_map import ITEMS


def companyfacts():
    """Generate a non-calendar fiscal year company with cumulative cash flows."""
    payload = {"cik": 0, "entityName": "SYNTHETIC TEST COMPANY — NOT REAL DATA", "facts": {"us-gaap": {}}}
    for fy in range(2021, 2027):
        start, cumulative = pd.Timestamp(f"{fy - 1}-10-01"), {}
        for q in range(1, 5):
            if fy == 2026 and q == 4:
                break
            month = (q * 3 + 9 - 1) % 12 + 1
            end_year = fy - 1 if q == 1 else fy
            end = pd.Timestamp(year=end_year, month=month, day=calendar.monthrange(end_year, month)[1])
            qstart = start if q == 1 else previous_end + pd.Timedelta(days=1)
            revenue = (1000 + 100 * (fy - 2021) + q * 20) * 1_000_000
            flows = {"revenue": revenue, "cogs": revenue * .6, "gross_profit": revenue * .4,
                     "research": revenue * .1, "sga": revenue * .1, "rent": revenue * .01,
                     "operating_expenses": revenue * .2, "operating_income": revenue * .2,
                     "interest_expense": revenue * .01, "pretax_income": revenue * .18,
                     "income_tax": revenue * .08, "net_income": revenue * .1,
                     "cfo": revenue * .1 + 50_000_000, "cfi": -40_000_000 * q,
                     "cff": -30_000_000 * q, "capex": 20_000_000 * q,
                     "debt_issued": 40_000_000, "debt_repaid": 30_000_000,
                     "short_debt_issued": 10_000_000, "short_debt_repaid": 5_000_000, "short_debt_net": 5_000_000,
                     "buybacks": 20_000_000, "dividends": 10_000_000,
                     "eps": revenue * .1 / 100_000_000, "dps": .1}
            instants = {"cash": 150_000_000 + fy * 10_000, "receivables": 100_000_000,
                        "inventory": 50_000_000, "current_assets": 500_000_000,
                        "ppe": 300_000_000, "goodwill": 100_000_000, "intangibles": 50_000_000,
                        "total_assets": 1_000_000_000, "current_liabilities": 250_000_000,
                        "current_debt": 50_000_000, "long_term_debt": 200_000_000,
                        "short_term_debt": 10_000_000, "current_borrowings": 60_000_000,
                        "total_liabilities": 600_000_000, "equity": 400_000_000, "equity_with_nci": 400_000_000}
            base = {"fy": fy, "fp": "FY" if q == 4 else f"Q{q}", "form": "10-K" if q == 4 else "10-Q",
                    "filed": (end + pd.Timedelta(days=35)).date().isoformat(), "end": end.date().isoformat(),
                    "accn": f"0000000000-{str(fy)[-2:]}-00000{q}"}
            for key, item in ITEMS.items():
                if not item.tags:
                    continue
                tag = "SalesRevenueNet" if key == "revenue" and fy <= 2023 else item.tags[0]
                target = payload["facts"]["us-gaap"].setdefault(tag, {"units": {}})["units"].setdefault(item.unit, [])
                if item.kind == "instant":
                    target.append({**base, "val": instants[key]})
                else:
                    cumulative[key] = cumulative.get(key, 0) + flows[key]
                    target.append({**base, "start": start.date().isoformat(), "val": cumulative[key]})
                    if q in (2, 3) and item.section in ("income", "per_share"):
                        target.append({**base, "start": qstart.date().isoformat(), "val": flows[key]})
            previous_end = end
    return payload
