"""
Opaque-Box, Requirement-Driven 4-Tier E2E Production Readiness Suite for Wisper (Gemini Flow).

Covers Features F1-F6 across:
- Tier 1: TestProdReadinessTier1FeatureCoverage (27 tests)
- Tier 2: TestProdReadinessTier2BoundaryCorner (27 tests)
- Tier 3: TestProdReadinessTier3Pairwise (15 tests)
- Tier 4: TestProdReadinessTier4RealWorldScenarios (6 tests)
Total: 75 tests.

Canonical invocation:
    E:\\PYTHON\\python.exe -m unittest tests/e2e/test_production_readiness_e2e.py -v
"""
import io
import json
import os
import re
import sys
import threading
import time
import unittest
import unittest.mock
import urllib.error
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")
os.environ.setdefault("KMP_BLOCKTIME", "0")

import numpy as np
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# CRITICAL: Import e2e_helpers BEFORE any app.* module so runtime/gemini_flow.log is never touched
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    HeadlessGeminiFlowHarness,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
    _reset_global_caches,
    build_duration_wav_bytes,
    feed_wav_via_recorder_callback,
    float32_to_wav_bytes,
    load_wav_float32,
)


def _load_16k_samples(wav_name: str) -> np.ndarray:
    """Loads a WAV file from tests/audio_synthetic and resamples to 16 kHz mono float32."""
    from app.audio_recorder import resample_to_16k_mono

    samples, sr = load_wav_float32(SYNTHETIC_AUDIO_DIR / wav_name)
    if sr != 16000:
        res = resample_to_16k_mono(samples, orig_sr=sr)
        samples = res[0] if isinstance(res, tuple) else res
    return samples.astype(np.float32)


def _init_streaming_state(app: Any, session_id: str = "e2e_stream_sess") -> None:
    """Initializes streaming events, caches, and reconciler on HeadlessGeminiFlowHarness.app."""
    app._streaming_consumer_done = threading.Event()
    app._streaming_tail_done = threading.Event()
    app._streaming_stop_event = threading.Event()
    app._streaming_finalized_text = ""
    app._streaming_tail_text = ""
    app._streaming_tail_dur = 0.0
    app._streaming_tail_launched = False
    app._speculative_tail = None
    app._pre_polished_cache = None
    app._active_session_id = session_id
    app._context_reconciler.reset(session_id=session_id)


def _attach_full_stop_listener(harness: HeadlessGeminiFlowHarness) -> threading.Event:
    """Connects signals.finished directly to _on_transcription_finished + Event for <200ms stop-to-paste timing."""
    from PyQt6.QtCore import Qt

    done_evt = threading.Event()

    def _on_sig_finished(*args):
        try:
            with unittest.mock.patch("pyperclip.copy"), unittest.mock.patch("pyperclip.paste", return_value=""):
                harness.app._on_transcription_finished(*args)
        finally:
            done_evt.set()

    harness.app.signals.finished.connect(_on_sig_finished, Qt.ConnectionType.DirectConnection)
    return done_evt


def _make_fake_whisper_model(default_text: str = "Simulated whisper output."):
    """Creates a minimal fake WhisperModel recording every transcribe() call kwargs."""

    class _FakeSeg:
        def __init__(self, text: str, start: float = 0.0, end: float = 1.0):
            self.text = text
            self.start = start
            self.end = end

    class _FakeInfo:
        language = "en"
        duration = 1.0

    class _FakeModel:
        def __init__(self):
            self.calls: List[Dict[str, Any]] = []

        def transcribe(self, audio_source, **kwargs):
            self.calls.append(dict(kwargs))
            return iter([_FakeSeg(default_text)]), _FakeInfo()

    return _FakeModel()


def _make_tone_16k(freq_hz: float, duration_sec: float, target_rms: float) -> np.ndarray:
    """Generates a deterministic pure sine wave at 16 kHz scaled to `target_rms`."""
    n = int(round(duration_sec * 16000))
    t = np.arange(n, dtype=np.float32) / 16000.0
    wave_arr = np.sin(2.0 * np.pi * freq_hz * t).astype(np.float32)
    cur_rms = float(np.sqrt(np.mean(wave_arr ** 2) + 1e-12))
    return (wave_arr * (target_rms / cur_rms)).astype(np.float32)


def _stop_recorder_threads(recorder: Any) -> None:
    """Ensures any background AudioRecorder writer thread is stopped cleanly before teardown."""
    try:
        recorder.is_recording = False
        if hasattr(recorder, "_stop_event") and recorder._stop_event is not None:
            recorder._stop_event.set()
        wt = getattr(recorder, "_writer_thread", None)
        if wt is not None and wt.is_alive():
            wt.join(timeout=2.0)
    except Exception:
        pass


def _stream_samples_through_app(
    harness: HeadlessGeminiFlowHarness,
    samples_16k: np.ndarray,
    session_id: str,
    trailing_silence_sec: float = 1.0,
    min_expected_chunks: int = 2,
    feed_block_sec: float = 0.5,
    feed_interval_sec: float = 0.08,
    wait_timeout: float = 12.0,
) -> None:
    """
    Feeds 16 kHz speech samples into recorder while real _start_streaming_chunk_worker runs,
    then appends trailing silence and waits for streaming chunks & queue to drain.
    """
    app = harness.app
    rec = app.recorder
    _init_streaming_state(app, session_id=session_id)
    rec.is_recording = True
    rec.start_time = time.time()
    rec._accumulated_16k_samples = []
    rec._total_16k_samples = 0
    rec._pruned_16k_samples = 0
    rec._last_chunk_sample_offset = 0
    rec._cursor_sample_offset = 0
    rec._chunk_list_idx = 0
    rec._chunk_inner_offset = 0
    rec._known_list_len = 0
    rec._first_chunk_ref = None
    rec._rolling_chunks_emitted = False
    rec._last_no_pause_cursor = -1
    rec._last_no_pause_total = 0

    app._start_streaming_chunk_worker()

    step = max(1600, int(feed_block_sec * 16000))
    for i in range(0, len(samples_16k), step):
        blk = samples_16k[i:i + step]
        with rec._buffer_lock:
            rec._accumulated_16k_samples.append(blk)
            rec._total_16k_samples += len(blk)
            rec._known_list_len = len(rec._accumulated_16k_samples)
            if rec._first_chunk_ref is None and rec._accumulated_16k_samples:
                rec._first_chunk_ref = rec._accumulated_16k_samples[0]
        time.sleep(feed_interval_sec)

    if trailing_silence_sec > 0:
        sil = np.zeros(int(trailing_silence_sec * 16000), dtype=np.float32)
        with rec._buffer_lock:
            rec._accumulated_16k_samples.append(sil)
            rec._total_16k_samples += len(sil)
            rec._known_list_len = len(rec._accumulated_16k_samples)

    effective_wait = max(float(wait_timeout), (len(samples_16k) / 16000.0) + float(trailing_silence_sec) + 4.0)
    deadline = time.time() + effective_wait
    while time.time() < deadline:
        with app._streaming_lock:
            cnt = len(app._streaming_chunks)
        q_empty = app._streaming_chunk_queue.empty() if app._streaming_chunk_queue is not None else True
        spec_idle = not getattr(app, "_speculative_tail_in_flight", False)
        if cnt >= min_expected_chunks and q_empty and app._streaming_chunk_queue.unfinished_tasks == 0 and spec_idle:
            # Give _streaming_loop one cycle to process any trailing pause / speculative tail
            time.sleep(0.45)
            if (
                app._streaming_chunk_queue.unfinished_tasks == 0
                and not getattr(app, "_speculative_tail_in_flight", False)
            ):
                break
        time.sleep(0.05)


