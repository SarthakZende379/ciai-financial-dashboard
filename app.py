"""Comparative Financial Analysis Dashboard — Streamlit entry point.

Three tabs:
  Compare  — deterministic charts from SEC XBRL (this phase)
  Ask      — LangGraph RAG agent (Phase 5–6)
  Evaluation — eval results and hallucination rate (Phase 7)

All numbers on screen trace back to a FinancialFact or ComputedMetric with
accession number and source URL. No LLM produced any number shown here.
"""

import streamlit as st
import plotly.graph_objects as go
import pandas as pd
from src.models import FinancialFact, ComputedMetric, NarrativeChunk

st.set_page_config(
    page_title="Pharma Financial Dashboard",
    page_icon="📊",
    layout="wide",
)

TICKERS = ["LLY", "MRK", "PFE"]
TICKER_NAMES = {"LLY": "Eli Lilly", "MRK": "Merck & Co.", "PFE": "Pfizer"}
COLORS = {"LLY": "#E31837", "MRK": "#00539B", "PFE": "#003087"}


# ---------------------------------------------------------------------------
# Data loading — cached so SEC network calls happen once per session
# ---------------------------------------------------------------------------

@st.cache_resource(show_spinner="Loading agent (LangGraph + FAISS)…")
def load_agent():
    """Compile the LangGraph agent once per session."""
    from src.agent.graph import get_compiled_graph
    return get_compiled_graph()


@st.cache_resource(show_spinner="Loading SEC XBRL data (cached after first run)…")
def load_store():
    from src.ingest.edgar import resolve_cik, fetch_company_facts
    from src.store.fact_store import build_store

    companies_facts = {}
    for t in TICKERS:
        cik = resolve_cik(t)
        raw = fetch_company_facts(cik)
        companies_facts[t] = (cik, raw)
    return build_store(companies_facts), companies_facts


# ---------------------------------------------------------------------------
# Chart helpers
# ---------------------------------------------------------------------------

def line_chart(df: pd.DataFrame, y_col: str, title: str, y_fmt: str = "value") -> go.Figure:
    """Multi-company line chart with hover provenance."""
    fig = go.Figure()
    for ticker in [t for t in TICKERS if t in df["ticker"].values]:
        sub = df[df["ticker"] == ticker].sort_values("year")
        if sub.empty:
            continue
        hover = sub.get("hover", sub["year"].astype(str))
        fig.add_trace(go.Scatter(
            x=sub["year"],
            y=sub[y_col],
            name=TICKER_NAMES[ticker],
            mode="lines+markers",
            line=dict(color=COLORS[ticker], width=2),
            marker=dict(size=7),
            hovertext=hover,
            hoverinfo="text",
        ))
    fig.update_layout(
        title=title,
        xaxis_title="Fiscal Year",
        yaxis_title=y_fmt,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(t=50, b=30),
        height=340,
    )
    return fig


def bar_chart(df: pd.DataFrame, y_col: str, title: str, y_fmt: str = "value") -> go.Figure:
    """Grouped bar chart."""
    fig = go.Figure()
    for ticker in [t for t in TICKERS if t in df["ticker"].values]:
        sub = df[df["ticker"] == ticker].sort_values("year")
        if sub.empty:
            continue
        hover = sub.get("hover", sub["year"].astype(str))
        fig.add_trace(go.Bar(
            x=sub["year"],
            y=sub[y_col],
            name=TICKER_NAMES[ticker],
            marker_color=COLORS[ticker],
            hovertext=hover,
            hoverinfo="text",
        ))
    fig.update_layout(
        title=title,
        barmode="group",
        xaxis_title="Fiscal Year",
        yaxis_title=y_fmt,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(t=50, b=30),
        height=340,
    )
    return fig


def source_table(df: pd.DataFrame, value_col: str, value_label: str) -> pd.DataFrame:
    """Build a provenance table for display in expanders."""
    rows = []
    for _, r in df.iterrows():
        url = r.get("source_url", "")
        accn = r.get("accession", r.get("accessions", ""))
        rows.append({
            "Company": TICKER_NAMES.get(r["ticker"], r["ticker"]),
            "FY": int(r["year"]),
            value_label: r[value_col],
            "Concept": r.get("concept", r.get("formula", "")),
            "Accession": accn,
            "SEC Filing": url,  # rendered as LinkColumn below
        })
    return pd.DataFrame(rows).sort_values(["Company", "FY"])


# ---------------------------------------------------------------------------
# Data builders (no LLM, all deterministic from fact_store + metrics.py)
# ---------------------------------------------------------------------------

