"""Ordered, period-specific standard US-GAAP fallbacks."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    label: str
    tags: tuple[str, ...]
    section: str
    kind: str = "flow"
    unit: str = "USD"


ITEMS = {
    "revenue": Item("Net sales / revenue", ("RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax", "Revenues", "SalesRevenueNet"), "income"),
    "cogs": Item("Cost of goods / revenue", ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"), "income"),
    "gross_profit": Item("Gross profit", ("GrossProfit",), "income"),
    "research": Item("Research & development", ("ResearchAndDevelopmentExpense",), "income"),
    "sga": Item("Selling, general & administrative", ("SellingGeneralAndAdministrativeExpense",), "income"),
    "rent": Item("Rent / operating lease cost", ("OperatingLeaseCost", "OperatingLeasesRentExpenseNet"), "income"),
    "operating_expenses": Item("Operating expenses (excludes COGS)", ("OperatingExpenses",), "income"),
    "operating_income": Item("Operating income", ("OperatingIncomeLoss",), "income"),
    "nonoperating_net_expense": Item("Non-operating expense, net", (), "income"),
    "interest_expense": Item("Interest expense", ("InterestExpenseNonoperating", "InterestAndDebtExpense", "InterestExpense"), "income"),
    "pretax_income": Item("Income before taxes", ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"), "income"),
    "income_tax": Item("Income tax expense / benefit", ("IncomeTaxExpenseBenefit",), "income"),
    "net_income": Item("Net income", ("NetIncomeLoss", "ProfitLoss"), "income"),
    "cash": Item("Cash & cash equivalents", ("CashAndCashEquivalentsAtCarryingValue",), "balance", "instant"),
    "receivables": Item("Receivables, net", ("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"), "balance", "instant"),
    "inventory": Item("Inventory", ("InventoryNet",), "balance", "instant"),
    "current_assets": Item("Current assets", ("AssetsCurrent",), "balance", "instant"),
    "ppe": Item("Property, plant & equipment, net", ("PropertyPlantAndEquipmentNet",), "balance", "instant"),
    "goodwill": Item("Goodwill", ("Goodwill",), "balance", "instant"),
    "intangibles": Item("Intangible assets, net", ("FiniteLivedIntangibleAssetsNet",), "balance", "instant"),
    "total_assets": Item("Total assets", ("Assets",), "balance", "instant"),
    "current_liabilities": Item("Current liabilities", ("LiabilitiesCurrent",), "balance", "instant"),
    "current_debt": Item("Current long-term debt", ("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"), "balance", "instant"),
    "long_term_debt": Item("Long-term debt, noncurrent", ("LongTermDebtNoncurrent",), "balance", "instant"),
    "short_term_debt": Item("Short-term borrowings outstanding", ("ShortTermBorrowings",), "balance", "instant"),
    "current_borrowings": Item("Total current borrowings", ("DebtCurrent",), "balance", "instant"),
    "total_debt": Item("Total interest-bearing debt", (), "balance", "instant"),
    "total_liabilities": Item("Total liabilities", ("Liabilities",), "balance", "instant"),
    "equity": Item("Stockholders' equity", ("StockholdersEquity",), "balance", "instant"),
    "equity_with_nci": Item("Equity including noncontrolling interests", ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",), "balance", "instant"),
    "cfo": Item("Operating cash flow", ("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"), "cashflow"),
    "cfi": Item("Investing cash flow", ("NetCashProvidedByUsedInInvestingActivities", "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations"), "cashflow"),
    "cff": Item("Financing cash flow", ("NetCashProvidedByUsedInFinancingActivities", "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations"), "cashflow"),
    "capex": Item("PP&E cash spending", ("PaymentsToAcquirePropertyPlantAndEquipment",), "cashflow"),
    "debt_issued": Item("Long-term debt issued", ("ProceedsFromIssuanceOfLongTermDebt", "ProceedsFromIssuanceOfLongTermDebtNet"), "cashflow"),
    "debt_repaid": Item("Long-term debt repaid", ("RepaymentsOfLongTermDebt", "RepaymentsOfLongTermDebtAndCapitalSecurities"), "cashflow"),
    "short_debt_issued": Item("Short-term borrowings", ("ProceedsFromShortTermDebt",), "cashflow"),
    "short_debt_repaid": Item("Short-term debt repaid", ("RepaymentsOfShortTermDebt",), "cashflow"),
    "short_debt_net": Item("Net short-term borrowing / repayment", ("ProceedsFromRepaymentsOfShortTermDebt", "ProceedsFromRepaymentsOfCommercialPaper"), "cashflow"),
    "buybacks": Item("Common stock repurchases", ("PaymentsForRepurchaseOfCommonStock",), "cashflow"),
    "dividends": Item("Cash dividends paid", ("PaymentsOfDividendsCommonStock", "PaymentsOfDividends"), "cashflow"),
    "eps": Item("Diluted EPS", ("EarningsPerShareDiluted",), "per_share", "flow", "USD/shares"),
    "dps": Item("Declared dividends per share", ("CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid"), "per_share", "flow", "USD/shares"),
}
INCOME = [k for k, v in ITEMS.items() if v.section == "income"]
BALANCE = [k for k, v in ITEMS.items() if v.section == "balance"]
CASHFLOW = [k for k, v in ITEMS.items() if v.section == "cashflow"]


def label(key):
    """Return a readable name for a metric key."""
    return ITEMS[key].label if key in ITEMS else key.replace("_", " ").capitalize()
