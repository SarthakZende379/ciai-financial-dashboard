# Comparative Financial Analysis Dashboard
**Sarthak Zende · CustomerInsights.AI AI Engineer Intern Take-Home**

---

## How to run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Add your GEMINI_API_KEY to .env (required for embeddings and LLM generation)

streamlit run app.py
# Opens at http://localhost:8501
```

**To run the evaluation:**
```bash
python eval/run_eval.py          # full 30-question run (~12 min on Gemini free tier)
python eval/run_eval.py --dry-run  # preview questions without API calls
```

**API keys needed:**

| Key | Where to get | Used for |
|---|---|---|
| `GEMINI_API_KEY` | **Required** — [aistudio.google.com](https://aistudio.google.com) | Embeddings (always) + LLM generation |
| `GROQ_API_KEY` | Optional fallback — [console.groq.com](https://console.groq.com) | LLM generation when Gemini quota is exhausted |

The free Gemini tier has strict daily limits (~15 RPM, limited RPD). If you hit quota, set `LLM_PROVIDER=groq` in `.env` and add a `GROQ_API_KEY`. The Compare tab and all XBRL number-crunching work with no API key at all — only the Ask tab needs the LLM.

---

## Design choices and why

### The core bet: numbers and narrative on separate rails

The dominant failure mode in financial Q&A is an LLM misreading a number from a PDF table and confidently reporting it. This system eliminates that failure mode by construction.

**Numbers rail (fully deterministic).**
All financial figures come from SEC's XBRL `company-facts` API — one JSON per company, machine-tagged, exact, with accession numbers attached. Derived metrics (gross/net margin, R&D margin, debt-to-equity, YoY growth, CAGR) are computed in plain Python from those facts. The LLM never touches a number on the way in or out. Every figure on screen traces back to a `FinancialFact` object with company, concept, period, value, unit, form, accession number, and SEC filing URL. If a number can't trace back, it's not shown.

**Narrative rail (RAG only for qualitative).**
Twelve actual 10-K and 10-Q filings were downloaded, parsed for MD&A and Risk Factors sections, chunked (~500 words), embedded with Gemini `models/gemini-embedding-001`, and stored in a local FAISS index. This rail is used only for qualitative questions ("why did Pfizer revenue fall?") and quant-to-narrative linkage. It never produces numbers.

**Why this division matters:** it makes the number path auditable. The verify node re-extracts every dollar figure from the LLM's draft answer and checks each one against the retrieved fact store within 2% tolerance. If a figure doesn't match, the answer is retried or refused — the LLM cannot hallucinate a number that wasn't in the context it was handed.

### LangGraph agent graph

```
classify → [refuse | lookup_facts]
lookup_facts → compute_metrics → retrieve_narrative → synthesize
synthesize → verify → [final_answer | synthesize (retry) | refuse]
```

- **classify**: one structured LLM call — determines question type, companies, fiscal years, and whether it's unanswerable before any data is touched.
- **lookup_facts / compute_metrics**: deterministic Python, no LLM. Also calls `get_conflicts()` per fact — if the same (concept, period) has different values in different filings (a recast), both values are passed to synthesize as a mandatory disclosure.
- **synthesize**: LLM writes the answer using only the facts/metrics/chunks it was handed. Cannot introduce external numbers.
- **verify**: deterministic dollar-amount reconciliation runs first; LLM grounding check runs second only if deterministic check passes.
- **refuse**: unanswerable questions (FY2026+ forecasts, stock prices, CEO pay, out-of-scope companies) hit this node directly after classify. Verify failures also route here after retries.

### Why I dropped to raw DataFrame for number lookup

LangChain vector retrievers do fuzzy semantic search — wrong for structured financial facts where you need an exact match on (company, label, year). The `fact_store.py` is a plain pandas DataFrame with deterministic key queries: `get_latest(company, label, year)` and `get_series(company, label)`. The FAISS vector store is used only for MD&A narrative, where semantic search is appropriate. This is an explicit "drop to raw" decision and it's the right one.

---

## Document sources

All data from the SEC EDGAR public API. No HTML table scraping, no LLM extraction from PDFs.

**XBRL facts** (the numbers rail):
Fetched from `https://data.sec.gov/api/xbrl/companyfacts/CIK.json` — one call per company, covers the full history of all tagged concepts. Cached to `data/cache/`. Retrieved 2026-06-04.