def build_revenue_df(store, tickers, min_yr, max_yr):
    rows = []
    for t in tickers:
        for f in store.get_series(t, "Revenue"):
            if min_yr <= f.fiscal_year <= max_yr:
                rows.append({
                    "year": f.fiscal_year, "ticker": t,
                    "value_B": f.value / 1e9,
                    "concept": f.concept,
                    "accession": f.accession,
                    "source_url": f.source_url,
                    "hover": (
                        f"{TICKER_NAMES[t]} FY{f.fiscal_year}"
                        f"<br><b>${f.value/1e9:.3f}B</b>"
                        f"<br>Concept: {f.concept}"
                        f"<br>Accession: {f.accession}"
                    ),
                })
    return pd.DataFrame(rows)


def build_margin_df(store, compute_fn, tickers, min_yr, max_yr):
    rows = []
    for t in tickers:
        for f in store.get_series(t, "Revenue"):
            if min_yr <= f.fiscal_year <= max_yr:
                m = compute_fn(store, t, f.fiscal_year)
                if m is None:
                    continue
                inp_accns = list(dict.fromkeys(i.accession for i in m.inputs))
                inp_urls = list(dict.fromkeys(i.source_url for i in m.inputs))
                rows.append({
                    "year": f.fiscal_year, "ticker": t,
                    "value_pct": m.value * 100,
                    "formula": m.formula,
                    "accessions": ", ".join(inp_accns),
                    "source_url": inp_urls[0] if inp_urls else "",
                    "hover": (
                        f"{TICKER_NAMES[t]} FY{f.fiscal_year}"
                        f"<br><b>{m.value*100:.1f}%</b>"
                        f"<br>Formula: {m.formula}"
                        f"<br>Accessions: {', '.join(inp_accns)}"
                    ),
                })
    return pd.DataFrame(rows)


def build_de_df(store, tickers, min_yr, max_yr):
    from src.metrics import compute_debt_to_equity
    rows = []
    for t in tickers:
        for f in store.get_series(t, "Revenue"):
            if min_yr <= f.fiscal_year <= max_yr:
                m = compute_debt_to_equity(store, t, f.fiscal_year)
                if m is None:
                    continue
                inp_accns = list(dict.fromkeys(i.accession for i in m.inputs))
                rows.append({
                    "year": f.fiscal_year, "ticker": t,
                    "value_ratio": m.value,
                    "formula": m.formula,
                    "accessions": ", ".join(inp_accns),
                    "hover": (
                        f"{TICKER_NAMES[t]} FY{f.fiscal_year}"
                        f"<br><b>{m.value:.2f}x</b>"
                        f"<br>Formula: {m.formula}"
                    ),
                })
    return pd.DataFrame(rows)


def build_yoy_df(store, tickers, min_yr, max_yr):
    from src.metrics import compute_yoy_growth
    rows = []
    for t in tickers:
        for f in store.get_series(t, "Revenue"):
            if min_yr <= f.fiscal_year <= max_yr:
                m = compute_yoy_growth(store, t, "Revenue", f.fiscal_year)
                if m is None:
                    continue
                inp_accns = list(dict.fromkeys(i.accession for i in m.inputs))
                rows.append({
                    "year": f.fiscal_year, "ticker": t,
                    "value_pct": m.value * 100,
                    "formula": m.formula,
                    "accessions": ", ".join(inp_accns),
                    "hover": (
                        f"{TICKER_NAMES[t]} FY{f.fiscal_year}"
                        f"<br><b>{m.value*100:+.1f}%</b>"
                        f"<br>{m.formula}"
                    ),
                })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Tab: Compare
# ---------------------------------------------------------------------------

