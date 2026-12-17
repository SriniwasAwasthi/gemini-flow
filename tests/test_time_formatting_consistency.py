"""
Verification Suite for Canonical Time Formatting ('H:MM AM' / 'H:MM PM')
across all 3 user input/transformation methods:
1. Normal speech dictation via hotkey (UniversalPipeline, AIPolishBrain, GeminiTransformService.polish_strict_verbatim, OllamaEngine)
2. Text transformation (GeminiTransformService.transform_universal_text, TransformEngine.transform_text)
3. Prompt transformation (GeminiTransformService.transform_to_ai_prompt, TransformEngine.convert_to_prompt)
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.intelligence.ai_polish_brain import AIPolishBrain
from app.intelligence.post_processing import fidelity_gate, normalize_time_expressions
from app.transcription.universal_pipeline import UniversalPipeline
from app.transformation.gemini_transform_service import (
    GeminiTransformResult,
    GeminiTransformService,
)
from app.transformation.transform_engine import TransformEngine, TransformType


class TestTimeFormattingConsistency(unittest.TestCase):
    def test_canonical_examples_and_am_pm_differentiation(self):
        cases = [
            ("5.40 p.m.", "5:40 PM"),
            ("5:40 p.m.", "5:40 PM"),
            ("5.40 a.m.", "5:40 AM"),
            ("5:40 am", "5:40 AM"),
            ("3.10 a.m.", "3:10 AM"),
            ("3:10 am", "3:10 AM"),
            ("7.49 p.m.", "7:49 PM"),
            ("7:49pm", "7:49 PM"),
            ("9.33 p.m.", "9:33 PM"),
            ("19.34 p.m.", "19:34 PM"),
            ("19:34 pm", "19:34 PM"),
            ("6.04 p.m.", "6:04 PM"),
            ("6:04 p.m.", "6:04 PM"),
            ("5 40 p.m.", "5:40 PM"),
            ("19 34 pm", "19:34 PM"),
            ("3 p.m.", "3:00 PM"),
            ("10 a.m.", "10:00 AM"),
        ]
        for raw, expected in cases:
            self.assertEqual(normalize_time_expressions(raw), expected, f"Failed for {raw!r}")

    def test_non_time_tokens_not_corrupted(self):
        prose = "I am testing $5.40 and version v5.40 and 3.14 at https://example.com/5.40pm today."
        self.assertEqual(normalize_time_expressions(prose), prose)

    def test_user_exact_dictation_and_prose_across_speech_pipelines(self):
        spoken = (
            "Hello. It's 15th of December, 2016 and 5.40 p.m. "
            "So I'm just analyzing this application. "
            "Whether all the things are working correctly or not. "
            "Could you please analyze and say me?"
        )
        pipe = UniversalPipeline()
        for lvl in ("none", "light", "medium"):
            out = pipe.process(spoken, mode="quick_grammar", cleanup_level=lvl)
            self.assertIn("5:40 PM.", out, f"cleanup_level={lvl} got: {out!r}")
            self.assertNotIn("5.40", out)
            self.assertNotIn("p.m.", out)
            self.assertNotIn("•", out)

        brain_out = AIPolishBrain.polish_speech(spoken, cleanup_level="medium")
        self.assertIn("5:40 PM.", brain_out)
        self.assertNotIn("•", brain_out)
        self.assertNotIn("p.m.", brain_out)

    def test_consistency_across_speech_text_transform_and_prompt_transform(self):
        sample_inputs = [
            "Schedule the sync for 5.40 a.m. and 7:49 p.m. and 19.34 pm.",
            "Meet at 3.10 am, 9:33 p.m., and 6.04 pm tomorrow.",
        ]
        expected_tokens = [
            ["5:40 AM", "7:49 PM", "19:34 PM"],
            ["3:10 AM", "9:33 PM", "6:04 PM"],
        ]

        pipe = UniversalPipeline()
        svc = GeminiTransformService(api_key="")

        for raw, tokens in zip(sample_inputs, expected_tokens):
            speech_out = pipe.process(raw, mode="clean_dictation", cleanup_level="medium")
            text_out = TransformEngine.transform_text(raw, transform_type=TransformType.TRANSFORM_TEXT)
            offline_text_out = svc._transform_offline_cognitive(raw)
            prompt_out = TransformEngine.convert_to_prompt(raw)

            for tok in tokens:
                self.assertIn(tok, speech_out)
                self.assertIn(tok, text_out)
                self.assertIn(tok, offline_text_out)
                self.assertIn(tok, prompt_out)

            for out in (speech_out, text_out, offline_text_out, prompt_out):
                self.assertNotIn("p.m.", out.lower())
                self.assertNotIn("a.m.", out.lower())

    def test_gemini_transform_service_normalizes_cloud_outputs_without_spurious_5_40_injection(self):
        svc = GeminiTransformService(api_key="AIzaDummyKeyForMock1234567890")
        raw_input = "Hello. It's December 15, 2016 and 5.40 p.m. Analyze the system."

        with patch.object(
            svc,
            "generate",
            return_value=GeminiTransformResult(
                success=True,
                text="Hello. It is December 15, 2016, at 5:40 p.m. Please analyze the system.",
                model_used="gemini-2.5-flash",
            ),
        ):
            t_res = svc.transform_universal_text(raw_input)
            self.assertTrue(t_res.success)
            self.assertIn("5:40 PM.", t_res.text)
            self.assertNotIn("p.m.", t_res.text)

            p_res = svc.polish_strict_verbatim(raw_input)
            self.assertTrue(p_res.success)
            self.assertIn("5:40 PM.", p_res.text)
            self.assertNotIn("p.m.", p_res.text)

        prompt_llm_out = (
            "<role>\nEngineer\n</role>\n"
            "<context>\nTime: 5:40 p.m.\n</context>\n"
            "<task>\nAnalyze the system at 5:40 p.m.\n</task>\n"
            "<constraints>\n- Keep accurate.\n</constraints>\n"
            "<output_format>\nMarkdown\n</output_format>"
        )
        with patch.object(
            svc,
            "generate",
            return_value=GeminiTransformResult(
                success=True,
                text=prompt_llm_out,
                model_used="gemini-2.5-flash",
            ),
        ):
            pr_res = svc.transform_to_ai_prompt(raw_input)
            self.assertTrue(pr_res.success)
            self.assertIn("5:40 PM", pr_res.text)
            self.assertNotIn("p.m.", pr_res.text)
            self.assertNotIn("Preserved exact terms: 5.40", pr_res.text)

    def test_fidelity_gate_accepts_dot_to_colon_pm_normalization(self):
        raw = "It is December 15, 2016 at 5.40 p.m. and we are checking status."
        polished = "It is December 15, 2016 at 5:40 PM and we are checking status."
        ok, _, reason = fidelity_gate(raw, polished)
        self.assertTrue(ok, f"fidelity_gate rejected normalized time: {reason}")


if __name__ == "__main__":
    unittest.main()