# =============================================================================
# TIER 1: FEATURE COVERAGE (27 tests across F1-F5 + F6 telemetry)
# =============================================================================
class TestProdReadinessTier1FeatureCoverage(IsolatedE2ETestCase):
    """Tier 1: Isolated requirement-driven feature coverage across F1-F5."""

    def setUp(self) -> None:
        super().setUp()
        _reset_global_caches()
        from app.offline.offline_engine import OfflineSpeechEngine
        OfflineSpeechEngine.get_whisper_model("tiny.en")

    def tearDown(self) -> None:
        _reset_global_caches()
        super().tearDown()

    # --- F1: Latency Verification (5 tests) ---

    def test_t1_f1_1_streaming_stop_to_paste_under_200ms_uncached(self):
        """F1.1: Uncached streaming on_stop_speech() -> signals.finished -> paste_text() < 200 ms."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager
        from app.intelligence.ollama_engine import OllamaEngine

        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "enable_marathon_streaming": True,
            "play_sounds": False,
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
            "auto_paste": True,
            "auto_learn_enabled": False,
            "api_key": "",
            "groq_api_key": "",
        })
        harness = HeadlessGeminiFlowHarness(cfg, app_name="Notepad", app_category="general")
        done_evt = _attach_full_stop_listener(harness)
        samples = _load_16k_samples("clip_30s.wav")[: 12 * 16000]

        fake_ctx = AppContext(
            app_name="Notepad",
            category="general",
            preferred_model="offline-whisper",
            tone_directive="Clear.",
            formatting_directive="Punctuation.",
        )

        # Warm Ollama probe once outside timing window? No — test actual cached Ollama availability contract!
        OllamaEngine._is_available = None
        with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
            with unittest.mock.patch("winsound.Beep"):
                _stream_samples_through_app(
                    harness,
                    samples,
                    session_id="t1_f1_1",
                    trailing_silence_sec=1.2,
                    min_expected_chunks=2,
                )
                # Ensure tail was captured or no trailing speech remains, and FORCE un-cached post-ASR path
                harness.app._pre_polished_cache = None
                self.assertIsNone(harness.app._pre_polished_cache)

                t_stop = time.perf_counter()
                harness.app.on_stop_speech()
                finished_ok = done_evt.wait(timeout=5.0)
                stop_to_paste_ms = (time.perf_counter() - t_stop) * 1000.0

        harness.app._streaming_consumer_done.wait(timeout=2.0)
        harness.app._streaming_tail_done.wait(timeout=2.0)
        _stop_recorder_threads(harness.app.recorder)

        self.assertTrue(finished_ok, "Timed out waiting for streaming stop delivery")
        self.assertGreaterEqual(len(harness.app.text_injector.pasted_texts), 1)
        pasted = harness.app.text_injector.pasted_texts[-1][0]
        self.assertGreater(len(pasted.strip()), 15)
        self.assertLess(stop_to_paste_ms, 200.0, f"Uncached stop-to-paste took {stop_to_paste_ms:.1f}ms (>= 200ms)")

    def test_t1_f1_2_spoken_command_matching_under_1ms(self):
        """F1.2: match_spoken_command executes in < 1.0 ms across commands, actions, and normal speech."""
        from app.commands import match_spoken_command

        probes = [
            ("summarize this quarterly report", True, "summarize"),
            ("bullet point: deploy build tonight", True, "bullet_point"),
            ("cancel dictation", True, "cancel_dictation"),
            ("we need to summarize our quarterly metrics tomorrow", False, None),
            ("let us start the meeting now and review the schedule", False, None),
        ]
        # Warm import/regex module state once, then verify per-call time
        match_spoken_command("warmup check")
        max_ms = 0.0
        for utterance, expect_match, expected_id in probes:
            t0 = time.perf_counter()
            res = match_spoken_command(utterance, selected_text="sample")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            max_ms = max(max_ms, elapsed_ms)
            if expect_match:
                self.assertIsNotNone(res, f"Expected match for {utterance!r}")
                self.assertEqual(res[0].id, expected_id)
            else:
                self.assertIsNone(res, f"Unexpected command match for {utterance!r}")
        self.assertLess(max_ms, 1.0, f"match_spoken_command took {max_ms:.3f}ms (>= 1.0ms)")

    def test_t1_f1_3_uncached_post_asr_pipeline_under_20ms(self):
        """F1.3: Uncached VocabEngine -> AIPolishBrain -> UniversalPipeline.process runs in < 20.0 ms."""
        from app.intelligence.ai_polish_brain import AIPolishBrain
        from app.transcription.universal_pipeline import UniversalPipeline
        from app.vocabulary.vocab_engine import VocabEngine

        cfg = self.workspace.create_config({
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
            "custom_vocabulary": ["Pydantic", "FastAPI"],
            "dictionary": [{"spoken": "pie dantic", "replacement": "Pydantic"}],
            "snippets": [{"trigger": "license header", "content": "// MIT 2026"}],
        })
        ve = VocabEngine.get_instance()
        pipe = UniversalPipeline(cfg)
        raw = (
            "um yesterday i go to the architecture review meeting and we discuss pie dantic schemas "
            "and fast api endpoints before deploying the release and please insert license header"
        )

        t0 = time.perf_counter()
        norm = ve.normalize(raw)
        polished = AIPolishBrain.polish_speech(norm) or norm
        final = pipe.process(
            raw_text=polished,
            mode="quick_grammar",
            language="en",
            snippets=cfg.get_snippets(),
            dictionary=cfg.get_dictionary(),
            cleanup_level="light",
            app_name="Notepad",
            app_category="general",
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertIn("Pydantic", final)
        self.assertIn("// MIT 2026", final)
        self.assertLess(elapsed_ms, 20.0, f"Post-ASR pipeline took {elapsed_ms:.2f}ms (>= 20.0ms)")

    def test_t1_f1_4_tiny_en_chunk_bounds_and_tail_streaming_mode(self):
        """F1.4: tiny.en streams 2.0-3.2s chunks (vad_filter=False) and passes decode_mode='streaming' on tail."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager

        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "enable_marathon_streaming": True,
            "play_sounds": False,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        done_evt = _attach_full_stop_listener(harness)
        samples = _load_16k_samples("clip_5s.wav")
        combined = np.concatenate([samples, np.zeros(int(0.8 * 16000), dtype=np.float32), samples[: int(1.0 * 16000)]])

        captured_calls: List[Dict[str, Any]] = []
        orig_transcribe = harness.app.transcription_engine.transcribe

        def _spy_transcribe(wav_path_or_bytes, **kwargs):
            from app.transcription.chunker import get_audio_info
            dur = 0.0
            if isinstance(wav_path_or_bytes, (bytes, bytearray)):
                try:
                    dur, _, _, _ = get_audio_info(bytes(wav_path_or_bytes))
                except Exception:
                    pass
            captured_calls.append({"dur": dur, **kwargs})
            return orig_transcribe(wav_path_or_bytes, **kwargs)

        fake_ctx = AppContext("Notepad", "general", "offline-whisper", "Clear.", "Punctuation.")
        with unittest.mock.patch.object(harness.app.transcription_engine, "transcribe", side_effect=_spy_transcribe):
            with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
                with unittest.mock.patch("winsound.Beep"):
                    _stream_samples_through_app(
                        harness,
                        combined,
                        session_id="t1_f1_4",
                        trailing_silence_sec=0.0,
                        min_expected_chunks=1,
                        feed_block_sec=0.5,
                        feed_interval_sec=0.08,
                    )
                    harness.app.on_stop_speech()
                    done_evt.wait(timeout=6.0)

        harness.app._streaming_consumer_done.wait(timeout=2.0)
        harness.app._streaming_tail_done.wait(timeout=2.0)
        _stop_recorder_threads(harness.app.recorder)

        streaming_calls = [c for c in captured_calls if c.get("decode_mode") == "streaming"]
        self.assertGreaterEqual(len(streaming_calls), 1, f"Expected streaming calls, got {captured_calls}")
        # Check streaming chunk max duration <= 3.5s so tiny.en skips Silero VAD overhead
        first_chunk_calls = [c for c in captured_calls if c["dur"] >= 1.8]
        self.assertTrue(first_chunk_calls, "No streaming chunks emitted")
        for c in first_chunk_calls:
            if c.get("decode_mode") != "final":
                self.assertLess(c["dur"], 3.5, f"tiny.en chunk duration {c['dur']:.2f}s >= 3.5s")
        # Every tail/speculative call (dur < 1.8s) must also pass decode_mode='streaming'
        tail_calls = [c for c in captured_calls if 0.2 <= c["dur"] < 1.8]
        for tc in tail_calls:
            self.assertEqual(tc.get("decode_mode"), "streaming", f"Tail call omitted decode_mode='streaming': {tc}")

    def test_t1_f1_5_transcript_telemetry_contract(self):
        """F1.5: Transcript.metadata and app._last_timing_metrics satisfy telemetry contract."""
        from app.transcription.contract import STAGE_TIMING_KEYS, Transcript

        t = Transcript(text="Hello", segments=[], audio_seconds=1.5, covered_seconds=1.5, model="offline-whisper")
        t.attach_telemetry(
            requested_model="groq-whisper-turbo",
            model_used="offline-whisper",
            fallback_occurred=True,
            temperature=0.0,
            stage_timings_ms={"asr_inference_ms": 12.5},
        )
        self.assertRegex(t.metadata["request_id"], r"^[0-9a-f]{12}$")
        self.assertEqual(t.metadata["temperature"], 0.0)
        self.assertTrue(t.metadata["fallback_occurred"])
        self.assertEqual(t.metadata["requested_model"], "groq-whisper-turbo")
        for k in STAGE_TIMING_KEYS:
            self.assertIn(k, t.metadata["stage_timings_ms"])

        # Verify attach_telemetry does not clobber existing fallback_occurred=True
        t.attach_telemetry(fallback_occurred=False)
        self.assertTrue(t.metadata["fallback_occurred"])

        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        harness = HeadlessGeminiFlowHarness(cfg)
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        with MockCloudHTTPRouter():
            ok, *_ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        metrics = harness.app._last_timing_metrics
        for expected_key in ("asr_stage_ms", "tier2_polish_ms", "pipeline_stages_ms", "total_ms", "rtf"):
            self.assertIn(expected_key, metrics)

    # --- F2: Silence & Noise Anti-Hallucination (5 tests) ---

    def test_t1_f2_1_silence_10s_wav_e2e_zero_hallucination(self):
        """F2.1: tests/audio_synthetic/silence_10s.wav -> zero speech, zero pastes, zero history."""
        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "auto_paste": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "silence_10s.wav").read_bytes()
        try:
            dur = feed_wav_via_recorder_callback(harness.app.recorder, wav_bytes)
            _, rec_wav, rec_dur, _, _ = harness.app.recorder.build_full_wav_bytes(wall_duration=dur)
        finally:
            _stop_recorder_threads(harness.app.recorder)

        self.assertEqual(rec_wav, b"")
        self.assertEqual(rec_dur, 0.0)

        with MockCloudHTTPRouter():
            sig = harness.run_full_dictation(rec_wav, rec_dur)
        self.assertTrue(sig[0])
        self.assertEqual(sig[1], "")
        self.assertEqual(len(harness.app.text_injector.pasted_texts), 0)
        self.assertEqual(len(cfg.get_history()), 0)

    def test_t1_f2_2_noise_10s_wav_e2e_zero_hallucination(self):
        """F2.2: tests/audio_synthetic/noise_10s.wav -> blocked by VAD gate, zero Whisper hallucinations."""
        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "auto_paste": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "noise_10s.wav").read_bytes()
        try:
            dur = feed_wav_via_recorder_callback(harness.app.recorder, wav_bytes)
            _, rec_wav, rec_dur, _, _ = harness.app.recorder.build_full_wav_bytes(wall_duration=dur)
        finally:
            _stop_recorder_threads(harness.app.recorder)

        self.assertEqual(rec_wav, b"")
        self.assertEqual(rec_dur, 0.0)

        with MockCloudHTTPRouter():
            sig = harness.run_full_dictation(rec_wav, rec_dur)
        self.assertTrue(sig[0])
        self.assertEqual(sig[1], "")
        self.assertEqual(len(harness.app.text_injector.pasted_texts), 0)
        self.assertEqual(len(cfg.get_history()), 0)

    def test_t1_f2_3_vad_calibrated_parameters_propagated(self):
        """F2.3: Silero VAD uses threshold=0.18, min_silence_duration_ms=600, speech_pad_ms=350 in recorder & ASR."""
        import faster_whisper.vad as fvad
        from app.audio_recorder import AudioRecorder
        from app.offline.offline_engine import OfflineSpeechEngine
        from app.transcription.engine import UnifiedTranscriptionEngine

        rec = AudioRecorder()
        captured_vad_opts = []
        orig_gst = fvad.get_speech_timestamps

        def _spy_gst(audio, vad_options=None, **kwargs):
            captured_vad_opts.append(vad_options)
            return [{"start": 0, "end": 16000}]

        with unittest.mock.patch.object(fvad, "get_speech_timestamps", side_effect=_spy_gst):
            has_speech, _ = rec._check_speech_vad(_make_tone_16k(300.0, 1.0, 0.02))
        self.assertTrue(has_speech)
        self.assertEqual(len(captured_vad_opts), 1)
        opt = captured_vad_opts[0]
        self.assertAlmostEqual(opt.threshold, 0.18, places=3)
        self.assertEqual(opt.min_silence_duration_ms, 600)
        self.assertEqual(opt.speech_pad_ms, 350)

        # Verify UnifiedTranscriptionEngine passes identical vad_parameters on >= 3.5s audio
        fake_model = _make_fake_whisper_model("Calibrated test.")
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        wav_5s = float32_to_wav_bytes(_load_16k_samples("clip_5s.wav"), 16000)
        with unittest.mock.patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=fake_model):
            t = eng.transcribe(wav_5s, model_name="offline-whisper", decode_mode="final")
        self.assertTrue(t.success)
        self.assertEqual(len(fake_model.calls), 1)
        vp = fake_model.calls[0].get("vad_parameters", {})
        self.assertTrue(fake_model.calls[0].get("vad_filter"))
        self.assertAlmostEqual(vp.get("threshold"), 0.18, places=3)
        self.assertEqual(vp.get("min_silence_duration_ms"), 600)
        self.assertEqual(vp.get("speech_pad_ms"), 350)

    def test_t1_f2_4_noise_suppressor_gain_cap_and_snr_floor(self):
        """F2.4: NoiseSuppressor skips amplification below SNR floor and caps gain at <= 2.5x."""
        from app.audio.noise_suppressor import NoiseSuppressor

        ns = NoiseSuppressor(sample_rate=16000, whisper_mode=True)
        low_noise = _make_tone_16k(200.0, 0.5, 0.001)
        out_low = ns.apply_whisper_mode_gain(low_noise, gain_db=14.0)
        self.assertTrue(np.allclose(out_low, low_noise, atol=1e-6))

        quiet_speech = _make_tone_16k(300.0, 0.5, 0.02)
        out_boost = ns.apply_whisper_mode_gain(quiet_speech, gain_db=14.0)
        in_rms = float(np.sqrt(np.mean(quiet_speech ** 2)))
        out_rms = float(np.sqrt(np.mean(out_boost ** 2)))
        ratio = out_rms / in_rms
        self.assertGreater(ratio, 1.5)
        self.assertLessEqual(ratio, 2.55)

    def test_t1_f2_5_whisper_mode_gain_runs_when_fan_filter_disabled(self):
        """F2.5: whisper_mode=True applies gain boost even when dsp_fan_filter_enabled=False."""
        from app.audio_recorder import AudioRecorder

        cfg = self.workspace.create_config({
            "whisper_mode": True,
            "dsp_fan_filter_enabled": False,
        })
        rec = AudioRecorder(config_manager=cfg)
        quiet_speech = _load_16k_samples("clip_5s.wav") * 0.22  # ~0.018 RMS quiet speech
        in_rms = float(np.sqrt(np.mean(quiet_speech ** 2)))

        rec.is_recording = True
        rec._accumulated_16k_samples = [quiet_speech]
        rec._total_16k_samples = len(quiet_speech)
        _, wav_bytes, _, _, _ = rec.build_full_wav_bytes(wall_duration=len(quiet_speech) / 16000.0)
        self.assertGreater(len(wav_bytes), 44)

        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            out_arr = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        out_rms = float(np.sqrt(np.mean(out_arr ** 2)))
        self.assertGreater(out_rms / in_rms, 1.4, "whisper_mode=True did not boost audio when dsp_fan_filter_enabled=False")
        self.assertLessEqual(out_rms / in_rms, 2.55)

    # --- F3: Two-Pass Streaming + Clause Reconciliation (5 tests) ---

    def test_t1_f3_1_decode_mode_streaming_vs_final_beam_and_vad(self):
        """F3.1: decode_mode='streaming' uses beam_size=1; 'final' uses beam_size=3, condition_on_previous_text=False."""
        from app.offline.offline_engine import OfflineSpeechEngine
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        fake_model = _make_fake_whisper_model("Beam verification.")
        wav_5s = float32_to_wav_bytes(_load_16k_samples("clip_5s.wav"), 16000)

        with unittest.mock.patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=fake_model):
            eng.transcribe(wav_5s, model_name="offline-whisper", decode_mode="streaming")
            eng.transcribe(wav_5s, model_name="offline-whisper", decode_mode="final")

        self.assertEqual(len(fake_model.calls), 2)
        self.assertEqual(fake_model.calls[0]["beam_size"], 1)
        self.assertEqual(fake_model.calls[0]["best_of"], 1)
        self.assertEqual(fake_model.calls[1]["beam_size"], 3)
        self.assertEqual(fake_model.calls[1]["best_of"], 3)
        self.assertFalse(fake_model.calls[0]["condition_on_previous_text"])
        self.assertFalse(fake_model.calls[1]["condition_on_previous_text"])
        self.assertEqual(fake_model.calls[0]["temperature"], 0.0)

    def test_t1_f3_2_last_chunk_sample_range_and_nonmutating_wav_slice(self):
        """F3.2: get_last_chunk_sample_range() tracks emitted chunk and get_wav_slice() preserves cursor."""
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder()
        s16 = _load_16k_samples("clip_5s.wav")[: 4 * 16000]
        rec.is_recording = True
        rec._accumulated_16k_samples = [s16]
        rec._total_16k_samples = len(s16)

        chunk_wav = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
        self.assertIsNotNone(chunk_wav)
        s_start, s_end = rec.get_last_chunk_sample_range()
        self.assertEqual(s_start, 0)
        self.assertGreaterEqual(s_end, int(2.0 * 16000))

        cursor_before = rec._cursor_sample_offset
        slice_wav = rec.get_wav_slice(s_start, s_end)
        self.assertIsNotNone(slice_wav)
        self.assertEqual(rec._cursor_sample_offset, cursor_before)
        with wave.open(io.BytesIO(slice_wav), "rb") as wf:
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getnframes(), s_end - s_start)

    def test_t1_f3_3_reconciler_pending_span_and_atomic_replace(self):
        """F3.3: get_pending_clause_span selects closed Pass-1 span; replace_clause_span upgrades without losing tail."""
        from app.transcription.context_reconciler import CumulativeContextReconciler

        rec = CumulativeContextReconciler()
        rec.reset(session_id="s_f3_3")
        rec.add_chunk(0, "Yesterday I go to", start_sec=0.0, end_sec=2.5, start_sample=0, end_sample=40000, session_id="s_f3_3")
        rec.add_chunk(1, "the main office.", start_sec=2.5, end_sec=5.0, start_sample=40000, end_sample=80000, session_id="s_f3_3")
        rec.add_chunk(2, "Now we review", start_sec=5.0, end_sec=7.5, start_sample=80000, end_sample=120000, session_id="s_f3_3")

        span = rec.get_pending_clause_span(max_clause_sec=18.0, min_chunks=2, include_open_tail=False)
        self.assertIsNotNone(span)
        sc, ec, sp_s, sp_e, _ = span
        self.assertEqual((sc, ec, sp_s, sp_e), (0, 1, 0, 80000))

        rec.replace_clause_span(sc, ec, "Yesterday I went to the main office.", session_id="s_f3_3")
        final = rec.finalize()
        self.assertIn("Yesterday I went to the main office.", final)
        self.assertIn("Now we review", final)
        self.assertEqual(final.lower().count("office"), 1)
        self.assertTrue(rec.chunk_history[0].pass2_applied)

    def test_t1_f3_4_clip_60s_two_pass_streaming_simulation(self):
        """F3.4: clip_60s.wav two-pass streaming + Pass-2 clause reconciliation achieves full coverage."""
        from app.audio_recorder import AudioRecorder
        from app.transcription.context_reconciler import CumulativeContextReconciler
        from app.transcription.engine import UnifiedTranscriptionEngine

        s60 = _load_16k_samples("clip_60s.wav")
        rec = AudioRecorder()
        rec.is_recording = True
        rec._accumulated_16k_samples = [s60[i: i + 3200] for i in range(0, len(s60), 3200)]
        rec._total_16k_samples = len(s60)

        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        reconciler = CumulativeContextReconciler()
        reconciler.reset(session_id="clip60_p2")

        chunk_id = 0
        while True:
            c_wav = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
            if not c_wav:
                break
            s_start, s_end = rec.get_last_chunk_sample_range()
            p1 = eng.transcribe(c_wav, model_name="offline-whisper", decode_mode="streaming")
            if p1.success and p1.text.strip():
                reconciler.add_chunk(
                    chunk_id=chunk_id,
                    raw_text=p1.text.strip(),
                    start_sample=s_start,
                    end_sample=s_end,
                    duration=(s_end - s_start) / 16000.0,
                    session_id="clip60_p2",
                )
            chunk_id += 1
            span = reconciler.get_pending_clause_span(max_clause_sec=18.0, min_chunks=2, include_open_tail=False)
            if span:
                sc, ec, sp_s, sp_e, prior = span
                sl_wav = rec.get_wav_slice(sp_s, sp_e)
                if sl_wav:
                    p2 = eng.transcribe(sl_wav, model_name="offline-whisper", previous_context=prior, decode_mode="final")
                    if p2.success and p2.text.strip():
                        reconciler.replace_clause_span(sc, ec, p2.text.strip(), session_id="clip60_p2")

        tail_wav = rec.get_tail_chunk(min_sec=0.2)
        if tail_wav:
            p1_tail = eng.transcribe(tail_wav, model_name="offline-whisper", decode_mode="streaming")
            if p1_tail.success and p1_tail.text.strip():
                reconciler.add_chunk(chunk_id=999999, raw_text=p1_tail.text.strip(), session_id="clip60_p2")

        final = reconciler.finalize()
        self.assertGreater(chunk_id, 5)
        self.assertIn("minute", final.lower())
        self.assertTrue(any(r.pass2_applied for r in reconciler.chunk_history))

    def test_t1_f3_5_e2e_background_pass2_via_headless_app(self):
        """F3.5: Background Pass-2 inside HeadlessGeminiFlowHarness upgrades closed Pass-1 span cleanly."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager

        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_valid_pass2",
            "whisper_model": "tiny.en",
            "enable_marathon_streaming": True,
            "cleanup_level": "light",
            "play_sounds": False,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        done_evt = _attach_full_stop_listener(harness)

        def _groq_asr_handler(req):
            # Detect Pass-2 multi-chunk slice (> 3.5s) vs Pass-1 single chunk (<= 3.5s)
            wav_len = len(req.files["file"][1]) if isinstance(req.files, dict) and "file" in req.files else 0
            if wav_len > int(3.8 * 32000):
                return (200, {"text": "Yesterday I went to the office.", "duration": 4.5, "segments": []})
            # Alternate Pass-1 chunk texts
            n_asr = len([r for r in router.requests_for("groq_asr")])
            txt = "yesterday i go to" if n_asr == 1 else "the office."
            return (200, {"text": txt, "duration": 2.3, "segments": []})

        s5 = _load_16k_samples("clip_5s.wav")
        fake_ctx = AppContext("Notepad", "general", "groq-whisper-turbo", "Clear.", "Punctuation.")

        with MockCloudHTTPRouter(routes={
            "groq_asr": _groq_asr_handler,
            "groq_chat": (200, {"choices": [{"message": {"content": "Yesterday I went to the office."}}]}),
        }) as router:
            with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
                with unittest.mock.patch("winsound.Beep"):
                    _stream_samples_through_app(
                        harness,
                        s5,
                        session_id="t1_f3_5",
                        trailing_silence_sec=0.8,
                        min_expected_chunks=2,
                        feed_block_sec=0.5,
                        feed_interval_sec=0.08,
                    )
                    harness.app.on_stop_speech()
                    finished_ok = done_evt.wait(timeout=6.0)

        harness.app._streaming_consumer_done.wait(timeout=2.0)
        harness.app._streaming_tail_done.wait(timeout=2.0)
        _stop_recorder_threads(harness.app.recorder)

        self.assertTrue(finished_ok)
        self.assertGreaterEqual(len(harness.app.text_injector.pasted_texts), 1)
        out = harness.app.text_injector.pasted_texts[-1][0]
        self.assertIn("Yesterday I went to the office.", out)
        self.assertEqual(out.lower().count("office"), 1)

    # --- F4: Strict-Verbatim Tier-2 Polish + Snippet Shielding (6 tests) ---

    def test_t1_f4_1_strict_verbatim_payload_store_false_no_thinking(self):
        """F4.1: polish_strict_verbatim sends STRICT_VERBATIM_POLISH_PROMPT, store=False, thinkingBudget=0."""
        from app.transformation.gemini_transform_service import (
            STRICT_VERBATIM_POLISH_PROMPT,
            GeminiTransformService,
        )

        cfg = self.workspace.create_config({
            "api_key": "AIzaSy_Valid_Strict_Test",
            "groq_api_key": "",
            "gemini_transform_model": "gemini-2.5-flash",
        })
        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Yesterday I went home."}]}}]
            }),
        }) as router:
            res = svc.polish_strict_verbatim("yesterday i go home")

        self.assertTrue(res.success)
        reqs = router.requests_for("gemini_transform")
        self.assertEqual(len(reqs), 1)
        body = reqs[0].json_body
        self.assertIs(body.get("store"), False)
        gen_cfg = body.get("generationConfig", {})
        self.assertEqual(gen_cfg.get("thinkingConfig", {}).get("thinkingBudget"), 0)
        self.assertEqual(gen_cfg.get("temperature"), 0.0)
        sys_txt = body.get("system_instruction", {}).get("parts", [{}])[0].get("text", "")
        self.assertIn(STRICT_VERBATIM_POLISH_PROMPT[:60], sys_txt)

    def test_t1_f4_2_numbers_currencies_dates_preserved_and_guarded(self):
        """F4.2: polish_strict_verbatim preserves numbers/currencies and rejects dropped numeric tokens."""
        from app.transformation.gemini_transform_service import GeminiTransformService

        cfg = self.workspace.create_config({
            "api_key": "AIzaSy_Valid_Num_Test",
            "groq_api_key": "",
        })
        svc = GeminiTransformService(config_manager=cfg)
        src = "In 2026 we bought 5 servers for $500 with 18% discount and pi 3.14."

        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": src}]}}]
            }),
        }):
            res_ok = svc.polish_strict_verbatim(src)
        self.assertTrue(res_ok.success)
        self.assertIn("$500", res_ok.text)
        self.assertIn("18%", res_ok.text)

        # Now drop "18%" in LLM output -> MUST fail with TERM_FIDELITY_MISMATCH
        dropped = "In 2026 we bought 5 servers for $500 with a discount and pi 3.14."
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": dropped}]}}]
            }),
        }):
            res_bad = svc.polish_strict_verbatim(src)
        self.assertFalse(res_bad.success)
        self.assertEqual(res_bad.error_type, "TERM_FIDELITY_MISMATCH")

    def test_t1_f4_3_compound_self_correction_cues_exempt_discarded_terms(self):
        """F4.3: Discarded terms before compound self-correction cues ('no, wait', 'I mean') do not trigger TERM_FIDELITY_MISMATCH."""
        from app.transformation.gemini_transform_service import GeminiTransformService

        cfg = self.workspace.create_config({"api_key": "AIzaSy_Valid_Cue_Test", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)

        cases = [
            ("The budget was $500 no, wait $750", "The budget was $750."),
            ("Deploy on Monday, I mean Tuesday", "Deploy on Tuesday."),
        ]
        for raw, corrected in cases:
            with MockCloudHTTPRouter(routes={
                "gemini_transform": (200, {
                    "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": corrected}]}}]
                }),
            }):
                res = svc.polish_strict_verbatim(raw)
            self.assertTrue(res.success, f"Valid self-correction rejected for {raw!r}: {res.error_message}")
            self.assertEqual(res.text, corrected)

    def test_t1_f4_4_mid_sentence_please_insert_snippet_no_spurious_period(self):
        """F4.4: Mid-sentence 'and please insert <trigger>' strips 'please insert' cleanly without spurious period."""
        from app.transcription.universal_pipeline import VoiceTriggerExpander

        snips = [{"trigger": "license header", "content": "// Copyright 2026 MIT"}]
        out = VoiceTriggerExpander.expand_triggers(
            "we deployed yesterday and please insert license header before release",
            snips,
        )
        self.assertIn("// Copyright 2026 MIT", out)
        self.assertNotIn("please insert", out.lower())
        self.assertNotIn("and.", out.lower())
        self.assertNotIn("insert.", out.lower())
        self.assertIn("and // Copyright 2026 MIT before release", out)

    def test_t1_f4_5_shield_restore_and_universal_pipeline_non_url_protection(self):
        """F4.5: Both 'text' & 'content' non-URL snippets survive shield -> polish -> restore -> UniversalPipeline.process."""
        from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
        from app.transformation.gemini_transform_service import GeminiTransformService

        snips = [
            {"trigger": "repo file", "content": "see main.py on github"},
            {"trigger": "short tag", "text": "keep helper.py intact"},
        ]
        dictionary = [{"spoken": "github", "replacement": "GITHUB_REPL"}]
        cfg = self.workspace.create_config({
            "api_key": "AIzaSy_Valid_Shield",
            "groq_api_key": "",
            "snippets": snips,
            "dictionary": dictionary,
            "custom_vocabulary": ["Main", "Helper"],
        })

        raw = "check engine.py on github and please insert repo file then add short tag"
        shielded, pairs = VoiceTriggerExpander.shield_snippets(raw, snips)
        self.assertEqual(len(pairs), 2)
        self.assertIn("__SNIPPET_PLACEHOLDER_0__", shielded)
        self.assertIn("__SNIPPET_PLACEHOLDER_1__", shielded)

        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{
                    "text": f"Check engine.py on github and __SNIPPET_PLACEHOLDER_0__ then __SNIPPET_PLACEHOLDER_1__"
                    if pairs[0][1].startswith("see")
                    else shielded
                }]}}]
            }),
        }):
            # Echo shielded string cleanly with capitalization
            pass

        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{
                    "text": shielded[0].upper() + shielded[1:]
                }]}}]
            }),
        }):
            res = svc.polish_strict_verbatim(shielded)
        self.assertTrue(res.success)
        restored = VoiceTriggerExpander.restore_snippets(res.text, pairs)

        pipe = UniversalPipeline(cfg)
        final = pipe.process(
            restored,
            mode="quick_grammar",
            language="en",
            snippets=snips,
            dictionary=dictionary,
            app_name="VS Code",
            app_category="developer",
        )
        # Non-URL snippet bodies MUST NOT be mutated by @filename or dictionary
        self.assertIn("see main.py on github", final)
        self.assertIn("keep helper.py intact", final)
        # Outside-snippet tokens MUST still be transformed
        self.assertIn("@engine.py", final)
        self.assertIn("GITHUB_REPL", final)

    def test_t1_f4_6_code_context_and_writing_style_propagation(self):
        """F4.6: Code context preserves snake_case/camelCase & punctuation; Casual in Slack strips trailing period."""
        from app.transcription.universal_pipeline import UniversalPipeline

        cfg_casual = self.workspace.create_config({"writing_style": "casual"})
        pipe_casual = UniversalPipeline(cfg_casual)
        out_slack = pipe_casual.process("Sounds good to me.", app_name="Slack", app_category="communication")
        self.assertFalse(out_slack.endswith("."))

        cfg_formal = self.workspace.create_config({"writing_style": "formal"})
        pipe_formal = UniversalPipeline(cfg_formal)
        out_slack_formal = pipe_formal.process("Sounds good to me.", app_name="Slack", app_category="communication")
        self.assertTrue(out_slack_formal.endswith("."))

        out_code = pipe_casual.process("Check snake_case and camelCase in app.py.", app_name="VS Code", app_category="developer")
        self.assertIn("snake_case", out_code)
        self.assertIn("camelCase", out_code)
        self.assertIn("@app.py", out_code)
        self.assertTrue(out_code.endswith("."))

    # --- F5: Unified Acoustic Vocabulary Biasing & Routing (6 tests) ---

    def test_t1_f5_1_build_biasing_terms_includes_custom_vocabulary_and_dedups(self):
        """F5.1: _build_biasing_terms merges custom_vocabulary, dictionary, custom_dictionary, and VocabEngine with case-insensitive dedup."""
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.vocabulary.vocab_engine import VocabEngine

        cfg = self.workspace.create_config({
            "custom_vocabulary": ["ZetaGraph", "zetaGraph", "KubeMesh"],
            "dictionary": [{"spoken": "x", "replacement": "HyperScale"}],
            "custom_dictionary": [{"spoken": "y", "replacement": "ChronosDB"}],
        })
        ve = VocabEngine.get_instance()
        ve.add_pair("auto term", "AutoTerm")

        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        terms = eng._build_biasing_terms(max_terms=40)
        low_terms = [t.lower() for t in terms]
        self.assertIn("zetagraph", low_terms)
        self.assertEqual(low_terms.count("zetagraph"), 1)
        self.assertIn("kubemesh", low_terms)
        self.assertIn("hyperscale", low_terms)
        self.assertIn("chronosdb", low_terms)
        self.assertIn("autoterm", low_terms)

    def test_t1_f5_2_faster_whisper_receives_biasing_initial_prompt(self):
        """F5.2: faster-whisper receives custom_vocabulary + dictionary biasing terms in initial_prompt."""
        from app.offline.offline_engine import OfflineSpeechEngine
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({
            "whisper_model": "tiny.en",
            "custom_vocabulary": ["ZetaGraph", "KubeMesh"],
            "dictionary": [{"spoken": "hyper scale", "replacement": "HyperScale"}],
        })
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        fake_model = _make_fake_whisper_model("ZetaGraph works.")
        wav_5s = float32_to_wav_bytes(_load_16k_samples("clip_5s.wav"), 16000)

        with unittest.mock.patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=fake_model):
            t = eng.transcribe(wav_5s, model_name="offline-whisper")
        self.assertTrue(t.success)
        init_prompt = fake_model.calls[0].get("initial_prompt", "")
        self.assertIn("ZetaGraph", init_prompt)
        self.assertIn("KubeMesh", init_prompt)
        self.assertIn("HyperScale", init_prompt)

    def test_t1_f5_3_groq_receives_biasing_prompt(self):
        """F5.3: Groq ASR multipart payload receives custom_vocabulary + dictionary terms in data['prompt']."""
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({
            "groq_api_key": "gsk_biasing_test",
            "custom_vocabulary": ["ZetaGraph", "KubeMesh"],
            "dictionary": [{"spoken": "hyper scale", "replacement": "HyperScale"}],
        })
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        wav_5s = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "ZetaGraph and KubeMesh.", "duration": 6.2, "segments": []}),
        }) as router:
            t = eng.transcribe(wav_5s, model_name="groq-whisper-turbo")
        self.assertTrue(t.success)
        reqs = router.requests_for("groq_asr")
        self.assertEqual(len(reqs), 1)
        prompt_val = (reqs[0].data or {}).get("prompt", "")
        self.assertIn("Key terms:", prompt_val)
        self.assertIn("ZetaGraph", prompt_val)
        self.assertIn("HyperScale", prompt_val)

    def test_t1_f5_4_deepgram_receives_keyterms_and_params(self):
        """F5.4: DeepgramProvider sends model=nova-3, smart_format=false, encoding=linear16, and keyterm list."""
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({
            "deepgram_api_key": "dg_biasing_test",
            "custom_vocabulary": ["ZetaGraph", "KubeMesh"],
            "dictionary": [{"spoken": "hyper scale", "replacement": "HyperScale"}],
        })
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        wav_5s = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        with MockCloudHTTPRouter(routes={
            "deepgram_asr": (200, {
                "results": {"channels": [{"alternatives": [{"transcript": "ZetaGraph ok", "confidence": 0.99, "words": []}]}]}
            }),
        }) as router:
            t = eng.transcribe(wav_5s, model_name="deepgram-nova-3")
        self.assertTrue(t.success)
        reqs = router.requests_for("deepgram_asr")
        self.assertEqual(len(reqs), 1)
        params = reqs[0].params
        self.assertEqual(params.get("model"), "nova-3")
        self.assertEqual(params.get("smart_format"), "false")
        self.assertEqual(params.get("encoding"), "linear16")
        keyterms = params.get("keyterm", [])
        self.assertIn("ZetaGraph", keyterms)
        self.assertIn("HyperScale", keyterms)

    def test_t1_f5_5_gemini_receives_biasing_system_instruction(self):
        """F5.5: Gemini ASR receives custom_vocabulary biasing terms in system_instruction + store=False + thinkingBudget=0."""
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({
            "api_key": "AIzaSy_Biasing_Test",
            "custom_vocabulary": ["ZetaGraph", "KubeMesh"],
            "dictionary": [{"spoken": "hyper scale", "replacement": "HyperScale"}],
        })
        eng = UnifiedTranscriptionEngine(api_key="AIzaSy_Biasing_Test", config_manager=cfg)
        wav_5s = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ZetaGraph ready."}]}}]
            }),
        }) as router:
            t = eng.transcribe(wav_5s, model_name="gemini-2.5-flash")
        self.assertTrue(t.success)
        reqs = router.requests_for("gemini_asr")
        self.assertEqual(len(reqs), 1)
        body = reqs[0].json_body
        self.assertIs(body.get("store"), False)
        self.assertEqual(body.get("generationConfig", {}).get("thinkingConfig", {}).get("thinkingBudget"), 0)
        parts = body.get("contents", [{}])[0].get("parts", [])
        sys_txt = parts[0].get("text", "")
        self.assertIn("Protected Vocabulary / Key Terms", sys_txt)
        self.assertIn("ZetaGraph", sys_txt)
        self.assertIn("HyperScale", sys_txt)

    def test_t1_f5_6_asr_provider_routing_in_headless_app(self):
        """F5.6: HeadlessGeminiFlowHarness routes via config.get_asr_provider() (deepgram / groq / faster_whisper)."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        # 1. asr_provider='deepgram'
        cfg_dg = self.workspace.create_config({
            "asr_provider": "deepgram",
            "model_name": "gemini-2.5-flash",
            "deepgram_api_key": "dg_route_test",
            "api_key": "",
            "groq_api_key": "",
            "cleanup_level": "none",
        })
        h_dg = HeadlessGeminiFlowHarness(cfg_dg)
        with MockCloudHTTPRouter(routes={
            "deepgram_asr": (200, {
                "results": {"channels": [{"alternatives": [{"transcript": "Deepgram routed.", "confidence": 0.99, "words": []}]}]}
            }),
        }) as router_dg:
            ok, out, _, _, _, model_used, _ = h_dg.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(len(router_dg.requests_for("deepgram_asr")), 1)
        self.assertIn("Deepgram", model_used)

        # 2. asr_provider='faster_whisper' even when cloud keys exist
        cfg_fw = self.workspace.create_config({
            "asr_provider": "faster_whisper",
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_unused_when_fw",
            "whisper_model": "tiny.en",
            "cleanup_level": "none",
        })
        h_fw = HeadlessGeminiFlowHarness(cfg_fw)
        with MockCloudHTTPRouter(strict_unmocked=True) as router_fw:
            ok_fw, out_fw, _, _, _, model_fw, _ = h_fw.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok_fw)
        self.assertEqual(model_fw, "offline-whisper")
        self.assertEqual(len(router_fw.requests_for("groq_asr")), 0)
        self.assertGreater(len(out_fw.strip()), 5)


