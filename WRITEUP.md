# WRITEUP — Comparative Financial Analysis Dashboard
**Sarthak Zende · CustomerInsights.AI AI Engineer Intern Take-Home**

---

## 1. Architecture and files considered

The core design decision is a **two-rail architecture** where numbers and narrative never mix in the LLM path.

**Numbers rail (deterministic, no LLM).**
All financial figures come from SEC's XBRL company-facts API (`/api/xbrl/companyfacts/CIK.json`). One API call per company yields the full historical time series for every tagged concept. Derived metrics — gross margin, net margin, R&D margin, debt-to-equity, YoY growth, CAGR — are computed in plain Python (`src/metrics.py`) from these facts. The LLM never produces, transcribes, or estimates a number. Every `FinancialFact` carries company, concept, fiscal period, value, unit, form, accession number, and source URL. Every `ComputedMetric` carries its formula and the exact input facts used. If a number on screen cannot trace back to one of these objects, it is not shown.

**Narrative rail (RAG).**
Twelve actual 10-K and 10-Q filings (4 per company: Eli Lilly, Merck, Pfizer) were downloaded and parsed. MD&A and Risk Factors sections were extracted, chunked into ~500-word segments, embedded with Gemini `models/gemini-embedding-001`, and stored in a local FAISS index (`data/faiss/`). The narrative rail is used only for qualitative questions and quant-to-narrative linkage (e.g., "Pfizer's revenue fell 41%; management attributes it to COVID product revenue decline").

**Why this bet is right.**
The dominant failure mode in financial Q&A is an LLM misreading a number from a PDF table. By making the number path deterministic from machine-tagged XBRL, that failure mode is eliminated by construction. The LLM only reasons over numbers we hand it — it cannot introduce a value not present in the retrieved context. This is verifiable: the verify node re-extracts every dollar figure from the draft answer and checks it against the fact store before the answer is shown.

**Key files:**
- `src/ingest/edgar.py` — CIK resolution, API fetch, disk cache
- `src/ingest/facts.py` — XBRL concept extraction, synonym resolution, conflict detection
- `src/ingest/narrative.py` — filing download, MD&A/Risk section extraction, chunking
- `src/metrics.py` — all derived metrics (deterministic Python, no LLM)
- `src/store/fact_store.py` — DataFrame-backed fact store; `get_latest()`, `get_series()`, `all_conflicts()`
- `src/store/vector_store.py` — FAISS wrapper; search for narrative chunks
- `src/agent/nodes.py` — LangGraph nodes: classify → lookup → compute → retrieve → synthesize → verify → refuse
- `src/agent/graph.py` — LangGraph state machine wiring
- `src/llm.py` / `src/embeddings.py` — provider abstraction (Gemini default, Groq fallback)
- `app.py` — Streamlit UI: Compare, Ask, Evaluation tabs

---

## 2. Hallucination rate and exec-trust

**Hallucination rate: confirmed 0%, measured manually — not yet confirmed by the automated harness.**
The 5 unanswerable questions (forward-looking forecasts, stock prices, CEO compensation, out-of-scope companies) were tested by hand in multiple sessions during development and refused correctly every time. The automated eval harness never reached questions u01–u05: the Gemini free-tier daily quota was exhausted mid-run by a prior extended eval attempt, and all subsequent runs — including a targeted 7-question patch batch run this morning — hit the same daily limit. This is an honest limitation: 0% is the real behavior, but it comes from manual testing, not from the harness. A paid API tier or a fresh quota window would let the harness confirm it.

