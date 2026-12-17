"""Unit tests verifying Step 4 Phonetic & Dictionary-Aware Fidelity Gate."""
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.intelligence.post_processing import (
    are_phonetically_equivalent,
    fidelity_gate,
    phonetic_key,
    post_process_transcript,
)
from app.transformation.gemini_transform_service import GeminiTransformService


class TestStep4PhoneticFidelityGate(unittest.TestCase):
    def test_phonetic_equivalence_accepts_asr_repairs_and_rejects_unrelated_words(self):
        self.assertTrue(are_phonetically_equivalent("pie torch", "PyTorch"))
        self.assertTrue(are_phonetically_equivalent("fast api", "FastAPI"))
        self.assertTrue(are_phonetically_equivalent("anti gravity", "Antigravity"))
        self.assertTrue(are_phonetically_equivalent("sri ni was", "Srinivas"))
        self.assertTrue(are_phonetically_equivalent("cooper netties", "Kubernetes", vocab_terms=["Kubernetes"]))

        self.assertFalse(are_phonetically_equivalent("cooper netties", "banana"))
        self.assertFalse(are_phonetically_equivalent("yesterday", "tomorrow"))
        self.assertFalse(are_phonetically_equivalent("database", "elephant"))
        self.assertEqual(phonetic_key("PyTorch"), phonetic_key("pietorch"))

    def test_fidelity_gate_allows_phonetic_compound_repairs(self):
        cases = [
            ("Deploy cooper netties now", "Deploy Kubernetes now.", ["Kubernetes"]),
            ("We use pie torch daily", "We use PyTorch daily.", ["PyTorch"]),
            ("Open anti gravity editor", "Open Antigravity editor.", ["Antigravity"]),
            ("Ask sri ni was today", "Ask Srinivas today.", ["Srinivas"]),
        ]
        for raw, pol, vocab in cases:
            ok, out, reason = fidelity_gate(raw, pol, vocab_terms=vocab)
            self.assertTrue(ok, f"Expected pass for '{raw}' -> '{pol}', got rejection: {reason}")
            self.assertEqual(out, pol)

    def test_fidelity_gate_still_blocks_hallucinations_numbers_and_dropped_shields(self):
        # 1. Hallucinated unrelated substitution
        ok_hal, _, _ = fidelity_gate(
            "Deploy cooper netties now",
            "Order tropical bananas immediately.",
            vocab_terms=["Kubernetes"],
        )
        self.assertFalse(ok_hal)

        # 2. Dropped number
        ok_num, _, _ = fidelity_gate("Deploy 4 nodes now", "Deploy nodes now.")
        self.assertFalse(ok_num)

        # 3. Invented number
        ok_inv, _, _ = fidelity_gate("Deploy Kubernetes now", "Deploy 99 Kubernetes now.")
        self.assertFalse(ok_inv)

        # 4. Dropped snippet placeholder
        ok_sh, _, _ = fidelity_gate("Check __SNIPPET_PLACEHOLDER_0__ now", "Check it now.")
        self.assertFalse(ok_sh)

        # 5. Long hallucinated expansion
        ok_len, _, _ = fidelity_gate(
            "Use PyTorch today",
            "Use PyTorch today because deep neural networks transform every workflow across the enterprise.",
        )
        self.assertFalse(ok_len)

    def test_post_process_transcript_forwards_vocab_terms_for_phonetic_repair(self):
        out = post_process_transcript(
            "deploy cooper netties in production",
            grammar_polish_enabled=True,
            polish_fn=lambda chunk, prompt: (True, "Deploy Kubernetes in production."),
            vocab_terms=["Kubernetes"],
        )
        self.assertEqual(out, "Deploy Kubernetes in production.")

    def test_gemini_transform_find_missing_terms_allows_phonetic_repair_only(self):
        # Phonetic compound repair of capitalized mishearing ("Cooper netties" -> "Kubernetes") is allowed
        missing_ok = GeminiTransformService._find_missing_terms(
            ["Cooper"],
            "Deploy Kubernetes in production.",
            raw_text="Deploy Cooper netties in production.",
            vocab_terms=["Kubernetes"],
        )
        self.assertEqual(missing_ok, [])

        # Genuinely dropped entity or number is still flagged
        missing_bad = GeminiTransformService._find_missing_terms(
            ["Cooper", "42"],
            "Deploy someone in production.",
            raw_text="Deploy Cooper on port 42 in production.",
            vocab_terms=["Kubernetes"],
        )
        self.assertIn("Cooper", missing_bad)
        self.assertIn("42", missing_bad)


if __name__ == "__main__":
    unittest.main()