# =============================================================================
# TIER 2: BOUNDARY & CORNER CASES (27 tests across F1-F6)
# =============================================================================
class TestProdReadinessTier2BoundaryCorner(IsolatedE2ETestCase):
    """Tier 2: Boundary values, error handling, timeouts, and cache/resource corner cases."""

    def setUp(self) -> None:
        super().setUp()
        _reset_global_caches()

    def tearDown(self) -> None:
        _reset_global_caches()
        super().tearDown()

    # --- F1 Boundaries (5 tests) ---

    def test_t2_f1_1_re_purge_cache_eviction_command_latency(self):
        """F1.2 Boundary: re.purge() before every match_spoken_command call still executes < 1.0 ms (P95 & max)."""
        from app.commands import match_spoken_command

        inputs = [
            "summarize this report",
            "make concise: we need to ship tomorrow",
            "bullet point: item one",
            "we need to summarize this architecture later in the afternoon",
            "please start dictation right now",
        ]
        latencies: List[float] = []
        for i in range(50):
            re.purge()
            utt = inputs[i % len(inputs)]
            t0 = time.perf_counter()
            match_spoken_command(utt, selected_text="ctx")
            latencies.append((time.perf_counter() - t0) * 1000.0)

        latencies.sort()
        p95 = latencies[int(0.95 * len(latencies)) - 1]
        max_ms = latencies[-1]
        self.assertLess(p95, 1.0, f"P95 command matching after re.purge() = {p95:.2f}ms (>= 1.0ms)")
        self.assertLess(max_ms, 2.0, f"Max command matching after re.purge() = {max_ms:.2f}ms")

    def test_t2_f1_2_empty_and_under_300ms_audio_ignored(self):
        """F1.1 Boundary: 0-byte and < 0.3s (2400 samples) audio resets state without invoking ASR."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "play_sounds": False})
        for n_samples in (0, 2400):
            harness = HeadlessGeminiFlowHarness(cfg)
            _init_streaming_state(harness.app, session_id=f"brief_{n_samples}")
            harness.app.recorder.is_recording = True
            harness.app.recorder.start_time = time.time()
            harness.app.recorder._accumulated_16k_samples = (
                [np.zeros(n_samples, dtype=np.float32)] if n_samples > 0 else []
            )
            harness.app.recorder._total_16k_samples = n_samples
            with unittest.mock.patch.object(harness.app.transcription_engine, "transcribe") as mock_asr:
                harness.app.on_stop_speech()
            mock_asr.assert_not_called()
            self.assertFalse(harness.app.is_busy_processing)

    def test_t2_f1_3_speculative_cache_skipped_when_cloud_polish_active(self):
        """F1.5 Boundary: Speculative tail pre-polish MUST NOT populate _pre_polished_cache when cloud polish is active."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager

        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "groq_api_key": "gsk_cloud_polish_active",
            "enable_marathon_streaming": True,
            "play_sounds": False,
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        done_evt = _attach_full_stop_listener(harness)
        s5 = _load_16k_samples("clip_5s.wav")
        fake_ctx = AppContext("Notepad", "general", "offline-whisper", "Clear.", "Punctuation.")

        with MockCloudHTTPRouter(routes={
            "groq_chat": (200, {"choices": [{"message": {"content": "Welcome to Gemini Flow. Fast, accurate speech dictation for Windows. CLOUD_POLISHED_RESULT."}}]}),
        }) as router:
            with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
                with unittest.mock.patch("winsound.Beep"):
                    _stream_samples_through_app(
                        harness,
                        s5,
                        session_id="t2_f1_3",
                        trailing_silence_sec=1.2,
                        min_expected_chunks=1,
                    )
                    # Speculative tail must NOT have populated _pre_polished_cache over cloud polish
                    self.assertIsNone(harness.app._pre_polished_cache)
                    harness.app.on_stop_speech()
                    finished_ok = done_evt.wait(timeout=6.0)

        harness.app._streaming_consumer_done.wait(timeout=2.0)
        harness.app._streaming_tail_done.wait(timeout=2.0)
        _stop_recorder_threads(harness.app.recorder)

        self.assertTrue(finished_ok)
        self.assertGreaterEqual(len(router.requests_for("groq_chat")), 1, "Cloud Tier-2 polish was bypassed by local pre-cache!")
        self.assertIn("CLOUD_POLISHED_RESULT", harness.app.text_injector.pasted_texts[-1][0])

    def test_t2_f1_4_session_change_invalidates_pre_polished_cache(self):
        """F1.5 Boundary: _pre_polished_cache from session A is ignored when active session is B."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en", "cleanup_level": "light"})
        harness = HeadlessGeminiFlowHarness(cfg)
        _init_streaming_state(harness.app, session_id="sess-B")
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        harness.app._pre_polished_cache = (
            "Welcome to Gemini Flow.",
            "STALE_SESSION_A_TEXT",
            "quick_grammar",
            "en",
            "sess-A",
        )
        with MockCloudHTTPRouter():
            ok, out, *_ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertNotIn("STALE_SESSION_A_TEXT", out)

    def test_t2_f1_5_ollama_probe_cached_no_repeated_timeout(self):
        """F1.6 Boundary: Repeated OllamaEngine.is_available calls within TTL cache offline status without repeated probes."""
        from app.intelligence.ollama_engine import OllamaEngine

        OllamaEngine._is_available = None
        if hasattr(OllamaEngine, "_last_probe_ts"):
            OllamaEngine._last_probe_ts = 0.0

        probe_calls = 0

        def _fail_urlopen(*args, **kwargs):
            nonlocal probe_calls
            probe_calls += 1
            raise urllib.error.URLError("Connection refused")

        with unittest.mock.patch("urllib.request.urlopen", side_effect=_fail_urlopen):
            r1 = OllamaEngine.is_available(timeout=0.05)
            t0 = time.perf_counter()
            r2 = OllamaEngine.is_available(timeout=0.05)
            r3 = OllamaEngine.is_available(timeout=0.05)
            cached_ms = (time.perf_counter() - t0) * 1000.0

        self.assertFalse(r1)
        self.assertFalse(r2)
        self.assertFalse(r3)
        self.assertEqual(probe_calls, 1, f"Ollama probe was not cached (executed {probe_calls} times)")
        self.assertLess(cached_ms, 1.0)

    # --- F2 Boundaries (5 tests) ---

    def test_t2_f2_1_zero_amplitude_and_1byte_corrupt_wav(self):
        """F2.1 Boundary: All-zero PCM and truncated 100-byte WAV return safely with no crash."""
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        eng = UnifiedTranscriptionEngine(config_manager=cfg)

        zero_wav = float32_to_wav_bytes(np.zeros(16000, dtype=np.float32), 16000)
        t_zero = eng.transcribe(zero_wav, model_name="offline-whisper")
        self.assertTrue(t_zero.success)
        self.assertEqual(t_zero.text.strip(), "")

        corrupt_wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 84
        t_corrupt = eng.transcribe(corrupt_wav, model_name="offline-whisper")
        self.assertEqual(t_corrupt.text.strip(), "")

    def test_t2_f2_2_loud_narrowband_tone_not_bypassed_as_speech(self):
        """F2.1 Boundary: Loud 220 Hz / 440 Hz tone (calc_rms=0.08 >= 0.05) with empty Silero VAD is rejected."""
        import faster_whisper.vad as fvad
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder()
        tone_220 = _make_tone_16k(220.0, 2.0, target_rms=0.08)
        tone_440 = _make_tone_16k(440.0, 2.0, target_rms=0.08)

        with unittest.mock.patch.object(fvad, "get_speech_timestamps", return_value=[]):
            has_220, _ = rec._check_speech_vad(tone_220)
            has_440, _ = rec._check_speech_vad(tone_440)

        self.assertFalse(has_220, "Loud 220 Hz tone bypassed empty Silero VAD!")
        self.assertFalse(has_440, "Loud 440 Hz tone bypassed empty Silero VAD!")

    def test_t2_f2_3_short_under_200ms_noise_burst_rejected(self):
        """F2.1 Boundary: <= 3200 samples (0.15s) low-energy & broadband noise bursts return has_speech=False."""
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder()
        rng = np.random.default_rng(42)
        quiet_burst = (rng.standard_normal(2400) * 0.001).astype(np.float32)
        broadband_burst = (rng.standard_normal(2400) * 0.015).astype(np.float32)

        self.assertFalse(rec._check_speech_vad(quiet_burst)[0])
        self.assertFalse(rec._check_speech_vad(broadband_burst)[0])

    def test_t2_f2_4_noise_suppressor_extreme_gain_db_clamped_2_5x(self):
        """F2.2 Boundary: Extreme gain_db=30.0 is clamped <= 2.5x and amplitude bounded in [-0.98, 0.98]."""
        from app.audio.noise_suppressor import NoiseSuppressor

        ns = NoiseSuppressor(sample_rate=16000, whisper_mode=True)
        quiet = _make_tone_16k(300.0, 0.5, 0.02)
        high = _make_tone_16k(300.0, 0.5, 0.70)

        out_quiet = ns.apply_whisper_mode_gain(quiet, gain_db=30.0)
        ratio = float(np.sqrt(np.mean(out_quiet ** 2))) / float(np.sqrt(np.mean(quiet ** 2)))
        self.assertLessEqual(ratio, 2.51)

        out_high = ns.apply_whisper_mode_gain(high, gain_db=30.0)
        self.assertLessEqual(float(np.max(np.abs(out_high))), 0.981)

    def test_t2_f2_5_noise_suppressor_negative_snr_floor_no_amplification(self):
        """F2.2 Boundary: 0.0039 RMS (below 0.004 SNR floor) passes unamplified with whisper_mode=True."""
        from app.audio.noise_suppressor import NoiseSuppressor

        ns = NoiseSuppressor(sample_rate=16000, whisper_mode=True)
        sub_floor = _make_tone_16k(250.0, 0.5, 0.0039)
        out = ns.apply_whisper_mode_gain(sub_floor, gain_db=12.0)
        self.assertTrue(np.allclose(out, sub_floor, atol=1e-6))

    # --- F3 Boundaries (6 tests) ---

    def test_t2_f3_1_disk_backed_wav_slice_past_30s_ram_pruning(self):
        """F3.3 Boundary: get_wav_slice(160000, 320000) reads disk-backed _current_wav_path when start < _pruned_16k_samples."""
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder()
        # Create a 45s deterministic 16kHz PCM16 WAV on disk (in isolated recordings dir)
        total_sec = 45.0
        n_total = int(total_sec * 16000)
        t = np.arange(n_total, dtype=np.float32) / 16000.0
        full_arr = (0.15 * np.sin(2.0 * np.pi * 330.0 * t)).astype(np.float32)

        disk_wav = self.tmp_path / "recordings" / "long_session.wav"
        disk_wav.parent.mkdir(parents=True, exist_ok=True)
        disk_wav.write_bytes(float32_to_wav_bytes(full_arr, 16000))

        # Simulate RAM pruning at 30.0s (480,000 samples)
        pruned_samples = 480000
        rec._current_wav_path = disk_wav
        rec._pruned_16k_samples = pruned_samples
        rec._accumulated_16k_samples = [full_arr[pruned_samples:]]
        rec._total_16k_samples = n_total
        rec._known_list_len = 1
        rec._first_chunk_ref = rec._accumulated_16k_samples[0]
        rec._cursor_sample_offset = pruned_samples + 80000
        rec._last_chunk_sample_offset = rec._cursor_sample_offset

        cursor_before = rec._cursor_sample_offset
        # Request 10s-20s slice entirely from pruned disk region
        slice_wav = rec.get_wav_slice(160000, 320000)
        self.assertIsNotNone(slice_wav, "get_wav_slice returned None for disk-backed >30s pruned range")
        self.assertEqual(rec._cursor_sample_offset, cursor_before)
        with wave.open(io.BytesIO(slice_wav), "rb") as wf:
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getnframes(), 160000)

    def test_t2_f3_2_silent_chunk_does_not_overwrite_last_chunk_sample_range(self):
        """F3.2 Boundary: Silent chunk rejected by _check_speech_vad MUST NOT overwrite get_last_chunk_sample_range()."""
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder()
        speech = _load_16k_samples("clip_5s.wav")[: int(2.2 * 16000)]
        silence = np.zeros(int(3.0 * 16000), dtype=np.float32)

        rec.is_recording = True
        rec._accumulated_16k_samples = [speech]
        rec._total_16k_samples = len(speech)
        c1 = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
        self.assertIsNotNone(c1)
        range_after_speech = rec.get_last_chunk_sample_range()
        self.assertGreater(range_after_speech[1], 0)

        # Now feed pure silence and try next chunk
        rec._accumulated_16k_samples.append(silence)
        c2 = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
        self.assertIsNone(c2)
        self.assertEqual(
            rec.get_last_chunk_sample_range(),
            range_after_speech,
            "Silent chunk overwrote _last_emitted_chunk_range!",
        )

    def test_t2_f3_3_sync_totals_locked_no_double_counting(self):
        """F3.2 Boundary: External _accumulated_16k_samples + _total_16k_samples setup is NOT double-counted by _sync_totals_locked()."""
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder()
        arr = np.zeros(32000, dtype=np.float32)
        with rec._buffer_lock:
            rec._accumulated_16k_samples = [arr]
            rec._total_16k_samples = len(arr)
            rec._sync_totals_locked()
            total = rec._total_16k_samples
        self.assertEqual(total, 32000, f"_sync_totals_locked double-counted samples: {total}")

    def test_t2_f3_4_wav_slice_under_200ms_or_inverted_range_returns_none(self):
        """F3.3 Boundary: get_wav_slice returns None for inverted ranges and < 0.2s slices."""
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder()
        rec._accumulated_16k_samples = [np.zeros(32000, dtype=np.float32)]
        rec._total_16k_samples = 32000
        self.assertIsNone(rec.get_wav_slice(1000, 500))
        self.assertIsNone(rec.get_wav_slice(0, 1600))

    def test_t2_f3_5_reconciler_stale_session_and_empty_pass2_rejected(self):
        """F3.4 Boundary: replace_clause_span rejects stale session_id and whitespace-only pass2_text."""
        from app.transcription.context_reconciler import CumulativeContextReconciler

        rec = CumulativeContextReconciler()
        rec.reset(session_id="active_s")
        rec.add_chunk(0, "Alpha clause.", start_sample=0, end_sample=32000, session_id="active_s")
        rec.add_chunk(1, "Beta clause.", start_sample=32000, end_sample=64000, session_id="active_s")
        before = rec.cumulative_text

        rec.replace_clause_span(0, 1, "Stale overwrite.", session_id="stale_s")
        self.assertEqual(rec.cumulative_text, before)
        rec.replace_clause_span(0, 1, "   ", session_id="active_s")
        self.assertEqual(rec.cumulative_text, before)
        self.assertFalse(any(r.pass2_applied for r in rec.chunk_history))

    def test_t2_f3_6_reconciler_out_of_order_chunks_and_max_clause_cap(self):
        """F3.4 Boundary: Out-of-order chunks (2, 0, 1) replay chronologically; max_clause_sec=18.0 caps span."""
        from app.transcription.context_reconciler import CumulativeContextReconciler

        rec = CumulativeContextReconciler()
        rec.reset(session_id="ooo")
        rec.add_chunk(2, "Third part.", start_sample=160000, end_sample=240000, session_id="ooo")
        rec.add_chunk(0, "First part", start_sample=0, end_sample=80000, session_id="ooo")
        rec.add_chunk(1, "second part.", start_sample=80000, end_sample=160000, session_id="ooo")
        final = rec.finalize()
        self.assertLess(final.find("First"), final.find("second"))
        self.assertLess(final.find("second"), final.find("Third"))

        # Now add chunks spanning > 18.0s and verify span stays <= 18.0s (288000 samples)
        rec2 = CumulativeContextReconciler()
        rec2.reset(session_id="cap18")
        for i in range(4):
            rec2.add_chunk(
                i,
                f"segment {i}" + ("." if i == 1 else ""),
                start_sample=i * 112000,
                end_sample=(i + 1) * 112000,  # 7s per chunk -> 28s total
                session_id="cap18",
            )
        span = rec2.get_pending_clause_span(max_clause_sec=18.0, min_chunks=2, include_open_tail=True)
        self.assertIsNotNone(span)
        self.assertLessEqual(span[3] - span[2], int(18.0 * 16000))

    # --- F4 Boundaries (6 tests) ---

    def test_t2_f4_1_groq_http_400_401_403_fast_fail_single_call(self):
        """F4.4 Boundary: HTTP 400 API_KEY_INVALID fast-fails in 1 cloud request without secondary cloud retry."""
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transformation.gemini_transform_service import GeminiTransformService

        cfg = self.workspace.create_config({
            "api_key": "AIzaSy_BAD_KEY_400",
            "groq_api_key": "",
            "whisper_model": "tiny.en",
        })
        eng = UnifiedTranscriptionEngine(api_key="AIzaSy_BAD_KEY_400", config_manager=cfg)
        wav_5s = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        with MockCloudHTTPRouter(routes={
            "gemini_asr": (400, {"error": {"code": 400, "message": "API_KEY_INVALID"}}),
        }) as router:
            t = eng.transcribe(wav_5s, model_name="gemini-2.5-flash")
        self.assertEqual(len(router.requests_for("gemini_asr")), 1, "Retried secondary cloud model after 400 API_KEY_INVALID!")
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(t.metadata.get("fallback_occurred"))

        # Also verify polish_strict_verbatim 400/401 fast-fail
        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (400, {"error": {"code": 400, "message": "API_KEY_INVALID"}}),
        }) as router_tx:
            res_tx = svc.polish_strict_verbatim("hello world")
        self.assertFalse(res_tx.success)
        self.assertEqual(len(router_tx.requests_for("gemini_transform")), 1)

    def test_t2_f4_2_groq_429_failover_and_timeout_under_6s(self):
        """F4.4 Boundary: Groq read timeout <= 6.0s; HTTP 429 fails over cleanly without multi-second sleep."""
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transformation.gemini_transform_service import GeminiTransformService

        cfg = self.workspace.create_config({
            "api_key": "AIzaSy_429_Backup",
            "groq_api_key": "gsk_rate_limited_429",
            "whisper_model": "tiny.en",
        })
        svc = GeminiTransformService(config_manager=cfg)
        t0 = time.perf_counter()
        with MockCloudHTTPRouter(routes={
            "groq_chat": (429, {"error": {"message": "Rate limit exceeded"}}),
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Recovered text."}]}}]
            }),
        }) as router:
            res = svc.polish_strict_verbatim("recovered text")
        elapsed = time.perf_counter() - t0

        groq_reqs = router.requests_for("groq_chat")
        self.assertGreaterEqual(len(groq_reqs), 1)
        timeout = groq_reqs[0].timeout
        read_timeout = timeout[1] if isinstance(timeout, tuple) else float(timeout)
        self.assertLessEqual(read_timeout, 6.0, f"Groq read timeout {read_timeout}s > 6.0s")
        self.assertTrue(res.success)
        self.assertGreaterEqual(len(router.requests_for("gemini_transform")), 1)
        self.assertLess(elapsed, 2.0, f"429 failover stalled for {elapsed:.2f}s")

        # Also check Groq ASR timeout <= 6.0s
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        wav_5s = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        with MockCloudHTTPRouter(routes={
            "groq_asr": (429, {"error": {"message": "Rate limit"}}),
        }) as router_asr:
            t_asr = eng.transcribe(wav_5s, model_name="groq-whisper-turbo")
        asr_to = router_asr.requests_for("groq_asr")[0].timeout
        asr_read_to = asr_to[1] if isinstance(asr_to, tuple) else float(asr_to)
        self.assertLessEqual(asr_read_to, 6.0)
        self.assertEqual(t_asr.model, "offline-whisper")

    def test_t2_f4_3_isolated_config_empty_groq_key_ignores_env_leak(self):
        """F4.4 Boundary: Isolated config with groq_api_key='' MUST NOT leak os.environ['GROQ_API_KEY']."""
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transformation.gemini_transform_service import GeminiTransformService

        cfg = self.workspace.create_config({
            "groq_api_key": "",
            "api_key": "",
            "whisper_model": "tiny.en",
        })
        wav_5s = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        with unittest.mock.patch.dict(os.environ, {"GROQ_API_KEY": "gsk_host_env_leak"}):
            svc = GeminiTransformService(config_manager=cfg)
            self.assertEqual(svc.get_groq_api_key(), "", "get_groq_api_key leaked host env var despite isolated empty config!")

            eng = UnifiedTranscriptionEngine(config_manager=cfg)
            with MockCloudHTTPRouter(strict_unmocked=True) as router:
                t = eng.transcribe(wav_5s, model_name="groq-whisper-turbo")
            self.assertEqual(len(router.requests_for("groq_asr")), 0)
            self.assertEqual(t.model, "offline-whisper")

    def test_t2_f4_4_standalone_no_actually_not_treated_as_correction_cue(self):
        """F4.3 Boundary: Standalone 'Actually'/'no' do NOT exempt dropped numeric tokens in strict-verbatim guard."""
        from app.transformation.gemini_transform_service import GeminiTransformService

        cfg = self.workspace.create_config({"api_key": "AIzaSy_Cue_Guard", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        raw = "Actually no one dropped the 500 packets today."
        dropped = "Actually no one dropped the packets today."

        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": dropped}]}}]
            }),
        }):
            res = svc.polish_strict_verbatim(raw)
        self.assertFalse(res.success)
        self.assertEqual(res.error_type, "TERM_FIDELITY_MISMATCH")

    def test_t2_f4_5_cleanup_level_none_bypasses_llm_polish(self):
        """F4.5 Boundary: cleanup_level='none' skips all LLM polish calls and runs only dictionary + snippets."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_valid_none",
            "api_key": "AIzaSy_valid_none",
            "cleanup_level": "none",
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
            "snippets": [{"trigger": "sig", "text": "-- Team"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "use fast api sig", "duration": 2.0, "segments": []}),
        }) as router:
            ok, out, *_ = harness.run_speech_worker(wav_bytes, 2.0)
        self.assertTrue(ok)
        self.assertEqual(len(router.requests_for("groq_chat")), 0)
        self.assertEqual(len(router.requests_for("gemini_transform")), 0)
        self.assertIn("FastAPI", out)
        self.assertIn("-- Team", out)

    def test_t2_f4_6_empty_and_whitespace_inputs_across_expander_and_polish(self):
        """F4.1/F4.3 Boundary: Empty/whitespace inputs return safely across expander, polish, and pipeline."""
        from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
        from app.transformation.gemini_transform_service import GeminiTransformService

        snips = [{"trigger": "hello", "content": "world"}]
        self.assertEqual(VoiceTriggerExpander.shield_snippets("", snips), ("", []))
        self.assertEqual(VoiceTriggerExpander.expand_triggers("", snips), "")
        self.assertEqual(VoiceTriggerExpander.restore_snippets("", []), "")
        self.assertEqual(UniversalPipeline().process("   "), "")

        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": ""})
        res = GeminiTransformService(cfg).polish_strict_verbatim("   ")
        self.assertTrue(res.success)
        self.assertEqual(res.text, "")

    # --- F5 & F6 Boundaries (5 tests) ---

    def test_t2_f5_1_user_terms_prioritized_over_builtin_defaults_on_max_terms(self):
        """F5.1 Boundary: User custom_vocabulary + custom_dictionary terms precede built-ins when max_terms=6."""
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.vocabulary.vocab_engine import VocabEngine

        cfg = self.workspace.create_config({
            "custom_vocabulary": ["ZetaGraph", "KubeMesh"],
            "dictionary": [{"spoken": "default", "replacement": "DefaultWord"}],
            "custom_dictionary": [{"spoken": "x", "replacement": "HyperScale"}],
        })
        ve = VocabEngine.get_instance()
        ve.add_pair("auto term", "AutoLearnedTerm")

        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        terms = eng._build_biasing_terms(max_terms=6)
        self.assertEqual(len(terms), 6)
        low_terms = {t.lower() for t in terms}
        self.assertIn("zetagraph", low_terms)
        self.assertIn("kubemesh", low_terms)
        self.assertIn("hyperscale", low_terms)
        self.assertIn("autolearnedterm", low_terms)

    def test_t2_f5_2_biasing_empty_and_single_char_terms_filtered(self):
        """F5.1 Boundary: Empty, whitespace, and 1-char terms do not pollute _build_biasing_terms."""
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({
            "custom_vocabulary": ["", "   ", "x", "A", "ValidTerm"],
            "dictionary": [{"spoken": "z", "replacement": "B"}],
        })
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        terms = eng._build_biasing_terms(max_terms=40)
        for t in terms:
            self.assertGreater(len(t.strip()), 1, f"Single-char or empty biasing term leaked: {t!r}")
        self.assertIn("ValidTerm", terms)

    def test_t2_f5_3_deepgram_fallback_sets_metadata_on_401_and_timeout(self):
        """F5.3 Boundary: Deepgram 401 -> Groq / offline sets fallback_occurred=True and requested_model='deepgram-nova-3'."""
        from app.transcription.engine import UnifiedTranscriptionEngine

        wav_5s = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "deepgram_api_key": "dg_bad_401",
            "groq_api_key": "gsk_valid_backup",
            "whisper_model": "tiny.en",
        })
        eng = UnifiedTranscriptionEngine(config_manager=cfg)

        with MockCloudHTTPRouter(routes={
            "deepgram_asr": (401, {"error": "Invalid credentials"}),
            "groq_asr": (200, {"text": "Groq rescued Deepgram.", "duration": 6.2, "segments": []}),
        }):
            t_groq = eng.transcribe(wav_5s, model_name="deepgram-nova-3")
        self.assertTrue(t_groq.success)
        self.assertEqual(t_groq.model, "groq-whisper-turbo")
        self.assertTrue(t_groq.metadata.get("fallback_occurred"))
        self.assertEqual(t_groq.metadata.get("requested_model"), "deepgram-nova-3")

        with MockCloudHTTPRouter(routes={
            "deepgram_asr": requests.exceptions.Timeout("Deepgram timeout"),
            "groq_asr": requests.exceptions.Timeout("Groq timeout"),
        }):
            t_off = eng.transcribe(wav_5s, model_name="deepgram-nova-3")
        self.assertTrue(t_off.success)
        self.assertEqual(t_off.model, "offline-whisper")
        self.assertTrue(t_off.metadata.get("fallback_occurred"))
        self.assertEqual(t_off.metadata.get("requested_model"), "deepgram-nova-3")

    def test_t2_f6_1_max_recording_seconds_clamped_le_600(self):
        """F6.1 Boundary: ConfigManager.load_config() clamps max_recording_seconds to (0, 600.0]."""
        for bad_val in (9999, 1200.5, 0, -10):
            cfg = self.workspace.create_config({"max_recording_seconds": bad_val})
            val = float(cfg.get("max_recording_seconds"))
            self.assertGreater(val, 0.0, f"Invalid non-positive max_recording_seconds={val} for input {bad_val}")
            self.assertLessEqual(val, 600.0, f"Unclamped max_recording_seconds={val} for input {bad_val}")

    def test_t2_f6_2_safety_cap_600s_triggers_auto_stop_in_recorder(self):
        """F6.1 Boundary: AudioRecorder.SAFETY_CAP_SECONDS == 600.0 and _writer_worker triggers on_safety_cap once at 600s."""
        from app.audio_recorder import AudioRecorder

        self.assertEqual(AudioRecorder.SAFETY_CAP_SECONDS, 600.0)
        cap_events: List[int] = []
        rec = AudioRecorder(on_safety_cap=lambda: cap_events.append(1))
        rec.device_sample_rate = 16000
        rec.device_channels = 1
        rec.is_recording = True
        rec.start_time = time.time() - 600.0
        rec._stop_event.clear()
        rec._accumulated_16k_samples = []
        # Seed total just 0.5s below 600s so one 1.0s callback crosses SAFETY_CAP_SECONDS
        rec._total_16k_samples = int(599.5 * 16000)

        t_worker = threading.Thread(target=rec._writer_worker, daemon=True)
        rec._writer_thread = t_worker
        t_worker.start()
        try:
            blk = np.zeros((16000, 1), dtype=np.float32)
            rec._audio_callback(blk, len(blk), None, None)
            rec._audio_callback(blk, len(blk), None, None)
            deadline = time.time() + 3.0
            while not cap_events and time.time() < deadline:
                time.sleep(0.02)
        finally:
            _stop_recorder_threads(rec)

        self.assertEqual(len(cap_events), 1, f"Expected on_safety_cap once, got {len(cap_events)}")