- LLY CIK: `0000059478`
- MRK CIK: `0000310158`
- PFE CIK: `0000078003`

**Narrative filings** (12 documents, 4 per company):

All filings are public SEC EDGAR documents. Direct links below.

| Company | Form | Accession | Period end | EDGAR link |
|---|---|---|---|---|
| Eli Lilly | 10-K | 0000059478-26-000013 | 2025-12-31 | https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000059478&type=10-K&dateb=&owner=include&count=10 |
| Eli Lilly | 10-K | 0000059478-25-000067 | 2024-12-31 | https://www.sec.gov/Archives/edgar/data/59478/000005947825000067/ |
| Eli Lilly | 10-Q | 0000059478-25-000254 | 2025-09-30 | https://www.sec.gov/Archives/edgar/data/59478/000005947825000254/ |
| Eli Lilly | 10-Q | 0000059478-26-000045 | 2026-03-31 | https://www.sec.gov/Archives/edgar/data/59478/000005947826000045/ |
| Merck | 10-K | 0001628280-25-007732 | 2024-12-31 | https://www.sec.gov/Archives/edgar/data/310158/000162828025007732/ |
| Merck | 10-K | 0000310158-26-000063 | 2025-12-31 | https://www.sec.gov/Archives/edgar/data/310158/000031015826000063/ |
| Merck | 10-Q | 0000310158-25-000059 | 2025-09-30 | https://www.sec.gov/Archives/edgar/data/310158/000031015825000059/ |
| Merck | 10-Q | 0001628280-26-029802 | 2026-03-31 | https://www.sec.gov/Archives/edgar/data/310158/000162828026029802/ |
| Pfizer | 10-K | 0000078003-25-000054 | 2024-12-31 | https://www.sec.gov/Archives/edgar/data/78003/000007800325000054/ |
| Pfizer | 10-K | 0000078003-26-000026 | 2025-12-31 | https://www.sec.gov/Archives/edgar/data/78003/000007800326000026/ |
| Pfizer | 10-Q | 0000078003-25-000150 | 2025-09-30 | https://www.sec.gov/Archives/edgar/data/78003/000007800325000150/ |
| Pfizer | 10-Q | 0000078003-26-000054 | 2026-03-31 | https://www.sec.gov/Archives/edgar/data/78003/000007800326000054/ |

Filings cached to `data/filings/`. FAISS index at `data/faiss/`. 421 narrative chunks total.

**Hand-verified against actual 10-K text** (PFE FY2025 10-K, accn=0000078003-26-000026):

| Metric | XBRL value | 10-K text | Result |
|---|---|---|---|
| Revenue FY2025 | $62,579M | "Total revenues $ 62,579" | Exact match |
| Long-term debt FY2025 | $61,641M | "Long-term debt 61,641" | Exact match |
| Stockholders' equity FY2025 | $86,476M | "Total Pfizer Inc. shareholders' equity 86,476" | Exact match |

---

## Evaluation results

**30-question labeled eval set** covering: factual lookup (8), derived metrics (6), comparison (5), quant-to-narrative (3), unanswerable/hallucination (5), conflict/restatement (3).

Ground-truth policy: expected values are the *as-originally-reported* figure (earliest-filed value from raw XBRL), not the pipeline's `get_latest()` output. Using pipeline output as ground truth would make the eval circular — this matters because some figures are recast in later filings (see PFE FY2023 revenue below).

**9 of 30 questions completed.** The Gemini free-tier daily quota was exhausted mid-run; all subsequent attempts including a targeted re-run hit the same daily limit. Full results are in `eval/results.json` and `eval/results.md`.

