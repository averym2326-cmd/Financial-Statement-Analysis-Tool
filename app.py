"""Run with `streamlit run app.py`; financial calculations live in core/."""

import calendar
import logging
import sqlite3

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
import streamlit as st

from core.analysis import analyze
from core.forecast import LIMITATIONS
from core.metrics import LINE_ITEMS, OPERATING_EXPENSES, NONOPERATING_EXPENSES, PERCENT_RATIOS
from core.statements import build_annual, build_quarterly, build_display_annual, fiscal_year_end_month, fiscal_year_label, matching_prior
from data.price_client import add_prices, quote_on_or_before, check_share_basis
from data.sec_client import get_companyfacts, ticker_to_cik
from data.tag_map import UNITS
from data.growth_experiment import record_growth_update

logger = logging.getLogger(__name__)
PALETTE = px.colors.qualitative.Safe + px.colors.qualitative.Plotly
COLOR_ITEMS = LINE_ITEMS + ["nonoperating_cost", "reconciliation_residual", "total_assets_only", "unallocated_assets", "unallocated_funding", "gross_margin", "profit_margin", "operating_margin", "current_ratio", "debt_to_assets", "pe", "dividend_yield", "payout_vs_cfo"]
COLORS = {item: PALETTE[i % len(PALETTE)] for i, item in enumerate(COLOR_ITEMS)}


def money(value):
    """Format dollars with one decimal and billion/million scale labels."""
    if pd.isna(value):
        return "Unavailable"
    if abs(value) >= 1e9:
        return f"${value / 1e9:,.1f}B"
    if abs(value) >= 1e6:
        return f"${value / 1e6:,.1f}M"
    return f"${value:,.1f}"


def _name(item):
    return {"long_term_debt":"Long-term debt (incl. current)", "long_term_debt_noncurrent":"Long-term debt, noncurrent", "consolidated_equity":"Equity incl. NCI", "total_assets_only":"Total assets (composition unavailable)", "cfo":"CFO", "cfi":"CFI", "cff":"CFF", "cogs":"COGS", "sga":"SG&A", "rnd":"R&D", "ppe_net":"PP&E, net", "pe":"P/E", "capex_ppe":"Capex (PP&E)", "nonoperating_income":"Net non-operating", "nonoperating_cost":"Net non-operating cost"}.get(item, item.replace("_", " ").capitalize())


def _year_labels(annual):
    return {year: fiscal_year_label(year, row) for year, row in annual.iterrows()}


def _display(table, annual):
    result = table.copy()
    result.index = [ _year_labels(annual).get(year, str(year)) for year in result.index ]
    return result


def _money_table(table, annual):
    result = _display(table, annual)
    for column in result:
        if column in UNITS:
            result[column] = result[column].map(lambda value: "Unavailable" if pd.isna(value) else f"{value:,.2f}")
        elif pd.api.types.is_numeric_dtype(result[column]) and not pd.api.types.is_bool_dtype(result[column]):
            result[column] = result[column].map(money)
    return result


def _chart(figure, x_title="Fiscal year", y_title="Dollars ($B)"):
    figure.update_layout(xaxis_title=x_title, yaxis_title=y_title, legend_title_text="", margin=dict(l=20,r=20,t=45,b=30))
    st.plotly_chart(figure, use_container_width=True)


def _bars(table, annual, items, title, percent=False, stacked=False, changes=None):
    figure = go.Figure()
    labels = [_year_labels(annual)[year] for year in table.index]
    for item in items:
        values = table[item] if percent else table[item] / 1e9
        text = None if changes is None else ["" if pd.isna(value) else f"{value:+.1f}% YoY" for value in changes[item]]
        figure.add_bar(name=_name(item), x=labels, y=values, marker_color=COLORS[item], text=text, textposition="auto")
    figure.update_layout(title=title, barmode="relative" if stacked else "group")
    _chart(figure, y_title="% of net sales" if percent else "Dollars ($B)")


