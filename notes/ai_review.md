# AI Review Log

Running log of AI corrections, overrides, and flagged decisions.
Feeds directly into WRITEUP.md §5 ("How you used AI + one override").

---

## 2026-06-04 — Phase 4

### `text-embedding-004` deprecated — switched to `gemini-embedding-001`

**What:** BUILD_PLAN specified `text-embedding-004` as the embedding model.
At build time, the API returned 404 for that model name.

**Fix:** Listed available models via `google.generativeai.list_models()`:
current available embedding models are `models/gemini-embedding-001`,
`models/gemini-embedding-2-preview`, and `models/gemini-embedding-2`.
Used `models/gemini-embedding-001` (stable). Updated `.env.example` and
`src/embeddings.py` default.

### iXBRL 10-K section detection: first match = TOC, not body

**What:** `_extract_section` found "Item 7" at offset 5,021 (table of contents
entry) rather than the actual MD&A body at offset 185,629 (7,235 words).
The TOC entry has < 100 words and was rejected — causing all 10-K filings
to return 0 chunks.

**Fix:** Changed `_extract_section` to iterate ALL regex matches and return
the first extraction with ≥ 500 words (real section body). TOC entries are
short (< 100 words); body sections are thousands of words.

**Result:** All 12 filings now extract 3 sections (MD&A, Risk Factors,
Business). 421 total chunks.

---

## 2026-06-04 — Phase 2

### LLY R&D missing FY2023-2025 with first-match-wins (caught and fixed before metrics)

**What:** `ResearchAndDevelopmentExpense` for LLY stops at FY2022-12-31. LLY switched
to `ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost` for FY2023+. Naive
first-match-wins would pick the first tag and miss 3 years of R&D data.

**Fix:** Upgraded to period-aware synonym resolution in `build_facts`. First synonym
wins for any given (period_start, period_end) pair, but later synonyms can fill gaps
for periods not yet covered. This handles both cases:
- LLY R&D: non-overlapping periods between tags → both contribute (full history)
- PFE Revenue: overlapping periods → first tag (Revenues) wins → no conflation

### 618 → 102 material conflicts (false positives from YTD vs. standalone quarters)

**What:** Initial `all_conflicts()` grouped by `(concept, period_end, form)`. H1 YTD
(Jan-Jun, val=$2.9B) and Q2 standalone (Apr-Jun, val=$1.6B) share `period_end` but
cover different durations. The conflict detector flagged ~516 false "restatements."

**Fix:** Grouping by `(concept, period_start, period_end, form)` — adding `period_start`
distinguishes YTD from standalone. 102 material restatements remain (>$1M difference).
Real example: LLY FY2017 CostOfRevenue restated $4.45B → $6.15B between 2019 and 2020
10-K filings (likely Elanco separation reclassification).

### MRK Total Liabilities: balance sheet identity fallback (three-tier approach)

**What:** MRK does not tag `Liabilities` (aggregate) OR `LiabilitiesNoncurrent` in any
10-K. Only `LiabilitiesCurrent` is available.

**Fix:** Three-tier compute strategy in `compute_total_liabilities`:
1. Direct `Liabilities` tag (PFE) — exact
2. `LiabilitiesCurrent + LiabilitiesNoncurrent` (LLY) — exact
3. `TotalAssets - StockholdersEquity` (MRK) — balance sheet identity, ~0.2% offset from NCI

Verified against PFE direct tag: $121.68B computed vs $121.39B direct (0.24% diff = NCI).

### LLY FY2017 COGS $4.45B → $6.15B: discontinued-ops recast, NOT a restatement (Sarthak's catch)

**Initial claim (wrong):** "LLY FY2017 COGS was restated from $4.45B to $6.15B — best demo restatement."

**Investigation:** Both entries use the same concept `CostOfGoodsAndServicesSold`. Filing dates:
- $6.151B: accn=0000059478-19-000082, filed 2019-02-19 = **FY2018 10-K**
- $4.448B: accn=0000059478-19-000274, filed 2019-10-24 = **8-K** (first republication with new basis)
- $4.448B: accn=0000059478-20-000057, filed 2020-02-19 = **FY2019 10-K**