def render_compare(store):
    from src.metrics import compute_gross_margin, compute_net_margin, compute_rd_margin

    st.header("Comparative Financial Analysis — LLY · MRK · PFE")
    st.caption(
        "All figures sourced from SEC XBRL company-facts API. "
        "No LLM produced or estimated any number shown. "
        "Hover any chart point to see the exact XBRL concept tag and accession number."
    )

    # Controls
    col_ctrl1, col_ctrl2 = st.columns([1, 3])
    with col_ctrl1:
        selected = st.multiselect(
            "Companies",
            TICKERS,
            default=TICKERS,
            format_func=lambda t: f"{t} — {TICKER_NAMES[t]}",
        )
    with col_ctrl2:
        yr_range = st.slider("Fiscal year range", 2019, 2025, (2020, 2025))

    if not selected:
        st.warning("Select at least one company.")
        return

    min_yr, max_yr = yr_range

    # ------------------------------------------------------------------
    # Revenue
    # ------------------------------------------------------------------
    rev_df = build_revenue_df(store, selected, min_yr, max_yr)
    if rev_df.empty:
        st.warning("No revenue data for selected range.")
        return

    st.plotly_chart(
        line_chart(rev_df, "value_B", "Revenue ($ Billion)", "$ Billion"),
        use_container_width=True,
    )
    with st.expander("Revenue — source facts"):
        tbl = source_table(rev_df, "value_B", "Revenue ($B)")
        tbl["Revenue ($B)"] = tbl["Revenue ($B)"].map(lambda v: f"${v:.3f}B")
        st.dataframe(
            tbl,
            use_container_width=True,
            hide_index=True,
            column_config={"SEC Filing": st.column_config.LinkColumn("SEC Filing", display_text="View filing")},
        )

    st.divider()

    # ------------------------------------------------------------------
    # Margins — two columns
    # ------------------------------------------------------------------
    col1, col2 = st.columns(2)

    with col1:
        gm_df = build_margin_df(store, compute_gross_margin, selected, min_yr, max_yr)
        st.plotly_chart(
            line_chart(gm_df, "value_pct", "Gross Margin (%)", "%"),
            use_container_width=True,
        )
        with st.expander("Gross Margin — formula and accessions"):
            if not gm_df.empty:
                st.caption(f"Formula: {gm_df.iloc[0]['formula']}")
                st.dataframe(
                    gm_df[["ticker", "year", "value_pct", "accessions"]].rename(
                        columns={"ticker": "Company", "year": "FY",
                                 "value_pct": "Gross Margin %", "accessions": "Accessions"}
                    ),
                    hide_index=True, use_container_width=True,
                )

    with col2:
        nm_df = build_margin_df(store, compute_net_margin, selected, min_yr, max_yr)
        st.plotly_chart(
            line_chart(nm_df, "value_pct", "Net Margin (%)", "%"),
            use_container_width=True,
        )
        with st.expander("Net Margin — formula and accessions"):
            if not nm_df.empty:
                st.caption(f"Formula: {nm_df.iloc[0]['formula']}")
                st.dataframe(
                    nm_df[["ticker", "year", "value_pct", "accessions"]].rename(
                        columns={"ticker": "Company", "year": "FY",
                                 "value_pct": "Net Margin %", "accessions": "Accessions"}
                    ),
                    hide_index=True, use_container_width=True,
                )

    st.divider()

    col3, col4 = st.columns(2)

    with col3:
        rd_df = build_margin_df(store, compute_rd_margin, selected, min_yr, max_yr)
        st.plotly_chart(
            line_chart(rd_df, "value_pct", "R&D Margin (%)", "%"),
            use_container_width=True,
        )
        with st.expander("R&D Margin — formula and accessions"):
            if not rd_df.empty:
                st.caption(f"Formula: {rd_df.iloc[0]['formula']}")
                st.dataframe(
                    rd_df[["ticker", "year", "value_pct", "accessions"]].rename(
                        columns={"ticker": "Company", "year": "FY",
                                 "value_pct": "R&D Margin %", "accessions": "Accessions"}
                    ),
                    hide_index=True, use_container_width=True,
                )

    with col4:
        de_df = build_de_df(store, selected, min_yr, max_yr)
        st.plotly_chart(
            bar_chart(de_df, "value_ratio", "Debt-to-Equity (x)", "Ratio"),
            use_container_width=True,
        )
        with st.expander("Debt-to-Equity — formula and accessions"):
            if not de_df.empty:
                st.caption(f"Formula: {de_df.iloc[0]['formula']}")
                st.dataframe(
                    de_df[["ticker", "year", "value_ratio", "accessions"]].rename(
                        columns={"ticker": "Company", "year": "FY",
                                 "value_ratio": "D/E", "accessions": "Accessions"}
                    ),
                    hide_index=True, use_container_width=True,
                )

    st.divider()

    # ------------------------------------------------------------------
    # Revenue YoY growth
    # ------------------------------------------------------------------
    yoy_df = build_yoy_df(store, selected, min_yr, max_yr)
    st.plotly_chart(
        bar_chart(yoy_df, "value_pct", "Revenue YoY Growth (%)", "%"),
        use_container_width=True,
    )
    with st.expander("Revenue YoY — formula and accessions"):
        if not yoy_df.empty:
            st.dataframe(
                yoy_df[["ticker", "year", "value_pct", "formula", "accessions"]].rename(
                    columns={"ticker": "Company", "year": "FY",
                             "value_pct": "YoY %", "formula": "Formula",
                             "accessions": "Accessions"}
                ),
                hide_index=True, use_container_width=True,
            )

    st.divider()

    # ------------------------------------------------------------------
    # Restatements / conflicts
    # ------------------------------------------------------------------
    st.subheader("Detected value conflicts across filings")
    st.caption(
        "Same (company, concept, period, form) reported with different values in "
        "different filings. May indicate a restatement or a discontinued-operations recast. "
        "Both values are shown with their source accession numbers."
    )
    conflicts = store.all_conflicts(form="10-K", fiscal_period="FY")
    # Filter to annual full-year periods (Dec 31 year-end — our three companies are all Dec filers)
    annual_conflicts = [
        c for c in conflicts
        if c["period_end"].endswith("-12-31")
        and (c["period_start"] is None or c["period_start"].endswith("-01-01"))
    ]
    # Also filter to material differences (>$1M)
    material = [
        c for c in annual_conflicts
        if abs(c["values"][-1] - c["values"][0]) > 1e6
    ]

    if not material:
        st.success("No material value conflicts detected in annual FY data.")
    else:
        for c in material:
            company_name = TICKER_NAMES.get(c["company"], c["company"])
            vals = [f"${v/1e9:.3f}B" for v in c["values"]]
            diff = abs(c["values"][-1] - c["values"][0]) / 1e9
            with st.expander(
                f"{company_name} · {c['label']} · {c['period_end'][:4]} · Δ${diff:.3f}B"
            ):
                st.write(f"**Concept:** `{c['concept']}`")
                st.write(f"**Period:** {c['period_end']}")
                col_a, col_b = st.columns(2)
                for i, (val, accn) in enumerate(zip(c["values"], c["accessions"])):
                    col = col_a if i % 2 == 0 else col_b
                    col.metric(f"Value {i+1}", f"${val/1e9:.3f}B")
                    col.caption(f"Accession: [{accn}](https://www.sec.gov/Archives/edgar/data/{accn.split('-')[0].lstrip('0')}/{accn.replace('-', '')}/)")
                st.info(
                    "⚠️ This system detects value differences between filings. "
                    "Whether the difference reflects an error correction, a restatement, "
                    "or a discontinued-operations recast requires reading the filing."
                )

    # ------------------------------------------------------------------
    # Data provenance footer
    # ------------------------------------------------------------------
    st.divider()
    st.caption(
        "**Data provenance:** Numbers sourced from SEC EDGAR XBRL company-facts API "
        "(https://data.sec.gov/api/xbrl/companyfacts/). "
        "CIKs resolved from https://www.sec.gov/files/company_tickers.json. "
        "All values are raw USD from XBRL, scaled to $B for display. "
        "Margins and derived metrics computed in deterministic Python — no LLM in the number path."
    )


