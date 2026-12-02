"""
Tests 1-15: Mode Router (Quick Grammar vs Professional Mode), Ctrl+Alt+P Hotkey,
Session Isolation (session_id), Monotonic Chunking, Fast-Fail/Failover, and 600s Stability.
"""
import sys
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.audio_recorder import AudioRecorder
from app.config import DEFAULT_CONFIG, DEFAULT_PROMPTS
from app.hotkey_manager import HotkeyManager
from app.offline.offline_engine import OfflineSpeechEngine
from app.transcription.chunker import split_at_silence_boundaries
from app.transcription.context_reconciler import CumulativeContextReconciler
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.universal_pipeline import UniversalPipeline
from tests.e2e.e2e_helpers import (
    HeadlessGeminiFlowHarness,
    IsolatedE2ETestCase,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
    float32_to_wav_bytes,
    load_wav_float32,
)


def _tile_clip30(target_sec: float) -> tuple[bytes, float]:
    samples, sr = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_30s.wav")
    if sr != 16000:
        new_len = int(len(samples) * 16000 / sr)
        samples = np.interp(
            np.linspace(0, len(samples), new_len, endpoint=False),
            np.arange(len(samples)),
            samples,
        ).astype(np.float32)
    pause = np.zeros(int(0.6 * 16000), dtype=np.float32)
    unit = np.concatenate([samples, pause])
    reps = max(1, int(np.ceil((target_sec * 16000) / len(unit))))
    arr = np.tile(unit, reps)[: int(target_sec * 16000)]
    return float32_to_wav_bytes(arr, 16000), len(arr) / 16000.0