@st.cache_data(ttl=3600, max_entries=16, show_spinner=False)
def load_company(ticker, target):
    """Load cached public sources and run the same analysis used in offline tests."""
    cik, name = ticker_to_cik(ticker)
    facts = get_companyfacts(cik)
    annual = build_annual(facts)
    quarterly = build_quarterly(facts)
    display = build_display_annual(facts, annual, quarterly)
    if display.table.empty:
        raise ValueError("No FY2023–FY2026 full-year or TTM statement data was found for this company.")
    month = fiscal_year_end_month(annual.table)
    display.table = add_prices(display.table, ticker)
    previous = matching_prior(display.table, quarterly.table)
    for year in display.table.index[display.table.is_ttm]:
        end = previous.loc[year, "period_end"]
        price_date = display.table.loc[year, "price_date"]
        if pd.notna(end) and pd.notna(price_date):
            quote = quote_on_or_before(ticker, price_date - pd.DateOffset(years=1))
            previous.loc[year, "price"] = quote.price
            previous.loc[year, "price_date"] = quote.date
    previous = check_share_basis(previous,ticker)
    return {"name":name, "cik":cik, "month":month, "annual":display, "quarterly":quarterly, "analysis":analyze(display.table, quarterly.table, target, previous)}


def _overview(annual, analysis):
    st.subheader("Latest financial position")
    year = annual.index[-1]
    st.caption(_year_labels(annual)[year])
    columns = st.columns(3)
    for i, item in enumerate(["net_sales", "net_income", "cfo", "gross_margin", "current_ratio", "debt_to_assets"]):
        is_ratio = item in analysis["ratios"]
        value = analysis["ratios"].loc[year,item] if is_ratio else annual.loc[year,item]
        delta = analysis["ratio_changes"].loc[year,item] if is_ratio else analysis["horizontal"].loc[year,item]
        formatted = (f"{value*100:.1f}%" if item in PERCENT_RATIOS else f"{value:.2f}x") if is_ratio and pd.notna(value) else money(value)
        delta_text = None if pd.isna(delta) else f"{delta:+.1f}{' pp' if item in PERCENT_RATIOS else 'x' if is_ratio else '%'} vs prior year"
        columns[i % 3].metric(_name(item), formatted, delta_text, delta_color="inverse" if item == "debt_to_assets" else "normal")
    flags = analysis["flags"]
    st.subheader("Red flags")
    st.caption("Rules are screening signals. Missing inputs are shown in the evaluation table.")
    for severity, symbol in [("high","🔴"),("medium","🟠"),("low","🟡")]:
        triggered = flags.loc[flags.triggered & flags.severity.eq(severity)]
        with st.expander(f"{symbol} {severity.capitalize()} severity — {len(triggered)}", expanded=not triggered.empty):
            if triggered.empty:
                st.write("No flags triggered.")
            for _, row in triggered.iterrows():
                st.markdown(f"**{_year_labels(annual)[row.year]} · {row['name']}**  \n{row.message}  \n{row.explanation}")
    counts = flags.groupby("year").triggered.sum().reindex(annual.index,fill_value=0)
    st.dataframe(_display(counts.to_frame("Triggered flags"),annual), use_container_width=True)
    with st.expander("All rule evaluations"):
        st.dataframe(flags.assign(year=flags.year.map(_year_labels(annual))).drop(columns="values"), hide_index=True, use_container_width=True)