# ---------------------------------------------------------------------------
# Tab: Ask — LangGraph agent with citation expanders
# ---------------------------------------------------------------------------

_EXAMPLE_QUESTIONS = [
    "What was Eli Lilly total revenue in FY2025?",
    "Why did Pfizer revenue fall so sharply in 2023?",
    "Compare gross margins of LLY, MRK, and PFE in FY2024.",
    "What risks did Merck highlight in its most recent annual report?",
    "What is Eli Lilly's debt-to-equity ratio for FY2025?",
]


def _render_fact_expander(facts: list[FinancialFact]) -> None:
    if not facts:
        return
    rows = []
    for f in facts:
        rows.append({
            "Company": TICKER_NAMES.get(f.company, f.company),
            "FY": f.fiscal_year,
            "Label": f.label,
            "Value": f"${f.value/1e9:.3f}B",
            "Concept": f.concept,
            "Accession": f.accession,
            "Filing": f.source_url,
        })
    df = pd.DataFrame(rows)
    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        column_config={"Filing": st.column_config.LinkColumn("Filing", display_text="View")},
    )


def _render_metric_expander(metrics: list[ComputedMetric]) -> None:
    if not metrics:
        return
    rows = []
    for m in metrics:
        if "Margin" in m.name or "Growth" in m.name or "CAGR" in m.name:
            display = f"{m.value*100:.2f}%"
        elif "Equity" in m.name:
            display = f"{m.value:.3f}x"
        elif "Profit" in m.name or "Liabilities" in m.name:
            display = f"${m.value/1e9:.3f}B"
        else:
            display = f"{m.value:.4f}"
        inp_accns = list(dict.fromkeys(i.accession for i in m.inputs))
        rows.append({
            "Company": m.company,
            "FY": m.fiscal_year,
            "Metric": m.name,
            "Value": display,
            "Formula": m.formula,
            "Accessions": ", ".join(inp_accns),
        })
    df = pd.DataFrame(rows)
    st.dataframe(df, use_container_width=True, hide_index=True)


