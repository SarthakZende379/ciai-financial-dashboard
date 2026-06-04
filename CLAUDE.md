# CLAUDE.md — Project Operating Rules

**Project:** Comparative Financial Analysis Dashboard over SEC filings (CustomerInsights.AI AI Engineer Intern take-home).
**Owner:** Sarthak Zende. **Deadline:** EOD Friday, June 5.
**Full spec:** `BUILD_PLAN.md` in this repo. Read it before Phase 1, and re-read the relevant section at the start of each phase. This file is the always-on summary; `BUILD_PLAN.md` is the detail.

You are pairing with Sarthak. He owns every line and must be able to explain it. Move fast on the happy path, then spend the real effort on accuracy, evaluation, and messy-data handling. **Do not over-build** — a small, verified system beats a large one we can't reason about. When unsure, cut scope and deepen quality.

---

## The one non-negotiable: numbers and narrative travel on two separate rails

1. **Numbers rail (deterministic, NO LLM in the path).** Financial figures come only from SEC's XBRL company-facts API (`https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`). All derived metrics (margins, YoY, CAGR, debt-to-equity) are computed in plain Python from those facts. **The LLM never produces, transcribes, or estimates a number — it only reasons over numbers we hand it.**
2. **Narrative rail (RAG).** Download ~12 actual filings (4 per company: 2 latest 10-Ks + 2 latest 10-Qs), parse MD&A and Risk Factors, chunk, embed into FAISS. RAG is used only for qualitative questions and quant-to-narrative linkage.

If you ever find yourself prompting an LLM to read a number off a PDF/HTML table, STOP and flag it. The only allowed exception is an explicitly-labeled "LLM-extracted, unverified" fallback when a concept is genuinely absent from XBRL.

---

## Runtime config (the app's own LLM calls)

- Provider: **Gemini free tier**. LLM = `gemini-2.0-flash`; embeddings = `text-embedding-004`. Read the key from `GEMINI_API_KEY` in `.env`.
- Put the provider behind a thin `src/llm.py` / `src/embeddings.py` interface so it can be swapped with one env var.
- Never hardcode or commit keys. Maintain `.env.example` with placeholder names only.
- Do NOT use Anthropic/Claude as the app's runtime model (separate billing). Claude Code is the builder; Gemini is the app's engine.

---

## Coding conventions

- Python 3.11. Pydantic v2 for all data models.
- **Provenance is mandatory.** Every `FinancialFact` carries company, concept, fiscal period, value, unit, form, accession, source_url. Every `ComputedMetric` carries its formula and the exact `inputs` (list of facts) used. If a number on screen can't trace back to a fact or a metric's inputs, it must not be shown.
- Cache every SEC API/document response to disk under `data/` so we don't re-hit the network.
- Send a descriptive `User-Agent` header on every SEC request or you'll get 403s.
- Keep functions small and documented. Sarthak must be able to explain any of them.
- Repo layout and data models are specified in `BUILD_PLAN.md` §5 and §10 — follow them.

---

## Guardrails — things you (the AI) tend to get wrong here. Self-flag these.

- **XBRL concept tags differ per company** (e.g. `Revenues` vs `RevenueFromContractWithCustomerExcludingAssessedTax`). Verify the tag against each company's own facts JSON before using it in a cross-company comparison. Never assume one tag fits all.
- **XBRL values are raw dollars**, not thousands/millions. Do not double-scale. Display in $M/$B with a clear label.
- **Do not invent API JSON field names.** Before writing any parser, fetch one live `companyfacts` response and one `company_tickers.json` response and show Sarthak the actual shape.
- **Resolve CIKs from `https://www.sec.gov/files/company_tickers.json` at runtime** — never trust a CIK from memory.
- **The `verify` node must do deterministic numeric reconciliation** (match every number in the draft answer to a retrieved fact/metric, re-run computed metrics), not an LLM "looks good." That distinction is the whole point.
- **Don't let the synthesizer cite sources it wasn't given.** It may cite only the facts/chunks passed into its context.
- **Resist scope creep** (multi-agent debate, memory, 12 chart types). Match the brief, no more.

---

## Phase priorities (detail in BUILD_PLAN.md §11)

Must-have, in order: (0) skeleton + provider abstraction → (1) EDGAR ingest + FinancialFacts → (2) deterministic metrics → (3) Compare tab over real numbers → (4) narrative ingest + FAISS → (5) LangGraph agent w/ verify+refuse → (6) Ask tab with citation expanders → (7) eval set + hallucination rate + Eval tab → (8) messy-data (restatement surfacing + unanswerable refusal) → (9) WRITEUP + README + accuracy hand-check.

If time runs short, cut in this order: stretch features (Langfuse tracing, extra metrics, query-decomposition polish) first. **Never cut:** accuracy hand-check, evaluation, the refusal + restatement demo, the writeup.

---

## Working protocol with Sarthak

- **Pause at each phase gate.** When you finish a phase, summarize what you built, what you'd verify, and what you're unsure about — then wait for Sarthak's go-ahead before the next phase.
- **Keep a running `notes/ai_review.md`.** Whenever Sarthak corrects/overrides you, or you flag a likely mistake, log it (what, why, the fix). This feeds the WRITEUP question "name one specific place where you overrode the AI." Don't retrofit it later.
- Surface tradeoffs explicitly rather than silently choosing. If two approaches exist, say which you'd pick and why in one or two lines.
- Tell Sarthak when you think this file or `BUILD_PLAN.md` is wrong. The plan is a strong prior, not gospel.

## Definition of done

Working Streamlit app (Ask / Compare / Evaluation tabs); every on-screen number traceable to source; at least one unanswerable question demonstrably refused and one restated figure surfaced with both sources; honest eval results incl. hallucination rate; `README.md`, `WRITEUP.md`, `.env.example`; no committed keys. Full checklist in `BUILD_PLAN.md` §15.