**Numeric accuracy from the 9 questions the harness completed:**
- **4 PASS** — LLY FY2025 revenue ($65.179B), MRK FY2024 revenue ($64.168B), LLY FY2025 net income ($20.640B), PFE FY2025 long-term debt ($61.641B). Every factual question the agent actually answered returned the exact XBRL ground-truth value.
- **2 FAIL** — PFE FY2023 and FY2022 revenue (the conflict/recast questions). What happened is worth explaining carefully: the agent *did* correctly surface both the originally-filed and the recast values side by side — the conflict-surfacing feature worked. But the answer also included the phrase "the difference is $1.057B," and the verifier rejected that derived delta because it wasn't in the set of stored fact values. The verifier did exactly what it's supposed to do: it refused to wave through a number it couldn't trace to a retrieved fact, and it forced a retry and ultimately a refusal rather than assert an ungrounded claim. That's the conservative grounding behavior you want in a financial system — the cost is two extra failures in the eval. The fix (whitelisting conflict-derived delta amounts in `_allowed_dollar_values`) has been applied, but quota exhaustion prevented a re-run to confirm it. The fix is not yet verified by the harness; calling it confirmed would repeat the pattern this build has been catching all along.
- **3 ERROR** — Gemini rate limit before the model ran. Not wrong answers; the model was throttled before responding.

**Would I put this in front of an exec?** For the Compare tab: yes — every number is XBRL-deterministic, and the PFE recast ($58.496B as-filed vs $59.553B recast) is now surfaced with both accession numbers in the conflict section and flagged with a diamond marker on the revenue chart. For the Ask tab: yes for factual lookups and comparisons over these three companies, with clear caveats that forward-looking questions are refused and coverage is limited to LLY, MRK, and PFE through their most recent filings.

**First thing I'd fix:** Get a paid API tier so the eval can run to completion; then the numeric accuracy rate and the hallucination rate would both be harness-measured rather than partially manual. After that, tighten quant-to-narrative scoring — the current substring matcher checks that expected keywords appear in the answer but doesn't verify the cited figures appear in the cited chunk text.

---

## 3. Most interesting insight

**Eli Lilly's GLP-1 revenue inflection dwarfs both Pfizer and Merck on every relevant metric.**

- LLY revenue CAGR 2021–2025: **23.2%** vs MRK 7.5% vs PFE −6.3%
- LLY gross margin FY2025: **83.0%** — 7 points above Merck, 11 above Pfizer
- LLY revenue FY2025: **$65.2B**, nearly tripling its FY2021 base of $28.3B

This is high confidence because it is derived deterministically from XBRL — no LLM was involved in computing these figures. The narrative rail corroborates it: the LLY FY2025 10-K MD&A explicitly names Mounjaro (tirzepatide) and Zepbound as the primary growth drivers.

The counterintuitive data point: **Merck's FY2023 net income was $0.365B on $60.1B revenue (0.6% net margin)**. This is not a decline in business performance — it is a direct consequence of the $10.2B Prometheus Biosciences in-process R&D charge from the acquisition. The system correctly surfaces this via the narrative rail, which prevents a user from concluding that Merck had a bad year operationally.

---

## 4. One failure found and diagnosed

**Primary showcase: Pfizer FY2023 revenue recast — fully verified.**

The pipeline's `get_latest()` silently returned $59.553B for Pfizer's FY2023 revenue. The as-originally-reported figure in the FY2023 10-K (accn=0000078003-24-000039, filed 2024-02-22) is $58.496B. The $1.057B difference was introduced in the FY2024 10-K (accn=0000078003-25-000054, filed 2025-02-27), when Pfizer reclassified royalty income from "Other (income)/deductions" into the revenue line. The FY2022 comparative was similarly recast: $100.330B originally → $101.175B recast (Δ$0.845B).

This was verified directly from the raw XBRL companyfacts JSON — both values exist under the same concept (`Revenues`), same fiscal period (`FY`), same form (`10-K`), different accession numbers. The XBRL itself carries the evidence; it takes a conflict-aware query to surface it.

**What the system does now:** `get_conflicts()` detects both the FY2022 and FY2023 conflicts. The Compare tab's "Detected value conflicts" section shows them with both accession numbers and a disclaimer. The revenue chart marks the recast data points with a distinct diamond marker and a hover tooltip showing both values. The Ask tab agent now includes conflict data in the synthesize prompt and shows a warning box when a conflict is detected for the queried period.