def _income(annual, analysis, year):
    st.subheader("Income statement bridge")
    row = analysis["income_bridge"].loc[year]
    items = ["net_sales","cogs","gross_profit_residual","gross_profit","operating_expenses","operating_residual","operating_income","nonoperating_income","income_tax","net_income_residual","net_income"]
    if row[items].isna().any():
        st.info("The waterfall needs complete income components and subtotals. See Data for missing items.")
    else:
        values = [row.net_sales,-row.cogs,row.gross_profit_residual,0,-row.operating_expenses,row.operating_residual,0,row.nonoperating_income,-row.income_tax,row.net_income_residual,0]
        figure = go.Figure(go.Waterfall(x=[_name(item) for item in items],y=np.array(values)/1e9,measure=["absolute","relative","relative","total","relative","relative","total","relative","relative","relative","total"], connector={"line":{"color":"#888"}}, increasing={"marker":{"color":COLORS["net_income"]}}, decreasing={"marker":{"color":COLORS["cogs"]}}, totals={"marker":{"color":COLORS["net_sales"]}}))
        figure.update_layout(title=_year_labels(annual)[year])
        _chart(figure,x_title="Bridge step")
    st.caption("Reported amounts are retained. Residual bars show differences between the reported subtotals and mapped components.")
    composition = analysis["income_composition"]
    _bars(composition,annual,list(composition.columns),"Common-size income contributions",percent=True,stacked=True)
    st.caption("Complete years sum to 100%, including the explicit residual. Incomplete years have no bar. Negative contributions extend below zero; expense details below may overlap these totals.")
    income_items = [item for item in analysis["vertical_income"] if item not in UNITS]
    changes = analysis["horizontal"][income_items].T
    directions = changes.copy()
    for item in OPERATING_EXPENSES + ["interest_expense","income_tax"]:
        directions.loc[item] *= -1
    heatmap = go.Figure(go.Heatmap(z=directions.to_numpy(dtype=float),customdata=changes.to_numpy(dtype=float),x=[_year_labels(annual)[year] for year in changes.columns],y=[_name(item) for item in changes.index],colorscale="RdYlGn",zmid=0,texttemplate="%{customdata:.1f}%",hovertemplate="%{y}<br>%{x}<br>YoY: %{customdata:.1f}%<extra></extra>",colorbar={"title":"Direction"}))
    heatmap.update_layout(title="YoY change — expense growth is red",height=480)
    _chart(heatmap,y_title="Line item")
    _bars(annual,annual,OPERATING_EXPENSES,"Operating expense details")
    _bars(annual,annual,NONOPERATING_EXPENSES,"Non-operating and tax trends")
    st.dataframe(_display(analysis["vertical_income"],annual).rename(columns=_name).style.format("{:.1f}%",na_rep="Unavailable"),use_container_width=True)
    st.subheader("Growth since FY2023 (index = 100)")
    st.dataframe(_display(analysis["growth_index"],annual).style.format("{:.1f}",na_rep="Unavailable"),use_container_width=True)
    st.caption("FY2023→FY2026 CAGR; a TTM endpoint is indicative. Nonpositive endpoints are not meaningful.")
    st.dataframe(_display(analysis["cagr"].dropna(how="all"),annual).style.format("{:.1f}%",na_rep="n/m"),use_container_width=True)


def _balance(annual, analysis, year):
    st.subheader("Asset composition")
    if year in analysis["assets"].attrs.get("invalid_years", []):
        st.warning("Asset categories overlap or do not form a valid composition. Showing only total assets; see Data for reported values and residuals.")
    assets = analysis["assets"].loc[year].dropna()
    assets = assets.loc[assets > 0]
    if assets.empty or pd.isna(annual.loc[year,"total_assets"]) or annual.loc[year,"total_assets"] <= 0:
        st.info("Asset composition is unavailable.")
    else:
        figure = go.Figure(go.Treemap(labels=[_name(item) for item in assets.index],parents=[""]*len(assets),values=assets.to_numpy(),customdata=(assets/annual.loc[year,"total_assets"]*100).to_numpy(),marker_colors=[COLORS[item] for item in assets.index],texttemplate="%{label}<br>%{customdata:.1f}% of assets",hovertemplate="%{label}<br>$%{value:,.0f}<extra></extra>"))
        figure.update_layout(title=_year_labels(annual)[year])
        _chart(figure,y_title="")
    st.caption("Unallocated amounts are explicit when detailed tags are missing. Invalid compositions show only the total; negative accounting residuals remain in Data.")
    funding = analysis["funding"]
    if funding.attrs.get("invalid_years"):
        st.warning("Some funding components do not reconcile to assets. Those years show only total assets.")
    _bars(funding,annual,list(funding.columns),"Liabilities and equity",stacked=True)
    _bars(annual,annual,["current_assets","current_liabilities"],"Current assets vs current liabilities",changes=analysis["horizontal"])
    st.dataframe(_display(analysis["vertical_balance"],annual).rename(columns=_name).style.format("{:.1f}%",na_rep="Unavailable"),use_container_width=True)