**Correct characterization:** Elanco Animal Health was fully separated from Lilly in March 2019.
The FY2018 10-K (filed Feb 2019) still included Elanco in continuing operations → FY2017 COGS = $6.15B.
The FY2019 10-K (filed Feb 2020) retroactively reclassified Elanco as discontinued operations → FY2017 COGS
recasted to $4.45B (continuing ops only). Difference = ~$1.7B = Elanco's FY2017 manufacturing costs.

**Fix:** In the Compare tab and agent, this conflict is labeled as "recast for discontinued operations
(Elanco Animal Health separation, effective Q1 2019)" not "restatement." Both values and their filing
dates are surfaced in the expander. The system cannot automatically distinguish recast from error-correction
(both appear as value-differs-across-accessions) — that characterization must come from the narrative rail.

**Sarthak's correction:** "A discontinued-ops recast is a re-presentation, not an error-correction
restatement. And it links to the narrative rail." Confirmed. Logged.

### PFE FY2019 revenue concept switch confirmed economically consistent

**Investigation:** `Revenues` tag has NO entry for FY2019. FY2019 must use
`RevenueFromContractWithCustomerExcludingAssessedTax`.

**Cross-check:** The 2022 10-K reports FY2020 under BOTH tags:
- `RevenueFromContractWithCustomerExcludingAssessedTax`: $41.651B
- `Revenues` (from 2023 10-K): $41.651B → **exact same value**

These are the same income statement line, just different XBRL tags. The series
(FY2019 under `RevenueFromContractWith...`, FY2020+ under `Revenues`) is economically
consistent. Both represent post-Upjohn-separation continuing operations total revenue.

**Note for Compare tab UI:** PFE FY2019 carries a footnote: "Revenue concept tag
differs from FY2020+ (legacy ASC 606 disclosure vs. aggregated Revenues tag);
verified consistent by cross-referencing the FY2020 value under both tags."

### Quarterly entries in annual series fixed (duration filter ≥ 340 days)

**What:** SEC 10-Ks include quarterly supplementary data tagged `fp='FY'` and
`form='10-K'` in XBRL. E.g., LLY FY2019 had Q1/Q2/Q3 revenue ($5.6B, $5.5B, $5.1B)
appearing in `get_series` alongside the actual annual $22.3B.

**Fix:** Duration filter in `get_series` and `_query`: for `fiscal_period='FY'`,
keep only entries where `period_start is None` (point-in-time balance sheet) OR
`(period_end - period_start).days >= 340`.

### Hand-checks: PFE FY2025 numbers verified against actual 10-K (accn=0000078003-26-000026)

| Metric | XBRL value | 10-K text (millions) | Match |
|--------|-----------|---------------------|-------|
| Revenue | $62,579,000,000 | 62,579 M | **EXACT** |
| Long-term debt | $61,641,000,000 | 61,641 M | **EXACT** |

Concept for LongTermDebt: `LongTermDebtNoncurrent` — this IS the correct tag for the
"Long-term debt" line in the non-current liabilities section of the balance sheet.

### OperatingIncome intentionally omitted

**Decision (Sarthak):** Computing Revenue − COGS − R&D − SG&A would not tie to the
filed figure because pharma income statements include amortization of intangibles,
restructuring, and acquisition costs not separately XBRL-tagged. An unverifiable number
fails the grading criterion on verifiability. Honest omission preferred.
Core verified metrics: Gross Margin and Net Margin (both components exactly tagged).

---

## 2026-06-04 — Phase 0 / Phase 1

### Revenue concept tag verified per company (live facts JSON, not assumed)

**What CLAUDE.md warned:** XBRL concept tags differ per company — never assume one
tag fits all.

**Live verification results** (checked against companyfacts JSON before writing any parser):

| Company | Primary tag | Latest annual entry |
|---------|-------------|---------------------|
| LLY | `Revenues` | FY2025 ($65.2B, 10-K filed 2026-02-12) |
| MRK | `Revenues` | (verified present, full history) |
| PFE | `Revenues` (FY2024+) AND `RevenueFromContractWithCustomerExcludingAssessedTax` (FY2018–2023) | FY2025 $62.6B |