def _render_chunk_expander(chunks: list[NarrativeChunk]) -> None:
    if not chunks:
        return
    for c in chunks:
        with st.expander(f"{TICKER_NAMES.get(c.company, c.company)} · {c.section} · {c.form} · {c.accession}"):
            st.caption(f"[View filing]({c.source_url})")
            st.write(c.text[:600] + ("…" if len(c.text) > 600 else ""))


def render_ask() -> None:
    st.header("Ask a Question")
    st.caption(
        "Answers are generated by a LangGraph agent grounded in SEC XBRL facts and filing text. "
        "Dollar figures come deterministically from XBRL — the LLM cannot introduce a number "
        "not present in the retrieved context. Every answer includes full provenance."
    )

    # Example question buttons
    st.write("**Example questions:**")
    cols = st.columns(len(_EXAMPLE_QUESTIONS))
    clicked_example = None
    for col, example in zip(cols, _EXAMPLE_QUESTIONS):
        if col.button(example[:50] + ("…" if len(example) > 50 else ""), use_container_width=True):
            clicked_example = example

    # Input
    default_q = clicked_example or st.session_state.get("ask_prefill", "")
    question = st.text_input(
        "Your question",
        value=default_q,
        placeholder="e.g. Why did Pfizer revenue fall in 2023?",
        key="ask_question_input",
    )

    ask_btn = st.button("Ask", type="primary", disabled=not question.strip())

    if ask_btn and question.strip():
        agent = load_agent()
        with st.spinner("Analyzing SEC filings…"):
            result = agent.invoke({"question": question.strip()})
        st.session_state["last_ask_result"] = result
        st.session_state["last_ask_question"] = question.strip()

    # Display last result
    result = st.session_state.get("last_ask_result")
    if not result:
        return

    st.divider()
    last_q = st.session_state.get("last_ask_question", "")
    st.write(f"**Q:** {last_q}")

    if result.get("refused"):
        st.warning(result["final_answer"])
        st.caption(f"Question type: `{result.get('question_type', '?')}` | Refused by agent")
    else:
        # Answer
        st.success("✅ Answer verified against retrieved facts") if result.get("verify_passed") else None
        st.markdown(result["final_answer"])

        # Citation expanders
        facts: list[FinancialFact] = result.get("facts", [])
        metrics: list[ComputedMetric] = result.get("metrics", [])
        chunks: list[NarrativeChunk] = result.get("chunks", [])

        if facts:
            with st.expander(f"Financial facts used ({len(facts)} facts from XBRL)"):
                st.caption("These are the exact XBRL-sourced values the agent had access to. "
                           "Every dollar figure in the answer must trace to one of these.")
                _render_fact_expander(facts)

        if metrics:
            with st.expander(f"Computed metrics ({len(metrics)} — deterministic Python, no LLM)"):
                st.caption("Derived from the facts above using the formula shown. "
                           "No LLM was involved in computing these values.")
                _render_metric_expander(metrics)

        if chunks:
            with st.expander(f"Narrative sources ({len(chunks)} chunks from MD&A / Risk Factors)"):
                st.caption("Text excerpts from actual filing documents used for qualitative context.")
                _render_chunk_expander(chunks)

        if not facts and not metrics and not chunks:
            st.caption("No supporting sources retrieved for this answer.")

        st.caption(
            f"Agent type: `{result.get('question_type', '?')}` | "
            f"Verified: {'✅' if result.get('verify_passed') else '❌'} | "
            f"Retries used: {2 - result.get('retries_left', 2)}"
        )


# ---------------------------------------------------------------------------
# Tab: Evaluation (Phase 7 stub)
# ---------------------------------------------------------------------------

def render_evaluation():
    st.header("Evaluation Results")
    st.info(
        "Evaluation framework (Phase 7) not yet built. "
        "Will show: answer correctness, citation accuracy, hallucination rate "
        "(# unanswerable questions answered instead of refused / total unanswerable)."
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

store, _ = load_store()

tab_compare, tab_ask, tab_eval = st.tabs(["📊 Compare", "💬 Ask", "🔬 Evaluation"])
# Initialize session state for Ask tab
if "last_ask_result" not in st.session_state:
    st.session_state["last_ask_result"] = None

with tab_compare:
    render_compare(store)

with tab_ask:
    render_ask()

with tab_eval:
    render_evaluation()
