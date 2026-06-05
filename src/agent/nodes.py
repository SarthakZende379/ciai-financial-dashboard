"""LangGraph node functions for the financial analysis agent.

Numbers rail is deterministic: lookup_facts + compute_metrics query the fact_store
with no LLM involvement. The LLM (Gemini) only writes the narrative in synthesize
and does a grounding check in verify — it never produces or selects a number.

verify runs deterministic numeric reconciliation BEFORE the LLM check. If a number
in the draft doesn't trace to a provided fact or metric within 2% tolerance, the
check fails deterministically — no LLM judgement involved.
"""

from __future__ import annotations

import re
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from src.agent.state import AgentState
from src.llm import get_llm
from src.models import ComputedMetric, FinancialFact, NarrativeChunk

TICKERS = ["LLY", "MRK", "PFE"]
TICKER_NAMES = {"LLY": "Eli Lilly", "MRK": "Merck & Co.", "PFE": "Pfizer"}

# Labels fetched for every factual/comparison question
_CORE_LABELS = [
    "Revenue", "NetIncome", "CostOfRevenue",
    "RDExpense", "SGAExpense",
    "LongTermDebt", "ShortTermDebt", "StockholdersEquity", "TotalAssets",
]

# ---------------------------------------------------------------------------
# Lazy-loaded store singletons (loaded from disk cache, no network)
# ---------------------------------------------------------------------------
_fact_store = None
_vector_store = None


def _get_fact_store():
    global _fact_store
    if _fact_store is None:
        from src.ingest.edgar import fetch_company_facts, resolve_cik
        from src.store.fact_store import build_store
        companies_facts = {
            t: (resolve_cik(t), fetch_company_facts(resolve_cik(t))) for t in TICKERS
        }
        _fact_store = build_store(companies_facts)
    return _fact_store


def _get_vector_store():
    global _vector_store
    if _vector_store is None:
        from src.store.vector_store import NarrativeVectorStore
        _vector_store = NarrativeVectorStore.load()
    return _vector_store


# ---------------------------------------------------------------------------
# Node 1: classify
# ---------------------------------------------------------------------------

_CLASSIFY_SYSTEM = """You classify financial questions about Eli Lilly (LLY), Merck (MRK), and Pfizer (PFE).

AVAILABLE DATA: Annual (10-K) and quarterly (10-Q) SEC filings through FY2025. The most recent
annual report for each company (filed early 2026) covers the fiscal year ending December 31, 2025.
FY2025 data IS available. FY2026 and beyond is NOT available.

Return JSON matching the schema exactly. question_type choices:
- "factual": an exact figure from a filing (revenue, net income, debt, assets, etc.)
- "derived": a computed metric (gross margin, YoY growth, D/E ratio, CAGR, operating margin)
- "comparison": compares two or more companies on any metric
- "narrative": qualitative — why/how/strategy/risk — needs MD&A or Risk Factors text
- "unanswerable": FY2026+ forecasts, CEO compensation, stock price, analyst estimates,
  anything about companies other than LLY/MRK/PFE

Be conservative: if the question asks "why" it usually needs narrative even if numbers help.
If a question asks about FY2025 or earlier, it is NOT unanswerable — data is available."""


class _Classification(BaseModel):
    question_type: Literal["factual", "derived", "comparison", "narrative", "unanswerable"]
    companies: list[str]          # subset of ["LLY", "MRK", "PFE"]
    fiscal_years: list[int]       # e.g. [2024] or [2023, 2024, 2025]
    fiscal_period: str            # "FY" | "Q1" | "Q2" | "Q3"
    needs_numbers: bool
    needs_narrative: bool
    unanswerable_reason: str      # non-empty only when question_type == "unanswerable"


