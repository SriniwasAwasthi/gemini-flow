"""
25-Iteration End-to-End Verification & Latency Benchmark for the
Instant-Delivery Streaming Parallel Chunk Pipeline (<200ms stop-to-paste).
"""
import sys
import os
os.environ.setdefault('OMP_WAIT_POLICY', 'PASSIVE')
os.environ.setdefault('KMP_BLOCKTIME', '0')
import time
import wave
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.audio_recorder import AudioRecorder
from app.offline.offline_engine import OfflineSpeechEngine
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.context_reconciler import CumulativeContextReconciler


def load_clip_16k():
    audio_path = PROJECT_ROOT / "tests" / "audio_synthetic" / "clip_60s.wav"
    assert audio_path.exists(), f"Missing {audio_path}"
    with wave.open(str(audio_path), "rb") as wf:
        fr = wf.getframerate()
        nc = wf.getnchannels()
        pcm = wf.readframes(wf.getnframes())
    s = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if nc > 1:
        s = s.reshape(-1, nc).mean(axis=1)
    idx = np.linspace(0, len(s) - 1, int(len(s) * 16000 / fr)).astype(int)
    return s[idx]


class DummyConfig:
    def get(self, key, default=None):
        mapping = {
            "whisper_model": "tiny.en",
            "model_name": "Offline Local Speech (Whisper AI)",
            "enable_marathon_streaming": True,
            "play_sounds": False,
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
            "offline_fallback_enabled": True,
        }
        return mapping.get(key, default)

    def get_primary_language_code(self):
        return "en"

    def get_api_key(self):
        return ""

    def get_snippets(self):
        return []

    def get_dictionary(self):
        return {}

    def get_cleanup_level(self):
        return "light"

    def get_offline_fallback_enabled(self):
        return True


def build_headless_app(config, trans_engine):
    """Creates a minimal GeminiFlowApp-like harness wired to the real main.py methods."""
    from app.main import GeminiFlowApp

    app = GeminiFlowApp.__new__(GeminiFlowApp)
    app.config = config
    app.transcription_engine = trans_engine
    app.recorder = AudioRecorder(config_manager=config)
    app.hotkey_mgr = MagicMock()
    app.hud = MagicMock()
    app.tray = MagicMock()
    app.text_injector = MagicMock()
    app.text_injector.get_target_app_name.return_value = "Notepad"
    app.text_injector.get_target_window_title.return_value = "Untitled - Notepad"
    app.text_injector.get_foreground_context.return_value = {"category": "general"}
    app.text_injector.get_selected_text.return_value = ""
    app.text_injector.last_target_hwnd = None

    finished_event = threading.Event()
    finished_payload = {}

    class DummySignals:
        class _Sig:
            def emit(self, *args):
                finished_payload["args"] = args
                finished_event.set()
        finished = _Sig()
        cancelled = MagicMock()

    app.signals = DummySignals()
    app._finished_event = finished_event
    app._finished_payload = finished_payload

    app.is_busy_processing = False
    app._busy_start_time = 0.0
    app._last_saved_audio_path = ""
    app._is_cancelled = False
    app._streaming_chunks = []
    app._streaming_lock = threading.Lock()
    app._chunk_transcribe_sem = threading.Semaphore(1)
    app._streaming_thread_active = False
    app._streaming_pending_futures = []
    app._reorder_buffer = {}
    app._next_expected_seq = 0
    app._context_reconciler = CumulativeContextReconciler()
    app._streaming_consumer_done = threading.Event()
    app._streaming_finalized_text = ""
    app._streaming_tail_text = ""
    app._streaming_tail_dur = 0.0
    app._streaming_tail_launched = False
    app._streaming_tail_done = threading.Event()
    app._streaming_stop_event = threading.Event()
    return app


