"""Parse XBRL companyfacts JSON into typed FinancialFact objects.

Design choices:
- CONCEPT_SYNONYMS: ordered list of us-gaap tags per canonical metric.
  FIRST-MATCH-WINS: we take the first tag that exists for a company and extract
  ONLY from that tag. This prevents concept conflation — e.g. PFE's "Revenues"
  (total revenues) and "RevenueFromContractWithCustomerExcludingAssessedTax"
  (ASC 606 product revenues, a narrower concept) differ by ~$7.7B for FY2021 and
  represent genuinely different line items, not a restatement. Unioning them would
  silently mix two different quantities under one label.
- Restatements (same concept tag, same period, different accession, different value)
  ARE kept: fact_store groups on (company, concept, period_end, form) and flags
  diverging values. Different concept tags → different metrics, never merged.
- Values are kept in raw USD — display layer scales to $M/$B.
- Only 10-K and 10-Q form entries are kept.
- fiscal_year = period_end.year. Valid only for December 31 filers (LLY/MRK/PFE);
  non-December filers would need e["fy"] for the correct label. Documented assumption.
"""

from __future__ import annotations

from datetime import date

from src.models import FinancialFact

# Canonical metric name → ordered list of us-gaap tags, tried in order.
# First tag found in a company's facts is used; remaining synonyms are skipped.
# Order matters: put the broadest/most-inclusive concept first.
CONCEPT_SYNONYMS: dict[str, list[str]] = {
    "Revenue": [
        "Revenues",                                          # total revenues (inclusive)
        "RevenueFromContractWithCustomerExcludingAssessedTax",  # ASC 606 only — narrower
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
    ],
    "CostOfRevenue": [
        "CostOfGoodsAndServicesSold",
        "CostOfRevenue",
        "CostOfGoodsSold",
    ],
    # GrossProfit and OperatingIncome are not directly XBRL-tagged by LLY/MRK/PFE.
    # metrics.py computes GrossProfit = Revenue − CostOfRevenue (exact, ties to filing).
    # OperatingIncome is NOT computed — it can't be reconstructed exactly from XBRL
    # components because pharma income statements include amortization of intangibles,
    # restructuring, and other items not separately tagged. Gross margin and net margin
    # are the verified core metrics; operating margin is omitted unless directly tagged.
    "GrossProfit": [
        "GrossProfit",
    ],
    "OperatingIncome": [
        "OperatingIncomeLoss",
    ],
    "SGAExpense": [
        "SellingGeneralAndAdministrativeExpense",
    ],
    "NetIncome": [
        "NetIncomeLoss",
        "NetIncomeLossAvailableToCommonStockholdersBasic",
    ],
    "RDExpense": [
        "ResearchAndDevelopmentExpense",
        # PFE uses this tag (excludes acquired in-process R&D)
        "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
    ],
    "TotalAssets": [
        "Assets",
    ],
    # LLY and MRK do not tag aggregate Liabilities; PFE does.
    # metrics.py computes TotalLiabilities = LiabilitiesCurrent + LiabilitiesNoncurrent
    # where the aggregate tag is absent. Both components are exactly reported.
    "TotalLiabilities": [
        "Liabilities",
    ],
    "LiabilitiesCurrent": [
        "LiabilitiesCurrent",
    ],
    "LiabilitiesNoncurrent": [
        "LiabilitiesNoncurrent",
    ],
    "LongTermDebt": [
        "LongTermDebt",
        "LongTermDebtNoncurrent",
    ],
    "ShortTermDebt": [
        "ShortTermBorrowings",
        "DebtCurrent",
        "LongTermDebtCurrent",
    ],
    "StockholdersEquity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
}

_EDGAR_ARCHIVE = "https://www.sec.gov/Archives/edgar/data"
_ALLOWED_FORMS = {"10-K", "10-Q"}


def _filing_url(cik: str, accn: str) -> str:
    """Construct the EDGAR archive folder URL for a filing."""
    nodash = accn.replace("-", "")
    return f"{_EDGAR_ARCHIVE}/{int(cik)}/{nodash}/"


