"""In-memory fact store (pandas DataFrame) over FinancialFact objects.

Conflict/restatement detection: same (company, concept, period_end, form) with
different accessions and different values = genuine restatement. These are surfaced
via get_conflicts() and all_conflicts() rather than silently resolved.

Dedup key: (company, concept, period_end, form).
  - 'concept' (not 'label') because different concept tags represent different line
    items even when mapped to the same canonical label. First-match-wins in facts.py
    guarantees one concept per label per company, so keying on concept is correct.
  - 'period_end' (not 'fiscal_year') because fiscal_year = period_end.year is only
    reliable for December 31 filers; period_end is unambiguous.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.models import FinancialFact


class FactStore:
    """Queryable store of FinancialFacts backed by a pandas DataFrame."""

    def __init__(self, facts: list[FinancialFact]) -> None:
        if not facts:
            self._df = pd.DataFrame()
            return
        rows = [f.model_dump() for f in facts]
        self._df = pd.DataFrame(rows)
        self._df["period_end"] = pd.to_datetime(self._df["period_end"])
        self._df["period_start"] = pd.to_datetime(self._df["period_start"])

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def get_latest(
        self,
        company: str,
        label: str,
        fiscal_year: int,
        fiscal_period: str = "FY",
        form: str = "10-K",
    ) -> FinancialFact | None:
        """Return the most recently filed fact for a (company, label, year, period).

        'Most recently filed' is determined by accession number (lexicographically
        later = filed later, valid for same-company filings where the filer CIK
        prefix is identical and the sequential suffix orders correctly).
        """
        df = self._query(company, label, fiscal_year, fiscal_period, form)
        if df.empty:
            return None
        row = df.sort_values("accession", ascending=False).iloc[0]
        return self._row_to_fact(row)

    def get_conflicts(
        self,
        company: str,
        label: str,
        fiscal_year: int,
        fiscal_period: str = "FY",
        form: str = "10-K",
    ) -> list[FinancialFact]:
        """Return all facts when the same (concept, period_end) has multiple values.

        A non-empty result means the figure was restated: different filings reported
        different values for the same period under the same concept tag.
        Returns [] when there is no conflict (identical values across accessions are
        not restatements; they are normal — the same figure appears as a comparative
        in later filings).
        """
        df = self._query(company, label, fiscal_year, fiscal_period, form)
        if df.empty:
            return []

        conflicts: list[FinancialFact] = []
        for (concept, period_start, period_end), group in df.groupby(
            ["concept", "period_start", "period_end"], dropna=False
        ):
            if group["value"].nunique() > 1:
                conflicts.extend(self._row_to_fact(r) for _, r in group.iterrows())
        return conflicts

    def get_series(
        self,
        company: str,
        label: str,
        fiscal_period: str = "FY",
        form: str = "10-K",
    ) -> list[FinancialFact]:
        """Return a time series of facts, one per fiscal_year, most-recently-filed value.

        Sorted ascending by fiscal_year. Use get_conflicts() to surface restatements.
        """
        df = self._df
        if df.empty:
            return []
        mask = (
            (df["company"] == company)
            & (df["label"] == label)
            & (df["fiscal_period"] == fiscal_period)
            & (df["form"] == form)
        )
        df = df[mask].copy()
        if df.empty:
            return []
        # Drop partial-year durations. SEC 10-K filings embed quarterly supplementary
        # data tagged fp='FY', creating spurious quarter-length entries in the annual
        # series. Filter: keep entries where period_start is None (point-in-time, i.e.
        # balance sheet) OR duration >= 340 days (full-year income statement).
        # Uses 340 not 365 to tolerate minor calendar variation; Sarthak's ≥360-371
        # suggestion rounded down slightly for robustness.
        if fiscal_period == "FY":
            has_start = df["period_start"].notna()
            duration_ok = (df["period_end"] - df["period_start"]).dt.days >= 340
            df = df[~has_start | duration_ok].copy()
        if df.empty:
            return []
        # Keep latest-filed entry per (concept, period_end)
        df = df.sort_values("accession", ascending=False)
        df = df.drop_duplicates(subset=["concept", "period_end"], keep="first")
        df = df.sort_values("fiscal_year")
        return [self._row_to_fact(r) for _, r in df.iterrows()]

    def all_conflicts(
        self,
        form: str | None = None,
        fiscal_period: str | None = None,
    ) -> list[dict]:
        """Return all groups where the same exact period has different values across filings.

        Groups on (company, label, concept, period_start, period_end, form). Adding
        period_start prevents false positives from H1 YTD ($X) vs Q2 standalone ($Y)
        which share period_end but represent different duration windows.

        Args:
            form: Filter to a specific form type (e.g. '10-K'). None = all forms.
            fiscal_period: Filter to a fiscal_period (e.g. 'FY'). None = all periods.

        Each returned dict has: company, label, concept, period_start, period_end,
        form, values (sorted), accessions (sorted).
        """
        if self._df.empty:
            return []
        df = self._df.copy()
        if form is not None:
            df = df[df["form"] == form]
        if fiscal_period is not None:
            df = df[df["fiscal_period"] == fiscal_period]

        found = []
        group_keys = ["company", "label", "concept", "period_start", "period_end", "form"]
        for keys, group in df.groupby(group_keys, dropna=False):
            if group["value"].nunique() > 1:
                company, label, concept, period_start, period_end, form_ = keys
                found.append(
                    {
                        "company": company,
                        "label": label,
                        "concept": concept,
                        "period_start": str(period_start.date()) if pd.notna(period_start) else None,
                        "period_end": str(period_end.date()),
                        "form": form_,
                        "values": sorted(group["value"].unique().tolist()),
                        "accessions": sorted(group["accession"].tolist()),
                    }
                )
        return found

    def companies(self) -> list[str]:
        """Return sorted list of company tickers in the store."""
        if self._df.empty:
            return []
        return sorted(self._df["company"].unique().tolist())

    def labels(self) -> list[str]:
        """Return sorted list of canonical metric labels in the store."""
        if self._df.empty:
            return []
        return sorted(self._df["label"].unique().tolist())

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Persist the store to a parquet file."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._df.to_parquet(path, index=False)

    @classmethod
    def load(cls, path: str | Path) -> "FactStore":
        """Load a previously saved store from a parquet file."""
        df = pd.read_parquet(path)
        store = cls([])
        store._df = df
        return store

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _query(
        self,
        company: str,
        label: str,
        fiscal_year: int,
        fiscal_period: str,
        form: str,
    ) -> pd.DataFrame:
        if self._df.empty:
            return pd.DataFrame()
        mask = (
            (self._df["company"] == company)
            & (self._df["label"] == label)
            & (self._df["fiscal_year"] == fiscal_year)
            & (self._df["fiscal_period"] == fiscal_period)
            & (self._df["form"] == form)
        )
        df = self._df[mask].copy()
        # Same duration filter as get_series — drop partial-year entries tagged fp='FY'
        if fiscal_period == "FY" and not df.empty:
            has_start = df["period_start"].notna()
            duration_ok = (df["period_end"] - df["period_start"]).dt.days >= 340
            df = df[~has_start | duration_ok]
        return df

    @staticmethod
    def _row_to_fact(row: pd.Series) -> FinancialFact:
        d = row.to_dict()
        # Convert pandas Timestamp back to date
        for k in ("period_end", "period_start"):
            if pd.notna(d.get(k)):
                d[k] = pd.Timestamp(d[k]).date()
            else:
                d[k] = None
        return FinancialFact(**d)


def build_store(companies_facts: dict[str, tuple[str, dict]]) -> FactStore:
    """Build a FactStore from multiple companies.

    companies_facts = {ticker: (cik, raw_companyfacts_dict)}
    """
    from src.ingest.facts import build_facts

    all_facts: list[FinancialFact] = []
    for ticker, (cik, raw) in companies_facts.items():
        all_facts.extend(build_facts(ticker, cik, raw))
    return FactStore(all_facts)
