import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import ConfigManager, DEFAULT_SNIPPETS
from app.intelligence.ai_polish_brain import AIPolishBrain
from app.transcription.chunker import detect_hallucination_loop
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.universal_pipeline import (
    UniversalPipeline,
    VoiceTriggerExpander,
    phonetic_repair_uncertain_terms,
)
from app.transformation.gemini_transform_service import (
    GeminiTransformResult,
    GeminiTransformService,
)
from app.vocabulary.auto_learner import AutoLearner
from app.vocabulary.vocab_engine import VocabularyEngine, VocabularyEntry


class TestSttAccuracyAndEngines(unittest.TestCase):
    """Regression suite covering hallucination gating, QuickText, Vocab, AutoLearner, grammar, and JSON polish."""

    def test_subdomain_and_prompt_echo_hallucinations_rejected(self):
        self.assertTrue(detect_hallucination_loop("https://sub.domain.example.com/api/v1"))
        self.assertTrue(detect_hallucination_loop("mail.internal.corp.org"))
        self.assertTrue(detect_hallucination_loop("node1.us-east-1.amazonaws.com"))
        self.assertTrue(
            detect_hallucination_loop("This is a properly punctuated, grammatically correct English dictation.")
        )
        # Spoken prose referencing a host/endpoint must remain intact
        self.assertFalse(detect_hallucination_loop("Open https://example.com/docs and check the endpoint."))

    def test_groq_verbose_json_filters_high_no_speech_and_prompt_echo(self):
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {
            "groq_api_key": "gsk_test_mock_key_1234567890",
            "selected_languages": ["English"],
        }.get(k, d)
        cfg.get_selected_languages.return_value = ["English"]
        cfg.get_primary_language_code.return_value = "en"
        cfg.get_dictionary.return_value = [
            {"spoken": "fast api", "replacement": "FastAPI"},
            {"spoken": "pie dantic", "replacement": "Pydantic"},
            {"spoken": "whisper x", "replacement": "WhisperX"},
            {"spoken": "git hub", "replacement": "GitHub"},
        ]

        eng = UnifiedTranscriptionEngine(config_manager=cfg)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "text": "sub.domain.example.com Hello world.",
            "language": "en",
            "duration": 1.5,
            "segments": [
                {"start": 0.0, "end": 0.6, "text": "sub.domain.example.com", "no_speech_prob": 0.85, "avg_logprob": -1.4, "compression_ratio": 1.1},
                {"start": 0.6, "end": 1.5, "text": "Hello world.", "no_speech_prob": 0.05, "avg_logprob": -0.2, "compression_ratio": 1.0},
            ],
        }

        with patch.object(eng.session, "post", return_value=mock_resp) as post_spy:
            tr = eng._transcribe_groq(b"RIFF" + b"\x00" * 3200, 1.5, language="en", decode_mode="streaming")
            self.assertTrue(tr.success)
            self.assertEqual(tr.text, "Hello world.")
            self.assertEqual(post_spy.call_args.kwargs["data"]["response_format"], "verbose_json")

        # Pure prompt regurgitation under low acoustic confidence must be purged
        echo_resp = MagicMock()
        echo_resp.status_code = 200
        echo_resp.json.return_value = {
            "text": "FastAPI Pydantic WhisperX GitHub",
            "language": "en",
            "duration": 1.2,
            "segments": [
                {"start": 0.0, "end": 1.2, "text": "FastAPI Pydantic WhisperX GitHub", "no_speech_prob": 0.52, "avg_logprob": -1.05, "compression_ratio": 1.1},
            ],
        }
        with patch.object(eng.session, "post", return_value=echo_resp):
            tr_echo = eng._transcribe_groq(b"RIFF" + b"\x00" * 3200, 1.2, language="en", decode_mode="final")
            self.assertTrue(tr_echo.success)
            self.assertEqual(tr_echo.text, "")

    def test_quicktext_deleted_defaults_stay_deleted_and_no_partial_trigger(self):
        import app.config as cfg_mod
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_cfg_file = Path(tmp_dir) / "cfg.json"
            with patch.object(cfg_mod, "CONFIG_FILE", tmp_cfg_file):
                cfg = ConfigManager.__new__(ConfigManager)
                cfg._lock = __import__("threading").RLock()
                cfg._explicit_keys = set()
                cfg.config = {"snippets": list(DEFAULT_SNIPPETS)}

                # Delete 'license header' via set_snippets
                remaining = [s for s in cfg.get_snippets() if s["trigger"].lower() != "license header"]
                cfg.set_snippets(remaining)

                reloaded = cfg.get_snippets()
                trigs = {s["trigger"].lower() for s in reloaded}
                self.assertNotIn("license header", trigs)
                self.assertIn("my developer bio", trigs)

        # Partial 4-of-5 token match must NOT trigger a 5-word snippet
        five_word_snip = [{"trigger": "send my updated developer bio", "content": "BIO_BODY"}]
        self.assertEqual(
            VoiceTriggerExpander.expand_triggers("Please send my updated developer profile today", five_word_snip),
            "Please send my updated developer profile today",
        )

    def test_vocab_engine_in_place_edit_invalidates_cache_and_phonetic_bounds(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            ve = VocabularyEngine(Path(tmp_dir) / "vocab.json")
            ve.entries = [
                VocabularyEntry(id="1", canonical_term="OldTarget", aliases=["oldalias"], app_scope="global", enabled=True),
                VocabularyEntry(id="2", canonical_term="Srinivas", aliases=[], app_scope="global", enabled=True),
                VocabularyEntry(id="3", canonical_term="Kubernetes", aliases=[], app_scope="code", enabled=True),
            ]
            self.assertEqual(ve.normalize("use oldalias now"), "Use OldTarget now")

            # Mutate entry in-place (simulating UI edit) even without incrementing _version
            ve.entries[0].canonical_term = "NewTarget"
            ve.entries[0].aliases = ["newalias"]
            self.assertEqual(ve.normalize("use newalias now"), "Use NewTarget now")
            self.assertEqual(ve.normalize("use oldalias now"), "Use oldalias now")

            # Phonetic repair catches genuine close typos while leaving normal English prose intact
            repaired = phonetic_repair_uncertain_terms(
                "Hey Srinewasz deployed Kubernetis with local files",
                vocab_engine=ve,
                app_scope="code",
            )
            self.assertIn("Srinivas", repaired)
            self.assertIn("Kubernetes", repaired)
            self.assertIn("local files", repaired)

    def test_autolearner_rejects_short_fragment_suffix_pollution(self):
        self.assertIsNone(
            AutoLearner.evaluate_correction(["hello", "world", "programming"], backspace_count=3, typed_chars=["a", "b"])
        )
        # Valid 3-char suffix repair still succeeds
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], backspace_count=3, typed_chars=list("was")),
            ("srinivas", "sriniwas"),
        )

    def test_grammar_and_compound_backtrack_resolution(self):
        pipe = UniversalPipeline()
        # Compound backtrack on plain clock times
        self.assertEqual(
            pipe.process("Let us meet at 2:00 or actually 3:00 tomorrow.", mode="quick_grammar", cleanup_level="light"),
            "Let us meet at 3:00 tomorrow.",
        )
        # Standalone 'actually' in continuous prose must NOT delete preceding words (GEMINI.md Rule #4)
        prose_keep = pipe.process("Actually I want to check the file.", mode="quick_grammar", cleanup_level="light")
        self.assertIn("actually", prose_keep.lower())

        # Subject-verb agreement, subjunctive, question inversion, and articles
        self.assertEqual(
            pipe.process("Um yesterday I go to office and he do not know why.", mode="quick_grammar", cleanup_level="light"),
            "Yesterday I went to the office and he does not know why.",
        )
        self.assertEqual(
            pipe.process("If I was you I would have did the same thing.", mode="quick_grammar", cleanup_level="light"),
            "If I were you, I would have done the same thing.",
        )
        self.assertEqual(
            pipe.process("Why you are not answering my messages?", mode="quick_grammar", cleanup_level="light"),
            "Why aren't you answering my messages?",
        )

    def test_strict_verbatim_json_parse_single_and_parallel_chunks(self):
        gts = GeminiTransformService(api_key="AIza_mock_key_1234567890")

        # 1. Single chunk: fenced JSON & 'corrected_text' key handled cleanly without raw JSON leak
        with patch.object(
            gts,
            "generate",
            return_value=GeminiTransformResult(
                success=True,
                text='```json\n{"corrected_text": "Hello world.", "uncertain_spans": []}\n```',
                model_used="gemini-2.5-flash",
            ),
        ):
            res = gts.polish_strict_verbatim("hello world", detect_uncertain=True)
            self.assertTrue(res.success)
            self.assertEqual(res.text, "Hello world.")

        # 2. Parallel >1200 chars branch must also unwrap JSON instead of pasting raw JSON blocks
        long_text = ("This is a long technical sentence checking speech accuracy. " * 25).strip()
        with patch.object(
            gts,
            "generate",
            side_effect=lambda **kw: GeminiTransformResult(
                success=True,
                text=json.dumps({"cleaned_text": kw["user_content"].strip(), "uncertain_spans": []}),
                model_used="gemini-2.5-flash",
            ),
        ):
            res_long = gts.polish_strict_verbatim(long_text, detect_uncertain=True)
            self.assertTrue(res_long.success)
            self.assertNotIn('"cleaned_text"', res_long.text)
            self.assertNotIn("{", res_long.text)


if __name__ == "__main__":
    unittest.main()