**The LLY FY2017 COGS conflict (downgraded from showcase):**

The fact store also detects two values for LLY's FY2017 cost of revenue: $4.448B (from later filings) and $6.151B (from the FY2018 10-K). Both use the same concept tag — not a tag change. The timing is consistent with Elanco Animal Health's March 2019 separation, after which Lilly retroactively reclassified Elanco as discontinued operations in subsequent filings.

**Important caveat:** this characterization is *inferred from filing dates and the size of the difference*, not read from the FY2018 or FY2019 10-K text. Those filings are not in our cache (we only cached the four most recent per company, all from 2024-2026). The system correctly surfaces the conflict with both values and a disclaimer that the underlying reason requires reading the filing — it does not fabricate an explanation. The Pfizer recast is the stronger demo because the evidence is complete and the accession-to-value mapping is unambiguous.

---

## 5. How I used AI, and one override

I used Claude (Sonnet 4.6 via Claude Code) as a coding pair throughout the build. The workflow was: I described what to build and the constraints (from `BUILD_PLAN.md` and `CLAUDE.md`), Claude drafted code, I reviewed it against the live API responses and filing data, and I corrected anything that didn't match.

**The marquee override — circular eval discovery:**

The AI generated the entire 30-question eval set's expected answers by calling `get_latest()` on the pipeline it was supposed to be testing. For Pfizer FY2023 revenue, this produced an expected value of $59.553B — the recast figure that the pipeline returns — rather than the $58.496B actually reported in the FY2023 10-K. A system that silently returned the recast value would have "passed" that question, and the eval would have produced a falsely inflated accuracy score.

I caught this by cross-checking the eval's expected values against the raw XBRL entries, which showed two distinct values for the same period under the same concept tag. Once I traced the discrepancy to the PFE royalty reclassification, I also found that f04 (PFE FY2022 revenue) had the same problem. The fix was to redefine the ground-truth sourcing policy: expected values are now the *earliest-filed* value for each period (as-originally-reported), derived deterministically from the raw XBRL entries, independent of `get_latest()`. This is documented at the top of `eval/questions.yaml`.

**Other overrides worth noting:**

The AI used `e["fy"]` for fiscal year labels — the XBRL filing year, not the data period year. A FY2025 10-K tags all three comparative income statement years as `fy=2025`. Fix: use `period_end.year` throughout.

The AI suggested a union of all synonym tags for Pfizer revenue, which would have double-counted $7.7B of alliance revenue. Fix: first-match-wins per period, later synonyms fill only uncovered periods.

The AI initially called the LLY FY2017 COGS conflict a "restatement" without reading the filing. I downgraded it to "inferred discontinued-ops recast, filing text not in cache to confirm."

---

## 6. Where the framework helped / where I fought it

**LangGraph helped** for the verify/refuse loop. The `verify → retry → refuse` conditional edge (with a retry counter) cleanly implements the "check, then try once more, then refuse" behavior. Without a graph framework, this would have been tangled conditional logic.

**I dropped to raw DataFrame lookups for numbers.** LangChain vector retrievers are wrong for structured financial fact lookup — they return semantically similar chunks, not exact matches by (company, concept, fiscal_year). Forcing fact lookup through a vector store would have introduced retrieval errors on precisely the path where accuracy is most critical. Instead, `fact_store.py` is a plain pandas DataFrame with exact key queries: `get_latest(company, label, year)` and `get_series(company, label)`. The vector store is used only for narrative (MD&A / Risk Factors), where fuzzy semantic search is appropriate. This is the right division — and it's the kind of decision the writeup is asking about.

**LangChain structured output** friction: `with_structured_output()` on Groq's LLaMA 3.3 returned empty strings on the first few calls before stabilizing. Gemini handled structured output reliably throughout. This is documented — for production use, the Gemini path is more reliable for the classify node's structured extraction.
