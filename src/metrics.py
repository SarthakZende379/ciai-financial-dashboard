"""Deterministic ComputedMetric calculators.

Every function returns a ComputedMetric with explicit formula and inputs (the exact
FinancialFacts used), making each computation reproducible and source-traceable.

Operating income is intentionally NOT computed here. Pharma income statements carry
amortization of intangibles, restructuring charges, and other items not separately
tagged in XBRL, so Revenue − COGS − R&D − SG&A would not tie to the filed figure.
An unverifiable number is worse than an honest omission. Gross margin and net margin
are exact (both components directly tagged) and form the verified core.
"""

from __future__ import annotations

from src.models import ComputedMetric, FinancialFact
from src.store.fact_store import FactStore


# ------------------------------------------------------------------
# Margin metrics (each period in isolation)
# ------------------------------------------------------------------

def compute_gross_profit(
    store: FactStore,
    company: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """Gross Profit = Revenue − CostOfRevenue (both directly XBRL-tagged; exact)."""
    rev = store.get_latest(company, "Revenue", fiscal_year, fiscal_period, form)
    cogs = store.get_latest(company, "CostOfRevenue", fiscal_year, fiscal_period, form)
    if rev is None or cogs is None:
        return None
    return ComputedMetric(
        name="Gross Profit",
        company=company,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        value=rev.value - cogs.value,
        formula="Revenue - CostOfRevenue",
        inputs=[rev, cogs],
    )


def compute_gross_margin(
    store: FactStore,
    company: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """Gross Margin = (Revenue − CostOfRevenue) / Revenue."""
    gp = compute_gross_profit(store, company, fiscal_year, fiscal_period, form)
    if gp is None:
        return None
    rev = next(f for f in gp.inputs if f.label == "Revenue")
    if rev.value == 0:
        return None
    return ComputedMetric(
        name="Gross Margin",
        company=company,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        value=gp.value / rev.value,
        formula="(Revenue - CostOfRevenue) / Revenue",
        inputs=gp.inputs,
    )


def compute_net_margin(
    store: FactStore,
    company: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """Net Margin = NetIncome / Revenue."""
    rev = store.get_latest(company, "Revenue", fiscal_year, fiscal_period, form)
    ni = store.get_latest(company, "NetIncome", fiscal_year, fiscal_period, form)
    if rev is None or ni is None or rev.value == 0:
        return None
    return ComputedMetric(
        name="Net Margin",
        company=company,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        value=ni.value / rev.value,
        formula="NetIncome / Revenue",
        inputs=[ni, rev],
    )


def compute_rd_margin(
    store: FactStore,
    company: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """R&D Margin = RDExpense / Revenue."""
    rev = store.get_latest(company, "Revenue", fiscal_year, fiscal_period, form)
    rd = store.get_latest(company, "RDExpense", fiscal_year, fiscal_period, form)
    if rev is None or rd is None or rev.value == 0:
        return None
    return ComputedMetric(
        name="R&D Margin",
        company=company,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        value=rd.value / rev.value,
        formula="RDExpense / Revenue",
        inputs=[rd, rev],
    )


def compute_sga_margin(
    store: FactStore,
    company: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """SG&A Margin = SGAExpense / Revenue."""
    rev = store.get_latest(company, "Revenue", fiscal_year, fiscal_period, form)
    sga = store.get_latest(company, "SGAExpense", fiscal_year, fiscal_period, form)
    if rev is None or sga is None or rev.value == 0:
        return None
    return ComputedMetric(
        name="SG&A Margin",
        company=company,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        value=sga.value / rev.value,
        formula="SGAExpense / Revenue",
        inputs=[sga, rev],
    )


# ------------------------------------------------------------------
# Balance sheet metrics
# ------------------------------------------------------------------

def compute_total_liabilities(
    store: FactStore,
    company: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """Total Liabilities — three-tier fallback strategy, all exact from XBRL.

    Tier 1: Direct Liabilities tag (PFE).
    Tier 2: LiabilitiesCurrent + LiabilitiesNoncurrent (LLY).
    Tier 3: TotalAssets − StockholdersEquity (MRK; accounting identity, exact except
            for noncontrolling interests which add a small offset ~0.2%).
    """
    # Tier 1: direct aggregate tag
    direct = store.get_latest(company, "TotalLiabilities", fiscal_year, fiscal_period, form)
    if direct is not None:
        return ComputedMetric(
            name="Total Liabilities",
            company=company,
            fiscal_year=fiscal_year,
            fiscal_period=fiscal_period,
            value=direct.value,
            formula="Liabilities (direct XBRL tag)",
            inputs=[direct],
        )
    # Tier 2: current + noncurrent components
    cur = store.get_latest(company, "LiabilitiesCurrent", fiscal_year, fiscal_period, form)
    non = store.get_latest(company, "LiabilitiesNoncurrent", fiscal_year, fiscal_period, form)
    if cur is not None and non is not None:
        return ComputedMetric(
            name="Total Liabilities",
            company=company,
            fiscal_year=fiscal_year,
            fiscal_period=fiscal_period,
            value=cur.value + non.value,
            formula="LiabilitiesCurrent + LiabilitiesNoncurrent",
            inputs=[cur, non],
        )
    # Tier 3: balance sheet identity (MRK does not tag aggregate or noncurrent liabilities)
    assets = store.get_latest(company, "TotalAssets", fiscal_year, fiscal_period, form)
    equity = store.get_latest(company, "StockholdersEquity", fiscal_year, fiscal_period, form)
    if assets is not None and equity is not None:
        return ComputedMetric(
            name="Total Liabilities",
            company=company,
            fiscal_year=fiscal_year,
            fiscal_period=fiscal_period,
            value=assets.value - equity.value,
            formula="TotalAssets - StockholdersEquity (balance sheet identity; ~0.2% offset from NCI)",
            inputs=[assets, equity],
        )
    return None


def compute_debt_to_equity(
    store: FactStore,
    company: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """Debt-to-Equity = (LongTermDebt + ShortTermDebt) / StockholdersEquity.

    ShortTermDebt is included if tagged; when absent the ratio uses LongTermDebt only
    and the formula is updated to reflect this. The formula string is the canonical
    audit trail.
    """
    ltd = store.get_latest(company, "LongTermDebt", fiscal_year, fiscal_period, form)
    std = store.get_latest(company, "ShortTermDebt", fiscal_year, fiscal_period, form)
    equity = store.get_latest(company, "StockholdersEquity", fiscal_year, fiscal_period, form)
    if ltd is None or equity is None or equity.value == 0:
        return None
    std_value = std.value if std is not None else 0.0
    inputs: list[FinancialFact] = [ltd, equity] + ([std] if std is not None else [])
    if std is not None:
        formula = "(LongTermDebt + ShortTermDebt) / StockholdersEquity"
    else:
        formula = "LongTermDebt / StockholdersEquity (ShortTermDebt not tagged)"
    return ComputedMetric(
        name="Debt to Equity",
        company=company,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        value=(ltd.value + std_value) / equity.value,
        formula=formula,
        inputs=inputs,
    )


# ------------------------------------------------------------------
# Time-series metrics (require data from multiple periods)
# ------------------------------------------------------------------

def compute_yoy_growth(
    store: FactStore,
    company: str,
    label: str,
    fiscal_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """Year-over-Year growth = (current − prior) / |prior|."""
    current = store.get_latest(company, label, fiscal_year, fiscal_period, form)
    prior = store.get_latest(company, label, fiscal_year - 1, fiscal_period, form)
    if current is None or prior is None or prior.value == 0:
        return None
    return ComputedMetric(
        name=f"{label} YoY Growth",
        company=company,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        value=(current.value - prior.value) / abs(prior.value),
        formula=f"({label}[{fiscal_year}] - {label}[{fiscal_year-1}]) / |{label}[{fiscal_year-1}]|",
        inputs=[current, prior],
    )


def compute_cagr(
    store: FactStore,
    company: str,
    label: str,
    start_year: int,
    end_year: int,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> ComputedMetric | None:
    """CAGR = (end_value / start_value) ^ (1 / n_years) − 1."""
    n = end_year - start_year
    if n <= 0:
        return None
    start_fact = store.get_latest(company, label, start_year, fiscal_period, form)
    end_fact = store.get_latest(company, label, end_year, fiscal_period, form)
    if start_fact is None or end_fact is None or start_fact.value <= 0:
        return None
    return ComputedMetric(
        name=f"{label} CAGR {start_year}–{end_year}",
        company=company,
        fiscal_year=end_year,
        fiscal_period=fiscal_period,
        value=(end_fact.value / start_fact.value) ** (1 / n) - 1,
        formula=f"({label}[{end_year}] / {label}[{start_year}]) ^ (1/{n}) - 1",
        inputs=[start_fact, end_fact],
    )


# ------------------------------------------------------------------
# Batch computation
# ------------------------------------------------------------------

def compute_all_metrics(
    store: FactStore,
    company: str,
    fiscal_period: str = "FY",
    form: str = "10-K",
) -> list[ComputedMetric]:
    """Compute all available metrics for a company across all periods in the store."""
    rev_series = store.get_series(company, "Revenue", fiscal_period, form)
    years = sorted({f.fiscal_year for f in rev_series})

    metrics: list[ComputedMetric] = []

    for year in years:
        for fn in (
            compute_gross_profit,
            compute_gross_margin,
            compute_net_margin,
            compute_rd_margin,
            compute_sga_margin,
            compute_total_liabilities,
            compute_debt_to_equity,
        ):
            m = fn(store, company, year, fiscal_period, form)
            if m is not None:
                metrics.append(m)

        for label in ("Revenue", "NetIncome"):
            m = compute_yoy_growth(store, company, label, year, fiscal_period, form)
            if m is not None:
                metrics.append(m)

    if len(years) >= 2:
        for label in ("Revenue", "NetIncome"):
            m = compute_cagr(store, company, label, years[0], years[-1], fiscal_period, form)
            if m is not None:
                metrics.append(m)

    return metrics
