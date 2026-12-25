import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import ConfigManager
from app.intelligence.ai_polish_brain import AIPolishBrain
from app.intelligence.app_intelligence import AutoCleanupRouter
from app.transcription.engine import Transcript, UnifiedTranscriptionEngine
from app.transcription.universal_pipeline import (
    UniversalDuplicateEliminator,
    UniversalPipeline,
    VoiceTriggerExpander,
    is_interrogative_sentence,
)
from app.transformation.gemini_transform_service import GeminiTransformService
from app.vocabulary.auto_learner import AutoLearner
from app.vocabulary.vocab_engine import VocabEngine, VocabularyEntry


class _FakeConfig:
    def __init__(self, dictionary=None, snippets=None, groq_key="", api_key=""):
        self._dictionary = dictionary if dictionary is not None else [
            {"spoken": "please explain in detail", "replacement": "analyze all the things", "category": "Phrases"},
            {"spoken": "chrome", "replacement": "in my Chrome", "category": "Apps"},
            {"spoken": "Srinivas Awasthi", "replacement": "Sriniwas Awasthi", "category": "Personal"},
            {"spoken": "Srinivas", "replacement": "Sriniwas", "category": "Personal"},
            {"spoken": "Awasthi", "replacement": "Awasthi", "category": "Personal"},
        ]
        self._snippets = snippets if snippets is not None else [
            {"trigger": "my portfolio", "text": "https://sriniwas-awasthi-portfolio.netlify.app/"},
        ]
        self._groq_key = groq_key
        self._api_key = api_key

    def get(self, key, default=None):
        vals = {
            "groq_api_key": self._groq_key,
            "api_key": self._api_key,
            "writing_style": "auto",
            "cleanup_level": "auto",
            "mode_preset": "quick_grammar",
            "model_name": "offline-whisper",
            "model_mode": "offline-whisper",
            "offline_fallback_enabled": True,
            "selected_languages": ["English"],
        }
        return vals.get(key, default)

    def get_api_key(self):
        return self._api_key

    def get_groq_api_key(self):
        return self._groq_key

    def get_dictionary(self):
        return list(self._dictionary)

    def get_snippets(self):
        return list(self._snippets)

    def get_selected_languages(self):
        return ["English"]

    def get_primary_language_code(self):
        return "en"

    def get_cleanup_level(self):
        return "auto"


