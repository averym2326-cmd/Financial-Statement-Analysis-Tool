"""Notebook-ready Plotly figures and standalone HTML exports."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from core.metrics import RATIO_LABELS
from data.tag_map import BALANCE, CASHFLOW, INCOME, label

COLORS = ["#137C66", "#466A94", "#D68B3D", "#9367A0", "#AC5961", "#5B8993", "#697582"]


def _style(fig, title, ytitle=None):
    fig.update_layout(title=title, template="plotly_white", colorway=COLORS,
                      font={"family": "Arial", "size": 12}, margin={"t": 70, "b": 60},
                      legend={"orientation": "h", "y": -.2}, height=480)
    if ytitle:
        fig.update_yaxes(title_text=ytitle)
    return fig


def figures(metrics, selected_period=None):
    """Build statement and ratio charts without double-counting subtotals."""
    values = metrics["values"].drop(index="FY2022", errors="ignore")
    available = values[values.revenue.notna()]
    if available.empty:
        return {}
    selected_period = selected_period or available.index[-1]
    row, charts = values.loc[selected_period], {}
    required = ["revenue", "cogs", "gross_profit", "operating_expenses", "operating_income", "nonoperating_net_expense", "income_tax", "net_income"]
    if row[required].notna().all():
        gross_residual = row.gross_profit - (row.revenue - row.cogs)
        operating_residual = row.operating_income - (row.gross_profit - row.operating_expenses)
        net_residual = row.net_income - (row.operating_income - row.nonoperating_net_expense - row.income_tax)
        names = ["Net sales", "COGS", "Gross profit residual", "Gross profit", "OpEx", "Operating residual", "Operating income", "Non-operating, net", "Taxes", "Net income residual", "Net income"]
        amounts = [row.revenue, -row.cogs, gross_residual, 0., -row.operating_expenses, operating_residual, 0.,
                   -row.nonoperating_net_expense, -row.income_tax, net_residual, 0.]
        fig = go.Figure(go.Waterfall(x=names, y=np.asarray(amounts) / 1e9,
                        measure=["absolute", "relative", "relative", "total", "relative", "relative", "total", "relative", "relative", "relative", "total"],
                        increasing={"marker": {"color": COLORS[0]}}, decreasing={"marker": {"color": COLORS[4]}}))
        charts["income_waterfall"] = _style(fig, f"From sales to profit · {selected_period}", "USD billions")
    parts = ["cogs", "operating_expenses", "nonoperating_net_expense", "income_tax", "net_income"]
    common = metrics["income_common_size"].reindex(values.index)
    complete = common[parts].notna().all(axis=1)
    fig = go.Figure()
    for key in parts:
        fig.add_bar(name=label(key), x=values.index, y=common[key].where(complete))
    fig.add_bar(name="Other / reconciliation", x=values.index, y=100 - common[parts].sum(axis=1, min_count=len(parts)))
    fig.update_layout(barmode="relative")
    charts["income_common_size"] = _style(fig, "Each line's share of sales · signed percentages", "% of net sales")
    if pd.notna(row.total_assets) and row.total_assets > 0:
        keys = ["cash", "receivables", "inventory", "ppe", "goodwill", "intangibles"]
        known = [(label(key), float(row[key])) for key in keys if pd.notna(row[key]) and row[key] > 0]
        if sum(v for _, v in known) <= row.total_assets:
            known.append(("Other / not separately mapped", float(row.total_assets - sum(v for _, v in known))))
        else:
            known = [("Total assets (mapped categories overlap)", float(row.total_assets))]
        names, amounts = zip(*[(n, v) for n, v in known if v > 0])
        fig = go.Figure(go.Treemap(labels=names, parents=[""] * len(names), values=amounts,
                                  textinfo="label+percent root", marker={"colors": COLORS}))
        charts["assets_treemap"] = _style(fig, f"Total assets = the whole story · {selected_period}")
    fig = go.Figure()
    fig.add_bar(name="Liabilities", x=values.index, y=values.total_liabilities / 1e9)
    fig.add_bar(name="Equity incl. NCI", x=values.index, y=values.equity_with_nci / 1e9)
    fig.update_layout(barmode="relative")
    charts["balance_funding"] = _style(fig, "How assets are financed · negative equity stays negative", "USD billions")
    for name, keys in (("income_yoy", INCOME), ("balance_yoy", BALANCE), ("cashflow_yoy", CASHFLOW)):
        growth = metrics["growth"].reindex(values.index)[keys].T.dropna(how="all")
        if not growth.empty:
            fig = go.Figure(go.Heatmap(z=growth.to_numpy(dtype=float), x=growth.columns,
                           y=[label(key) for key in growth.index], zmid=0, colorscale="RdYlGn",
                           colorbar={"title": "% change"}, hovertemplate="%{y}<br>%{x}: %{z:.2f}%<extra></extra>"))
            charts[name] = _style(fig, name.replace("_", " ").title() + " · green = increase, red = decrease")
            charts[name].update_layout(height=max(440, 28 * len(growth) + 120))
    ratios = metrics["ratios"].reindex(values.index)
    fig = make_subplots(rows=3, cols=2, subplot_titles=list(RATIO_LABELS.values()), vertical_spacing=.16)
    for i, (key, title) in enumerate(RATIO_LABELS.items()):
        fig.add_trace(go.Scatter(x=ratios.index, y=ratios[key], mode="lines+markers", name=title, connectgaps=False), row=i // 2 + 1, col=i % 2 + 1)
    charts["ratios"] = _style(fig, "Ratios through time · FY2026 is TTM")
    charts["ratios"].update_layout(height=830, showlegend=False)
    fig = go.Figure()
    for key in ("cfo", "cfi", "cff"):
        fig.add_bar(name=label(key), x=values.index, y=values[key] / 1e9)
    fig.update_layout(barmode="group")
    charts["cash_flow"] = _style(fig, "Cash flow by category", "USD billions")
    fig = go.Figure()
    for key in ("debt_issued", "short_debt_issued", "debt_repaid", "short_debt_repaid", "short_debt_net", "buybacks", "dividends", "capex"):
        sign = 1 if key.endswith("issued") or key == "short_debt_net" else -1
        shown = values[key].where(values.short_debt_issued.isna() & values.short_debt_repaid.isna()) if key == "short_debt_net" else values[key]
        fig.add_bar(name=label(key), x=values.index, y=sign * shown / 1e9)
    fig.update_layout(barmode="relative")
    charts["financing_and_capex"] = _style(fig, "Borrowing, repayments, shareholder payouts & PP&E spending", "USD billions; outflows negative")
    return charts


def forecast_figures(model, target):
    """Plot held-out predictions and four future observation intervals."""
    history, forecast, backtest = model["history"], model["forecast"], model["backtest"]
    fig = go.Figure()
    fig.add_scatter(x=history.period, y=history[target] / 1e9, name="Reported", mode="lines+markers")
    fig.add_scatter(x=forecast.period, y=forecast.lower_95 / 1e9, line={"width": 0}, showlegend=False)
    fig.add_scatter(x=forecast.period, y=forecast.upper_95 / 1e9, line={"width": 0}, fill="tonexty",
                    fillcolor="rgba(19,124,102,0.15)", name="95% prediction interval")
    fig.add_scatter(x=forecast.period, y=forecast.predicted / 1e9, name="Forecast", mode="lines+markers", line={"dash": "dash"})
    future = _style(fig, f"{label(target)} · next four fiscal quarters", "USD billions")
    fig = go.Figure()
    fig.add_scatter(x=backtest.period, y=backtest[target] / 1e9, name="Actual", mode="lines+markers")
    fig.add_scatter(x=backtest.period, y=backtest.predicted / 1e9, name="Held-out prediction", mode="lines+markers")
    return {f"{target}_forecast": future, f"{target}_backtest": _style(fig, "Last four quarters · trained only on earlier quarters", "USD billions")}
