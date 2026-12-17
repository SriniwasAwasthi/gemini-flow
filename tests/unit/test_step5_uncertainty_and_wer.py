"""Unit tests verifying Step 5 Uncertainty Span Merging and WER/CER Regression Engine."""
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.benchmark.benchmark_engine import (
    BenchmarkEngine,
    compute_cer,
    compute_wer,
    normalize_for_wer,
)
from app.transformation.gemini_transform_service import GeminiTransformService


class TestStep5UncertaintyAndWER(unittest.TestCase):
    def test_wer_and_cer_calculations(self):
        self.assertEqual(normalize_for_wer("Hello, World!"), ["hello", "world"])

        exact = compute_wer("Deploy Kubernetes now.", "deploy kubernetes now")
        self.assertEqual(exact["wer"], 0.0)
        self.assertTrue(exact["exact_match"])
        self.assertEqual(compute_cer("Deploy now.", "deploy now."), 0.0)

        one_sub = compute_wer("one two three four", "one two tree four")
        self.assertAlmostEqual(one_sub["wer"], 0.25, places=4)
        self.assertEqual(one_sub["substitutions"], 1)
        self.assertEqual(one_sub["insertions"], 0)
        self.assertEqual(one_sub["deletions"], 0)
        self.assertFalse(one_sub["exact_match"])

        empty_both = compute_wer("", "")
        self.assertEqual(empty_both["wer"], 0.0)
        self.assertTrue(empty_both["exact_match"])

    def test_evaluate_stt_regression_pass_and_fail_thresholds(self):
        cases = [
            {"id": "c1", "wav_bytes": b"wav1", "reference": "Deploy Kubernetes cluster now", "category": "tech"},
            {"id": "c2", "wav_bytes": b"wav2", "reference": "Send report at 3 pm", "category": "numbers"},
        ]

        pass_report = BenchmarkEngine.evaluate_stt_regression(
            cases,
            transcribe_fn=lambda audio, c: c["reference"],
            max_avg_wer=0.05,
            max_case_wer=0.10,
        )
        self.assertTrue(pass_report["passed"])
        self.assertEqual(pass_report["total_cases"], 2)
        self.assertEqual(pass_report["avg_wer"], 0.0)
        self.assertEqual(pass_report["avg_cer"], 0.0)
        self.assertEqual(pass_report["exact_match_rate"], 1.0)

        fail_report = BenchmarkEngine.evaluate_stt_regression(
            cases,
            transcribe_fn=lambda audio, c: "completely wrong words here" if c["id"] == "c1" else c["reference"],
            max_avg_wer=0.15,
            max_case_wer=0.35,
        )
        self.assertFalse(fail_report["passed"])
        self.assertGreater(fail_report["avg_wer"], 0.15)
        self.assertEqual(len(fail_report["failures"]), 1)

    def test_discover_ground_truth_cases_reads_benchmark_600_fixtures(self):
        discovered = BenchmarkEngine.discover_ground_truth_cases(limit=5)
        if (PROJECT_ROOT / "tests" / "benchmark_600" / "audio_samples").exists():
            self.assertGreater(len(discovered), 0)
            self.assertLessEqual(len(discovered), 5)
            self.assertTrue(Path(discovered[0]["audio_path"]).exists())
            self.assertTrue(bool(discovered[0]["reference"]))

    def test_merge_asr_and_llm_uncertain_spans(self):
        asr_meta = {
            "low_confidence": True,
            "low_confidence_words": ["PyTorch", "their"],
            "low_confidence_segments": ["Deploy PyTorch and check their cluster"],
        }
        merged = GeminiTransformService.merge_asr_and_llm_uncertain_spans(
            asr_metadata=asr_meta,
            raw_text="deploy pytorch and check their cluster on Azure",
            cleaned_text="Deploy PyTorch and check their cluster on Azure.",
            llm_spans=["their", "Azure"],
            protected_terms=["PyTorch"],
            max_spans=5,
        )
        # PyTorch is in protected_terms -> excluded; 'their', 'Azure', and segment token 'cluster' merged deduplicated
        self.assertNotIn("PyTorch", merged)
        self.assertIn("their", merged)
        self.assertIn("Azure", merged)
        self.assertEqual(len([s for s in merged if s.lower() == "their"]), 1)


if __name__ == "__main__":
    unittest.main()