# =============================================================================
# TIER 3: CROSS-FEATURE PAIRWISE COMBINATIONS (15 tests)
# =============================================================================
class TestProdReadinessTier3Pairwise(IsolatedE2ETestCase):
    """Tier 3: Pairwise feature combinations across F1-F6."""

    def setUp(self) -> None:
        super().setUp()
        _reset_global_caches()
        from app.offline.offline_engine import OfflineSpeechEngine
        OfflineSpeechEngine.get_whisper_model("tiny.en")

    def tearDown(self) -> None:
        _reset_global_caches()
        super().tearDown()

    def test_t3_01_f1_x_f3_tiny_en_streaming_plus_background_pass2_under_200ms(self):
        """F1 x F3: tiny.en 2.0-3.2s streaming + background Pass-2 + uncached stop-to-paste < 200ms."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager
        from app.intelligence.ollama_engine import OllamaEngine

        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "enable_marathon_streaming": True,
            "play_sounds": False,
            "auto_paste": True,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        done_evt = _attach_full_stop_listener(harness)
        samples = _load_16k_samples("clip_30s.wav")[: 10 * 16000]
        fake_ctx = AppContext("Notepad", "general", "offline-whisper", "Clear.", "Punctuation.")

        OllamaEngine._is_available = None
        with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
            with unittest.mock.patch("winsound.Beep"):
                _stream_samples_through_app(harness, samples, session_id="t3_01", trailing_silence_sec=1.0, min_expected_chunks=2)
                harness.app._pre_polished_cache = None
                t_stop = time.perf_counter()
                harness.app.on_stop_speech()
                ok = done_evt.wait(timeout=5.0)
                elapsed_ms = (time.perf_counter() - t_stop) * 1000.0

        harness.app._streaming_consumer_done.wait(timeout=2.0)
        harness.app._streaming_tail_done.wait(timeout=2.0)
        _stop_recorder_threads(harness.app.recorder)

        self.assertTrue(ok)
        self.assertLess(elapsed_ms, 200.0)
        self.assertGreaterEqual(len(harness.app.text_injector.pasted_texts), 1)

    def test_t3_02_f2_x_f3_silent_pause_inside_35s_streaming_preserves_range_and_disk_slice(self):
        """F2 x F3: >30s recording with mid-session silent pause preserves sample range and reads disk-backed Pass-2 slice."""
        from app.audio_recorder import AudioRecorder

        s5 = _load_16k_samples("clip_5s.wav")
        sil_3s = np.zeros(3 * 16000, dtype=np.float32)
        # > 33s total audio with silent gap in the middle
        combined = np.concatenate([s5, s5, s5, s5, s5, sil_3s, s5[: 2 * 16000]])

        rec = AudioRecorder()
        disk_wav = self.tmp_path / "recordings" / "t3_02_session.wav"
        disk_wav.parent.mkdir(parents=True, exist_ok=True)
        disk_wav.write_bytes(float32_to_wav_bytes(combined, 16000))

        rec.is_recording = True
        rec._current_wav_path = disk_wav
        rec._pruned_16k_samples = 320000  # 20s pruned
        rec._accumulated_16k_samples = [combined[320000:]]
        rec._total_16k_samples = len(combined)
        rec._known_list_len = 1
        rec._first_chunk_ref = rec._accumulated_16k_samples[0]

        c_speech = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
        self.assertIsNotNone(c_speech)
        saved_range = rec.get_last_chunk_sample_range()

        # Advance cursor onto the 3s silent segment
        sil_start = len(s5) * 5
        with rec._buffer_lock:
            rec._align_cursor_locked(sil_start)
        c_sil = rec.get_next_streaming_chunk(min_sec=2.0, max_sec=3.2, overlap_sec=0.4)
        self.assertIsNone(c_sil)
        self.assertEqual(rec.get_last_chunk_sample_range(), saved_range)

        # Disk-backed Pass-2 slice from pruned <20s region still succeeds
        p2_slice = rec.get_wav_slice(0, 80000)
        self.assertIsNotNone(p2_slice)
        with wave.open(io.BytesIO(p2_slice), "rb") as wf:
            self.assertEqual(wf.getnframes(), 80000)

    def test_t3_03_f2_x_f1_whisper_mode_no_fan_filter_x_silence_10s_e2e(self):
        """F2 x F1: whisper_mode=True + dsp_fan_filter_enabled=False on silence_10s.wav -> '' with zero hallucination."""
        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "whisper_mode": True,
            "dsp_fan_filter_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "silence_10s.wav").read_bytes()
        try:
            dur = feed_wav_via_recorder_callback(harness.app.recorder, wav_bytes)
            _, rec_wav, rec_dur, _, _ = harness.app.recorder.build_full_wav_bytes(wall_duration=dur)
        finally:
            _stop_recorder_threads(harness.app.recorder)

        self.assertEqual(rec_wav, b"")
        t0 = time.perf_counter()
        with MockCloudHTTPRouter():
            sig = harness.run_full_dictation(rec_wav, rec_dur)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(sig[0])
        self.assertEqual(sig[1], "")
        self.assertLess(elapsed_ms, 200.0)
        self.assertEqual(len(harness.app.text_injector.pasted_texts), 0)

    def test_t3_04_f3_x_f4_pass2_upgrade_invalidates_cache_and_shields_snippet(self):
        """F3 x F4: Background Pass-2 replace_clause_span invalidates _pre_polished_cache and shields snippet across Tier-2."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager

        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_t3_04",
            "api_key": "",
            "whisper_model": "tiny.en",
            "enable_marathon_streaming": True,
            "snippets": [{"trigger": "license header", "content": "// Copyright 2026 MIT"}],
            "dictionary": [{"spoken": "copyright", "replacement": "COPYRIGHT_MUTATED"}],
            "play_sounds": False,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        done_evt = _attach_full_stop_listener(harness)
        s5 = _load_16k_samples("clip_5s.wav")
        fake_ctx = AppContext("Notepad", "general", "groq-whisper-turbo", "Clear.", "Punctuation.")

        def _groq_asr_fn(req):
            wav_len = len(req.files["file"][1]) if isinstance(req.files, dict) and "file" in req.files else 0
            if wav_len > int(3.8 * 32000):
                return (200, {"text": "We shipped yesterday and please insert license header.", "duration": 4.5, "segments": []})
            n_asr = len(router.requests_for("groq_asr"))
            return (200, {"text": "we shipped yesterday" if n_asr == 1 else "and please insert license header.", "duration": 2.3, "segments": []})

        def _groq_chat_fn(req):
            msgs = (req.json_body or {}).get("messages", [])
            user_msg = msgs[-1]["content"] if msgs else ""
            # Tier-2 MUST receive sentinel placeholder, never raw snippet body
            self.assertIn("__SNIPPET_PLACEHOLDER_0__", user_msg)
            return (200, {"choices": [{"message": {"content": user_msg}}]})

        with MockCloudHTTPRouter(routes={"groq_asr": _groq_asr_fn, "groq_chat": _groq_chat_fn}) as router:
            with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
                with unittest.mock.patch("winsound.Beep"):
                    _stream_samples_through_app(harness, s5, session_id="t3_04", trailing_silence_sec=0.8, min_expected_chunks=2)
                    harness.app.on_stop_speech()
                    ok = done_evt.wait(timeout=6.0)

        harness.app._streaming_consumer_done.wait(timeout=2.0)
        harness.app._streaming_tail_done.wait(timeout=2.0)
        _stop_recorder_threads(harness.app.recorder)

        self.assertTrue(ok)
        out = harness.app.text_injector.pasted_texts[-1][0]
        self.assertIn("// Copyright 2026 MIT", out)
        self.assertNotIn("COPYRIGHT_MUTATED", out)

    def test_t3_05_f4_x_f5_custom_vocab_biasing_x_strict_verbatim_x_mid_sentence_snippet(self):
        """F4 x F5: custom_vocabulary biasing in Groq ASR + mid-sentence snippet + strict_verbatim numbers."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_t3_05",
            "custom_vocabulary": ["ZetaGraph"],
            "snippets": [{"trigger": "license header", "content": "// Copyright 2026 MIT"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)

        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": "we shipped ZetaGraph for $1,500 with 18% margin and please insert license header today",
                "duration": 5.0,
                "segments": [],
            }),
            "groq_chat": lambda req: (200, {
                "choices": [{"message": {"content": (req.json_body["messages"][-1]["content"]).replace("we shipped", "We shipped")}}]
            }),
        }) as router:
            ok, out, *_ = harness.run_speech_worker(wav_bytes, 5.0)

        self.assertTrue(ok)
        self.assertIn("ZetaGraph", (router.requests_for("groq_asr")[0].data or {}).get("prompt", ""))
        self.assertIn("$1,500", out)
        self.assertIn("18%", out)
        self.assertIn("and // Copyright 2026 MIT today", out)
        self.assertNotIn("please insert", out.lower())

    def test_t3_06_f4_x_f1_strict_verbatim_fidelity_mismatch_rescues_via_aipolish_under_20ms(self):
        """F4 x F1: TERM_FIDELITY_MISMATCH from LLM rescues via AIPolishBrain + UniversalPipeline preserving 18% in < 20ms."""
        from app.intelligence.ollama_engine import OllamaEngine

        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_t3_06",
            "api_key": "AIzaSy_t3_06",
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        OllamaEngine._is_available = False  # Deterministic offline rescue without port 11434 wait

        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "um the tax rate is 18% in 2026", "duration": 3.0, "segments": []}),
            # Both Gemini & Groq drop "18%" -> polish_strict_verbatim rejects with TERM_FIDELITY_MISMATCH
            "gemini_transform": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "The tax rate is in 2026."}]}}]}),
            "groq_chat": (200, {"choices": [{"message": {"content": "The tax rate is in 2026."}}]}),
        }):
            ok, out, *_ = harness.run_speech_worker(wav_bytes, 3.0)

        self.assertTrue(ok)
        self.assertIn("18%", out)
        self.assertIn("2026", out)
        pipe_ms = harness.app._last_timing_metrics.get("pipeline_stages_ms", {}).get("pipeline_total_ms", 999.0)
        self.assertLess(pipe_ms, 20.0)

    def test_t3_07_f5_x_f4_deepgram_401_fallback_still_runs_strict_verbatim_and_snippets(self):
        """F5 x F4: asr_provider='deepgram' 401 fallback to offline-whisper still runs strict-verbatim + snippets + dictionary."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "asr_provider": "deepgram",
            "model_name": "deepgram-nova-3",
            "deepgram_api_key": "dg_bad_401",
            "groq_api_key": "",
            "api_key": "AIzaSy_Valid_Polish",
            "whisper_model": "tiny.en",
            "snippets": [{"trigger": "fast accurate speech dictation", "text": "SHIELDED_SNIP"}],
            "dictionary": [{"spoken": "windows", "replacement": "Windows-11"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "deepgram_asr": (401, {"error": "Unauthorized"}),
            "gemini_transform": lambda req: (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{
                    "text": req.json_body["contents"][0]["parts"][0]["text"]
                }]}}]
            }),
        }) as router:
            ok, out, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 6.21)

        self.assertTrue(ok)
        self.assertEqual(model_used, "offline-whisper")
        self.assertGreaterEqual(len(router.requests_for("gemini_transform")), 1)
        self.assertIn("SHIELDED_SNIP", out)
        self.assertIn("Windows-11", out)

    def test_t3_08_f5_x_f2_gemini_asr_biasing_x_noise_10s_vad_gate(self):
        """F5 x F2: Gemini ASR with populated custom_vocabulary still blocks noise_10s.wav at AudioRecorder VAD gate."""
        cfg = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_Valid_Gate",
            "custom_vocabulary": ["ZetaGraph", "KubeMesh"],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "noise_10s.wav").read_bytes()
        try:
            dur = feed_wav_via_recorder_callback(harness.app.recorder, wav_bytes)
            _, rec_wav, rec_dur, _, _ = harness.app.recorder.build_full_wav_bytes(wall_duration=dur)
        finally:
            _stop_recorder_threads(harness.app.recorder)

        with MockCloudHTTPRouter(strict_unmocked=True) as router:
            sig = harness.run_full_dictation(rec_wav, rec_dur)
        self.assertTrue(sig[0])
        self.assertEqual(sig[1], "")
        self.assertEqual(len(router.requests_for("gemini_asr")), 0)

    def test_t3_09_f4_x_f3_compound_self_correction_across_two_pass_boundary(self):
        """F4 x F3: Clause split across 'budget was $500' and 'no, wait $750' reconciles in Pass-2 and passes strict-verbatim."""
        from app.transcription.context_reconciler import CumulativeContextReconciler
        from app.transformation.gemini_transform_service import GeminiTransformService

        rec = CumulativeContextReconciler()
        rec.reset(session_id="t3_09")
        rec.add_chunk(0, "The budget was $500", start_sample=0, end_sample=40000, session_id="t3_09")
        rec.add_chunk(1, "no, wait $750.", start_sample=40000, end_sample=80000, session_id="t3_09")
        span = rec.get_pending_clause_span(max_clause_sec=18.0, min_chunks=2, include_open_tail=False)
        self.assertIsNotNone(span)
        rec.replace_clause_span(span[0], span[1], "The budget was $500 no, wait $750.", session_id="t3_09")
        merged = rec.finalize()

        cfg = self.workspace.create_config({"api_key": "AIzaSy_Valid_T3_09", "groq_api_key": ""})
        svc = GeminiTransformService(cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "The budget was $750."}]}}]
            }),
        }):
            res = svc.polish_strict_verbatim(merged)
        self.assertTrue(res.success, f"Rejected valid self-correction across two-pass boundary: {res.error_message}")
        self.assertEqual(res.text, "The budget was $750.")

    def test_t3_10_f1_x_f4_re_purge_plus_command_mode_plus_dictionary(self):
        """F1 x F4: re.purge() + match_spoken_command (<1ms) + execute_command_category + dictionary normalization."""
        from app.commands import match_spoken_command
        from app.gemini_engine import GeminiEngine
        from app.transformation.gemini_transform_service import GeminiTransformService

        re.purge()
        t0 = time.perf_counter()
        matched = match_spoken_command("summarize this fast api architecture report")
        match_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(match_ms, 1.0)
        self.assertIsNotNone(matched)
        cmd, payload = matched

        cfg = self.workspace.create_config({
            "api_key": "",
            "groq_api_key": "",
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
        })
        res = GeminiTransformService(cfg).execute_command_category(cmd, payload)
        self.assertTrue(res.success)
        final = GeminiEngine.apply_dictionary(res.text, cfg.get_dictionary())
        self.assertIn("FastAPI", final)

    def test_t3_11_f4_x_f5_dev_ide_code_context_x_non_url_snippet_x_biasing(self):
        """F4 x F5: Dev IDE code context + custom_vocabulary + non-URL snippet protects snippet body while tagging spoken @engine.py."""
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transcription.universal_pipeline import UniversalPipeline

        snips = [{"trigger": "config note", "content": "check config.py on github"}]
        dictionary = [{"spoken": "github", "replacement": "GITHUB_X"}]
        cfg = self.workspace.create_config({
            "custom_vocabulary": ["Pydantic"],
            "snippets": snips,
            "dictionary": dictionary,
        })
        terms = UnifiedTranscriptionEngine(config_manager=cfg)._build_biasing_terms(max_terms=20)
        self.assertIn("Pydantic", terms)

        out = UniversalPipeline(cfg).process(
            "inspect engine.py with pydantic and config note",
            mode="quick_grammar",
            language="en",
            snippets=snips,
            dictionary=dictionary,
            app_name="VS Code",
            app_category="developer",
        )
        self.assertIn("@engine.py", out)
        self.assertIn("Pydantic", out)
        self.assertIn("check config.py on github", out)
        self.assertNotIn("@config.py", out)
        self.assertNotIn("GITHUB_X", out)

    def test_t3_12_f1_x_f5_invalid_groq_key_cached_zero_delay_next_dictation(self):
        """F1 x F5: First Groq 401 caches key; second dictation makes 0 HTTP calls to groq_asr or groq_chat."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_bad_cached_401",
            "api_key": "",
            "whisper_model": "tiny.en",
        })
        harness = HeadlessGeminiFlowHarness(cfg)

        with MockCloudHTTPRouter(routes={
            "groq_asr": (401, {"error": {"message": "Invalid API Key"}}),
            "groq_chat": (401, {"error": {"message": "Invalid API Key"}}),
        }) as r1:
            ok1, *_ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok1)
        self.assertEqual(len(r1.requests_for("groq_asr")), 1)

        with MockCloudHTTPRouter(strict_unmocked=True) as r2:
            ok2, out2, _, _, _, model2, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok2)
        self.assertEqual(model2, "offline-whisper")
        self.assertEqual(len(r2.requests_for("groq_asr")), 0)
        self.assertEqual(len(r2.requests_for("groq_chat")), 0)
        self.assertGreater(len(out2.strip()), 10)

    def test_t3_13_f3_x_f5_multilingual_config_with_biasing_and_reconciler(self):
        """F3 x F5: Multilingual config (primary_lang=None) + custom_vocabulary biasing + reconciler works crash-free."""
        from app.transcription.context_reconciler import CumulativeContextReconciler
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transcription.universal_pipeline import UniversalPipeline

        cfg = self.workspace.create_config({
            "selected_languages": ["English", "Spanish"],
            "custom_vocabulary": ["ZetaGraph"],
            "groq_api_key": "gsk_multi",
        })
        lang = cfg.get_primary_language_code()
        self.assertIsNone(lang)

        rec = CumulativeContextReconciler()
        rec.reset(session_id="multi")
        rec.add_chunk(0, "Hola equipo ZetaGraph", language=lang or "en", start_sample=0, end_sample=32000, session_id="multi")
        rec.add_chunk(1, "funciona perfecto.", language=lang or "en", start_sample=32000, end_sample=64000, session_id="multi")
        span = rec.get_pending_clause_span(min_chunks=2, include_open_tail=False)
        self.assertIsNotNone(span)
        rec.replace_clause_span(span[0], span[1], "Hola equipo ZetaGraph funciona perfecto.", language=lang, session_id="multi")
        merged = rec.finalize(language=lang)
        final = UniversalPipeline(cfg).process(merged, language=lang)
        self.assertIn("ZetaGraph", final)
        self.assertIn("funciona perfecto", final)

        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        self.assertIn("ZetaGraph", eng._build_biasing_terms(max_terms=10))

    def test_t3_14_f2_x_f4_quiet_speech_whisper_mode_x_cleanup_medium_style_casual(self):
        """F2 x F4: Quiet speech with whisper_mode=True + cleanup_level='medium' + Slack Casual style."""
        from app.audio_recorder import AudioRecorder
        from app.transcription.universal_pipeline import UniversalPipeline

        cfg = self.workspace.create_config({
            "whisper_mode": True,
            "dsp_fan_filter_enabled": False,
            "cleanup_level": "medium",
            "writing_style": "casual",
        })
        rec = AudioRecorder(config_manager=cfg)
        quiet = _load_16k_samples("clip_5s.wav") * 0.22
        rec.is_recording = True
        rec._accumulated_16k_samples = [quiet]
        rec._total_16k_samples = len(quiet)
        _, wav_bytes, _, _, _ = rec.build_full_wav_bytes(wall_duration=len(quiet) / 16000.0)
        self.assertGreater(len(wav_bytes), 44)

        out = UniversalPipeline(cfg).process(
            "um basically we are ready to ship now.",
            mode="quick_grammar",
            cleanup_level="medium",
            app_name="Slack",
            app_category="communication",
        )
        self.assertNotIn("um ", out.lower())
        self.assertFalse(out.endswith("."))

    def test_t3_15_f6_x_f3_600s_cap_plus_disk_pruned_streaming_cleanup(self):
        """F6 x F3: Clamped 600s config + disk-pruned >30s session stops cleanly with stop_recording(fast_streaming=True)."""
        from app.audio_recorder import AudioRecorder

        cfg = self.workspace.create_config({"max_recording_seconds": 1200})
        self.assertLessEqual(float(cfg.get("max_recording_seconds")), 600.0)

        rec = AudioRecorder(config_manager=cfg)
        disk_wav = self.tmp_path / "recordings" / "t3_15.wav"
        disk_wav.parent.mkdir(parents=True, exist_ok=True)
        arr = _load_16k_samples("clip_5s.wav")
        disk_wav.write_bytes(float32_to_wav_bytes(arr, 16000))

        rec.is_recording = True
        rec.start_time = time.time() - 35.0
        rec._current_wav_path = disk_wav
        rec._pruned_16k_samples = 480000
        rec._accumulated_16k_samples = [arr]
        rec._total_16k_samples = 480000 + len(arr)
        rec._rolling_chunks_emitted = True

        wav_path, wav_bytes, dur, samples_cnt, rms = rec.stop_recording(fast_streaming=True)
        self.assertFalse(rec.is_recording)
        self.assertGreater(dur, 30.0)


# =============================================================================
# TIER 4: REAL-WORLD MULTI-FEATURE SCENARIOS (6 tests)
# =============================================================================
class TestProdReadinessTier4RealWorldScenarios(IsolatedE2ETestCase):
    """Tier 4: End-to-end real-world multi-feature application workloads."""

    def setUp(self) -> None:
        super().setUp()
        _reset_global_caches()
        from app.offline.offline_engine import OfflineSpeechEngine
        OfflineSpeechEngine.get_whisper_model("tiny.en")

    def tearDown(self) -> None:
        _reset_global_caches()
        super().tearDown()

    def test_t4_s1_numbers_code_biasing_snippet_strict_verbatim_e2e(self):
        """Scenario 1: clip_numbers_code.wav in VS Code with biasing, numbers/currencies, strict-verbatim, snippet, & Shift+Alt+Z."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_numbers_code.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_s1_valid",
            "api_key": "AIzaSy_s1_valid",
            "custom_vocabulary": ["FastAPI", "Pydantic"],
            "custom_dictionary": [
                {"spoken": "snake case", "replacement": "snake_case"},
                {"spoken": "camel case", "replacement": "camelCase"},
            ],
            "snippets": [{"trigger": "project footer", "content": "// License MIT 2026"}],
            "auto_paste": True,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(
            cfg,
            app_name="VS Code",
            window_title="main.py - VS Code",
            app_category="dev",
        )
        raw_asr = (
            "um project update for 2026 the total cost is $1,500 with 18% tax "
            "we benchmarked the python api using snake case functions and camel case variables "
            "the constant pi is approximately 3.14 and please insert project footer"
        )
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": raw_asr, "duration": 20.42, "segments": []}),
            "gemini_transform": lambda req: (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{
                    "text": (
                        "Project update for 2026: the total cost is $1,500 with 18% tax. "
                        "We benchmarked the Python API using snake case functions and camel case variables. "
                        "The constant pi is approximately 3.14 and __SNIPPET_PLACEHOLDER_0__"
                    )
                }]}}]
            }),
        }) as router:
            sig = harness.run_full_dictation(wav_bytes, 20.42)

        self.assertTrue(sig[0])
        groq_prompt = (router.requests_for("groq_asr")[0].data or {}).get("prompt", "")
        self.assertIn("FastAPI", groq_prompt)
        self.assertIn("Pydantic", groq_prompt)

        tx_body = router.requests_for("gemini_transform")[0].json_body
        self.assertIs(tx_body.get("store"), False)
        self.assertEqual(tx_body.get("generationConfig", {}).get("thinkingConfig", {}).get("thinkingBudget"), 0)

        pasted = harness.app.text_injector.pasted_texts[-1][0]
        for expected in ("2026", "$1,500", "18%", "3.14", "snake_case", "camelCase", "// License MIT 2026"):
            self.assertIn(expected, pasted)

        # Verify Shift+Alt+Z reverts to pre-Tier-2 raw acoustic transcript
        with unittest.mock.patch("time.sleep"):
            harness.app._on_recover_last_transcript()
        self.assertEqual(harness.app.text_injector.pasted_texts[-1][0], raw_asr)

    def test_t4_s2_clip_30s_streaming_uncached_under_200ms_with_two_pass(self):
        """Scenario 2: clip_30s.wav real streaming (uncached < 200ms stop-to-paste) + Pass-2 reconciliation."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager
        from app.intelligence.ollama_engine import OllamaEngine

        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "enable_marathon_streaming": True,
            "play_sounds": False,
            "auto_paste": True,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        done_evt = _attach_full_stop_listener(harness)
        samples = _load_16k_samples("clip_30s.wav")
        fake_ctx = AppContext("Notepad", "general", "offline-whisper", "Clear.", "Punctuation.")

        OllamaEngine._is_available = None
        with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
            with unittest.mock.patch("winsound.Beep"):
                _stream_samples_through_app(
                    harness,
                    samples,
                    session_id="t4_s2",
                    trailing_silence_sec=1.2,
                    min_expected_chunks=4,
                    feed_block_sec=0.5,
                    feed_interval_sec=0.06,
                    wait_timeout=18.0,
                )
                harness.app._pre_polished_cache = None
                t_stop = time.perf_counter()
                harness.app.on_stop_speech()
                ok = done_evt.wait(timeout=5.0)
                stop_ms = (time.perf_counter() - t_stop) * 1000.0

        harness.app._streaming_consumer_done.wait(timeout=3.0)
        harness.app._streaming_tail_done.wait(timeout=3.0)
        _stop_recorder_threads(harness.app.recorder)

        self.assertTrue(ok)
        self.assertLess(stop_ms, 200.0, f"clip_30s uncached stop-to-paste took {stop_ms:.1f}ms (>= 200ms)")
        pasted = harness.app.text_injector.pasted_texts[-1][0]
        self.assertIn("welcome", pasted.lower())
        self.assertIn("desktop", pasted.lower())

    def test_t4_s3_clip_5s_invalid_key_fast_fail_with_biasing_and_snippet(self):
        """Scenario 3: clip_5s.wav invalid Gemini key 401 fast-fails in 1 call -> offline-whisper + UniversalPipeline."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_INVALID_S3",
            "groq_api_key": "",
            "whisper_model": "tiny.en",
            "custom_vocabulary": ["Gemini Flow"],
            "dictionary": [{"spoken": "windows", "replacement": "Windows-11"}],
            "snippets": [{"trigger": "fast accurate speech dictation", "text": "VERIFIED_SNIPPET_BODY"}],
            "auto_paste": True,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (401, {"error": {"message": "API_KEY_INVALID"}}),
            "gemini_transform": (401, {"error": {"message": "API_KEY_INVALID"}}),
        }) as router:
            sig = harness.run_full_dictation(wav_bytes, 6.21)

        self.assertTrue(sig[0])
        self.assertEqual(len(router.requests_for("gemini_asr")), 1)
        self.assertEqual(sig[5], "offline-whisper")
        pasted = harness.app.text_injector.pasted_texts[-1][0]
        self.assertIn("Windows-11", pasted)
        self.assertIn("VERIFIED_SNIPPET_BODY", pasted)

    def test_t4_s4_silence_and_noise_10s_zero_hallucination_with_whisper_mode(self):
        """Scenario 4: silence_10s.wav & noise_10s.wav with whisper_mode=True, dsp_fan_filter=False, and custom_vocabulary."""
        for wav_name in ("silence_10s.wav", "noise_10s.wav"):
            cfg = self.workspace.create_config({
                "model_name": "offline-whisper",
                "whisper_model": "tiny.en",
                "whisper_mode": True,
                "dsp_fan_filter_enabled": False,
                "custom_vocabulary": ["Gemini Flow", "KubeMesh", "ZetaGraph"],
                "auto_paste": True,
            })
            harness = HeadlessGeminiFlowHarness(cfg)
            wav_bytes = (SYNTHETIC_AUDIO_DIR / wav_name).read_bytes()
            try:
                dur = feed_wav_via_recorder_callback(harness.app.recorder, wav_bytes)
                _, rec_wav, rec_dur, _, _ = harness.app.recorder.build_full_wav_bytes(wall_duration=dur)
            finally:
                _stop_recorder_threads(harness.app.recorder)

            self.assertEqual(rec_wav, b"", f"{wav_name} produced non-empty WAV despite zero speech!")
            with MockCloudHTTPRouter():
                sig = harness.run_full_dictation(rec_wav, rec_dur)
            self.assertTrue(sig[0])
            self.assertEqual(sig[1], "")
            self.assertEqual(len(harness.app.text_injector.pasted_texts), 0)
            self.assertEqual(len(cfg.get_history()), 0)

    def test_t4_s5_compound_self_correction_mid_sentence_snippet_and_slack_casual(self):
        """Scenario 5: Compound self-correction + mid-sentence snippet + Slack Casual + Groq biasing."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_s5_valid",
            "api_key": "",
            "custom_vocabulary": ["FastAPI"],
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
            "snippets": [{"trigger": "license header", "content": "// Copyright 2026 MIT"}],
            "writing_style": "casual",
            "auto_paste": True,
            "auto_learn_enabled": False,
        })
        harness = HeadlessGeminiFlowHarness(
            cfg,
            app_name="Slack",
            window_title="#eng-releases - Slack",
            app_category="communication",
        )
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": "um yesterday i deploy the fast api service for $500 no, wait $750 and please insert license header in slack",
                "duration": 5.0,
                "segments": [],
            }),
            "groq_chat": (200, {
                "choices": [{"message": {"content": "Yesterday I deployed the fast api service for $750 and please insert __SNIPPET_PLACEHOLDER_0__ in Slack."}}]
            }),
        }) as router:
            sig = harness.run_full_dictation(wav_bytes, 5.0)

        self.assertTrue(sig[0])
        self.assertIn("FastAPI", (router.requests_for("groq_asr")[0].data or {}).get("prompt", ""))
        pasted = harness.app.text_injector.pasted_texts[-1][0]
        self.assertIn("FastAPI", pasted)
        self.assertIn("$750", pasted)
        self.assertNotIn("$500", pasted)
        self.assertIn("and // Copyright 2026 MIT in Slack", pasted)
        self.assertNotIn("please insert", pasted.lower())
        self.assertFalse(pasted.endswith("."))

    def test_t4_s6_clip_60s_marathon_disk_slice_pass2_and_600s_cap(self):
        """Scenario 6: clip_60s.wav marathon >30s disk-backed Pass-2 slice + max_recording_seconds=9999 clamped <= 600.0."""
        from app.audio_recorder import AudioRecorder
        from app.transcription.context_reconciler import CumulativeContextReconciler
        from app.transcription.engine import UnifiedTranscriptionEngine

        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "max_recording_seconds": 9999,
            "auto_paste": True,
        })
        self.assertLessEqual(float(cfg.get("max_recording_seconds")), 600.0)

        s60 = _load_16k_samples("clip_60s.wav")
        disk_wav = self.tmp_path / "recordings" / "marathon_60s.wav"
        disk_wav.parent.mkdir(parents=True, exist_ok=True)
        disk_wav.write_bytes(float32_to_wav_bytes(s60, 16000))

        rec = AudioRecorder(config_manager=cfg)
        rec.is_recording = True
        rec._current_wav_path = disk_wav
        pruned_at = 480000  # 30.0s pruned from RAM
        rec._pruned_16k_samples = pruned_at
        rec._accumulated_16k_samples = [s60[pruned_at:]]
        rec._total_16k_samples = len(s60)
        rec._known_list_len = 1
        rec._first_chunk_ref = rec._accumulated_16k_samples[0]

        # Extract disk-backed Pass-2 slice from pruned region [0..160000] (0s..10s)
        disk_slice = rec.get_wav_slice(0, 160000)
        self.assertIsNotNone(disk_slice)

        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        t_p2 = eng.transcribe(disk_slice, model_name="offline-whisper", decode_mode="final")
        self.assertTrue(t_p2.success)
        self.assertIn("minute", t_p2.text.lower())

        reconciler = CumulativeContextReconciler()
        reconciler.reset(session_id="s6_60s")
        reconciler.add_chunk(0, "This is a one", start_sample=0, end_sample=80000, session_id="s6_60s")
        reconciler.add_chunk(1, "minute benchmark.", start_sample=80000, end_sample=160000, session_id="s6_60s")
        reconciler.replace_clause_span(0, 1, t_p2.text.strip(), session_id="s6_60s")
        final_txt = reconciler.finalize()

        cfg.add_history_entry(text=final_txt, duration_sec=57.94, mode="quick_grammar", app_name="Notepad", model="offline-whisper")
        self.assertEqual(len(cfg.get_history()), 1)
        self.assertIn("minute", cfg.get_history()[0]["text"].lower())


if __name__ == "__main__":
    unittest.main()
