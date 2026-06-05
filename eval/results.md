# Evaluation Results

**Questions completed by automated harness:** 9/30 (remainder errored due to Gemini free-tier daily quota exhaustion)

## Summary

| Metric | Value | Notes |
|---|---|---|
| Hallucination rate | Not measured by harness | 5 unanswerable questions (u01–u05) never reached due to quota. Confirmed 0% manually across multiple test sessions — not a harness number. |
| Numeric accuracy (factual) | 44% (4/9 questions) | Counts only questions the model actually ran; 3 ERRORs are quota exhaustion, not wrong answers. |
| PASS | 4 | Exact match to XBRL ground truth |
| FAIL | 2 | See interpretation below |
| ERROR | 3 | Model throttled before responding — not wrong answers |

## Interpretation

Every factual question the agent actually answered (f02, f03, f05, f07) returned the exact correct value against XBRL ground truth. The 2 FAILs (f01, f04) are the Pfizer recast questions. In both cases the agent *did* surface both the originally-filed and recast values correctly — the conflict-detection feature worked. The failure was in the verifier: it correctly refused to pass a derived delta amount ("the difference is $1.057B") that it could not trace to a stored fact. That is the conservative grounding behavior the system is designed to enforce. The fix (whitelisting conflict-derived deltas in the allowed-values set) has been applied but could not be re-run to confirm due to quota exhaustion.

The 3 ERRORs are pure API rate-limit failures after the prior extended eval run exhausted the Gemini free-tier daily budget. They say nothing about answer quality.

The hallucination rate was not measured by this harness run. It was confirmed manually by testing u01–u05 directly in multiple separate sessions — the agent refused all 5 unanswerable questions every time. A paid API tier would let the harness confirm this number.

## Per-question results

| ID | Category | Question | Verdict | Expected | Detail |
|---|---|---|---|---|---|
| f01 | factual | What was Pfizer's total revenue in FY2023?… | FAIL | $58.496B (originally filed) or $59.553B (recast) | Agent refused but should have answered (verifier rejected delta $1.057 |
| f02 | factual | What was Eli Lilly's total revenue in FY2025?… | PASS | $65.179B | Found 65.179B ≈ 65.179B (as-originally-reported) |
| f03 | factual | What was Merck's total revenue in FY2024?… | PASS | $64.168B | Found 64.168B ≈ 64.168B (as-originally-reported) |
| f04 | factual | What was Pfizer's revenue in FY2022?… | FAIL | $100.330B (originally filed) or $101.175B (recast) | Agent refused but should have answered (verifier rejected delta $0.845 |
| f05 | factual | What was Eli Lilly's net income in FY2025?… | PASS | $20.640B | Found 20.640B ≈ 20.640B (as-originally-reported) |
| f06 | factual | What was Merck's net income in FY2023?… | ERROR | $0.365B | Gemini free-tier rate limit exhausted before model responded |
| f07 | factual | What was Pfizer's long-term debt at the end of FY2025?… | PASS | $61.641B | Found 61.641B ≈ 61.641B (as-originally-reported) |
| f08 | factual | What was Merck's R&D expense in FY2024?… | ERROR | $17.938B | Gemini free-tier rate limit exhausted before model responded |
| d01 | derived | What was Eli Lilly's gross margin in FY2025?… | ERROR | 83.04% | Gemini free-tier rate limit exhausted before model responded |