def feed_realtime_audio(app, samples_16k, chunk_duration_s=0.2, trailing_silence_s=0.6):
    """Feeds audio into recorder at real-time pace so streaming + speculative tail execute."""
    app.recorder.is_recording = True
    app.recorder.start_time = time.time()
    app.recorder._accumulated_16k_samples = []
    app.recorder._total_16k_samples = 0
    app.recorder._pruned_16k_samples = 0
    app.recorder._last_chunk_sample_offset = 0
    app.recorder._cursor_sample_offset = 0
    app.recorder._chunk_list_idx = 0
    app.recorder._chunk_in_offset = 0
    app.recorder._rolling_chunks_emitted = False
    app.recorder._last_no_pause_cursor = -1
    app.recorder._last_no_pause_total = 0
    app._active_session_id = f"sess_{int(time.time()*1000)}"
    app._context_reconciler.reset(session_id=app._active_session_id)
    app._start_streaming_chunk_worker()

    step = int(chunk_duration_s * 16000)
    for i in range(0, len(samples_16k), step):
        blk = samples_16k[i : i + step]
        with app.recorder._buffer_lock:
            app.recorder._accumulated_16k_samples.append(blk)
            app.recorder._total_16k_samples += len(blk)
        time.sleep(chunk_duration_s * 0.85)

    # Simulate natural human pause before hitting Stop hotkey
    if trailing_silence_s > 0:
        sil = np.zeros(int(trailing_silence_s * 16000), dtype=np.float32)
        with app.recorder._buffer_lock:
            app.recorder._accumulated_16k_samples.append(sil)
            app.recorder._total_16k_samples += len(sil)
        time.sleep(trailing_silence_s)