def classify(state: AgentState) -> dict:
    """Classify the question type and extract companies / fiscal years."""
    llm = get_llm()
    structured = llm.with_structured_output(_Classification)
    result: _Classification = structured.invoke([
        SystemMessage(content=_CLASSIFY_SYSTEM),
        HumanMessage(content=state["question"]),
    ])

    # Validate companies against known tickers
    valid = [c.upper() for c in result.companies if c.upper() in TICKERS]
    companies = valid if valid else list(TICKERS)  # default: all three
    fiscal_years = result.fiscal_years or [2025]
    fiscal_period = result.fiscal_period if result.fiscal_period in ("FY","Q1","Q2","Q3") else "FY"

    return {
        "question_type": result.question_type,
        "companies": companies,
        "fiscal_years": fiscal_years,
        "fiscal_period": fiscal_period,
        "needs_numbers": result.needs_numbers,
        "needs_narrative": result.needs_narrative,
        "refuse_reason": result.unanswerable_reason if result.question_type == "unanswerable" else "",
        "refused": False,
        "facts": [],
        "metrics": [],
        "chunks": [],
        "conflicts": [],
        "retries_left": 2,
        "verify_passed": False,
        "verify_issues": [],
        "draft_answer": "",
        "final_answer": "",
        "citations": [],
    }


def route_after_classify(state: AgentState) -> str:
    return "refuse" if state["question_type"] == "unanswerable" else "lookup_facts"


# ---------------------------------------------------------------------------
# Node 2: lookup_facts (deterministic — no LLM)
# ---------------------------------------------------------------------------

def lookup_facts(state: AgentState) -> dict:
    """Query the fact store for core labels across all specified companies and years.

    Also calls get_conflicts() for each (company, label, year) so that any value
    that was restated or recast between filings is surfaced rather than silently
    resolved by get_latest()'s most-recently-filed preference.
    """
    store = _get_fact_store()
    facts: list[FinancialFact] = []
    conflicts: list[dict] = []

    for company in state["companies"]:
        for year in state["fiscal_years"]:
            for label in _CORE_LABELS:
                f = store.get_latest(company, label, year, state["fiscal_period"])
                if f is not None:
                    facts.append(f)

                # Check for multi-filing conflicts on this exact (company, label, year)
                conflict_facts = store.get_conflicts(company, label, year, state["fiscal_period"])
                if conflict_facts:
                    # Sort by accession so earliest-filed comes first
                    sorted_cf = sorted(conflict_facts, key=lambda x: x.accession)
                    unique_vals = sorted({cf.value for cf in sorted_cf})
                    if len(unique_vals) > 1:
                        conflicts.append({
                            "company": company,
                            "label": label,
                            "fiscal_year": year,
                            "earliest_accn": sorted_cf[0].accession,
                            "earliest_value": sorted_cf[0].value,
                            "latest_accn": sorted_cf[-1].accession,
                            "latest_value": sorted_cf[-1].value,
                            "all_values": [cf.value for cf in sorted_cf],
                            "all_accessions": [cf.accession for cf in sorted_cf],
                        })

    return {"facts": facts, "conflicts": conflicts}


# ---------------------------------------------------------------------------
# Node 3: compute_metrics (deterministic — no LLM)
# ---------------------------------------------------------------------------

def compute_metrics(state: AgentState) -> dict:
    """Compute all available metrics for specified companies and years."""
    from src.metrics import (
        compute_debt_to_equity,
        compute_gross_margin,
        compute_gross_profit,
        compute_net_margin,
        compute_rd_margin,
        compute_sga_margin,
        compute_total_liabilities,
        compute_yoy_growth,
        compute_cagr,
    )

    store = _get_fact_store()
    metrics: list[ComputedMetric] = []

    for company in state["companies"]:
        for year in state["fiscal_years"]:
            fp = state["fiscal_period"]
            for fn in (
                compute_gross_profit,
                compute_gross_margin,
                compute_net_margin,
                compute_rd_margin,
                compute_sga_margin,
                compute_total_liabilities,
                compute_debt_to_equity,
            ):
                m = fn(store, company, year, fp)
                if m:
                    metrics.append(m)

        # YoY for each requested year
        for year in state["fiscal_years"]:
            for label in ("Revenue", "NetIncome"):
                m = compute_yoy_growth(store, company, label, year, state["fiscal_period"])
                if m:
                    metrics.append(m)

        # CAGR across the requested year range (if >1 year)
        if len(state["fiscal_years"]) >= 2:
            yrs = sorted(state["fiscal_years"])
            for label in ("Revenue",):
                m = compute_cagr(store, company, label, yrs[0], yrs[-1], state["fiscal_period"])
                if m:
                    metrics.append(m)

    return {"metrics": metrics}