def _cash_flow(annual, analysis):
    _bars(annual,annual,["cfo","cfi","cff"],"Cash flow by activity",changes=analysis["horizontal"])
    status = analysis["horizontal"][["cfo_positive"]].copy()
    status["cfo_positive"] = status.cfo_positive.map(lambda value: "Unavailable" if pd.isna(value) else "✅" if value else "❌")
    st.dataframe(_display(status.rename(columns={"cfo_positive":"CFO > 0?"}),annual),use_container_width=True)
    _bars(annual,annual,["capex_ppe"],"Capital expenditure",changes=analysis["horizontal"])
    _bars(annual,annual,["debt_issued","debt_repaid","buybacks","dividends_paid"],"Financing cash flows (uses shown as positive amounts)",changes=analysis["horizontal"])
    st.dataframe(_money_table(annual[["cfo","cfi","cff","capex_ppe","debt_issued","debt_repaid","buybacks","dividends_paid"]],annual),use_container_width=True)


def _ratios(annual, analysis):
    ratios = analysis["ratios"]
    for item in ratios:
        percent = item in PERCENT_RATIOS
        values = ratios[item] * (100 if percent else 1)
        benchmark = analysis["ratio_benchmark"][item] * (100 if percent else 1)
        labels = [_year_labels(annual)[year] for year in ratios.index]
        figure = go.Figure()
        figure.add_scatter(x=labels,y=values,mode="lines+markers",name=_name(item),line_color=COLORS[item])
        figure.add_scatter(x=labels,y=benchmark,mode="lines+markers",name="Prior-year benchmark",line={"color":COLORS[item],"dash":"dot"},opacity=.5)
        figure.update_layout(title=_name(item))
        _chart(figure,y_title="Percent (%)" if percent else "Multiple (x)")
    formatted = _display(ratios,annual)
    for item in ratios:
        formatted[item] = formatted[item].map(lambda value: "n/m" if pd.isna(value) else f"{value*100:.1f}%" if item in PERCENT_RATIOS else f"{value:.2f}x")
    formatted["Price used"] = [money(value) if pd.notna(value) else "Price unavailable" for value in annual.price]
    formatted["Price date"] = ["Unavailable" if pd.isna(value) else value.strftime("%Y-%m-%d") for value in annual.price_date]
    formatted["Share basis"] = annual["market_basis_note"].to_numpy()
    st.dataframe(formatted.rename(columns=_name),use_container_width=True)
    st.caption("Margins, yields, and percentage ratios change in percentage points; multiples change in x. Current-ratio-drop flags use the configured relative percent threshold.")
    st.dataframe(_display(analysis["ratio_changes"],annual).style.format("{:+.2f}",na_rep="Unavailable"),use_container_width=True)


