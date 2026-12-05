"""Live SEC validation: run from the repository root with SEC_USER_AGENT set."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.statements import build_annual
from core.flags import evaluate_flags
from data.sec_client import get_companyfacts, ticker_to_cik

APPLE_2023 = {
    "net_sales": 383_285_000_000,
    "cogs": 214_137_000_000,
    "net_income": 96_995_000_000,
    "total_assets": 352_583_000_000,
    "total_liabilities": 290_437_000_000,
    "cfo": 110_543_000_000,
}


def main():
    """Assert known Apple FY2023 values, then report on the requested ticker."""
    cik, _ = ticker_to_cik("AAPL")
    apple = build_annual(get_companyfacts(cik))
    for item, expected in APPLE_2023.items():
        actual = apple.table.loc[2023, item]
        assert actual == expected, f"AAPL FY2023 {item}: {actual} != {expected}"
    print("Apple FY2023 validation passed.")
    ticker = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    cik, name = ticker_to_cik(ticker)
    result = build_annual(get_companyfacts(cik))
    print(f"\n{name} ({cik})\nTags: {result.tags_used}\nMissing: {result.missing}")
    print(result.table.to_string())
    print("\nRed flags:")
    print(evaluate_flags(result.table).to_string(index=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, AssertionError) as exc:
        sys.exit(str(exc))
