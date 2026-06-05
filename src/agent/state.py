"""LangGraph state for the financial analysis agent."""

from __future__ import annotations

from typing import TypedDict

from src.models import ComputedMetric, FinancialFact, NarrativeChunk


class AgentState(TypedDict):
    # ── Input ──────────────────────────────────────────────────────────────
    question: str

    # ── Classification (set by classify node) ──────────────────────────────
    question_type: str      # "factual" | "derived" | "comparison" | "narrative" | "unanswerable"
    companies: list[str]   # tickers, e.g. ["LLY"] or ["LLY", "MRK", "PFE"]
    fiscal_years: list[int]
    fiscal_period: str     # "FY" | "Q1" | "Q2" | "Q3"
    needs_numbers: bool
    needs_narrative: bool

    # ── Retrieved context (set by lookup / retrieve nodes) ─────────────────
    facts: list[FinancialFact]
    metrics: list[ComputedMetric]
    chunks: list[NarrativeChunk]
    # Conflicts: same (concept, period_end) has different values across filings.
    # Each entry: {company, label, fiscal_year, earliest_accn, earliest_value,
    #              latest_accn, latest_value, all_values, all_accessions}
    conflicts: list[dict]

    # ── Working state ───────────────────────────────────────────────────────
    draft_answer: str
    verify_passed: bool
    verify_issues: list[str]
    retries_left: int

    # ── Output ─────────────────────────────────────────────────────────────
    final_answer: str
    citations: list[dict]   # [{label, value, accession, source_url}, ...]
    refused: bool
    refuse_reason: str