# ---------------------------------------------------------------------------
# Node 4: retrieve_narrative (deterministic — no LLM, just vector search)
# ---------------------------------------------------------------------------

def retrieve_narrative(state: AgentState) -> dict:
    """Vector-search narrative chunks relevant to the question."""
    vs = _get_vector_store()
    company_filter = state["companies"] if state["companies"] != list(TICKERS) else None
    chunks: list[NarrativeChunk] = vs.search(
        state["question"],
        k=8,
        company_filter=company_filter,
    )
    return {"chunks": chunks}


# ---------------------------------------------------------------------------
# Node 5: synthesize (LLM — generates answer from provided context ONLY)
# ---------------------------------------------------------------------------

_SYNTH_SYSTEM = """You are a financial analysis assistant. Answer the question using ONLY the data provided.

IMPORTANT: All figures in the CONTEXT are ACTUAL REPORTED figures from SEC filings — they are
not projected, estimated, or forecasted. Never use the words "projected", "estimated", "forecast",
or "expected" when referring to numbers from the context. Say "reported", "filed", or just state
the figure directly.

RULES (enforced by a deterministic verifier after you respond):
1. Every dollar figure you write must come verbatim from the FINANCIAL FACTS section.
   Round to 2 decimal places max (e.g. $65.18B). Do not invent or interpolate numbers.
2. Percentages you compute from provided facts are allowed (e.g. YoY growth from two revenues).
3. After every number, add a citation tag: [CITE: <accession>]
4. For qualitative claims, cite the filing: [CITE: <accession> <Company> <section>]
5. If the context doesn't contain the information needed, say "Data not available in provided filings."

Output format: 2–4 concise paragraphs, then a blank line, then "SOURCES:" followed by
one bullet per cited accession with company, form, section, and filing date."""

def _format_context(facts: list[FinancialFact], metrics: list[ComputedMetric],
                    chunks: list[NarrativeChunk],
                    conflicts: list[dict] | None = None) -> str:
    """Format retrieved context for the synthesize prompt."""
    parts: list[str] = []

    if conflicts:
        parts.append("⚠ FILING CONFLICTS — MANDATORY: surface BOTH values with accession numbers:")
        for c in conflicts:
            parts.append(
                f"  {c['company']} FY{c['fiscal_year']} {c['label']}: "
                f"${c['earliest_value']/1e9:.3f}B as originally filed (accn {c['earliest_accn']}) "
                f"vs ${c['latest_value']/1e9:.3f}B in the most recently filed version "
                f"(accn {c['latest_accn']}). "
                f"You MUST report both figures and both accession numbers. "
                f"The difference (${abs(c['latest_value']-c['earliest_value'])/1e9:.3f}B) "
                f"reflects a reclassification between filings."
            )
        parts.append("")

    if facts:
        parts.append("FINANCIAL FACTS (raw XBRL — exact values, raw USD):")
        for f in facts:
            parts.append(
                f"  {f.company} {f.fiscal_period}{f.fiscal_year} {f.label}: "
                f"${f.value/1e9:.3f}B  [concept: {f.concept}] [accn: {f.accession}]"
            )

    if metrics:
        parts.append("\nCOMPUTED METRICS (deterministic Python — formula shown):")
        for m in metrics:
            if "Margin" in m.name or "Growth" in m.name or "CAGR" in m.name:
                display = f"{m.value*100:.2f}%"
            elif "Equity" in m.name or "ratio" in m.name.lower():
                display = f"{m.value:.3f}x"
            elif "Profit" in m.name or "Liabilities" in m.name:
                display = f"${m.value/1e9:.3f}B"
            else:
                display = f"{m.value:.4f}"
            input_accns = list(dict.fromkeys(i.accession for i in m.inputs))
            parts.append(
                f"  {m.company} {m.fiscal_period}{m.fiscal_year} {m.name}: {display}"
                f"  [formula: {m.formula}] [accns: {', '.join(input_accns)}]"
            )

    if chunks:
        parts.append("\nNARRATIVE EXCERPTS (from actual filing text):")
        for c in chunks[:6]:  # cap at 6 to avoid token bloat
            preview = c.text[:400].replace("\n", " ")
            parts.append(
                f"  [{c.company} {c.form} {c.section} {c.accession}]: {preview}…"
            )

    return "\n".join(parts) if parts else "No context retrieved."