def _forecast(analysis, target, ticker):
    experiment = analysis["growth_forecast"]
    st.subheader("Seasonal growth experiment · weight 0.5")
    if experiment.forecast.empty:
        st.info(experiment.warning)
    else:
        try:
            update = record_growth_update(ticker, target, experiment)
            st.info(update["summary"])
            st.caption(f"Latest saved update: {update['recorded_at']}. New inputs create a new record; unchanged reruns retain this summary.")
        except (OSError, sqlite3.Error):
            logger.exception("Could not record growth experiment update")
            st.warning("The growth forecast is available, but its update could not be saved. Check local cache access.")
        st.caption("Forecast = matching quarter last year + 0.5 × average of the latest four year-over-year dollar changes. Weight stays fixed; no calibrated prediction intervals yet.")
        st.dataframe(experiment.forecast.style.format({"baseline":money,"growth_adjustment":money,"predicted":money}),use_container_width=True)
        st.download_button("Download growth forecast CSV",experiment.forecast.to_csv(),file_name=f"{ticker}_{target}_growth_05.csv",mime="text/csv")
    st.subheader("Original trend and seasonality regression")
    result = analysis["forecast"]
    for warning in result.warnings:
        if warning != LIMITATIONS:
            st.warning(warning)
    if result.fitted_model is None:
        st.caption(LIMITATIONS)
        return
    fitted, future, backtest = result.fitted_values, result.forecast, result.backtest
    figure = go.Figure()
    figure.add_scatter(x=future.period_end,y=future.upper/1e9,mode="lines",line_width=0,showlegend=False,hoverinfo="skip")
    figure.add_scatter(x=future.period_end,y=future.lower/1e9,mode="lines",line_width=0,fill="tonexty",fillcolor="rgba(100,140,200,0.2)",name="95% interval (original regression)")
    figure.add_scatter(x=fitted.period_end,y=fitted.actual/1e9,mode="lines+markers",name="Actual",line_color=COLORS[target])
    figure.add_scatter(x=fitted.period_end,y=fitted.fitted/1e9,mode="lines",name="Fitted",line={"color":COLORS[target],"dash":"dot"})
    figure.add_scatter(x=future.period_end,y=future.predicted/1e9,mode="lines+markers",name="Forecast",line={"color":COLORS[target],"dash":"dash"})
    if not experiment.forecast.empty:
        figure.add_scatter(x=experiment.forecast.period_end,y=experiment.forecast.predicted/1e9,mode="lines+markers",name="Growth weight 0.5",line={"dash":"dashdot"})
    figure.update_layout(title=f"Quarterly {_name(target).lower()} forecast")
    _chart(figure,x_title="Quarter end (future dates estimated)")
    columns = st.columns(4)
    for column, name, value in zip(columns,["R²","Adjusted R²","Holdout MAPE","Seasonal baseline MAPE"],[result.r_squared,result.adjusted_r_squared,result.mape,result.baseline_mape]):
        column.metric(name,"Unavailable" if pd.isna(value) else f"{value:.1f}%" if "MAPE" in name else f"{value:.3f}")
    st.caption(f"Both MAPE scores use the same {result.n_scored} of {len(backtest)} holdout quarters; see the scored column.")
    figure = go.Figure()
    for item, dash in [("actual","solid"),("predicted","dash"),("baseline","dot")]:
        figure.add_scatter(x=backtest.period_end,y=backtest[item]/1e9,name=item.capitalize(),mode="lines+markers",line={"color":COLORS[target],"dash":dash})
    figure.update_layout(title="Last four quarters held out from training")
    _chart(figure,x_title="Fiscal quarter end")
    st.dataframe(backtest.style.format({"actual":money,"predicted":money,"baseline":money,"ape_pct":"{:.1f}%","baseline_ape_pct":"{:.1f}%"},na_rep="Unavailable"),use_container_width=True)
    st.dataframe(future.style.format({"predicted":money,"lower":money,"upper":money},na_rep="Unavailable"),use_container_width=True)
    st.subheader("OLS coefficients")
    st.dataframe(result.coef_table.style.format("{:.4g}"),use_container_width=True)
    with st.expander("Full model summary"):
        st.text(result.fitted_model.summary().as_text())
    st.caption(LIMITATIONS)