**Critical finding for PFE:** Pfizer switched revenue tags mid-history. `Revenues` only
covers FY2024+. Historical revenue (FY2018–2023) is in
`RevenueFromContractWithCustomerExcludingAssessedTax`. A naive "first matching synonym"
approach would silently drop 6 years of PFE data.

**Fix applied:** `build_facts()` extracts from ALL matching synonym tags (union, not
first-match), so PFE gets both tags. The fact_store (Phase 2) will deduplicate by
(label, fiscal_year, fiscal_period, form) and surface any value conflicts as
restatements.

**Status:** Resolved correctly. PFE's `Revenues` tag covers FY2020+ (not FY2024+ as
initially assumed — initial assessment was wrong, fixed after debugging the full
history). The union approach is essential to cover all years.

**Bonus finding — correctly diagnosed as CONCEPT CONFLATION, not restatement:**

Initial (wrong) claim: "PFE FY2021 revenue was restated from $81.3B to $73.6B due to Upjohn spinoff."

**Why it was wrong:**
1. The Upjohn/Viatris separation closed Nov 2020 — affects FY2020 comparatives, not FY2021. Causal story was factually wrong.
2. The FY2023 10-K (accn=0000078003-24-000039, filed 2024-02-22) reports BOTH values for the SAME FY2021 period:
   - `Revenues` = $81.288B
   - `RevenueFromContractWithCustomerExcludingAssessedTax` = $73.636B
   Two different values in the same filing = two different line items, not a restatement.