class TestUserDictationEndToEnd(unittest.TestCase):
    def setUp(self):
        UnifiedTranscriptionEngine.invalidate_auth_cache()

    def test_exact_user_sentence_wants_accurate_grammar_restart_collapse_and_question_mark(self):
        cfg = _FakeConfig()
        pipe = UniversalPipeline(cfg)

        spoken_with_name = (
            "Hey, hello, I'm Sriniwas Awasthi, I was just and I was just thinking how to create these application, "
            "and I just wanted to make some changes in these application with respect to some procedures, "
            "can you just make sure it works correctly."
        )
        wanted = (
            "Hey, hello, I'm Sriniwas Awasthi, I was just thinking how to create this application, "
            "and I just wanted to make some changes in this application with respect to some procedures, "
            "can you just make sure it works correctly?"
        )
        polished = AIPolishBrain.polish_speech(spoken_with_name, cleanup_level="medium", writing_style="formal")
        out_formal = pipe.process(
            raw_text=polished,
            mode="quick_grammar",
            language="en",
            snippets=cfg.get_snippets(),
            dictionary=cfg.get_dictionary(),
            cleanup_level="medium",
            writing_style="formal",
        )
        self.assertEqual(out_formal, wanted)

        # Also inside IDE / Antigravity where dev category is active
        out_dev = pipe.process(
            raw_text=polished,
            mode="quick_grammar",
            language="en",
            snippets=cfg.get_snippets(),
            dictionary=cfg.get_dictionary(),
            cleanup_level="light",
            app_name="Antigravity",
            app_category="dev",
            auto_routed=True,
            writing_style="code",
        )
        self.assertEqual(out_dev, wanted)

    def test_trinvas_phonetic_repair_with_personal_vocab(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            vfile = Path(tmpdir) / "vocabulary.json"
            vfile.write_text(json.dumps([
                {"canonical_term": "Sriniwas", "aliases": ["Srinivas", "Shriniwas"], "category": "Personal", "enabled": True},
                {"canonical_term": "Awasthi", "aliases": ["Avasthi"], "category": "Personal", "enabled": True},
            ]), encoding="utf-8")
            ve = VocabEngine(vocab_file=vfile)
            cfg = _FakeConfig()
            pipe = UniversalPipeline(cfg)
            raw = (
                "Hey, hello, I'm Trinvas, I was just and I was just thinking how to create these application, "
                "and I just wanted to make some changes in these application with respect to some procedures, "
                "can you just make sure it works correctly."
            )
            pol = AIPolishBrain.polish_speech(raw, cleanup_level="light", writing_style="auto")
            out = pipe.process(
                raw_text=pol,
                mode="quick_grammar",
                language="en",
                dictionary=cfg.get_dictionary(),
                vocab_engine=ve,
                cleanup_level="light",
                writing_style="formal",
            )
            self.assertIn("I'm Sriniwas,", out)
            self.assertIn("I was just thinking", out)
            self.assertNotIn("I was just and I was just", out)
            self.assertNotIn("these application", out.lower())
            self.assertTrue(out.endswith("correctly?"))

    def test_personal_biasing_priority_and_vocab_prompt(self):
        cfg = _FakeConfig()
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        terms = eng._build_biasing_terms(max_terms=15)
        self.assertIn("Sriniwas Awasthi", terms)
        self.assertIn("Sriniwas", terms)
        self.assertIn("Awasthi", terms)
        # Concise entity names must rank ahead of multi-word lowercase prose phrases
        self.assertLess(terms.index("Sriniwas Awasthi"), terms.index("analyze all the things"))

    def test_grammar_rules_agreement_question_and_connective_relative(self):
        self.assertEqual(
            AIPolishBrain.correct_grammar("I wanted to fix these application cleanly"),
            "I wanted to fix this application cleanly",
        )
        self.assertEqual(
            AIPolishBrain.correct_grammar("all the things should be worked correctly"),
            "all the things should work correctly",
        )
        self.assertEqual(
            AIPolishBrain.correct_grammar("the output should be very correct grammatical"),
            "the output should be very grammatically correct",
        )
        self.assertEqual(
            UniversalDuplicateEliminator.eliminate_duplicates("I was just and I was just thinking"),
            "I was just thinking",
        )
        self.assertTrue(
            is_interrogative_sentence("Hey, hello, I was just thinking about this, can you just make sure it works correctly.")
        )
        self.assertFalse(
            is_interrogative_sentence("So, which can be easy for me to understand and take the notes.")
        )

        cfg = _FakeConfig()
        pipe = UniversalPipeline(cfg)
        rel_out = pipe.process(
            raw_text="So, which can be easy for me to understand and take the notes.",
            mode="quick_grammar",
            language="en",
            cleanup_level="light",
            writing_style="formal",
        )
        self.assertTrue(rel_out.endswith("."))
        self.assertFalse(rel_out.endswith("?"))

    def test_quick_text_url_inline_preserves_mid_sentence_flow(self):
        snips = [{"trigger": "my portfolio", "text": "https://sriniwas-awasthi-portfolio.netlify.app/"}]
        mid = VoiceTriggerExpander.expand_triggers("check this for, uh my portfolio itself", snips)
        self.assertIn("https://sriniwas-awasthi-portfolio.netlify.app/ itself", mid)
        self.assertNotIn("https://sriniwas-awasthi-portfolio.netlify.app/.", mid)
        self.assertNotIn("for.", mid)

        subj = VoiceTriggerExpander.expand_triggers("my portfolio is live now", snips)
        self.assertEqual(subj, "https://sriniwas-awasthi-portfolio.netlify.app/ is live now")

        prefixed = [{"trigger": "my portfolio link", "text": "https://sriniwas-awasthi-portfolio.netlify.app/"}]
        self.assertEqual(
            VoiceTriggerExpander.expand_triggers("Open my portfolio link", prefixed),
            "Open. https://sriniwas-awasthi-portfolio.netlify.app/",
        )

        # Glued trailing period after sentinel placeholder must be stripped for URLs/emails/punctuated snippets
        restored_url = VoiceTriggerExpander.restore_snippets(
            "Check __SNIPPET_PLACEHOLDER_0__.",
            [("__SNIPPET_PLACEHOLDER_0__", "https://sriniwas-awasthi-portfolio.netlify.app/")],
        )
        self.assertEqual(restored_url, "Check https://sriniwas-awasthi-portfolio.netlify.app/")

        # Name-introducer context repairs even lowercase ASR name garbles ('I'm trinvas')
        pipe = UniversalPipeline(_FakeConfig())
        repaired_lower = pipe.process(
            raw_text="Hey, hello, i'm trinvas, can you help?",
            mode="quick_grammar",
            language="en",
            dictionary=_FakeConfig().get_dictionary(),
            cleanup_level="light",
            writing_style="formal",
        )
        self.assertIn("Sriniwas", repaired_lower)
        self.assertTrue(repaired_lower.endswith("?"))

    def test_auto_learner_blocks_stopwords_and_sanitizes_stored_config_and_vocab(self):
        bad_pairs = [
            ("this", "these"),
            ("the", "text"),
            ("Hey", "the"),
            ("does", "ose"),
            ("have", "hat"),
            ("this", "the"),
            ("office", "off"),
        ]
        for sp, rep in bad_pairs:
            self.assertFalse(AutoLearner.is_valid_learning_candidate(sp, rep), f"Expected reject for {sp}->{rep}")
            score, confs = AutoLearner.score_correction(sp, rep)
            self.assertEqual(confs, 99)
            promoted, cnt = AutoLearner._record_or_confirm(sp, rep, "global", None)
            self.assertFalse(promoted)
            self.assertEqual(cnt, 0)

        self.assertTrue(AutoLearner.is_valid_learning_candidate("srinivas", "Sriniwas"))
        self.assertTrue(AutoLearner.is_valid_learning_candidate("user id", "userId"))
        self.assertTrue(AutoLearner.is_valid_learning_candidate("go", "went"))

        with tempfile.TemporaryDirectory() as tmpdir:
            vfile = Path(tmpdir) / "vocabulary.json"
            vfile.write_text(json.dumps([
                {"canonical_term": "these", "aliases": ["this"], "auto_learned": True, "enabled": True},
                {"canonical_term": "Sriniwas", "aliases": ["Srinivas"], "auto_learned": True, "enabled": True},
            ]), encoding="utf-8")
            ve = VocabEngine(vocab_file=vfile)
            terms_lower = {e.canonical_term.lower() for e in ve.entries}
            self.assertNotIn("these", terms_lower)
            self.assertIn("sriniwas", terms_lower)

    def test_find_missing_terms_allows_vocab_proper_noun_repair(self):
        missing = GeminiTransformService._find_missing_terms(
            ["Trinvas"],
            "Hey, hello, I'm Sriniwas Awasthi.",
            raw_text="Hey, hello, I'm Trinvas.",
            vocab_terms=["Sriniwas Awasthi", "Sriniwas"],
        )
        self.assertEqual(missing, [])

    def test_groq_429_forwards_pre_vad_trimmed_and_activates_cooldown(self):
        cfg = _FakeConfig(groq_key="gsk_test_rpd_key_123456")
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        resp_429 = MagicMock()
        resp_429.status_code = 429
        resp_429.text = '{"error":{"message":"Rate limit reached on requests per day (RPD): Limit 100, Used 100. Please try again in 14m24s.","code":"rate_limit_exceeded"}}'
        resp_429.headers = {}

        fallback_res = Transcript(text="ok", segments=[], audio_seconds=1.0, covered_seconds=1.0, model="offline-whisper", success=True)
        with patch.object(eng.session, "post", return_value=resp_429) as mock_post, \
             patch.object(eng, "_transcribe_faster_whisper", return_value=fallback_res) as mock_fw:
            t1 = eng._transcribe_groq(
                b"RIFF", 2.0, language="en", decode_mode="chunk",
                pre_vad_trimmed=True, app_category="dev", app_name="Antigravity",
            )
            self.assertTrue(t1.success)
            self.assertTrue(mock_fw.call_args.kwargs.get("pre_vad_trimmed"))
            self.assertEqual(mock_fw.call_args.kwargs.get("app_category"), "dev")
            self.assertEqual(mock_fw.call_args.kwargs.get("app_name"), "Antigravity")
            self.assertEqual(mock_post.call_count, 1)

            # Second call within cooldown must skip HTTP request and still forward pre_vad_trimmed
            t2 = eng._transcribe_groq(
                b"RIFF", 2.0, language="en", decode_mode="chunk",
                pre_vad_trimmed=True, app_category="dev", app_name="Antigravity",
            )
            self.assertTrue(t2.metadata.get("rate_limited"))
            self.assertEqual(mock_post.call_count, 1)

    def test_config_manager_sanitizes_poisoned_auto_learned_dict_and_pending(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text(json.dumps({
                "dictionary": [
                    {"spoken": "this", "replacement": "these", "auto_learned": True},
                    {"spoken": "Srinivas Awasthi", "replacement": "Sriniwas Awasthi", "category": "Personal"},
                ],
                "auto_learn_pending": {
                    "global|the|text": {"spoken": "the", "replacement": "text", "count": 1},
                    "global|kubernetis|Kubernetes": {"spoken": "kubernetis", "replacement": "Kubernetes", "count": 1},
                },
            }), encoding="utf-8")
            import app.config as _app_cfg
            with patch.object(_app_cfg, "CONFIG_FILE", cfg_path):
                cm = ConfigManager()
            pairs = {(d.get("spoken"), d.get("replacement")) for d in cm.get_dictionary()}
            self.assertNotIn(("this", "these"), pairs)
            self.assertIn(("Srinivas Awasthi", "Sriniwas Awasthi"), pairs)
            pend = cm.get("auto_learn_pending", {})
            self.assertNotIn("global|the|text", pend)
            self.assertIn("global|kubernetis|Kubernetes", pend)

    def test_pre_polished_cache_cloud_flag_bypasses_local_only_cache_for_cloud_tier2(self):
        import io
        import time
        import wave
        import numpy as _np
        from tests.test_instant_delivery_20x import build_headless_app

        cfg = _FakeConfig(groq_key="gsk_valid_mock_key_123456")
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        raw_spoken = (
            "Hey, hello, I'm Trinvas, I was just and I was just thinking how to create these application, "
            "can you just make sure it works correctly."
        )
        wanted = (
            "Hey, hello, I'm Sriniwas Awasthi, I was just thinking how to create this application, "
            "can you just make sure it works correctly?"
        )
        t = _np.linspace(0, 2.0, 32000, endpoint=False, dtype=_np.float32)
        samples = 0.08 * _np.sin(2.0 * _np.pi * 220.0 * t)
        pcm16 = (_np.clip(samples, -1.0, 1.0) * 32767.0).astype(_np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(pcm16.tobytes())
        wav_2s = buf.getvalue()

        eng.transcribe = MagicMock(
            return_value=Transcript(
                text="",
                segments=[],
                audio_seconds=0.1,
                covered_seconds=0.1,
                model="offline-whisper",
                success=True,
            )
        )
        app = build_headless_app(cfg, eng)
        app._active_screen_b64 = None
        app._incremental_polished_prefix = None
        sess_id = "sess_cloud_flag"
        app._active_session_id = sess_id
        app._context_reconciler.reset(session_id=sess_id)
        app._context_reconciler.add_chunk(0, raw_spoken, session_id=sess_id)
        preview_raw = app._context_reconciler.preview_finalize(tail_text="", language="en", session_id=sess_id)
        # Seed a stale local-only pre-polished cache (cloud_polished=False)
        app._pre_polished_cache = (preview_raw, "stale local unpolished", "quick_grammar", "en", sess_id, "auto", "auto", False)

        mock_svc = MagicMock()
        mock_svc.get_api_key.return_value = ""
        mock_svc.get_groq_api_key.return_value = "gsk_valid_mock_key_123456"
        mock_svc._gemini_invalid_keys = set()
        mock_svc._groq_invalid_keys = set()
        mock_svc.polish_strict_verbatim.return_value = MagicMock(
            success=True, text=wanted, model_used="qwen/qwen3.8-27b", latency_seconds=0.18, uncertain_spans=[]
        )
        app.gemini_transform_service = mock_svc

        app.recorder.is_recording = True
        app.recorder.start_time = time.time() - 2.0
        app.recorder._accumulated_16k_samples = [samples[i : i + 3200] for i in range(0, len(samples), 3200)]
        app.recorder._total_16k_samples = len(samples)
        app.recorder._rolling_chunks_emitted = True
        app._streaming_chunks = [(0, raw_spoken)]
        app._streaming_consumer_done.set()
        app._speculative_tail = {"end_sample": len(samples) - 1600, "text": "", "dur": 0.1, "session_id": sess_id}
        app.recorder.stop = MagicMock(return_value=wav_2s)

        app.on_stop_speech()
        self.assertTrue(app._finished_event.wait(timeout=4.0))
        ok, out_text, _dur, _mode, _app_n, _model, emitted_raw = app._finished_payload["args"]
        self.assertTrue(ok)
        mock_svc.polish_strict_verbatim.assert_called_once()
        self.assertEqual(out_text, wanted)
        self.assertEqual(emitted_raw, preview_raw)


if __name__ == "__main__":
    unittest.main()
