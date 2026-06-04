# BUILD PLAN — Comparative Financial Analysis Dashboard
### CustomerInsights.AI — AI Engineer Intern Take-Home
**Owner:** Sarthak Zende · **Deadline:** EOD Friday, June 5 · **Submit to:** careers@customerinsights.ai

> This is the reference document for the build. The coding chat (Claude Sonnet) should treat this as the source of truth for architecture and priorities, but is expected to exercise judgment, flag where the plan is wrong, and not blindly follow it. Every section marked **CRITICAL REVIEW** is a place where Sarthak personally verifies the AI's output before moving on.

---

## 0. How the graders are reading this (optimize for this, not for feature count)

Re-read of the brief tells us exactly what wins. In priority order:

1. **Accuracy of numbers** — they will hand-check a few figures against the original filings. A wrong number anywhere is disproportionately damaging.
2. **Verifiability** — every number traceable to a source (filing + concept + period); every computed metric shows its inputs and formula.
3. **Behavior under messy/missing data** — refuses unanswerable questions instead of inventing; surfaces conflicts/restatements instead of silently picking.
4. **Rigor of evaluation** — an honest labeled question set with a real hallucination rate beats a polished UI.
5. **Judgment in the writeup** — how we prioritized, what we cut, where we overrode the AI.

Explicitly **de-prioritized by the brief:** visual polish, breadth of features, covering everything. The brief says a focused, well-executed subset wins. **Do not over-build.** When in doubt, cut scope and deepen quality.

---

## 1. The core architectural bet (read this before writing any code)

**Numbers and narrative travel on two separate rails.**

- **Numbers rail (deterministic, no LLM):** Pull structured financial facts from SEC's XBRL company-facts API. These are machine-tagged, exact, and carry their own provenance (accession number, fiscal period, form). All derived metrics (margins, YoY, CAGR, leverage) are computed in plain Python from these facts. **No LLM ever produces or transcribes a number.** The LLM only *reasons over numbers we hand it.*
- **Narrative rail (RAG):** Download a handful of actual filing documents (10-K / 10-Q), parse out MD&A and Risk Factors text, chunk and embed them. RAG is used **only** for qualitative questions and for the quant-to-narrative linkage ("operating margin fell ~4pts; management attributes it to…").

Why this is the right bet: it makes the number path verifiable by construction, kills the dominant failure mode (LLMs misreading financial tables in PDFs), and still satisfies every "table stakes" requirement. It's also a clean story for the writeup.

**CRITICAL REVIEW (Sarthak):** If Sonnet proposes extracting numbers by prompting an LLM over PDF/HTML tables, reject it. The number path must be deterministic from XBRL. The only exception is a clearly-labeled fallback used *only* when a concept is genuinely missing from XBRL, and even then the value must be shown as "LLM-extracted, unverified."

---

## 2. Company & filing selection

**Recommended set — US pharma:** Eli Lilly (LLY, CIK 0000059478), Merck & Co (MRK, CIK 0000310158), Pfizer (PFE, CIK 0000078003).

Rationale: (a) CIAI's customers *are* pharma/biotech — picking this sector signals domain awareness; (b) there's a genuinely interesting analytical story (Lilly's GLP-1-driven revenue and margin surge vs. Pfizer's post-COVID-vaccine revenue cliff) that the dashboard can surface; (c) all three are large-cap full XBRL filers.

**Strong alternative — semiconductors:** NVIDIA (NVDA, 0001045810), AMD (AMD, 0000002488), Intel (INTC, 0000050863). Even sharper growth-divergence story if pharma feels too complex.

**Filings to gather (target 10–15 total):** For each company, download **4 filings** for the narrative rail — the 2 most recent annual 10-Ks and the 2 most recent quarterly 10-Qs (3 companies × 4 = 12 filings, satisfies the 10–15 requirement). The numbers rail (XBRL company-facts) automatically spans **all** historical periods in a single API call per company, so trend/CAGR data is covered far beyond those 12 documents.

