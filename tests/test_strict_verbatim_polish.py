"""
Tests for Phase 2 (Solution #3): Strict-Verbatim Tier-2 LLM Polish & Snippet Sentinel Shielding.
Verifies:
1. VoiceTriggerExpander.shield_snippets & restore_snippets protect both 'text' and 'content' snippets.
2. GeminiTransformService.polish_strict_verbatim sends store=False and thinkingConfig=0.
3. Term-fidelity guard rejects LLM responses that drop __SNIPPET_PLACEHOLDER_<idx>__ or required terms.
4. Code context & writing_style metadata are passed cleanly.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.transcription.universal_pipeline import VoiceTriggerExpander
from app.transformation.gemini_transform_service import GeminiTransformService


class TestStrictVerbatimPolish(unittest.TestCase):
    def test_snippet_sentinel_shielding_and_restoration(self):
        snippets = [
            {"trigger": "my email", "content": "sri@example.com"},
            {"trigger": "dev bio", "text": "Principal AI Engineer at Gemini Flow."},
        ]
        raw = "Please send the report to my email and include my dev bio."
        shielded, pairs = VoiceTriggerExpander.shield_snippets(raw, snippets)

        self.assertEqual(len(pairs), 2)
        self.assertNotIn("sri@example.com", shielded)
        self.assertNotIn("Principal AI Engineer", shielded)
        self.assertIn("__SNIPPET_PLACEHOLDER_0__", shielded)
        self.assertIn("__SNIPPET_PLACEHOLDER_1__", shielded)

        restored = VoiceTriggerExpander.restore_snippets(shielded, pairs)
        self.assertIn("sri@example.com", restored)
        self.assertIn("Principal AI Engineer at Gemini Flow.", restored)

    def test_polish_strict_verbatim_payload_and_fidelity_guard(self):
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": "Yesterday, I walked to the GeminiFlow office and sent __SNIPPET_PLACEHOLDER_0__."
                            }
                        ]
                    }
                }
            ]
        }
        mock_session.post.return_value = mock_resp

        service = GeminiTransformService(api_key="AIzaSyTestKeyForUnitTesting123456", session=mock_session)
        res = service.polish_strict_verbatim(
            text="yesterday i walk to the GeminiFlow office and send __SNIPPET_PLACEHOLDER_0__",
            app_context={"app_name": "Slack", "category": "Messaging"},
            writing_style="Casual",
            is_code_context=False,
            cleanup_level="light",
        )

        self.assertTrue(res.success)
        self.assertIn("__SNIPPET_PLACEHOLDER_0__", res.text)
        # Verify store=False and thinkingConfig are set in the Gemini REST payload
        called_kwargs = mock_session.post.call_args.kwargs
        payload = called_kwargs["json"]
        self.assertFalse(payload["store"])
        self.assertEqual(payload["generationConfig"]["thinkingConfig"]["thinkingBudget"], 0)

    def test_polish_strict_verbatim_rejects_dropped_placeholder_or_term(self):
        mock_session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        # Simulated LLM hallucination that drops __SNIPPET_PLACEHOLDER_0__ and GeminiFlow
        mock_resp.json.return_value = {
            "candidates": [
                {"content": {"parts": [{"text": "Yesterday, I walked to the office."}]}}
            ]
        }
        mock_session.post.return_value = mock_resp

        service = GeminiTransformService(api_key="AIzaSyTestKeyForUnitTesting123456", session=mock_session)
        res = service.polish_strict_verbatim(
            text="yesterday i walk to GeminiFlow and send __SNIPPET_PLACEHOLDER_0__",
        )

        self.assertFalse(res.success)
        self.assertEqual(res.error_type, "TERM_FIDELITY_MISMATCH")


if __name__ == "__main__":
    unittest.main()
