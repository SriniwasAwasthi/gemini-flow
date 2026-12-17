"""
Regression tests for speech-to-text word retention, quiet-speech VAD rescue,
phonetic-guard safety against false word substitutions, and Cleanup Mode /
Writing Style UI persistence in SettingsDialog.
"""
import io
import sys
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.e2e.e2e_helpers  # noqa: F401
from tests.e2e.e2e_helpers import IsolatedE2ETestCase
from PyQt6.QtWidgets import QApplication

from app.audio_recorder import AudioRecorder
from app.gemini_engine import GeminiEngine
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.universal_pipeline import (
    ContextualSelfCorrectionEngine,
    UniversalPipeline,
    phonetic_repair_uncertain_terms,
)
from app.vocabulary.vocab_engine import VocabularyEngine
from app.ui.settings_dialog import SettingsDialog


def _make_wav(duration_sec: float = 1.5, freq_hz: float = 220.0, amp: float = 0.25, sr: int = 16000) -> bytes:
    t = np.linspace(0, duration_sec, int(sr * duration_sec), endpoint=False)
    pcm = (np.sin(2 * np.pi * freq_hz * t) * amp * 32767).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class TestSTTFidelityAndVerbatimControls(IsolatedE2ETestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        VocabularyEngine._cached_instance = None

    def tearDown(self):
        VocabularyEngine._cached_instance = None
        super().tearDown()

    def test_groq_retains_confident_segments_and_flags_dropped_segments(self):
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {"groq_api_key": "gsk_test_key_123456"}.get(k, d)
        cfg.get_groq_api_key.return_value = "gsk_test_key_123456"
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        wav = _make_wav(2.0, amp=0.25)

        # Case 1: Borderline no_speech_prob=0.65 with confident avg_logprob=-0.35 MUST NOT be dropped
        mock_resp_keep = MagicMock()
        mock_resp_keep.status_code = 200
        mock_resp_keep.json.return_value = {
            "text": "Keep every spoken word.",
            "language": "en",
            "duration": 2.0,
            "segments": [
                {"text": "Keep every", "no_speech_prob": 0.12, "avg_logprob": -0.20, "compression_ratio": 1.1},
                {"text": "spoken word.", "no_speech_prob": 0.65, "avg_logprob": -0.35, "compression_ratio": 1.1},
            ],
        }
        with patch.object(eng.session, "post", return_value=mock_resp_keep):
            res_keep = eng._transcribe_groq(wav, 2.0)
        self.assertTrue(res_keep.success)
        self.assertEqual(res_keep.text, "Keep every spoken word.")
        self.assertNotIn("dropped_segments", res_keep.metadata)

        # Case 2: Actually dropped segment (ns_prob=0.90) triggers low_confidence + completeness_gap flags
        mock_resp_drop = MagicMock()
        mock_resp_drop.status_code = 200
        mock_resp_drop.json.return_value = {
            "text": "First part.",
            "language": "en",
            "duration": 2.0,
            "segments": [
                {"text": "First part.", "no_speech_prob": 0.10, "avg_logprob": -0.20, "compression_ratio": 1.1},
                {"text": "ghost", "no_speech_prob": 0.90, "avg_logprob": -1.40, "compression_ratio": 1.1},
            ],
        }
        with patch.object(eng.session, "post", return_value=mock_resp_drop):
            res_drop = eng._transcribe_groq(wav, 2.0)
        self.assertEqual(res_drop.metadata.get("dropped_segments"), 1)
        self.assertTrue(res_drop.metadata.get("low_confidence"))
        self.assertTrue(res_drop.metadata.get("completeness_gap"))

    def test_quiet_speech_vad_rescue_accepts_low_amplitude_speech(self):
        rec = AudioRecorder()
        t = np.linspace(0, 1.0, 16000, endpoint=False)
        # Quiet 220 Hz tonal signal with peak ~0.0012 (between 0.0010 and 0.0015)
        quiet_sig = (np.sin(2 * np.pi * 220.0 * t) * 0.0012).astype(np.float32)

        call_count = {"n": 0}

        def _fake_timestamps(samples, vad_opt):
            call_count["n"] += 1
            # First pass on unnormalized quiet audio misses; second pass on normalized copy detects speech
            return [] if call_count["n"] == 1 else [{"start": 1000, "end": 14000}]

        with patch("faster_whisper.vad.get_speech_timestamps", side_effect=_fake_timestamps):
            ok, ts = rec._check_speech_vad(quiet_sig)
        self.assertTrue(ok)
        self.assertEqual(ts, [{"start": 1000, "end": 14000}])

    def test_phonetic_repair_never_overwrites_common_english_words(self):
        ve = VocabularyEngine.get_instance()
        ve.add_entry("Redis", ["red is"], category="Programming")
        ve.add_entry("cache", ["cash"], category="Technical")
        ve.add_entry("Kubernetes", ["kubernetis"], category="Programming")
        ve.add_pair("srinivas", "Sriniwas", category="Personal", auto_learned=True)

        # Common English words ('reads', 'case') must NOT be replaced by 'Redis' / 'cache'
        unchanged = phonetic_repair_uncertain_terms(
            "He reads the file in that case.",
            vocab_engine=ve,
            app_scope="prose",
        )
        self.assertEqual(unchanged, "He reads the file in that case.")

        # Genuine typos/proper-noun variants still repair cleanly
        repaired = phonetic_repair_uncertain_terms(
            "Deploy kubernetis with sreenivas today.",
            vocab_engine=ve,
            app_scope="global",
        )
        self.assertIn("Kubernetes", repaired)
        self.assertIn("Sriniwas", repaired)

    def test_self_correction_preserves_normal_clauses_with_cue_words(self):
        # Normal prose containing 'or no', 'I mean', 'correction' without pause/restart must not drop leading words
        for sent in (
            "Yes or no I think it works.",
            "This is a correction for the previous bug.",
            "What I mean is it fails silently.",
        ):
            out = ContextualSelfCorrectionEngine.resolve(sent)
            self.assertEqual(out, sent)

        # Real restarts with pause/cue continue to collapse properly
        self.assertEqual(
            ContextualSelfCorrectionEngine.resolve("Make it blue, no wait, make it green."),
            "Make it green.",
        )
        self.assertEqual(
            ContextualSelfCorrectionEngine.resolve("Make it blue. Actually, make it green."),
            "Make it green.",
        )

    def test_settings_dialog_exposes_and_persists_cleanup_level_and_style(self):
        cfg = self.workspace.create_config({"cleanup_level": "none", "writing_style": "formal"})
        gem = GeminiEngine(api_key="")
        sd = SettingsDialog(cfg, gem)
        try:
            self.assertTrue(hasattr(sd, "cleanup_level_combo"))
            self.assertTrue(hasattr(sd, "writing_style_combo"))
            self.assertEqual(sd.cleanup_level_combo.currentData(), "none")
            self.assertEqual(sd.writing_style_combo.currentData(), "formal")

            idx_light = sd.cleanup_level_combo.findData("light")
            sd.cleanup_level_combo.setCurrentIndex(idx_light)
            idx_casual = sd.writing_style_combo.findData("casual")
            sd.writing_style_combo.setCurrentIndex(idx_casual)
            sd.save_settings()

            self.assertEqual(cfg.get("cleanup_level"), "light")
            self.assertEqual(cfg.get("writing_style"), "casual")

            # Verify 'none' verbatim mode preserves exact wording in UniversalPipeline
            pipe = UniversalPipeline(cfg)
            exact = pipe.process(
                "What I mean is actually please check if he reads that case",
                cleanup_level="none",
                auto_routed=False,
            )
            self.assertEqual(exact, "What I mean is actually please check if he reads that case")
        finally:
            sd.close()

    def test_smart_auto_cleanup_and_all_adaptive_styles_zero_config(self):
        from app.intelligence.app_intelligence import AppIntelligenceManager, AutoCleanupRouter

        mgr = AppIntelligenceManager()
        wa_ctx = mgr.resolve_context("chrome.exe", "WhatsApp - Google Chrome")
        self.assertEqual(wa_ctx.category, "communication")

        gmail_ctx = mgr.resolve_context("chrome.exe", "Inbox - Gmail - Google Chrome")
        self.assertEqual(gmail_ctx.category, "email")

        # Zero-config default Auto routing picks context-appropriate level + style automatically
        lvl_chat, st_chat, _, _ = AutoCleanupRouter.decide(
            "hey um see you at 5", app_context=wa_ctx, configured_cleanup="auto", configured_style="auto"
        )
        self.assertEqual((lvl_chat, st_chat), ("light", "casual"))

        lvl_mail, st_mail, _, _ = AutoCleanupRouter.decide(
            "um please review the server_config.py file before tomorrow morning",
            app_context=gmail_ctx,
            configured_cleanup="auto",
            configured_style="auto",
        )
        self.assertEqual((lvl_mail, st_mail), ("medium", "formal"))

        lvl_code, st_code, _, _ = AutoCleanupRouter.decide(
            "getUserProfile", app_name="VS Code", app_category="dev", configured_cleanup="auto", configured_style="auto"
        )
        self.assertEqual((lvl_code, st_code), ("none", "code"))

        # Explicit & adaptive styles work consistently in UniversalPipeline without manual toggling
        cfg = self.workspace.create_config({"cleanup_level": "auto", "writing_style": "auto"})
        pipe = UniversalPipeline(cfg)

        out_formal = pipe.process("the deployment finished on time", cleanup_level="medium", writing_style="formal", auto_routed=False)
        self.assertEqual(out_formal, "The deployment finished on time.")

        out_casual = pipe.process("see you in five minutes", cleanup_level="light", writing_style="casual", auto_routed=False)
        self.assertEqual(out_casual, "See you in five minutes")

        out_vcasual = pipe.process("sounds good to me", cleanup_level="light", writing_style="very_casual", auto_routed=False)
        self.assertEqual(out_vcasual, "Sounds good to me")

        out_excited = pipe.process("we shipped the release today!", cleanup_level="light", writing_style="excited", auto_routed=False)
        self.assertEqual(out_excited, "We shipped the release today!")

        out_verbatim = pipe.process("um ah exact words here", cleanup_level="none", writing_style="auto", auto_routed=False)
        self.assertEqual(out_verbatim, "um ah exact words here")


if __name__ == "__main__":
    unittest.main()