**CRITICAL REVIEW (Sarthak):** Do not trust CIKs from memory (mine or Sonnet's). Resolve every ticker → CIK from the authoritative SEC file `https://www.sec.gov/files/company_tickers.json` at runtime, and log the resolved CIK. A wrong CIK silently pulls the wrong company's data.

---

## 3. Tech stack (cost-conscious, "small models encouraged")

| Layer | Choice | Note |
|---|---|---|
| Language | Python 3.11 | |
| UI | Streamlit | |
| Orchestration | **LangGraph** (+ LangChain primitives) | Graders explicitly want to see agentic graph behavior |
| LLM | **Gemini 2.0/2.5 Flash** (primary) or `gpt-4o-mini` (alt) | Free-tier friendly; provider behind a thin abstraction |
| Embeddings | `text-embedding-004` (Gemini) or `text-embedding-3-small` (OpenAI) | Cheap; local `all-MiniLM-L6-v2` as zero-cost fallback |
| Vector store | FAISS (local, persisted to disk) | No external infra |
| Structured store | pandas DataFrame / SQLite for facts | Numbers are tabular, not vectors — keep them out of the vector store |
| Data models | **Pydantic v2** | Typed, traceable facts |
| SEC ingest | `requests` to `data.sec.gov` APIs (+ `sec-edgar-downloader` optional for raw docs) | |
| HTML/PDF parse | BeautifulSoup (HTML 10-Ks), `pdfplumber` only if a PDF is unavoidable | |
| Tracing (stretch) | Langfuse (self-host) or LangSmith | JD lists this as strongly preferred |

Put the LLM and embedding clients behind a single `llm.py` / `embeddings.py` interface so the provider can be swapped with one env var. This also gives a clean writeup point about "where we dropped to a raw API call."

---

## 4. SEC EDGAR access — exact endpoints

All requests **must** send a descriptive `User-Agent` header (e.g. `"Sarthak Zende sarthak@example.com"`) or SEC will 403 you. Be polite: ≤10 req/s, cache everything to disk.

- Ticker→CIK map: `https://www.sec.gov/files/company_tickers.json`
- All XBRL facts for a company: `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json` (CIK zero-padded to 10 digits) — **this is the numbers rail.**
- Single concept across periods: `https://data.sec.gov/api/xbrl/companyconcept/CIK##########/us-gaap/{Concept}.json`
- Filing history (to find accession numbers / document URLs): `https://data.sec.gov/submissions/CIK##########.json`
- Filing documents live under `https://www.sec.gov/Archives/edgar/data/{cik}/{accession-no-nodashes}/...`

**CRITICAL REVIEW (Sarthak):** Verify the JSON shapes against a live response before building parsers on top of them — Sonnet will confidently invent field names. In `companyfacts`, facts live under `facts → us-gaap → {Concept} → units → USD → [list of period objects]`. Each object has `val`, `fy`, `fp`, `form`, `accn`, `start`/`end`. **Values are in raw dollars, not thousands/millions** — see §7 on units.

---

## 5. Data models (Pydantic v2) — provenance is non-negotiable

```python
class FinancialFact(BaseModel):
    company: str            # ticker
    cik: str
    concept: str            # us-gaap tag, e.g. "RevenueFromContractWithCustomerExcludingAssessedTax"
    label: str              # human-readable
    value: float            # raw USD
    unit: str               # "USD", "shares", etc.
    fiscal_year: int
    fiscal_period: str      # "FY", "Q1", "Q2", "Q3"
    period_start: date | None
    period_end: date
    form: str               # "10-K" / "10-Q"
    accession: str          # provenance
    source_url: str         # direct link to the filing

class ComputedMetric(BaseModel):
    name: str               # "Gross Margin"
    company: str
    fiscal_year: int
    fiscal_period: str
    value: float
    formula: str            # "(Revenue - COGS) / Revenue"
    inputs: list[FinancialFact]   # the exact facts used — this is what makes it reproducible

class NarrativeChunk(BaseModel):
    company: str
    cik: str
    section: str            # "MD&A" | "Risk Factors" | ...
    text: str
    form: str
    accession: str
    source_url: str
    item_ref: str | None    # e.g. "Item 7"
```

Every answer the system gives must be reconstructable from these objects. If a number on screen can't point back to a `FinancialFact` or a `ComputedMetric` (whose `inputs` point to facts), it shouldn't be shown.

---

## 6. The agentic layer (LangGraph) — this is where "agentic behavior" is earned

State machine, not a single retrieval shot. Graph state carries the question, its classification, retrieved facts/chunks, computed metrics, a draft answer, a verification verdict, and a confidence score.

```mermaid
flowchart TD
    A[classify_and_route] -->|factual / derived / comparison| B[rewrite_query]
    A -->|narrative| B
    A -->|likely unanswerable| R[refuse]
    B --> C{needs numbers?}
    C -->|yes| D[lookup_facts  - structured XBRL]
    C -->|narrative only| E[retrieve_narrative  - vector search]
    D --> F[compute_metrics  - deterministic Python]
    E --> G[synthesize]
    F --> G[synthesize]
    G --> H[verify  - grounding + numeric reconcile]
    H -->|pass| I[final_answer + citations]
    H -->|fail, retries left| B
    H -->|fail, no retries| R[refuse]
```

**Node responsibilities:**
- `classify_and_route` — label the question: factual lookup / derived metric / comparison / narrative / unanswerable. Cheap LLM call with a tight schema.
- `rewrite_query` — decompose multi-part questions and expand to the concept tags / companies / periods needed. (Agentic: query rewriting.)
- `lookup_facts` — deterministic query against the facts store. No LLM.
- `compute_metrics` — deterministic Python. Returns `ComputedMetric` with inputs + formula.
- `synthesize` — LLM writes the answer **using only the facts/chunks passed in**, and must attach citations. System prompt forbids introducing any number not present in the provided context.
- `verify` — the differentiator. Deterministic checks first: extract every numeric token from the draft and confirm each maps to a retrieved fact or computed metric (within tolerance); re-run each computed metric and compare. Then a lightweight LLM grounding check: "is every claim supported by the provided context? answer yes/no + which claim fails." If anything fails → loop back to rewrite (max 1–2 retries) → else refuse. (Agentic: retrieval verification + self-checking.)
- `refuse` — produce an honest "I can't answer this from the available filings because…" with what was missing.

**CRITICAL REVIEW (Sarthak):** Watch for Sonnet making `verify` a pure LLM "looks good to me" rubber stamp. The numeric reconciliation must be deterministic string/number matching against the fact store, not an LLM vibe-check. That distinction is the whole point.

---

## 7. Handling the messy reality (worth real points — do at least two of these well)

1. **Unanswerable → refuse.** Router + verify must let "what will revenue be next year?" or "what's the CEO's salary?" (if not in corpus) fall through to a refusal. Track this explicitly for the hallucination metric.
2. **Restated / conflicting figures → surface, don't silently pick.** XBRL `companyfacts` frequently contains *multiple values for the same (concept, fiscal period)* reported in different filings (a figure restated in a later 10-K). When the fact store has >1 value for a (company, concept, period), the UI/answer shows **both with their source filings and filing dates**, and notes which is the latest. This is a strong, easy-to-demo win.
3. **Unit normalization.** XBRL values are raw dollars. Display in $M/$B consistently and label it. Do not let any code path scale twice.
4. **Fiscal-period alignment.** Pharma companies here are calendar-year filers, but never assume — align comparisons by `period_end`, not by label, and flag mismatched fiscal calendars if the alt company set is used.
5. **Missing concept / different tag per company.** Companies tag revenue differently (`Revenues` vs `RevenueFromContractWithCustomerExcludingAssessedTax`). Maintain a small concept-synonym map and, if none match, mark the metric "unavailable for this company" rather than guessing.

**CRITICAL REVIEW (Sarthak):** The concept-tag mismatch is the most likely place the AI silently produces a wrong comparison (pulling `Revenues` for one company and a segment-level tag for another). Verify the chosen tag per company against the company's own facts JSON before trusting any cross-company number.

---

## 8. Evaluation framework (honest > impressive)

Build `eval/questions.yaml` with ~25–30 labeled questions across categories, each with `question`, `category`, `expected` (value/answer or `REFUSE`), and `source` (where the truth lives so you can defend it):

- **Factual lookup** (~8): "Pfizer total revenue FY2023?" → exact value.
- **Derived metric** (~6): "Eli Lilly gross margin FY2023?" → computed value within tolerance.
- **Comparison** (~5): "Who had the higher operating margin in FY2023, LLY or MRK?" → company + both values.
- **Quant-to-narrative** (~3): "Why did Pfizer's revenue fall in 2023?" → must cite MD&A.
- **Unanswerable** (~5): forward-looking / not-in-filings → must `REFUSE`.
- **Conflict/restatement** (~2): a period with a restated value → must surface both.

Runner (`eval/run_eval.py`) executes the agent over all questions and reports:
- **Answer correctness** (numeric within tolerance; semantic match for text).
- **Citation accuracy** — does the cited source actually contain the figure (auto-checkable for numbers against the fact store).
- **Hallucination rate** = (# unanswerable questions where it produced an answer instead of refusing) / (# unanswerable questions). **This is the headline metric the brief asks for — make it prominent.**
- **Refusal precision/recall.**

Output a results table to the dashboard and to `eval/results.md` with a short, honest interpretation. **State your real numbers even if imperfect** — the brief explicitly values honesty over perfect scores.

---

## 9. Streamlit app structure

Keep it three tabs, not a sprawl:
1. **Ask** — the RAG/agent Q&A box. Answer renders with inline citations; an expander under each answer shows the exact `FinancialFact`s / `ComputedMetric` inputs + formula + source links. Show the refusal honestly when it refuses.
2. **Compare** — the comparative charts: revenue, gross/operating/net margin, YoY growth, debt-to-equity across the 3 companies over time. Every chart point hoverable back to its source facts.
3. **Evaluation** — the eval results table + hallucination rate + interpretation. Showing this in-app is a credibility signal.

A small "data provenance" caption everywhere: which filings, pulled when.

---

## 10. Repository layout

```
ciai-financial-dashboard/
├── app.py                     # Streamlit entry (3 tabs)
├── README.md
├── WRITEUP.md
├── requirements.txt
├── .env.example               # provider keys; never commit real keys
├── src/
│   ├── ingest/
│   │   ├── edgar.py           # CIK resolve, companyfacts, filing download (cached)
│   │   ├── facts.py           # XBRL JSON -> list[FinancialFact]
│   │   └── narrative.py       # filing HTML -> MD&A/Risk chunks -> NarrativeChunk
│   ├── store/
│   │   ├── fact_store.py      # DataFrame/SQLite over FinancialFact (+ conflict detection)
│   │   └── vector_store.py    # FAISS over NarrativeChunk
│   ├── metrics.py             # deterministic ComputedMetric calculators
│   ├── agent/
│   │   ├── graph.py           # LangGraph state machine
│   │   ├── nodes.py           # classify/rewrite/lookup/retrieve/compute/synthesize/verify/refuse
│   │   └── state.py
│   ├── llm.py                 # provider abstraction
│   └── embeddings.py
├── eval/
│   ├── questions.yaml
│   ├── run_eval.py
│   └── results.md
└── data/                      # cached SEC responses + FAISS index (gitignore large blobs)
```

---

## 11. Phased build plan (time-boxed for a ~1-day sprint)

Ship a working happy path FAST, then spend the bulk of time on the differentiators (accuracy, evaluation, messy-data, writeup). **Each phase ends with a Sarthak review gate.**

| Phase | What | Priority | Rough box |
|---|---|---|---|
| 0 | Repo skeleton, env, deps, provider abstraction | Must | 30 min |
| 1 | `edgar.py` + `facts.py`: CIK resolve, pull companyfacts, build `FinancialFact`s, cache to disk | Must | 2 hr |
| 2 | `metrics.py`: revenue, margins, YoY, CAGR, debt-to-equity — deterministic, with inputs | Must | 1.5 hr |
| 3 | Minimal Streamlit **Compare** tab over real numbers (proves the data is right early) | Must | 1 hr |
| 4 | `narrative.py` + FAISS: download 12 filings, extract MD&A/Risk, chunk, embed | Must | 2 hr |
| 5 | LangGraph agent: route → rewrite → lookup/retrieve → compute → synthesize → **verify** → refuse | Must | 3 hr |
| 6 | **Ask** tab wired to the agent with citation expanders | Must | 1 hr |
| 7 | Evaluation set + runner + hallucination rate + **Evaluation** tab | Must | 2 hr |
| 8 | Messy-data: restatement surfacing + unanswerable refusal (verify these actually fire) | High | 1.5 hr |
| 9 | WRITEUP.md + README + screenshots + final accuracy hand-check | Must | 1.5 hr |
| 10 | Stretch: Langfuse tracing, more derived metrics, query decomposition polish | Stretch | if time |

If time runs short, the cut order is: stretch (10) → extra metrics → polish. **Never cut: accuracy hand-check, evaluation, refusal/restatement demo, writeup.** A smaller verified system beats a bigger unverified one — the brief says so directly.

---

## 12. Critical AI-review protocol (this is graded — bank the evidence as you go)

The brief's writeup asks: "name one specific place where you overrode or corrected what the AI suggested" and "where did you fight the framework or drop to a raw API call." **Keep a running `notes/ai_review.md` while building** so the writeup is authentic, not retrofitted. High-probability override points to watch for and document when they happen:

- **XBRL concept tags:** AI will confidently use `Revenues` for everyone; verify per-company tags against the live facts JSON (the real example to write up).
- **Unit scaling:** AI may treat XBRL values as thousands. They're raw dollars. Catch any double-scaling.
- **Fake API fields:** AI invents `companyfacts` JSON keys. Validate against a live response.
- **Verify node turning into a rubber stamp:** insist on deterministic numeric reconciliation, not an LLM "looks fine."
- **Over-building:** AI will want to add memory, multi-agent debate, 12 chart types. Prune to the brief.
- **Citation hallucination:** confirm the synthesizer cites only chunks/facts actually passed to it.
- **Framework friction (drop-to-raw candidates):** LangChain retrievers are wrong for structured number lookup — use a plain DataFrame query for facts and reserve vector retrieval for narrative. That's a legitimate, explainable "dropped to raw" decision.

---

## 13. WRITEUP.md — pre-seeded outline (fill with real numbers at the end)

Keep to ~1 page. Address each brief question directly:

1. **Architecture & files considered** — the two-rail design (deterministic XBRL numbers vs. RAG narrative) and why; the 12 narrative filings + full XBRL history.
2. **Hallucination rate & exec-trust** — state the real number from eval. Would you put it in front of an exec? Honest answer + the *first thing you'd fix* (likely: tighten concept-tag matching / expand the eval set).
3. **Most interesting insight** — e.g., the margin/revenue divergence between the companies, with how confident you are and why (it's confident because it's deterministic from XBRL).
4. **One failure you found and diagnosed** — use a real one from `ai_review.md` (the concept-tag mismatch or a unit slip is ideal).
5. **How you used AI + one override** — your real workflow with Sonnet, and the specific correction.
6. **Where the framework helped / where you fought it** — LangGraph helped for the verify/refuse loop; you dropped to raw DataFrame lookups for numbers because forcing them through a vector retriever was wrong.

---

## 14. README.md — outline

How to run (`pip install -r requirements.txt`, set keys in `.env`, `streamlit run app.py`); design choices and why (point to WRITEUP); document sources (exact EDGAR filings + accession numbers + retrieval date); how to run the eval (`python eval/run_eval.py`).

---

## 15. Pre-submission checklist

- [ ] A few numbers hand-verified against the actual filings (open the 10-K, find the figure, match it).
- [ ] At least one unanswerable question demonstrably refused (screenshot).
- [ ] At least one restated/conflicting figure surfaced with both sources (screenshot).
- [ ] Eval results present with an honest hallucination rate + interpretation.
- [ ] Every on-screen number traces to a source via the expander.
- [ ] No real API keys committed; `.env.example` only.
- [ ] WRITEUP.md answers all six questions; README runs clean from scratch.
- [ ] Repo zipped or Git link ready; email to careers@customerinsights.ai before EOD Fri Jun 5.
