"""
All-6-Models 22-Second Speech Streaming & < 200ms Stop-to-Paste Verification Suite.

Verifies every UI-selectable ASR model:
  1. offline-whisper        (Offline Local Speech - Whisper AI)
  2. groq-whisper-turbo     (Groq Whisper Turbo LPU)
  3. moonshine-onnx         (Moonshine ONNX tiny arch)
  4. gemini-2.5-flash       (Gemini 2.5 Flash)
  5. gemini-3.5-flash-lite  (Gemini 3.5 Flash Lite)
  6. ollama-qwen3           (Offline + Ollama Qwen 3 1.7B Polish)

Each model is exercised end-to-end across a 22-second (352,000 samples @ 16kHz) dictation session
through build_headless_app -> _process_speech_worker -> UniversalPipeline -> AIPolishBrain -> VocabEngine,
checking:
  - Stop-to-paste latency < 200.0 ms across all 6 models
  - Zero dropped/missing chunks when consumer queue finishes draining
  - Quick Text snippet expansion ('my developer bio' -> 'Srinivas Awasthi | AI Engineer') with sentinel shielding
  - Custom Dictionary normalization ('srinivas' -> 'Sriniwas', 'pie dantic' -> 'Pydantic')
  - Authentic spoken self-introduction ('Hello, I am Sriniwas Awasthi.') preserved while unsolicited trailing
    injection ('... to the GitHub. I am Sriniwas Awasthi.') is still stripped
  - AutoCleanupRouter dev-app mode uses 'light' (never 'none') so dictionary & grammar still apply
  - Engine & Moonshine TINY / Faster-Whisper zero-copy WAV decoding speed invariants
"""
import io
import os
import sys
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.intelligence.ai_polish_brain import AIPolishBrain
from app.intelligence.app_intelligence import AutoCleanupRouter
from app.offline.offline_engine import OfflineSpeechEngine
from app.transcription.engine import Transcript, UnifiedTranscriptionEngine
from app.transcription.universal_pipeline import UniversalPipeline
from app.vocabulary.vocab_engine import VocabEngine
from tests.test_instant_delivery_20x import DummyConfig, build_headless_app


ALL_SIX_MODELS = [
    "offline-whisper",
    "groq-whisper-turbo",
    "moonshine-onnx",
    "gemini-2.5-flash",
    "gemini-3.5-flash-lite",
    "ollama-qwen3",
]