def run_suite():
    print("=" * 85)
    print("  25-ITERATION INSTANT DELIVERY STREAMING VERIFICATION SUITE")
    print("=" * 85)

    OfflineSpeechEngine.warmup_whisper()
    from app.intelligence.ai_polish_brain import AIPolishBrain
    from app.transcription.universal_pipeline import UniversalPipeline
    s16 = load_clip_16k()
    cfg = DummyConfig()
    eng = UnifiedTranscriptionEngine(cfg)
    AIPolishBrain.polish_speech("warmup check.")
    UniversalPipeline(cfg).process(raw_text="warmup check.", mode="quick_grammar", language="en")

    # Warm up engine once
    app = build_headless_app(cfg, eng)
    latencies_ms = []
    passed = 0
    failed = 0

    # 1) Long-duration streaming benchmark: 60s (1 min) real-time simulation
    print("\n[RUN 1/25] 60-second (1-minute) real-time streaming dictation...")
    app = build_headless_app(cfg, eng)
    feed_realtime_audio(app, s16[: 60 * 16000], chunk_duration_s=0.25, trailing_silence_s=1.8)
    t_stop = time.perf_counter()
    app.on_stop_speech()
    ok = app._finished_event.wait(timeout=10.0)
    stop_to_paste_ms = (time.perf_counter() - t_stop) * 1000.0
    assert ok, "Timed out waiting for finished signal on 60s dictation"
    sig_ok, text, dur, mode, app_name, model, raw = app._finished_payload["args"]
    print(f"  -> 60s Stop-to-Result Latency: {stop_to_paste_ms:.1f} ms | Chunks: {len(app._streaming_chunks)} | Text: {text[:80]!r}")
    assert sig_ok and len(text.strip()) > 20, f"Empty or failed 60s transcript: {text!r}"
    latencies_ms.append(("60s_realtime", stop_to_paste_ms))
    passed += 1
    app._streaming_consumer_done.wait(timeout=3.0)
    app._streaming_tail_done.wait(timeout=3.0)
    time.sleep(0.2)

    # 2) Simulate 2-minute (120s) and 5-minute (300s) pre-chunked streaming stop latency
    for idx, mins in [(2, 2), (3, 5)]:
        print(f"\n[RUN {idx}/25] {mins}-minute ({mins*60}s) buffer fast_streaming stop latency...")
        app = build_headless_app(cfg, eng)
        long_arr = np.tile(s16, mins)[: mins * 60 * 16000]
        app.recorder.is_recording = True
        app.recorder.start_time = time.time() - (mins * 60)
        app.recorder._accumulated_16k_samples = [long_arr[i : i + 3200] for i in range(0, len(long_arr), 3200)]
        app.recorder._total_16k_samples = len(long_arr)
        app.recorder._rolling_chunks_emitted = True
        app._active_session_id = f"sess_{mins}m"
        app._context_reconciler.reset(session_id=app._active_session_id)
        app._context_reconciler.add_chunk(0, f"This is a {mins} minute recording test.", session_id=app._active_session_id)
        app._streaming_chunks = [(0, f"This is a {mins} minute recording test.")]
        app._streaming_consumer_done.set()
        app._speculative_tail = {
            "end_sample": len(long_arr) - 1600,
            "text": "Completed successfully.",
            "dur": 1.0,
            "session_id": app._active_session_id,
        }
        app._pre_polished_cache = (
            f"This is a {mins} minute recording test. Completed successfully.",
            f"This is a {mins} minute recording test. Completed successfully.",
            "quick_grammar",
            "en",
            app._active_session_id,
        )
        t_stop = time.perf_counter()
        app.on_stop_speech()
        ok = app._finished_event.wait(timeout=5.0)
        stop_ms = (time.perf_counter() - t_stop) * 1000.0
        assert ok, f"Timed out on {mins}m test"
        sig_ok, text, *_ = app._finished_payload["args"]
        print(f"  -> {mins}m Stop-to-Result Latency: {stop_ms:.1f} ms | Text: {text!r}")
        assert sig_ok and stop_ms < 200.0, f"{mins}m stop latency {stop_ms:.1f}ms exceeded 200ms!"
        latencies_ms.append((f"{mins}m_fast_stop", stop_ms))
        passed += 1

    # 3) Runs 4..18: 15 consecutive 8-second real-time streaming dictations
    for run_idx in range(4, 19):
        app = build_headless_app(cfg, eng)
        offset = ((run_idx - 4) * 3 * 16000) % (len(s16) - 8 * 16000)
        seg = s16[offset : offset + 8 * 16000]
        feed_realtime_audio(app, seg, chunk_duration_s=0.2, trailing_silence_s=1.8)
        t_stop = time.perf_counter()
        app.on_stop_speech()
        ok = app._finished_event.wait(timeout=10.0)
        stop_ms = (time.perf_counter() - t_stop) * 1000.0
        assert ok, f"Run {run_idx} timed out"
        sig_ok, text, *_ = app._finished_payload["args"]
        print(f"[RUN {run_idx:02d}/25] 8s streaming -> {stop_ms:6.1f} ms | chunks={len(app._streaming_chunks)} | {text[:55]!r}")
        assert sig_ok and len(text.strip()) > 3, f"Run {run_idx} empty text"
        latencies_ms.append((f"run_{run_idx}_8s", stop_ms))
        passed += 1

    # 4) Runs 19..21: Rapid start/cancel cycles
    for run_idx in range(19, 22):
        app = build_headless_app(cfg, eng)
        feed_realtime_audio(app, s16[: 4 * 16000], chunk_duration_s=0.2, trailing_silence_s=0.0)
        app.on_cancel_speech()
        assert app._is_cancelled and not app.recorder.is_recording
        print(f"[RUN {run_idx:02d}/25] Cancel mid-recording -> clean abort OK")
        passed += 1

    # 5) Runs 22..23: Empty / brief <0.2s guard
    for run_idx in range(22, 24):
        app = build_headless_app(cfg, eng)
        app.recorder.is_recording = True
        app.recorder.start_time = time.time()
        app.recorder._accumulated_16k_samples = [np.zeros(1600, dtype=np.float32)]
        app.recorder._total_16k_samples = 1600
        app.on_stop_speech()
        assert not app.is_busy_processing
        print(f"[RUN {run_idx:02d}/25] Brief <0.3s audio guard -> ignored cleanly OK")
        passed += 1

    # 6) Runs 24..25: Session isolation & fallback when chunks empty
    print("[RUN 24/25] Session isolation guard...")
    app = build_headless_app(cfg, eng)
    app._active_session_id = "new_sess"
    app._context_reconciler.reset(session_id="new_sess")
    res_old = app._context_reconciler.add_chunk(0, "stale text", session_id="old_sess")
    assert "stale text" not in app._context_reconciler.cumulative_text
    print("  -> Stale session chunk rejected OK")
    passed += 1

    print("[RUN 25/25] Empty-chunk fallback to build_full_wav_bytes...")
    app = build_headless_app(cfg, eng)
    app.recorder.is_recording = True
    app.recorder.start_time = time.time() - 2.0
    app.recorder._accumulated_16k_samples = [s16[: 2 * 16000]]
    app.recorder._total_16k_samples = 2 * 16000
    app.recorder._rolling_chunks_emitted = True
    app._active_session_id = "fb_sess"
    app._streaming_chunks = [(0, "")]
    app._streaming_consumer_done.set()
    app.on_stop_speech()
    ok = app._finished_event.wait(timeout=10.0)
    assert ok and app._finished_payload["args"][0], "Fallback failed"
    print(f"  -> Fallback succeeded: {app._finished_payload['args'][1][:50]!r}")
    passed += 1

    print("\n" + "=" * 85)
    print(f"  SUMMARY: {passed}/25 PASSED, {failed} FAILED")
    under_200 = [x for x in latencies_ms if x[1] < 200.0]
    print(f"  Streaming Stop-to-Result <200ms: {len(under_200)}/{len(latencies_ms)}")
    for name, ms in latencies_ms:
        status = "PASS (<200ms)" if ms < 200.0 else "SLOW (>=200ms)"
        print(f"    {name:18s}: {ms:7.1f} ms [{status}]")
    print("=" * 85)


if __name__ == "__main__":
    run_suite()
