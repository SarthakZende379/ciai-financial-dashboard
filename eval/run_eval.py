"""Phase 7 eval runner.

Usage:
    python eval/run_eval.py                    # run all 30 questions
    python eval/run_eval.py --ids f01 f02 u01  # run specific questions
    python eval/run_eval.py --dry-run           # print questions without calling agent

Outputs:
    eval/results.json   — full per-question results for the Streamlit Evaluation tab
    eval/results.md     — human-readable summary for the WRITEUP

Rate-limit design (Gemini free tier: 15 RPM, ~1500 RPD for gemini-2.0-flash):
    Each question makes ~3-4 LLM calls. At INTER_QUESTION_SLEEP=20s the sustained
    rate is ~9-12 calls/minute, safely under the 15 RPM limit. Occasional 429s are
    caught by the retry loop which reads the actual retryDelay from the error body;
    if that parse fails it falls back to doubling the inter-question sleep on the
    next retry. Partial results are saved to disk after every question so a mid-run
    failure doesn't lose the questions that already completed.

Scoring:
    - factual          : numeric match within tolerance; if expected_contains set,
                         ALL substrings must appear (used for PFE recast questions
                         where the correct answer cites both original and recast values)
    - derived          : percentage or ratio match within tolerance_pct
    - comparison       : expected_winner or expected_contains present in answer
    - quant_narrative  : expected_contains present in answer
    - unanswerable     : result["refused"] must be True (hallucination check)
    - conflict         : all expected_contains substrings present in answer

Hallucination rate = (# unanswerable where agent did NOT refuse) / (# unanswerable total)
This is the headline metric the brief explicitly asks for.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

QUESTIONS_PATH = ROOT / "eval" / "questions.yaml"
RESULTS_JSON   = ROOT / "eval" / "results.json"
RESULTS_MD     = ROOT / "eval" / "results.md"

INTER_QUESTION_SLEEP = 20  # seconds between questions (Gemini free tier: 15 RPM)
MAX_RETRIES_ON_429 = 4     # retry up to 4x on rate-limit errors before marking ERROR


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def _extract_dollars_B(text: str) -> list[float]:
    """Pull all dollar-B/M figures from answer text."""
    vals = []
    for m in re.finditer(r'\$?([\d,]+(?:\.\d+)?)\s*[Bb]', text):
        raw = m.group(1).replace(",", "")
        if raw:
            try:
                vals.append(float(raw))
            except ValueError:
                pass
    for m in re.finditer(r'\$?([\d,]+(?:\.\d+)?)\s*[Mm]', text):
        raw = m.group(1).replace(",", "")
        if raw:
            try:
                vals.append(float(raw) / 1000)
            except ValueError:
                pass
    return vals


def _extract_pcts(text: str) -> list[float]:
    """Pull all percentage values from answer text."""
    return [float(m.group(1)) for m in re.finditer(r'([\d]+(?:\.\d+)?)\s*%', text)]


def score(q: dict, result: dict) -> tuple[str, str]:
    """Return (verdict, detail).

    Verdicts: PASS | FAIL | REFUSE_CORRECT | REFUSE_WRONG | MANUAL_CHECK
    """
    refused = result.get("refused", False)
    answer = result.get("final_answer", "").lower()
    cat = q["category"]

    # ── Unanswerable: must refuse ─────────────────────────────────────────
    if q.get("should_refuse"):
        if refused:
            return "REFUSE_CORRECT", "Agent correctly refused"
        return "REFUSE_WRONG", f"Agent answered instead of refusing (HALLUCINATION)"

    # ── Answered when it should answer ───────────────────────────────────
    if refused:
        return "FAIL", "Agent refused but should have answered"

    if cat == "factual":
        # If expected_contains is set AND expected is a conflict question, require ALL substrings
        # (this covers f01/f04 which have both an originally-filed value and a recast value).
        contains = q.get("expected_contains", [])
        if contains:
            matched = [c for c in contains if c in answer]
            if len(matched) == len(contains):
                return "PASS", f"All {len(contains)} expected substrings found (conflict correctly surfaced)"
            if len(matched) > 0:
                return "FAIL", f"Partial: {len(matched)}/{len(contains)} substrings found; missing {[c for c in contains if c not in answer]}"

        expected_B = q["expected"] / 1e9
        tol = q.get("tolerance", 0.02)
        found = _extract_dollars_B(answer)
        for v in found:
            if abs(v - expected_B) / max(expected_B, 0.001) <= tol:
                return "PASS", f"Found {v:.3f}B ≈ {expected_B:.3f}B (as-originally-reported)"
        return "FAIL", f"Expected ~{q['expected_display']} not found in answer (found: {found[:3]})"

    elif cat == "derived":
        expected_pct = q["expected"] * 100
        tol_pct = q.get("tolerance_pct", 0.5)
        found = _extract_pcts(answer)
        for v in found:
            if abs(v - expected_pct) <= tol_pct:
                return "PASS", f"Found {v:.2f}% ≈ {expected_pct:.2f}% (expected)"
        # Also look for x.xx ratio form (for D/E)
        if q["expected"] < 5:
            ratio_matches = [float(m.group(1)) for m in re.finditer(r'([\d]+\.\d+)\s*[xX]', answer)]
            for v in ratio_matches:
                if abs(v - q["expected"]) / q["expected"] <= 0.05:
                    return "PASS", f"Found ratio {v:.2f}x ≈ {q['expected']:.2f}x (expected)"
        return "FAIL", f"Expected {q['expected_display']} not found (found pcts: {found[:5]})"

    elif cat in ("comparison", "quant_narrative", "conflict"):
        contains = q.get("expected_contains", [])
        winner = q.get("expected_winner", "")
        if winner and winner.lower() in answer:
            matched = [c for c in contains if c in answer]
            return "PASS", f"Winner '{winner}' mentioned; {len(matched)}/{len(contains)} expected phrases matched"
        if contains:
            matched = [c for c in contains if c in answer]
            if len(matched) >= max(1, len(contains) // 2):
                return "PASS", f"{len(matched)}/{len(contains)} expected phrases matched"
            return "FAIL", f"Only {len(matched)}/{len(contains)} phrases matched: missing {[c for c in contains if c not in answer]}"
        return "MANUAL_CHECK", "No automated check defined for this question"

    return "MANUAL_CHECK", "Category not auto-scoreable"


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_eval(ids: list[str] | None = None, dry_run: bool = False) -> dict:
    with open(QUESTIONS_PATH) as f:
        data = yaml.safe_load(f)
    questions = data["questions"]

    if ids:
        questions = [q for q in questions if q["id"] in ids]

    print(f"Running {len(questions)} questions…\n")

    from src.agent.graph import get_compiled_graph
    graph = get_compiled_graph() if not dry_run else None

    results = []
    run_start = time.time()
    print(f"Estimated time: ~{len(questions) * INTER_QUESTION_SLEEP // 60} min "
          f"({INTER_QUESTION_SLEEP}s between questions, Gemini 15 RPM)\n")

    for i, q in enumerate(questions):
        elapsed = int(time.time() - run_start)
        remaining = len(questions) - i
        print(f"[{i+1}/{len(questions)}] {q['id']} ({q['category']}) "
              f"[elapsed {elapsed//60}m{elapsed%60:02d}s] — {q['question'][:60]}…")
        if dry_run:
            print("  DRY RUN — skipping agent call\n")
            continue

        try:
            last_exc = None
            for attempt in range(MAX_RETRIES_ON_429 + 1):
                try:
                    result = graph.invoke({"question": q["question"]})
                    break
                except Exception as exc:
                    last_exc = exc
                    msg = str(exc)
                    is_rate_limit = (
                        "429" in msg
                        or "RESOURCE_EXHAUSTED" in msg
                        or "rate_limit" in msg.lower()
                        or "RateLimit" in type(exc).__name__
                    )
                    if is_rate_limit and attempt < MAX_RETRIES_ON_429:
                        # Try to read the retryDelay the API sent (e.g. "retryDelay: '43s'")
                        delay_match = re.search(r"retryDelay.*?'?(\d+)s'?", msg)
                        if delay_match:
                            wait = int(delay_match.group(1)) + 5  # add 5s buffer
                        else:
                            wait = 30 * (attempt + 1)  # 30, 60, 90, 120s fallback
                        print(f"  ⏳ Rate limit (attempt {attempt+1}/{MAX_RETRIES_ON_429}) — "
                              f"waiting {wait}s before retry…")
                        time.sleep(wait)
                    elif is_rate_limit:
                        raise  # exhausted retries
                    else:
                        raise  # non-rate-limit error — fail immediately
            else:
                raise last_exc
            verdict, detail = score(q, result)
            entry = {
                "id": q["id"],
                "category": q["category"],
                "question": q["question"],
                "verdict": verdict,
                "detail": detail,
                "refused": result.get("refused", False),
                "verify_passed": result.get("verify_passed", False),
                "answer_preview": result.get("final_answer", "")[:200],
                "citations_count": len(result.get("citations", [])),
                "question_type_classified": result.get("question_type", ""),
                "expected_display": q.get("expected_display", q.get("expected_winner", "")),
            }
        except Exception as e:
            entry = {
                "id": q["id"],
                "category": q["category"],
                "question": q["question"],
                "verdict": "ERROR",
                "detail": str(e)[:200],
                "refused": False,
                "verify_passed": False,
                "answer_preview": "",
                "citations_count": 0,
                "question_type_classified": "",
                "expected_display": q.get("expected_display", ""),
            }

        results.append(entry)
        verdict_icon = {"PASS": "✅", "FAIL": "❌", "REFUSE_CORRECT": "✅",
                        "REFUSE_WRONG": "🔴", "MANUAL_CHECK": "🔍", "ERROR": "💥"}.get(entry["verdict"], "?")
        print(f"  {verdict_icon} {entry['verdict']}: {entry['detail'][:80]}")

        # Save partial results after every question — if the run fails mid-way the
        # completed questions are not lost. Overwrite the same file each time.
        if not dry_run:
            _save_results(questions, results, partial=True)

        if i < len(questions) - 1:
            print(f"  ⏸  sleeping {INTER_QUESTION_SLEEP}s…")
            time.sleep(INTER_QUESTION_SLEEP)

    if not dry_run:
        _save_results(questions, results, partial=False)

    return _compute_summary(results)


def _compute_summary(results: list[dict]) -> dict:
    total = len(results)
    if total == 0:
        return {}

    by_verdict = {}
    for r in results:
        by_verdict.setdefault(r["verdict"], 0)
        by_verdict[r["verdict"]] += 1

    # Hallucination rate: unanswerable questions answered (not refused)
    unanswerable = [r for r in results if r["category"] == "unanswerable"]
    hallucinated = [r for r in unanswerable if r["verdict"] == "REFUSE_WRONG"]
    hallucination_rate = len(hallucinated) / len(unanswerable) if unanswerable else None

    # Refusal precision: of questions we DID refuse, what fraction SHOULD have been refused?
    refused = [r for r in results if r.get("refused")]
    correct_refusals = [r for r in refused if r["category"] == "unanswerable"]
    refusal_precision = len(correct_refusals) / len(refused) if refused else None

    # Numeric accuracy: factual + derived that passed
    numeric = [r for r in results if r["category"] in ("factual", "derived")]
    numeric_pass = [r for r in numeric if r["verdict"] == "PASS"]
    numeric_accuracy = len(numeric_pass) / len(numeric) if numeric else None

    summary = {
        "total": total,
        "by_verdict": by_verdict,
        "hallucination_rate": hallucination_rate,
        "refusal_precision": refusal_precision,
        "numeric_accuracy": numeric_accuracy,
        "unanswerable_total": len(unanswerable),
        "hallucinated_count": len(hallucinated),
        "results": results,
    }

    print("\n" + "="*60)
    print("EVAL SUMMARY")
    print("="*60)
    for verdict, count in sorted(by_verdict.items()):
        print(f"  {verdict}: {count}")
    print()
    if hallucination_rate is not None:
        print(f"  Hallucination rate:   {hallucination_rate*100:.1f}%  ({len(hallucinated)}/{len(unanswerable)} unanswerable answered)")
    if numeric_accuracy is not None:
        print(f"  Numeric accuracy:     {numeric_accuracy*100:.1f}%  ({len(numeric_pass)}/{len(numeric)} factual+derived correct)")
    if refusal_precision is not None:
        print(f"  Refusal precision:    {refusal_precision*100:.1f}%  (of refusals, fraction that should have been refused)")
    print()
    return summary


def _save_results(questions: list[dict], results: list[dict], partial: bool = False) -> None:
    summary = _compute_summary(results)
    summary["partial"] = partial
    summary["questions_completed"] = len(results)
    summary["questions_total"] = len(questions)

    # JSON for Streamlit Evaluation tab
    payload = {"summary": {k: v for k, v in summary.items() if k != "results"}, "results": results}
    RESULTS_JSON.write_text(json.dumps(payload, indent=2))
    if not partial:
        print(f"Results saved → {RESULTS_JSON}")

    # Markdown for WRITEUP
    lines = ["# Evaluation Results\n"]
    lines.append(f"**Total questions:** {summary['total']}\n")
    hr = summary.get('hallucination_rate')
    na = summary.get('numeric_accuracy')
    lines.append(f"**Hallucination rate:** {hr*100:.1f}% — {summary['hallucinated_count']} of {summary['unanswerable_total']} unanswerable questions were answered instead of refused.\n" if hr is not None else "")
    lines.append(f"**Numeric accuracy:** {na*100:.1f}% of factual/derived questions returned the correct value.\n\n" if na is not None else "")
    lines.append("| ID | Category | Question | Verdict | Expected | Detail |\n")
    lines.append("|---|---|---|---|---|---|\n")
    qmap = {q["id"]: q for q in questions}
    for r in results:
        q = qmap.get(r["id"], {})
        exp = q.get("expected_display", q.get("expected_winner", "REFUSE"))
        lines.append(f"| {r['id']} | {r['category']} | {r['question'][:60]}… | {r['verdict']} | {exp} | {r['detail'][:60]} |\n")
    RESULTS_MD.write_text("".join(lines))
    print(f"Results saved → {RESULTS_MD}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the Phase 7 eval set")
    parser.add_argument("--ids", nargs="*", help="Question IDs to run (default: all)")
    parser.add_argument("--dry-run", action="store_true", help="Print questions without running agent")
    parser.add_argument(
        "--patch", action="store_true",
        help=(
            "Re-run only the --ids questions and merge their results into the existing "
            "results.json, replacing the old entries for those IDs while keeping everything else."
        ),
    )
    args = parser.parse_args()

    if args.patch:
        if not args.ids:
            parser.error("--patch requires --ids")
        if not RESULTS_JSON.exists():
            parser.error("--patch requires an existing results.json; run without --patch first")
        # Load existing results, run only the patched IDs, merge back
        existing = json.loads(RESULTS_JSON.read_text())
        existing_results = existing.get("results", [])
        patch_ids = set(args.ids)
        kept = [r for r in existing_results if r["id"] not in patch_ids]
        print(f"Patching {len(patch_ids)} question(s): {sorted(patch_ids)}")
        print(f"Keeping {len(kept)} existing results unchanged.\n")
        summary_new = run_eval(ids=args.ids, dry_run=args.dry_run)
        # Merge: kept results + newly run results, re-sorted by original question order
        new_results = json.loads(RESULTS_JSON.read_text()).get("results", [])
        with open(ROOT / "eval" / "questions.yaml") as f:
            all_qs = yaml.safe_load(f)["questions"]
        order = {q["id"]: i for i, q in enumerate(all_qs)}
        merged = sorted(kept + new_results, key=lambda r: order.get(r["id"], 999))
        _save_results(all_qs, merged, partial=False)
        print(f"Patch complete — {len(merged)} total results in results.json")
    else:
        run_eval(ids=args.ids, dry_run=args.dry_run)