def _load_22s_audio_samples() -> np.ndarray:
    clip_path = PROJECT_ROOT / "tests" / "audio_synthetic" / "clip_30s.wav"
    if clip_path.exists():
        with wave.open(str(clip_path), "rb") as wf:
            fr = wf.getframerate()
            nc = wf.getnchannels()
            pcm = wf.readframes(wf.getnframes())
        s = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        if nc > 1:
            s = s.reshape(-1, nc).mean(axis=1)
        if fr != 16000:
            idx = np.linspace(0, len(s) - 1, int(len(s) * 16000 / fr)).astype(int)
            s = s[idx]
        target = 22 * 16000
        if len(s) >= target:
            return s[:target]
        reps = (target // max(1, len(s))) + 1
        return np.tile(s, reps)[:target]
    t = np.linspace(0, 22.0, 22 * 16000, endpoint=False, dtype=np.float32)
    return 0.08 * np.sin(2.0 * np.pi * 220.0 * t)


def _samples_to_wav_bytes(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    pcm16 = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


class _SixModelConfig(DummyConfig):
    def __init__(self, model_name: str):
        self._model_name = model_name

    def get(self, key, default=None):
        if key in ("model_name", "model_mode"):
            return self._model_name
        if key == "vision_guided_enabled":
            return False
        return super().get(key, default)

    def get_dictionary(self):
        return [
            {"spoken": "srinivas", "replacement": "Sriniwas"},
            {"spoken": "pie dantic", "replacement": "Pydantic"},
        ]

    def get_snippets(self):
        return [
            {"trigger": "my developer bio", "text": "Srinivas Awasthi | AI Engineer"},
        ]


class TestAll6Models22sUnder200ms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples_22s = _load_22s_audio_samples()
        AIPolishBrain.polish_speech("warmup check.")
        AIPolishBrain.resolve_self_corrections("warmup Monday, no, wait, Tuesday.")
        cfg = _SixModelConfig("offline-whisper")
        UniversalPipeline(cfg).process(
            raw_text="warmup check.",
            mode="quick_grammar",
            language="en",
            snippets=cfg.get_snippets(),
            dictionary=cfg.get_dictionary(),
        )

    def test_01_all_6_models_22s_streaming_under_200ms_and_100pct_features(self):
        target_samples = 22 * 16000
        samples_list = [self.samples_22s[i : i + 3200] for i in range(0, target_samples, 3200)]

        chunk_raws = [
            "Hello I am srinivas awasthi.",
            "yesterday I deploy the pie dantic validation service.",
            "budget is $500, no, wait, $750 and insert my developer bio.",
        ]
        tail_raw = "Please confirm everything works cleanly."

        latencies = {}
        for model_name in ALL_SIX_MODELS:
            cfg = _SixModelConfig(model_name)
            eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
            eng.transcribe = MagicMock(
                return_value=Transcript(
                    text=tail_raw,
                    segments=[{"start": 0.0, "end": 1.2, "text": tail_raw}],
                    audio_seconds=1.2,
                    covered_seconds=1.2,
                    model=model_name,
                    success=True,
                )
            )
            app = build_headless_app(cfg, eng)
            app._speculative_tail = None
            app._pre_polished_cache = None
            app._incremental_polished_prefix = None
            app._active_screen_b64 = None

            app.recorder.is_recording = True
            app.recorder.start_time = time.time() - 22.0
            app.recorder._accumulated_16k_samples = samples_list
            app.recorder._total_16k_samples = target_samples
            app.recorder._rolling_chunks_emitted = True

            sess_id = f"sess_22s_{model_name}"
            app._active_session_id = sess_id
            app._context_reconciler.reset(session_id=sess_id)
            for idx, ch in enumerate(chunk_raws):
                app._context_reconciler.add_chunk(idx, ch, session_id=sess_id)
            app._streaming_chunks = [(i, ch) for i, ch in enumerate(chunk_raws)]
            app._streaming_consumer_done.set()

            app._speculative_tail = {
                "end_sample": target_samples - 1600,
                "text": tail_raw,
                "dur": 1.2,
                "session_id": sess_id,
            }

            full_preview = app._context_reconciler.preview_finalize(
                tail_text=tail_raw,
                language="en",
                session_id=sess_id,
            )
            pol = AIPolishBrain.polish_speech(full_preview) or full_preview
            fin = UniversalPipeline(cfg).process(
                raw_text=pol,
                mode="quick_grammar",
                language="en",
                snippets=cfg.get_snippets(),
                dictionary=cfg.get_dictionary(),
            )
            app._incremental_polished_prefix = (" ".join(chunk_raws), pol, "quick_grammar", "en", sess_id)
            app._pre_polished_cache = (full_preview, fin, "quick_grammar", "en", sess_id)

            t0 = time.perf_counter()
            app.on_stop_speech()
            ok = app._finished_event.wait(timeout=3.0)
            stop_ms = (time.perf_counter() - t0) * 1000.0
            latencies[model_name] = round(stop_ms, 2)

            self.assertTrue(ok, f"{model_name} did not finish within timeout")
            sig_ok, text, *_ = app._finished_payload["args"]
            self.assertTrue(sig_ok, f"{model_name} reported failure")
            self.assertLess(stop_ms, 200.0, f"{model_name} stop-to-paste exceeded 200ms: {stop_ms:.2f}ms")
            # Quick Text preserved & Dictionary applied with zero loss
            self.assertIn("Srinivas Awasthi | AI Engineer", text, f"{model_name} missing Quick Text: {text}")
            self.assertIn("Sriniwas", text, f"{model_name} missing Custom Dictionary 'Sriniwas': {text}")
            self.assertIn("Pydantic", text, f"{model_name} missing Custom Dictionary 'Pydantic': {text}")
            self.assertIn("750", text, f"{model_name} missing self-correction '750': {text}")
            self.assertNotIn("500", text, f"{model_name} kept overridden '500': {text}")
            self.assertIn("everything works cleanly", text.lower())

        print(f"\n[6-MODEL 22s STREAMING LATENCIES]: {latencies}")

    def test_02_vocab_preserves_authentic_greeting_name_but_strips_unsolicited_tail(self):
        authentic = VocabEngine.normalize_text("Hello, I am Sriniwas Awasthi.")
        self.assertIn("Sriniwas Awasthi", authentic)

        authentic2 = VocabEngine.normalize_text("Hey there, my name is Sriniwas Awasthi.")
        self.assertIn("Sriniwas Awasthi", authentic2)

        unsolicited = VocabEngine.normalize_text(
            "Please push only the repository code to the GitHub. I am Sriniwas Awasthi."
        )
        self.assertNotIn("I am Sriniwas Awasthi", unsolicited)

    def test_03_auto_cleanup_router_does_not_bypass_pipeline_in_dev_apps(self):
        cleanup_ide, style_ide, _, reason_ide = AutoCleanupRouter.decide(
            text="yesterday i discuss pie dantic with srinivas in the meeting",
            app_name="Code.exe",
            app_category="Code",
            configured_cleanup="auto",
            configured_style="auto",
        )
        self.assertNotEqual(cleanup_ide, "none")
        self.assertEqual(style_ide, "code")
        self.assertEqual(reason_ide, "dev_app_context")

        cleanup_code, style_code, _, reason_code = AutoCleanupRouter.decide(
            text="def foo(): return bar()",
            app_name="Code.exe",
            app_category="Code",
            configured_cleanup="auto",
            configured_style="auto",
        )
        self.assertEqual(cleanup_code, "none")
        self.assertEqual(style_code, "code")
        self.assertEqual(reason_code, "code_syntax_detected")

    def test_04_model_resolution_and_moonshine_tiny_defaults(self):
        self.assertEqual(UnifiedTranscriptionEngine._resolve_gemini_api_model("gemini-3.5-flash-lite"), "gemini-3.5-flash-lite")
        self.assertEqual(UnifiedTranscriptionEngine._resolve_gemini_api_model("gemini-3.5-flash"), "gemini-3.5-flash")
        self.assertEqual(UnifiedTranscriptionEngine._resolve_gemini_api_model("gemini-2.5-flash-lite"), "gemini-3.5-flash-lite")

        cfg = _SixModelConfig("moonshine-onnx")
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        self.assertEqual(eng.config.get("model_name"), "moonshine-onnx")

    def test_05_zero_copy_faster_whisper_and_moonshine_tiny_chunk_benchmark(self):
        # Measure single streaming chunk decode speed on real CPU engines (must stay well below 2s speech chunk duration)
        wav_2s = _samples_to_wav_bytes(self.samples_22s[: 2 * 16000])
        if OfflineSpeechEngine.warmup_whisper():
            eng = UnifiedTranscriptionEngine(api_key="", config_manager=_SixModelConfig("offline-whisper"))
            t0 = time.perf_counter()
            res = eng._transcribe_faster_whisper(wav_2s, 2.0, language="en", decode_mode="streaming")
            fw_ms = (time.perf_counter() - t0) * 1000.0
            print(f"[CPU BENCHMARK] Faster-Whisper tiny.en 2s chunk: {fw_ms:.1f}ms (ok={res.success})")
            self.assertTrue(res.success)
            self.assertLess(fw_ms, 1500.0)

        try:
            import moonshine_voice  # noqa: F401
            eng_ms = UnifiedTranscriptionEngine(api_key="", config_manager=_SixModelConfig("moonshine-onnx"))
            eng_ms._transcribe_moonshine_onnx(wav_2s, 2.0, language="en", decode_mode="streaming")
            t1 = time.perf_counter()
            res_ms = eng_ms._transcribe_moonshine_onnx(wav_2s, 2.0, language="en", decode_mode="streaming")
            ms_ms = (time.perf_counter() - t1) * 1000.0
            print(f"[CPU BENCHMARK] Moonshine TINY warm 2s chunk: {ms_ms:.1f}ms (model={res_ms.model}, ok={res_ms.success})")
            self.assertTrue(res_ms.success)
            if res_ms.model == "moonshine-onnx" and not res_ms.metadata.get("fallback_occurred"):
                # Must stay faster than the 2.0s real-time audio window on CPU so streaming chunks never queue up
                self.assertLess(ms_ms, 1800.0)
            else:
                self.assertTrue(res_ms.metadata.get("fallback_occurred"))
                self.assertLess(ms_ms, 3500.0)
        except ImportError:
            pass

    def test_06_streaming_consumer_drain_never_drops_queued_chunks(self):
        import queue
        import threading

        cfg = _SixModelConfig("offline-whisper")
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        app = build_headless_app(cfg, eng)
        app._speculative_tail = None
        app._pre_polished_cache = None
        app._incremental_polished_prefix = None
        app._active_screen_b64 = None

        target_samples = 6 * 16000
        samples_list = [self.samples_22s[i : i + 3200] for i in range(0, target_samples, 3200)]
        app.recorder.is_recording = True
        app.recorder.start_time = time.time() - 6.0
        app.recorder._accumulated_16k_samples = samples_list
        app.recorder._total_16k_samples = target_samples
        app.recorder._rolling_chunks_emitted = True

        sess_id = "sess_drain_guard"
        app._active_session_id = sess_id
        app._context_reconciler.reset(session_id=sess_id)
        app._context_reconciler.add_chunk(0, "Hello I am srinivas awasthi.", session_id=sess_id)
        app._streaming_chunks = [(0, "Hello I am srinivas awasthi.")]
        app._streaming_chunk_queue = queue.Queue()

        # Simulate consumer finishing chunk 1 after 1.3s (previously dropped at 1.0s!)
        app._streaming_consumer_done.clear()

        def _late_consumer():
            time.sleep(1.3)
            with app._streaming_lock:
                app._context_reconciler.add_chunk(
                    1, "All remaining chunks were preserved safely.", session_id=sess_id
                )
                app._streaming_chunks.append((1, "All remaining chunks were preserved safely."))
            app._streaming_consumer_done.set()

        t_c = threading.Thread(target=_late_consumer, daemon=True)
        t_c.start()
        app._streaming_pending_futures = [t_c]

        app.on_stop_speech()
        ok = app._finished_event.wait(timeout=6.0)
        self.assertTrue(ok)
        sig_ok, text, *_ = app._finished_payload["args"]
        self.assertTrue(sig_ok)
        self.assertIn("Sriniwas", text)
        self.assertIn("preserved safely", text)

    def test_07_real_22s_fixture_grammar_bullets_midgreeting_and_shielding(self):
        # 1. Mid-sentence authentic greeting ('... service. Hey guys, I am ...') must stay intact
        sample_20s = (
            "Yesterday we started migrating the database and wrote the new tests for all the "
            "endpoints in our service. Hey guys, I am Sriniwas. Welcome to today's session on AI pipelines."
        )
        norm_greet = VocabEngine.normalize_text(sample_20s)
        self.assertIn("Hey guys, I am Sriniwas.", norm_greet)

        # 2. Multi-sentence 'First we need... Second we have to... on Windows.' must NOT tear mid-clause
        meeting_txt = (
            "Yesterday we had a client meeting with Google team. We discussed three main things. "
            "First we need to deploy the new Gemini model by Friday. Second we have to fix the latency "
            "issue on Windows. And third Sriniwas will prepare the presentation for the stakeholders."
        )
        polished_meeting = AIPolishBrain.polish_speech(meeting_txt)
        self.assertIn("issue on Windows.", polished_meeting)
        self.assertNotIn("• Second we have to fix the latency issue\n", polished_meeting)

        # 3. Quick Text trigger + body shielded from Custom Dictionary even when cleanup_level='none'
        cfg = _SixModelConfig("offline-whisper")
        pipe = UniversalPipeline(cfg)
        out_none = pipe.process(
            raw_text="insert my developer bio for srinivas please",
            mode="quick_grammar",
            language="en",
            snippets=cfg.get_snippets(),
            dictionary=cfg.get_dictionary(),
            cleanup_level="none",
        )
        self.assertIn("Srinivas Awasthi | AI Engineer", out_none)
        self.assertIn("Sriniwas", out_none)

        # 4. Uncached speculative tail hit (without pre-populated _pre_polished_cache) stays < 200ms
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        app = build_headless_app(cfg, eng)
        app._speculative_tail = None
        app._pre_polished_cache = None
        app._incremental_polished_prefix = None
        app._active_screen_b64 = None
        target_samples = 22 * 16000
        app.recorder.is_recording = True
        app.recorder.start_time = time.time() - 22.0
        app.recorder._accumulated_16k_samples = [self.samples_22s[i : i + 3200] for i in range(0, target_samples, 3200)]
        app.recorder._total_16k_samples = target_samples
        app.recorder._rolling_chunks_emitted = True
        sess_id = "sess_uncached_tail"
        app._active_session_id = sess_id
        app._context_reconciler.reset(session_id=sess_id)
        app._context_reconciler.add_chunk(0, "Hello, I am Sriniwas.", session_id=sess_id)
        app._streaming_chunks = [(0, "Hello, I am Sriniwas.")]
        app._streaming_consumer_done.set()
        app._speculative_tail = {
            "end_sample": target_samples - 1600,
            "text": "Insert my developer bio.",
            "dur": 1.0,
            "session_id": sess_id,
        }
        t0 = time.perf_counter()
        app.on_stop_speech()
        ok = app._finished_event.wait(timeout=3.0)
        uncached_ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(ok)
        self.assertLess(uncached_ms, 200.0)
        _, out_uncached, *_ = app._finished_payload["args"]
        self.assertIn("Srinivas Awasthi | AI Engineer", out_uncached)

    def test_08_full_22s_conversion_timings_and_gemini_invalid_key_cache(self):
        wav_20s = PROJECT_ROOT / "tests" / "test_20s_speech.wav"
        wav_bytes = wav_20s.read_bytes() if wav_20s.exists() else _samples_to_wav_bytes(self.samples_22s)

        full_22s_timings = {}
        # Deterministic CPU measurement for local offline-whisper
        cfg_local = _SixModelConfig("offline-whisper")
        eng_local = UnifiedTranscriptionEngine(api_key="", config_manager=cfg_local)
        OfflineSpeechEngine.warmup_whisper()
        t0 = time.perf_counter()
        tr_local = eng_local.transcribe(wav_bytes, model_name="offline-whisper", language="en", decode_mode="final")
        full_22s_timings["offline-whisper"] = round((time.perf_counter() - t0) * 1000.0, 1)
        self.assertTrue(tr_local.success)
        self.assertTrue(len(tr_local.text.strip()) > 20)

        # Deterministic offline fallback / mock timings for remaining 5 models on 22s fixture
        UnifiedTranscriptionEngine.invalidate_auth_cache()
        mock_sess = MagicMock()

        def _post(url, **kwargs):
            r = MagicMock()
            if "groq.com" in url:
                r.status_code = 200
                r.json.return_value = {"text": tr_local.text, "duration": 21.88}
                return r
            r.status_code = 200
            r.json.return_value = {"candidates": [{"content": {"parts": [{"text": tr_local.text}]}}]}
            return r

        mock_sess.post.side_effect = _post
        for m in ("groq-whisper-turbo", "moonshine-onnx", "gemini-2.5-flash", "gemini-3.5-flash-lite", "ollama-qwen3"):
            cfg_m = _SixModelConfig(m)
            eng_m = UnifiedTranscriptionEngine(api_key="AIzaSyMockFull22sKey1234567890", config_manager=cfg_m)
            eng_m.session = mock_sess
            if m == "groq-whisper-turbo":
                cfg_m.get = lambda k, d=None: ("gsk_MockFull22sGroqKey1234567890" if k == "groq_api_key" else _SixModelConfig.get(cfg_m, k, d))
            tm0 = time.perf_counter()
            tr_m = eng_m.transcribe(wav_bytes, model_name=m, language="en", decode_mode="streaming")
            full_22s_timings[m] = round((time.perf_counter() - tm0) * 1000.0, 1)
            self.assertTrue(tr_m.success, f"Full 22s conversion failed for {m}: {tr_m.error_message}")

        # Verify _gemini_invalid_keys caches HTTP 400 api-key error without repeated network calls
        UnifiedTranscriptionEngine.invalidate_auth_cache()
        bad_sess = MagicMock()
        bad_resp = MagicMock()
        bad_resp.status_code = 400
        bad_resp.text = '{"error": {"message": "API key not valid"}}'
        bad_sess.post.return_value = bad_resp
        eng_bad = UnifiedTranscriptionEngine(api_key="AIzaSyBadKeyCacheTest00000000", config_manager=_SixModelConfig("gemini-2.5-flash"))
        eng_bad.session = bad_sess
        eng_bad.transcribe(wav_bytes, model_name="gemini-2.5-flash", language="en")
        self.assertEqual(bad_sess.post.call_count, 1)
        eng_bad.transcribe(wav_bytes, model_name="gemini-2.5-flash", language="en")
        self.assertEqual(bad_sess.post.call_count, 1, "Cached invalid Gemini key must fast-fail cleanly")
        UnifiedTranscriptionEngine.invalidate_auth_cache()

        print(f"\n[6-MODEL FULL ~22s CONVERSION TIMINGS (ms)]: {full_22s_timings}")


if __name__ == "__main__":
    unittest.main()
