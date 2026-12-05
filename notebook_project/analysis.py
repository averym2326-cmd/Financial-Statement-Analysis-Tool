"""Reusable notebook entry point: deterministic financial analysis, no app."""
import os
from pathlib import Path
import pandas as pd
from core.flags import evaluate
from core.forecast import fit_forecast
from core.metrics import calculate
from core.statements import build_statements
from data.price_client import attach_market, fetch_history
from data.sec_client import SecClient

ROOT = Path(__file__).resolve().parent


def analyze(ticker="AAPL", user_agent=None, refresh=False, as_of=None, fetch_prices=True):
    """Load a ticker, build FY2023–26 analysis and fit quarterly OLS models."""
    identity = ROOT / "config" / "sec_user_agent.txt"
    user_agent = user_agent or os.getenv("SEC_USER_AGENT") or (identity.read_text().strip() if identity.exists() else "")
    client = SecClient(user_agent, ROOT / ".cache" / "sec")
    company = client.resolve(ticker, refresh)
    statements = build_statements(client.companyfacts(company["cik"], refresh), as_of)
    notices = client.notices + statements.notices
    annual, prior, source = statements.annual, statements.prior_ttm, "SEC companyfacts"
    if fetch_prices:
        try:
            history, price_notices = fetch_history(company["ticker"], ROOT / ".cache" / "prices", refresh)
            annual, prior, split_notices = attach_market(statements, history)
            notices += price_notices + split_notices
            source += " + Yahoo Finance prices/actions"
        except RuntimeError as exc:
            notices.append(str(exc))
    metrics = calculate(annual, prior)
    models = {}
    for target in ("revenue", "net_income"):
        try:
            models[target] = fit_forecast(statements.quarters, target, annual.end.max())
        except ValueError as exc:
            notices.append(f"{target} forecast unavailable: {exc}")
    missing = metrics["values"].loc[[f"FY{y}" for y in (2023, 2024, 2025)]].revenue.isna()
    if missing.any():
        notices.append("Missing annual revenue: " + ", ".join(missing[missing].index) + ". Check tags and filings.")
    return {"company": company, "statements": statements, "metrics": metrics,
            "flags": evaluate(metrics["signals"]), "models": models, "notices": notices, "source": source}


def export(result, directory=None):
    """Export calculation, model and source-audit CSVs for a notebook run."""
    directory = Path(directory) if directory else ROOT / "reports" / result["company"]["ticker"]
    directory.mkdir(parents=True, exist_ok=True)
    for name, table in result["metrics"].items():
        table.to_csv(directory / f"{name}.csv")
    result["statements"].quarters.to_csv(directory / "quarters.csv", index=False)
    provenance = result["statements"].provenance.copy()
    cik = int(result["company"]["cik"])
    provenance["filing_links"] = provenance.accessions.map(lambda value: "; ".join(
        f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/{accn}-index.html"
        for accn in value.split("; ") if accn))
    provenance.to_csv(directory / "provenance.csv", index=False)
    result["flags"].to_csv(directory / "flags.csv", index=False)
    for target, model in result["models"].items():
        for name in ("forecast", "backtest", "coefficients"):
            model[name].to_csv(directory / f"{target}_{name}.csv")
    summary = {target: {key: model[key] for key in ("mape", "mae", "rmse", "seasonal_naive_mae", "r_squared")} for target, model in result["models"].items()}
    pd.DataFrame(summary).T.to_csv(directory / "model_scores.csv")
    (directory / "notes.txt").write_text(result["source"] + "\n" + "\n".join(result["notices"]) + "\n")
    return directory