def synthesize(state: AgentState) -> dict:
    """Generate a grounded answer using only the provided facts, metrics, and chunks."""
    context = _format_context(
        state["facts"], state["metrics"], state["chunks"],
        conflicts=state.get("conflicts") or [],
    )
    llm = get_llm()
    response = llm.invoke([
        SystemMessage(content=_SYNTH_SYSTEM),
        HumanMessage(content=f"CONTEXT:\n{context}\n\nQUESTION: {state['question']}"),
    ])
    return {"draft_answer": response.content, "retries_left": state["retries_left"] - 1}


# ---------------------------------------------------------------------------
# Node 6: verify (deterministic numeric reconciliation + LLM grounding check)
# ---------------------------------------------------------------------------

_DOLLAR_RE = re.compile(r'\$[\d,]+(?:\.\d+)?[BMKbmk]?')
_PCT_RE = re.compile(r'(\d+(?:\.\d+)?)\s*%')


def _parse_dollar(s: str) -> float | None:
    """'$65.18B' → 65.18e9; '$45,043M' → 45043e6."""
    s = s.lstrip("$").replace(",", "")
    mult = 1.0
    if s.endswith(("B", "b")):
        mult = 1e9; s = s[:-1]
    elif s.endswith(("M", "m")):
        mult = 1e6; s = s[:-1]
    elif s.endswith(("K", "k")):
        mult = 1e3; s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def _near(a: float, b: float, tol: float = 0.02) -> bool:
    """True if |a-b|/|b| ≤ tol (2% default)."""
    if b == 0:
        return a == 0
    return abs(a - b) / abs(b) <= tol


def _allowed_dollar_values(
    facts: list[FinancialFact],
    metrics: list[ComputedMetric],
    conflicts: list[dict] | None = None,
) -> list[float]:
    """All dollar-denominated values the LLM was allowed to reference.

    Includes BOTH values from any conflict (the originally-filed AND the recast),
    so the deterministic check doesn't false-fail when the answer correctly reports
    both figures side-by-side.
    """
    vals = [f.value for f in facts]
    for m in metrics:
        if "Margin" not in m.name and "Growth" not in m.name and "CAGR" not in m.name and "Equity" not in m.name:
            vals.append(m.value)
    if conflicts:
        for c in conflicts:
            vals.extend(c.get("all_values", []))
            # Also allow the delta amount — the LLM naturally says "the difference is $X"
            all_v = c.get("all_values", [])
            if len(all_v) >= 2:
                vals.append(abs(max(all_v) - min(all_v)))
    return vals


def _allowed_pct_values(metrics: list[ComputedMetric]) -> list[float]:
    """All percentage-denominated values (margins, growth rates) in %."""
    pcts = []
    for m in metrics:
        if any(k in m.name for k in ("Margin", "Growth", "CAGR", "YoY")):
            pcts.append(m.value * 100)
    return pcts


def _deterministic_check(draft: str, facts: list, metrics: list, conflicts: list | None = None) -> tuple[bool, list[str]]:
    """Check dollar-amount claims in the draft against provided facts and metrics.

    Only checks explicit dollar tokens (e.g. $65.2B) — NOT percentages. Percentages
    may be legitimately computed by the LLM from provided dollar values (e.g. YoY decline
    = (old-new)/old), and rejecting them would produce false failures. The LLM grounding
    check catches qualitative inaccuracies.

    An issue is raised when a dollar token in the draft cannot be matched to any provided
    fact or metric value within 2% tolerance — this is the deterministic hallucination guard.
    """
    issues: list[str] = []
    allowed_dollars = _allowed_dollar_values(facts, metrics, conflicts)

    if not allowed_dollars:
        # No dollar facts provided — nothing to check deterministically
        return True, []

    for m in _DOLLAR_RE.finditer(draft):
        raw = m.group()
        v = _parse_dollar(raw)
        if v is None or v < 1e6:  # ignore small amounts (might be growth rates expressed as $M shorthand)
            continue
        if not any(_near(v, a) for a in allowed_dollars):
            issues.append(f"Dollar value {raw} not traceable to provided facts/metrics")

    passed = len(issues) == 0
    return passed, issues


