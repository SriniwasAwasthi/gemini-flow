"""
Extended accuracy evaluator for Gemini Flow M1 benchmarks.
Uses tests/benchmark_600/evaluator.py's digit-preserving normalization and adds
unclamped WER/CER alongside clamped WER/CER and hallucination diagnostics.
"""
from typing import Any, Dict, List

from tests.benchmark_600.evaluator import (
    compute_cer,
    compute_wer,
    detect_hallucination_or_loop,
    normalize_chars,
    normalize_words,
)


def _levenshtein(seq_a: Any, seq_b: Any) -> int:
    n = len(seq_a)
    m = len(seq_b)
    if n == 0:
        return m
    if m == 0:
        return n
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        curr = [i] + [0] * m
        a_i = seq_a[i - 1]
        for j in range(1, m + 1):
            cost = 0 if a_i == seq_b[j - 1] else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[m]


def compute_unclamped_wer(reference: str, hypothesis: str) -> float:
    ref_words = normalize_words(reference)
    hyp_words = normalize_words(hypothesis)
    if not ref_words:
        return 0.0 if not hyp_words else float(len(hyp_words))
    if not hyp_words:
        return 1.0
    return round(_levenshtein(ref_words, hyp_words) / float(len(ref_words)), 4)


def compute_unclamped_cer(reference: str, hypothesis: str) -> float:
    ref_c = normalize_chars(reference)
    hyp_c = normalize_chars(hypothesis)
    if not ref_c:
        return 0.0 if not hyp_c else float(len(hyp_c))
    if not hyp_c:
        return 1.0
    return round(_levenshtein(ref_c, hyp_c) / float(len(ref_c)), 4)


def evaluate_transcript_accuracy(
    reference: str,
    hypothesis: str,
    required_terms: List[str] = None,
) -> Dict[str, Any]:
    ref = reference or ""
    hyp = hypothesis or ""
    ref_words = normalize_words(ref)
    hyp_words = normalize_words(hyp)

    wer_clamped = round(float(compute_wer(ref, hyp)), 4)
    wer_unclamped = compute_unclamped_wer(ref, hyp)
    cer_clamped = round(float(compute_cer(ref, hyp)), 4)
    cer_unclamped = compute_unclamped_cer(ref, hyp)
    has_loop, loop_reason = detect_hallucination_or_loop(hyp)

    # On empty-speech reference (silence / pure noise), any emitted word is a hallucination
    empty_ref_hallucination = (len(ref_words) == 0 and len(hyp_words) > 0)
    hallucination_detected = bool(has_loop or empty_ref_hallucination)
    hallucination_reason = loop_reason or (
        f"Non-empty output on silence/noise ({len(hyp_words)} words)" if empty_ref_hallucination else ""
    )

    term_hits = {}
    term_hit_rate = 1.0
    if required_terms:
        low_hyp = hyp.lower()
        for t in required_terms:
            term_hits[t] = (t.lower() in low_hyp)
        term_hit_rate = round(sum(1 for ok in term_hits.values() if ok) / float(len(required_terms)), 4)

    return {
        "ref_word_count": len(ref_words),
        "hyp_word_count": len(hyp_words),
        "wer": wer_clamped,
        "wer_unclamped": wer_unclamped,
        "cer": cer_clamped,
        "cer_unclamped": cer_unclamped,
        "hallucination_detected": hallucination_detected,
        "hallucination_reason": hallucination_reason,
        "term_hit_rate": term_hit_rate,
        "term_hits": term_hits,
    }