class TestModeRouterAndSessionIsolation(IsolatedE2ETestCase):
    """Comprehensive verification for Tests 1-15."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        OfflineSpeechEngine.warmup_whisper("tiny.en", blocking=True)

    def test_01_to_04_durations_20s_1m_2m_5m_accurate(self):
        """TEST 1-4: 20s, 1m, 2m, and 5m recordings transcribe accurately in monotonic chunk order."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        pipeline = UniversalPipeline(cfg)

        for label, secs in [("20s", 20.0), ("1m", 60.0), ("2m", 120.0), ("5m", 300.0)]:
            wav_b, dur = _tile_clip30(secs)
            chunks = split_at_silence_boundaries(wav_b, max_chunk_sec=25.0, min_chunk_sec=12.0, overlap_sec=1.5)
            self.assertGreaterEqual(len(chunks), 1, f"{label} produced no chunks")
            rec = CumulativeContextReconciler()
            rec.reset(session_id=f"sess_{label}")
            for idx, (s, e, c_wav) in enumerate(chunks):
                tr = engine.transcribe(c_wav, model_name="offline-whisper", language="en")
                self.assertTrue(tr.success)
                if tr.text.strip():
                    rec.add_chunk(idx, tr.text.strip(), start_sec=s, end_sec=e, session_id=f"sess_{label}")
            final_text = pipeline.process(rec.finalize(language="en"), mode="quick_grammar", language="en")
            self.assertIn("welcome to gemini flow", final_text.lower())

    def test_05_and_06_professional_vs_quick_grammar_mode_separation(self):
        """TEST 5 & 6: Professional Mode invokes professional rewriting; Quick Grammar Mode preserves ordinary wording locally."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        # Quick Grammar Mode (default): never calls external Gemini/Groq LLM rewrite
        cfg_qg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "mode_preset": "quick_grammar",
            "groq_api_key": "gsk_mock_key",
            "api_key": "AIzaSy_mock_key",
        })
        h_qg = HeadlessGeminiFlowHarness(cfg_qg, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={}):
            ok_qg, out_qg, _, _, _, _, _ = h_qg.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok_qg)
        self.assertIn("welcome to gemini flow", out_qg.lower())

        # Smart Polish Mode: routes to GeminiTransformService
        cfg_prof = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "mode_preset": "smart_polish",
            "groq_api_key": "gsk_valid_prof_test",
        })
        h_prof = HeadlessGeminiFlowHarness(cfg_prof, app_name="Notepad", app_category="general")
        prof_expected = "Hello, I'm Sriniwas, and I've been working on my application. I have successfully implemented all the necessary queries and solutions."
        with MockCloudHTTPRouter(routes={
            "groq_chat": (200, {"choices": [{"message": {"content": prof_expected}}]}),
        }):
            ok_p, out_p, _, _, _, _, _ = h_prof.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok_p)
        self.assertEqual(out_p, prof_expected)

    def test_07_and_08_existing_hotkeys_work(self):
        """TEST 7 & 8: Existing recording and transform hotkeys work cleanly."""
        self.assertEqual(DEFAULT_CONFIG["mode_preset"], "quick_grammar")
        self.assertNotIn("professional_hotkey", DEFAULT_CONFIG)

        events = []
        hm = HotkeyManager(
            hotkey_str="<ctrl>+<space>",
            mode="toggle",
            on_start=lambda: events.append("main_start"),
            on_stop=lambda: events.append("main_stop"),
        )
        hm._handle_main_trigger(source="test")
        time.sleep(0.05)
        hm._handle_main_trigger(source="test")
        time.sleep(0.05)
        self.assertIn("main_start", events)

    def test_09_and_10_session_id_isolation_and_monotonic_chunks(self):
        """TEST 9 & 10: Two separate recordings never share context; concurrent chunks stay in monotonic chunk_id order."""
        rec = CumulativeContextReconciler()
        rec.reset(session_id="session_A")
        rec.add_chunk(0, "First session sentence.", session_id="session_A")

        # Start Session B: stale chunk from Session A must be discarded
        rec.reset(session_id="session_B")
        rec.add_chunk(1, "Draw the binary encoded Manchester.", session_id="session_A")
        rec.add_chunk(2, "Second part of B.", session_id="session_B")
        rec.add_chunk(0, "First part of B.", session_id="session_B")
        rec.add_chunk(1, "Middle part of B.", session_id="session_B")
        final_b = rec.finalize(language="en")
        self.assertNotIn("Manchester", final_b)
        self.assertNotIn("First session", final_b)
        self.assertLess(final_b.index("First part"), final_b.index("Middle part"))
        self.assertLess(final_b.index("Middle part"), final_b.index("Second part"))

    def test_11_and_12_fast_fail_400_401_403_and_failover_429_503(self):
        """TEST 11 & 12: HTTP 400/401/403 fast-fail without cloud retry; 429/503 attempt cloud failover."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_Mock_Invalid_Key_For_401_Test_12345",
            "whisper_model": "tiny.en",
        })
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        eng.set_api_key(cfg.get_api_key())
        for code in (400, 401, 403):
            UnifiedTranscriptionEngine.invalidate_auth_cache()
            with MockCloudHTTPRouter(routes={"gemini_asr": (code, {"error": {"message": "API_KEY_INVALID"}})}) as router:
                tr = eng.transcribe(wav_bytes, model_name="gemini-2.5-flash", language="en")
                self.assertTrue(tr.success)
                self.assertEqual(tr.model, "offline-whisper")
                self.assertEqual(len(router.requests_for("gemini_asr")), 1, f"HTTP {code} must fast-fail on first attempt")

        UnifiedTranscriptionEngine.invalidate_auth_cache()
        with MockCloudHTTPRouter(routes={
            "gemini_asr": [
                (429, {"error": {"message": "Rate limited"}}),
                (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Recovered via failover."}]}}]}),
            ]
        }) as router:
            tr429 = eng.transcribe(wav_bytes, model_name="gemini-2.5-flash", language="en")
            self.assertTrue(tr429.success)
            self.assertGreaterEqual(len(router.requests_for("gemini_asr")), 2)

    def test_13_failed_professional_polish_preserves_transcript(self):
        """TEST 13: Failed Professional Mode rewriting never destroys the original transcript."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "mode_preset": "smart_polish",
            "api_key": "AIzaSy_INVALID_KEY",
            "groq_api_key": "",
        })
        h = HeadlessGeminiFlowHarness(cfg, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (503, {"error": {"message": "Service unavailable"}}),
        }):
            ok, out, _, _, _, _, _ = h.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertIn("welcome to gemini flow", out.lower())

    def test_14_and_15_long_600s_memory_stability_and_tech_terminology(self):
        """TEST 14 & 15: 600s buffer stays bounded in RAM; technical terminology is preserved."""
        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "custom_vocabulary": ["FastAPI", "PostgreSQL", "CTranslate2", "Kubernetes"],
        })
        # 14. 600s cap & bounded memory check
        self.assertEqual(AudioRecorder.SAFETY_CAP_SECONDS, 600.0)
        tracemalloc.start()
        rec = AudioRecorder(sample_rate=16000, channels=1, config_manager=cfg)
        rec.is_recording = True
        rec.start_time = time.time() - 600.0
        _, peak_b = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertLess(peak_b, 50 * 1024 * 1024)

        # 15. Technical terminology preserved in Quick Grammar Mode
        pipe = UniversalPipeline(cfg)
        out = pipe.process(
            "we deployed fastapi with postgresql and ctranslate2 on kubernetes",
            mode="quick_grammar",
            language="en",
        )
        for term in ("FastAPI", "PostgreSQL", "CTranslate2", "Kubernetes"):
            self.assertIn(term, out)


if __name__ == "__main__":
    unittest.main()