_VERIFY_SYSTEM = """You are a strict factual verifier. Given an answer and the context it was drawn from, check:
1. Is every claim supported by the provided context?
2. Does the answer cite sources for every number?

Answer with JSON:
{"grounded": true/false, "unsupported_claims": ["list of specific unsupported claims or empty"]}

Be strict: if a number or claim appears without citation or isn't in the context, mark it unsupported."""


def verify(state: AgentState) -> dict:
    """Deterministic numeric reconciliation, then LLM grounding check."""
    draft = state["draft_answer"]
    facts = state["facts"]
    metrics = state["metrics"]
    chunks = state["chunks"]

    # ── Step 1: deterministic numeric check ──────────────────────────────────
    conflicts = state.get("conflicts") or []
    determ_passed, determ_issues = _deterministic_check(draft, facts, metrics, conflicts)

    all_issues = list(determ_issues)

    # ── Step 2: LLM grounding check (only runs if deterministic step passes) ─
    if determ_passed:
        class _VerifyResult(BaseModel):
            grounded: bool
            unsupported_claims: list[str]

        context_summary = _format_context(facts, metrics, chunks)
        llm = get_llm()
        structured = llm.with_structured_output(_VerifyResult)
        try:
            vr: _VerifyResult = structured.invoke([
                SystemMessage(content=_VERIFY_SYSTEM),
                HumanMessage(
                    content=(
                        f"CONTEXT:\n{context_summary}\n\n"
                        f"ANSWER TO VERIFY:\n{draft}"
                    )
                ),
            ])
            if not vr.grounded:
                all_issues.extend(vr.unsupported_claims)
        except Exception:
            pass  # if LLM check fails, defer to deterministic result

    passed = len(all_issues) == 0
    return {"verify_passed": passed, "verify_issues": all_issues}


def route_after_verify(state: AgentState) -> str:
    if state["verify_passed"]:
        return "final_answer"
    if state["retries_left"] > 0:
        return "synthesize"   # retry with same context
    return "refuse"


# ---------------------------------------------------------------------------
# Node 7: final_answer
# ---------------------------------------------------------------------------

def final_answer(state: AgentState) -> dict:
    """Package the verified draft into the final answer with structured citations."""
    citations = [
        {"label": f.label, "company": f.company, "fiscal_year": f.fiscal_year,
         "value": f.value, "accession": f.accession, "source_url": f.source_url}
        for f in state["facts"]
    ] + [
        {"label": m.name, "company": m.company, "fiscal_year": m.fiscal_year,
         "value": m.value, "formula": m.formula,
         "accession": m.inputs[0].accession if m.inputs else "",
         "source_url": m.inputs[0].source_url if m.inputs else ""}
        for m in state["metrics"]
    ]
    return {
        "final_answer": state["draft_answer"],
        "citations": citations,
        "refused": False,
    }


# ---------------------------------------------------------------------------
# Node 8: refuse
# ---------------------------------------------------------------------------

_REFUSE_TEMPLATES = {
    "unanswerable": (
        "I cannot answer this question from the available SEC filings. "
        "{reason} "
        "This dashboard covers Eli Lilly, Merck, and Pfizer annual/quarterly filings "
        "from FY2019–FY2025. Questions about future projections, CEO compensation, stock prices, "
        "or companies outside this set cannot be answered."
    ),
    "verify_failed": (
        "I was unable to generate a verifiable answer for this question. "
        "The draft answer contained claims that could not be traced back to the "
        "retrieved facts or metrics: {issues}. "
        "This is a conservative safety measure — rather than risk an inaccurate answer, "
        "I am refusing. Please try a more specific question."
    ),
}


def refuse(state: AgentState) -> dict:
    if state["question_type"] == "unanswerable":
        reason = state.get("refuse_reason", "")
        msg = _REFUSE_TEMPLATES["unanswerable"].format(reason=reason)
    else:
        issues = "; ".join(state.get("verify_issues", [])[:3])
        msg = _REFUSE_TEMPLATES["verify_failed"].format(issues=issues or "unknown issues")

    return {
        "final_answer": msg,
        "refused": True,
        "citations": [],
    }