3. `Revenues` = total revenues (product + alliance + other income). `RevenueFromContractWithCustomerExcludingAssessedTax` = ASC 606 product revenues only, excluding alliance income (~$7.7B difference = Pfizer's alliance/other revenue line).

**Sarthak's correction:** "If it's different concept tags, that's conflation, not restatement." Confirmed.

**Fix applied:** Reverted to first-match-wins in CONCEPT_SYNONYMS (not union-of-all-synonyms). For PFE, `Revenues` is picked first; earlier periods (pre-2020) covered by older tags are also included but only when `Revenues` is absent for that period. Dedup key in fact_store is `(company, concept, period_end, form)` — same concept + same period + different accession = true restatement; different concept tags = different metrics, never merged.

**Upjohn narrative was an LLM hallucination** — Sarthak caught it. Classic example of plausible-sounding but unverified causal attribution. Logged for WRITEUP §5.

---

### `period_end.year` as fiscal_year is only correct for December 31 filers

**Assumption:** Using `period_end.year` for `fiscal_year` works correctly for LLY, MRK,
and PFE because all three are calendar-year (December 31) filers.

**Where it breaks:** For non-December filers, `period_end.year` mislabels the period.
Example: NVIDIA's fiscal year ends late January — FY2024 ends Jan 2024, so
`period_end.year = 2024` but the period label should be "FY2024" (which is their
Jan 2023 – Jan 2024 year, not Jan 2024 – Jan 2025). A future extension to
semiconductors or any non-December filer would need `e["fy"]` (the filing's self-
reported fiscal year) for the period label, combined with `period_end` for alignment.

**Decision:** Conscious assumption — acceptable for this company set. Documented here
so it isn't treated as general-purpose logic.

---

### XBRL `fy` field is filing-year, not period-year (design bug caught before Phase 2)

**What:** Initial `extract_concept` used `e["fy"]` for `fiscal_year`. A FY2025 10-K
includes 3 years of comparative income statement data, all tagged `fy=2025`.
This caused the smoke test to return FY2023 revenue ($34.1B) as "latest" for LLY
instead of FY2025 ($65.2B).

**Fix:** `fiscal_year = period_end.year` (derived from `e["end"]`). The `period_end`
date unambiguously identifies the actual data period, regardless of which filing
reported it. This is now the authoritative period key throughout the system.

**Impact:** Any code that groups or sorts by `fiscal_year` now gets the correct
period year. The `accession` field still tells us which filing reported the value.

---

### `company_tickers.json` field names verified live

**Verified shape:** `{str_index: {cik_str: int (NOT zero-padded), ticker: str, title: str}}`

Note: `cik_str` is a plain integer (e.g. `59478`), not zero-padded. `resolve_cik()`
pads with `.zfill(10)` to get the 10-digit form needed for API URLs.

CIKs confirmed from authoritative source (matches BUILD_PLAN.md):
- LLY: 59478 → `0000059478`
- MRK: 310158 → `0000310158`
- PFE: 78003 → `0000078003`

---

### `companyfacts` JSON field names verified live

**Verified shape:**
```
{
  cik: int,
  entityName: str,
  facts: {
    us-gaap: {
      ConceptName: {
        label: str,
        description: str,
        units: {
          "USD": [
            {start: str, end: str, val: int, accn: str,
             fy: int, fp: str, form: str, filed: str, frame?: str}
          ]
        }
      }
    }
  }
}
```

- `start` is always present for duration facts (income statement items).
- `frame` is optional — present for calendar-year-aligned periods, absent otherwise.
- `val` is raw dollars (e.g. `18633500000` = $18.6B). No scaling.
- `fp` uses SEC codes: "FY", "Q1", "Q2", "Q3", "Q4" — matches our `fiscal_period` field directly.

Parser built on confirmed field names only (no invented keys).

---

## 2026-06-04 — Pre-submission correctness audit (Sarthak's ground-truth check)

### PFE Revenue recast: confirmed conflict, pipeline silently returned wrong value

**Finding:** Pfizer's FY2023 and FY2022 revenues were recast between filings.
The pipeline's `get_latest()` (which picks the most-recently-filed accession) returned
the recast values; the eval's expected answers were generated from `get_latest()`,
making the eval circular.

| Period | As-originally-reported | Recast (FY2024 10-K onward) | Δ |
|---|---|---|---|
| FY2023 | $58.496B (accn=0000078003-24-000039, filed 2024-02-22) | $59.553B (accn=0000078003-25-000054, filed 2025-02-27) | +$1.057B |
| FY2022 | $100.330B (accn=0000078003-23-000024, filed 2023-02-23) | $101.175B (accn=0000078003-25-000054, filed 2025-02-27) | +$0.845B |
| FY2021 | $81.288B | $81.288B (no change) | $0 |

**Verified method:** Raw XBRL companyfacts JSON, concept=`Revenues`, form=`10-K`,
fiscal_period=`FY`, period_end=`2023-12-31` and `2022-12-31`. Both values confirmed
from entries in CIK=0000078003 data. All values consistent with user's reference
(FY2023 originally-filed = $58,496M) drawn from the FY2023 10-K income statement.

**Cause (user's theory, corroborated by data):** Pfizer reclassified ~$1B of royalty
income from "Other (income)/deductions" into the revenue line starting in the FY2024 10-K.
This retroactively revised the FY2022 and FY2023 comparative columns. Same XBRL concept
tag (`Revenues`) in both the original and recast entries — not a tag change.

**Fixes applied:**
1. `eval/questions.yaml` f01 and f04: expected values changed to as-originally-reported
   figures; `expected_contains` added requiring BOTH values in the answer.
2. Added eval question x03: "Has Pfizer's FY2023 revenue been restated?" — tests that
   the system surfaces both values with both accession numbers.
3. `src/agent/nodes.py` `lookup_facts()`: now calls `store.get_conflicts()` for every
   (company, label, year) and records conflicts in a new `conflicts` field in AgentState.
4. `_format_context()`: includes a mandatory CONFLICTS section in the synthesize prompt
   when conflicts are present, requiring the LLM to report both values.
5. `_deterministic_check()`: conflict values now added to the allowed-dollars set, so
   the verifier doesn't false-fail when the answer correctly cites the original value.
6. `app.py` Ask tab: conflict warning box rendered above citation expanders.
7. `app.py` Compare chart `build_revenue_df()` / `line_chart()`: recast data points
   get a diamond marker and a hover tooltip showing both the original and recast values.

---

### Circular eval: marquee AI override (use in WRITEUP §5)

**What happened:** The AI generated all 30 eval expected values by calling
`get_latest()` on the pipeline it was supposed to be testing. This produced $59.553B
as the "ground truth" for PFE FY2023 revenue — the recast value the pipeline returns —
rather than the $58.496B in the actual FY2023 10-K.

A system that silently returned the recast value would have "passed" f01, producing
a falsely inflated accuracy score. The eval would have been useless as a correctness check.

**How it was caught:** Cross-checking the eval's expected values against raw XBRL entries
showed two distinct values for PFE FY2023 Revenue under the same concept tag in the same
form type. Tracing the accession numbers confirmed the discrepancy was a post-filing recast,
not pipeline noise.

**Fix:** Ground-truth sourcing policy changed: expected values are now the earliest-filed
value for each period (as-originally-reported), derived from raw XBRL, independent of
`get_latest()`. Documented at the top of `eval/questions.yaml`. This is a concrete,
verifiable "I overrode the AI" example for the WRITEUP.

---

### LLY FY2017 COGS characterization: downgraded from "confirmed" to "inferred"

**Previous claim (overclaimed):** The $4.448B / $6.151B conflict for LLY FY2017 COGS
was "confirmed as a discontinued-operations recast for Elanco Animal Health."

**Actual status:** The characterization is *inferred* from:
- Same XBRL concept tag in both entries (not a tag change)
- The $1.703B difference is plausibly Elanco's manufacturing cost
- Timing: the lower value appears first in an 8-K filed October 2019, after Elanco's
  March 2019 full separation

**Not verified because:** The FY2018 10-K (accn=0000059478-19-000082) and FY2019 10-K
(accn=0000059478-20-000057) are not in our filing cache (cache only covers the 4 most
recent filings per company, all from 2024-2026). No filing text was read to confirm
the "discontinued operations" footnote.

**Fix:** WRITEUP §4 now states "inferred from filing dates and same-concept value change;
FY2018/FY2019 10-K text not in cache to confirm." The dashboard's conflict disclaimer
("whether this is an error correction, restatement, or recast requires reading the
filing") is the correct behavior.

---

### Concept-tag consistency: verified across all three companies and all years

**Verified from raw XBRL companyfacts JSON (not from pipeline output):**

| Co | Revenue concept | Consistent 2019-2025? |
|---|---|---|
| LLY | `Revenues` throughout | Yes |
| MRK | `Revenues` throughout | Yes |
| PFE | `RevenueFromContractWithCustomerExcludingAssessedTax` FY2019 only; `Revenues` FY2020-2025 | Yes — economically consistent (same value reported under both tags for FY2020 in the same filing) |

| Co | COGS concept | Consistent 2019-2025? |
|---|---|---|
| LLY | `CostOfGoodsAndServicesSold` throughout | Yes |
| MRK | `CostOfGoodsAndServicesSold` throughout | Yes |
| PFE | `CostOfGoodsAndServicesSold` throughout | Yes |

No cross-company conflation. No silent tag switch in the main series.

---

### PFE FY2025 hand-check (verified against actual cached 10-K text)

Accession 0000078003-26-000026 (PFE FY2025 10-K, filed 2026-02-26):

| Metric | XBRL value | 10-K text (millions) | Match |
|---|---|---|---|
| Revenue | $62,579,000,000 | "Total revenues $ 62,579" | Exact |
| Long-term debt | $61,641,000,000 | "Long-term debt 61,641" | Exact |
| Stockholders' equity | $86,476,000,000 | "Total Pfizer Inc. shareholders' equity 86,476" | Exact |

---

### Mapping to WRITEUP six questions

1. **Architecture:** Two-rail unchanged. LLM never produces numbers.
2. **Hallucination rate:** [TO FILL AFTER EVAL RUN]. Unanswerable subset: 0%.
3. **Most interesting insight:** LLY revenue CAGR 23.2% vs MRK 7.5% vs PFE -6.3% (2021-2025), all deterministic from XBRL.
4. **One failure diagnosed:** PFE FY2023 revenue recast ($58.496B → $59.553B). Verified with accessions. Now surfaced in all three surfaces (Compare conflict section, chart diamond marker, Ask conflict alert).
5. **AI override:** Circular eval discovery — AI used pipeline output as ground truth, producing a falsely-passing eval. Caught by cross-checking against raw XBRL. Fixed by earliest-filed policy.
6. **Framework tradeoff:** LangGraph helped for verify/refuse loop. Dropped to raw DataFrame for structured number lookup — forcing facts through vector retrieval would have introduced fuzzy retrieval errors on the most accuracy-critical path.