def extract_concept(
    company: str,
    cik: str,
    raw: dict,
    concept: str,
    label: str,
    forms: set[str] = _ALLOWED_FORMS,
) -> list[FinancialFact]:
    """Extract all period entries for one us-gaap concept from companyfacts JSON.

    Returns ALL entries for the concept (including multiple accessions for the same
    period). Entries from different accessions with different values = restatements;
    fact_store surfaces them. Entries from the same accession are unique by design.
    """
    concept_data = raw.get("facts", {}).get("us-gaap", {}).get(concept)
    if not concept_data:
        return []

    results: list[FinancialFact] = []
    for unit, entries in concept_data.get("units", {}).items():
        for e in entries:
            if e.get("form") not in forms:
                continue
            try:
                period_end = date.fromisoformat(e["end"])
                results.append(
                    FinancialFact(
                        company=company,
                        cik=cik,
                        concept=concept,
                        label=label,
                        value=float(e["val"]),
                        unit=unit,
                        fiscal_year=period_end.year,
                        fiscal_period=e["fp"],
                        period_start=date.fromisoformat(e["start"]) if "start" in e else None,
                        period_end=period_end,
                        form=e["form"],
                        accession=e["accn"],
                        source_url=_filing_url(cik, e["accn"]),
                    )
                )
            except (KeyError, ValueError):
                continue
    return results


def build_facts(
    company: str,
    cik: str,
    raw: dict,
    forms: set[str] = _ALLOWED_FORMS,
) -> list[FinancialFact]:
    """Build FinancialFacts using period-aware synonym resolution.

    For each canonical label, synonyms are tried in order. For any given
    (period_start, period_end, form) tuple, the FIRST synonym that covers it wins.
    A later synonym can only add facts for periods NOT yet covered. This means:

    - LLY R&D: ResearchAndDevelopmentExpense covers 2007-2022; ExcludingAcquiredInProcessCost
      covers 2023-2025. No overlap → both contribute. Full history captured.
    - PFE Revenue: Revenues covers 2020-2025; RevenueFromContract... covers 2016-2023.
      Overlap for 2020-2023 → Revenues wins. Unique pre-2020 periods from the second
      tag are added. No conflation — the $81.3B vs $73.6B for FY2021 is never mixed.

    Within a single concept, ALL accession entries for a given period are preserved
    so that restatements (same period, different accessions, different values) can
    be detected by the fact_store.
    """
    usgaap = raw.get("facts", {}).get("us-gaap", {})
    all_facts: list[FinancialFact] = []

    for label, synonyms in CONCEPT_SYNONYMS.items():
        covered: set[tuple] = set()  # (period_start, period_end, form) claimed by earlier synonyms

        for concept in synonyms:
            if concept not in usgaap:
                continue
            concept_facts = extract_concept(company, cik, raw, concept, label, forms)

            # Group by period key — include all accessions per period (for restatement detection)
            periods: dict[tuple, list[FinancialFact]] = {}
            for f in concept_facts:
                key = (f.period_start, f.period_end, f.form)
                periods.setdefault(key, []).append(f)

            for key, period_facts in periods.items():
                if key not in covered:
                    all_facts.extend(period_facts)
                    covered.add(key)
                # else: this period was already covered by an earlier synonym → skip

    return all_facts


def selected_concepts(company: str, raw: dict) -> dict[str, str]:
    """Return {canonical_label: selected_tag} for the company's facts.

    Use this to audit which concept tag was chosen per company before computing
    any cross-company comparison. A tag of 'MISSING' means no synonym matched.
    """
    usgaap = raw.get("facts", {}).get("us-gaap", {})
    result = {
        label: next((c for c in synonyms if c in usgaap), "MISSING")
        for label, synonyms in CONCEPT_SYNONYMS.items()
    }
    return result


def audit_concept_selection(companies: dict[str, dict]) -> None:
    """Print a per-company concept-tag audit table for human review.

    Call before any cross-company comparison. companies = {ticker: raw_facts_dict}.
    """
    labels = list(CONCEPT_SYNONYMS.keys())
    header = f"{'Label':22s}" + "".join(f"  {t:5s}" for t in companies)
    print(header)
    print("-" * len(header))
    for label in labels:
        row = f"{label:22s}"
        for ticker, raw in companies.items():
            tag = selected_concepts(ticker, raw).get(label, "MISSING")
            # Abbreviate long tags for readability
            short = tag[:30] if tag != "MISSING" else "MISSING"
            row += f"  {short}"
        print(row)