| ID | Question | Verdict | Detail |
|---|---|---|---|
| f01 | PFE FY2023 revenue | ❌ FAIL | Agent surfaced both values correctly; verifier blocked the derived delta "$1.057B" (fix applied, unconfirmed by re-run) |
| f02 | LLY FY2025 revenue | ✅ PASS | $65.179B — exact XBRL match |
| f03 | MRK FY2024 revenue | ✅ PASS | $64.168B — exact XBRL match |
| f04 | PFE FY2022 revenue | ❌ FAIL | Same verifier delta issue as f01 |
| f05 | LLY FY2025 net income | ✅ PASS | $20.640B — exact XBRL match |
| f06 | MRK FY2023 net income | 💥 ERROR | Gemini daily quota exhausted |
| f07 | PFE FY2025 long-term debt | ✅ PASS | $61.641B — exact XBRL match |
| f08 | MRK FY2024 R&D expense | 💥 ERROR | Gemini daily quota exhausted |
| d01 | LLY FY2025 gross margin | 💥 ERROR | Gemini daily quota exhausted |

**Hallucination rate:** The 5 unanswerable questions (u01–u05) never reached the harness due to quota. They were confirmed by manual testing in multiple sessions — the agent refused every time. This is a manually-confirmed 0%, not a harness-measured number. A paid API tier would close that gap.

**The 2 FAILs are a story about verifier rigor, not wrong answers.** In both cases the agent correctly surfaced the conflict — it showed the originally-filed value and the recast value side by side, which is the intended behavior. The verifier then rejected "the difference is $1.057B" because that derived delta wasn't in the set of stored fact values. The verifier did its job: it refused to pass an untraced number. The fix whitelists conflict-derived delta amounts; it was applied but could not be confirmed by re-run.

**What was not completed:** full 30-question run (API quota); quant-to-narrative and comparison categories untested by harness; derived metrics accuracy unconfirmed beyond manual spot-checks.

---

## Repository layout

```
ciai-financial-dashboard/
├── app.py                  # Streamlit entry — Compare / Ask / Evaluation tabs
├── WRITEUP.md              # Design decisions, eval interpretation, AI usage
├── README.md               # This file
├── requirements.txt
├── .env.example            # Key names only; never commit real .env
├── eval/
│   ├── questions.yaml      # 30 labeled questions with ground-truth sourcing notes
│   ├── run_eval.py         # Runner: rate-limit-aware, partial save, --patch flag
│   ├── results.json        # Per-question results (auto-generated, updated live)
│   └── results.md          # Markdown summary (auto-generated)
├── notes/
│   ├── ai_review.md        # Every AI correction and override, dated
│   └── screenshots/        # refusal_demo.png, restatement_demo.png
├── src/
│   ├── llm.py              # Provider abstraction (gemini / groq)
│   ├── embeddings.py       # Always Gemini (FAISS index built with Gemini embeddings)
│   ├── models.py           # Pydantic v2: FinancialFact, ComputedMetric, NarrativeChunk
│   ├── metrics.py          # Deterministic metrics — no LLM
│   ├── ingest/
│   │   ├── edgar.py        # CIK resolve, XBRL fetch, disk cache
│   │   ├── facts.py        # Concept extraction, synonym resolution, conflict detection
│   │   └── narrative.py    # Filing download, MD&A/Risk extraction, chunking
│   ├── store/
│   │   ├── fact_store.py   # pandas DataFrame store; get_latest, get_series, get_conflicts
│   │   └── vector_store.py # FAISS wrapper
│   └── agent/
│       ├── state.py        # LangGraph AgentState
│       ├── nodes.py        # All 8 nodes
│       └── graph.py        # Graph wiring
└── data/
    ├── cache/              # XBRL JSON (3 companies)
    ├── filings/            # 12 cached 10-K/10-Q HTML files
    └── faiss/              # index.faiss + chunks.pkl
```

---

## Known limitations

**Data coverage:** LLY, MRK, PFE only, through filings as of 2026-06-04. No other companies.

**Conflict characterization:** The system detects value differences between filings automatically (same concept, same period, different values across accessions) but cannot automatically determine *why* — whether it's an error correction, a restatement, or a discontinued-operations recast requires reading the filing text. The UI surfaces both values with a disclaimer rather than guessing.

**Unanswerable scope:** CEO compensation (proxy statements not loaded), current stock prices, analyst estimates, and FY2026+ projections are all refused.

**API dependency:** The Ask tab requires a Gemini or Groq API key. The Compare tab and all XBRL-derived numbers work entirely offline from the cached data.
