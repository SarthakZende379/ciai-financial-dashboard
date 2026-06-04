"""Pydantic v2 data models. Provenance fields are non-optional — if a number
can't point back to a FinancialFact or ComputedMetric, it must not be shown."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel


class FinancialFact(BaseModel):
    company: str         # ticker, e.g. "LLY"
    cik: str             # zero-padded 10-digit CIK
    concept: str         # us-gaap tag actually used, e.g. "Revenues"
    label: str           # canonical human-readable name, e.g. "Revenue"
    value: float         # raw USD (never pre-scaled — display layer divides by 1e6/1e9)
    unit: str            # "USD", "shares", etc.
    fiscal_year: int
    fiscal_period: str   # "FY" | "Q1" | "Q2" | "Q3" | "Q4"
    period_start: date | None
    period_end: date
    form: str            # "10-K" | "10-Q"
    accession: str       # e.g. "0000059478-25-000013"
    source_url: str      # EDGAR archive link for this filing


class ComputedMetric(BaseModel):
    name: str            # e.g. "Gross Margin"
    company: str
    fiscal_year: int
    fiscal_period: str
    value: float
    formula: str         # e.g. "(Revenue - CostOfRevenue) / Revenue"
    inputs: list[FinancialFact]  # exact facts used — makes the metric reproducible


class NarrativeChunk(BaseModel):
    company: str
    cik: str
    section: str         # "MD&A" | "Risk Factors"
    text: str
    form: str
    accession: str
    source_url: str
    item_ref: str | None = None  # e.g. "Item 7"