def _data(annual_result, quarterly, previous):
    annual = annual_result.table
    st.subheader("Annual statements")
    st.dataframe(_money_table(annual,annual),use_container_width=True)
    st.download_button("Download annual CSV",_display(annual,annual).to_csv(),file_name="annual_statements.csv",mime="text/csv")
    st.subheader("Quarterly history — derived Q4 values marked")
    st.dataframe(quarterly.table,use_container_width=True)
    st.download_button("Download quarterly CSV",quarterly.table.to_csv(),file_name="quarterly_statements.csv",mime="text/csv")
    tags = pd.DataFrame({"Annual / TTM source":annual_result.tags_used,"Quarterly source":quarterly.tags_used})
    st.dataframe(tags,use_container_width=True)
    st.write("Missing annual / TTM items: " + (", ".join(annual_result.missing) or "None"))
    st.write("Missing quarterly items: " + (", ".join(quarterly.missing) or "None"))
    st.subheader("Matching prior-year values used for YoY")
    st.caption("Each row is the comparison for the displayed year. The dates identify its actual prior window; missing comparisons are unavailable.")
    st.dataframe(_money_table(previous,annual),use_container_width=True)
    st.caption("Unavailable concepts stay NaN. Cash-flow tags often report only YTD values: excluded YTD facts can leave individual quarters and TTM flows unavailable.")


def main():
    """Render seven analysis tabs after an explicit ticker submission."""
    st.set_page_config(page_title="accfsa · Financial statement analysis",page_icon="📊",layout="wide")
    st.title("accfsa")
    st.caption("Financial statement analysis · SEC XBRL · FY2023–FY2026")
    with st.sidebar:
        ticker = st.text_input("Stock ticker",value="AAPL",max_chars=15).strip().upper()
        run = st.button("Run",type="primary")
        target = st.radio("Forecast target",["net_sales","net_income"],format_func=_name)
        show_tags = st.checkbox("show raw XBRL tags used")
    if run:
        st.session_state["ticker"] = ticker
    if "ticker" not in st.session_state:
        st.info("Enter a US-listed ticker and select Run to load its public filings.")
        return
    try:
        with st.spinner("Loading filings and calculating statements…"):
            company = load_company(st.session_state["ticker"],target)
    except (ValueError, RuntimeError) as exc:
        st.error(str(exc))
        return
    except OSError:
        logger.exception("Could not access the local cache")
        st.error("The local cache could not be read or written. Check its directory permissions.")
        return
    except Exception:
        logger.exception("Could not prepare company analysis")
        st.error("This company's data could not be processed. Try another ticker or refresh the cached data.")
        return
    annual_result, quarterly, analysis = company["annual"],company["quarterly"],company["analysis"]
    annual = annual_result.table
    st.header(f"{company['name']} · {st.session_state['ticker']}")
    st.caption(f"CIK {company['cik']} · Fiscal year-end month: {calendar.month_name[company['month']]}")
    if annual.is_ttm.any():
        st.info(_year_labels(annual)[2026] + ". YoY uses the matching prior-year TTM and quarter-end balance snapshot.")
        if pd.isna(analysis["previous"].loc[2026, "period_end"]):
            st.warning("Matching prior-year quarter unavailable; FY2026 YoY comparisons are unavailable.")
    elif 2026 not in annual.index:
        st.info("No FY2026 data is available. Showing available FY2023–FY2025 statements.")
    if annual.price.isna().any():
        st.warning("Price unavailable for one or more years; affected market ratios are n/m.")
    if not annual.market_basis_safe.all():
        st.warning("A split or unverified share basis makes P/E and dividend yield unavailable for some years. See Ratios for details.")
    if show_tags:
        st.dataframe(pd.Series(annual_result.tags_used,name="XBRL tag / formula"),use_container_width=True)
    year = st.selectbox("Statement year",list(annual.index),index=len(annual)-1,format_func=lambda value:_year_labels(annual)[value])
    tabs = st.tabs(["Overview","Income Statement","Balance Sheet","Cash Flow","Ratios","Forecast","Data"])
    with tabs[0]:
        _overview(annual,analysis)
    with tabs[1]:
        _income(annual,analysis,year)
    with tabs[2]:
        _balance(annual,analysis,year)
    with tabs[3]:
        _cash_flow(annual,analysis)
    with tabs[4]:
        _ratios(annual,analysis)
    with tabs[5]:
        _forecast(analysis,target,st.session_state["ticker"])
    with tabs[6]:
        _data(annual_result,quarterly,analysis["previous"])


if __name__ == "__main__":
    main()
