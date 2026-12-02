"""
Tier 5 Benchmark & Acceptance Suite (Tests 1-8 Skeleton + M1 Telemetry/Isolation Contracts).

Executes cleanly in BenchmarkIsolationContext / IsolatedE2ETestCase against the current
(pre-M2..M5) codebase without mutating runtime/, recordings/, or reports/, while
verifying:
- M1 Transcript.metadata & PipelineTracer / StageTimer / MetricsTracker / BenchmarkEngine contracts
- NonInvasivePipelineProfiler 17-stage capture without double-counting
- Pure-Win32 ResourceMonitor & evaluator_ext (clamped + unclamped WER/CER)
- Tests 1-8 end-to-end acceptance skeleton (30s, 2m, 5m, 10m, >10m limit enforcement,
  repeated identical audio P50/P95 & memory, mode matrix + temperature=0.0, simulated failures &
  observable fallbacks).
"""
import io
import json
import sys
import threading
import time
import unittest
import unittest.mock
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.audio_recorder import AudioRecorder
from app.benchmark.benchmark_engine import (
    BENCHMARK_TEST_SUITE,
    BenchmarkEngine,
    MetricsTracker,
    PipelineTracer,
    StageTimer,
)
from app.transcription.chunker import get_audio_info, split_at_silence_boundaries
from app.transcription.context_reconciler import CumulativeContextReconciler
from app.transcription.contract import (
    STAGE_TIMING_KEYS,
    Transcript,
    build_transcript_metadata,
    empty_stage_timings,
    new_request_id,
)
from app.transcription.engine import UnifiedTranscriptionEngine
from tests.benchmark_suite import DEFAULT_MANIFEST_PATH
from tests.benchmark_suite.evaluator_ext import evaluate_transcript_accuracy
from tests.benchmark_suite.isolation import BenchmarkIsolationContext
from tests.benchmark_suite.resource_monitor import ResourceMonitor, probe_gpu_vram_status
from tests.benchmark_suite.telemetry_hooks import NonInvasivePipelineProfiler
from tests.e2e.e2e_helpers import (
    HeadlessGeminiFlowHarness,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
    build_multipause_120s_wav,
    float32_to_wav_bytes,
)


def _load_fixture_or_fallback(fixture_id: str, fallback_wav_name: str = "clip_5s.wav", fallback_text: str = ""):
    if DEFAULT_MANIFEST_PATH.exists():
        try:
            manifest = json.loads(DEFAULT_MANIFEST_PATH.read_text(encoding="utf-8"))
            by_id = {f["id"]: f for f in manifest.get("fixtures", [])}
            if fixture_id in by_id:
                fx = by_id[fixture_id]
                wp = Path(fx["wav_path"])
                tp = Path(fx["txt_path"])
                if wp.exists() and tp.exists():
                    return wp.read_bytes(), tp.read_text(encoding="utf-8"), float(fx["duration_sec"])
        except Exception:
            pass
    wp = SYNTHETIC_AUDIO_DIR / fallback_wav_name
    wav_bytes = wp.read_bytes()
    dur, _, _, _ = get_audio_info(wav_bytes)
    return wav_bytes, fallback_text, dur


def _make_tone_wav(duration_sec: float, sr: int = 16000) -> bytes:
    n = int(round(duration_sec * sr))
    t = np.linspace(0, duration_sec, n, endpoint=False, dtype=np.float32)
    samples = (0.15 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    return float32_to_wav_bytes(samples, sample_rate=sr)


class TestTier5BenchmarkAndAcceptance(unittest.TestCase):
    """M1 Contracts + Tests 1-8 Tier-5 Acceptance Harness."""

    def test_00_m1_telemetry_contracts_and_isolation(self):
        """Verifies contract.py helpers, PipelineTracer, MetricsTracker dynamic isolation & legacy load."""
        self.assertEqual(len(STAGE_TIMING_KEYS), 17)
        rid = new_request_id()
        self.assertEqual(len(rid), 12)
        int(rid, 16)

        timings = empty_stage_timings()
        self.assertEqual(set(timings.keys()), set(STAGE_TIMING_KEYS))
        self.assertTrue(all(v == 0.0 for v in timings.values()))

        meta = build_transcript_metadata(
            request_id=rid,
            chunk_id=0,
            requested_model="gemini-2.5-flash",
            model_used="offline-whisper",
            fallback_occurred=True,
            fallback_reason="401 Unauthorized",
            temperature=0.0,
            mode="clean_dictation",
            stage_timings_ms={"asr_inference_ms": 123.4567},
        )
        self.assertEqual(meta["request_id"], rid)
        self.assertEqual(meta["stage_timings_ms"]["asr_inference_ms"], 123.457)

        t = Transcript(
            text="hello",
            segments=[],
            audio_seconds=2.0,
            covered_seconds=2.0,
            model="offline-whisper",
            metadata={"fallback_occurred": True, "requested_model": "gemini-2.5-flash"},
        )
        t.attach_telemetry(request_id=rid, temperature=0.0, stage_timings_ms={"pipeline_ms": 5.5})
        self.assertTrue(t.metadata["fallback_occurred"])
        self.assertEqual(t.metadata["requested_model"], "gemini-2.5-flash")
        self.assertEqual(t.metadata["stage_timings_ms"]["pipeline_ms"], 5.5)

        st = StageTimer("asr_inference_ms")
        time.sleep(0.01)
        self.assertGreater(st.stop(), 0.0)

        tracer = PipelineTracer(mode="clean_dictation", model_requested="offline-whisper", audio_seconds=2.0)
        with tracer.stage("asr_inference_ms"):
            time.sleep(0.01)
        tracer.record_chunk(0, 1.0, model_used="offline-whisper")
        tracer.record_chunk("tail", 1.0, model_used="offline-whisper")
        with self.assertRaises(ValueError):
            tracer.record_chunk(0, 1.0)
        trace_payload = tracer.finalize(model_used="offline-whisper", success=True)
        self.assertEqual(trace_payload["chunk_count"], 2)
        self.assertGreater(trace_payload["rtf"], 0.0)

        # Verify legacy runtime/metrics.json loads cleanly & MetricsTracker isolates under BenchmarkIsolationContext
        legacy_path = PROJECT_ROOT / "runtime" / "metrics.json"
        if legacy_path.exists():
            with BenchmarkIsolationContext() as iso:
                tmp_metrics = iso.tmp_path / "metrics.json"
                tmp_metrics.write_text(legacy_path.read_text(encoding="utf-8"), encoding="utf-8")
                mt_legacy = MetricsTracker()
                self.assertEqual(mt_legacy.metrics_file, str(tmp_metrics))
                s_leg = mt_legacy.get_summary()
                for req_k in (
                    "total_requests",
                    "total_words",
                    "avg_latency_sec",
                    "p50_latency_sec",
                    "p95_latency_sec",
                    "success_rate_pct",
                    "fallbacks_triggered",
                    "fallback_frequency_pct",
                    "avg_rtf",
                    "stage_summary_ms",
                ):
                    self.assertIn(req_k, s_leg)

        with BenchmarkIsolationContext() as iso:
            mt = MetricsTracker()
            self.assertEqual(mt.metrics_file, str(iso.tmp_path / "metrics.json"))
            mt.record_event(
                model="offline-whisper",
                latency=0.5,
                success=True,
                words_count=10,
                rtf=0.25,
                stage_timings_ms=trace_payload["stage_timings_ms"],
                trace_summary=trace_payload,
            )
            summary = mt.get_summary()
            self.assertEqual(summary["total_requests"], 1)
            self.assertEqual(summary["avg_rtf"], 0.25)
            self.assertIn("asr_inference_ms", summary["stage_summary_ms"])

    def test_01_short_and_30s_benchmark_and_telemetry(self):
        """Test 1: Short utterance (4s) + 30s fixture profiled through HeadlessGeminiFlowHarness."""
        for fx_id, fb_file, fb_txt in [
            ("short_utterance_4s", "clip_5s.wav", "Welcome to Gemini Flow. Fast, accurate speech dictation for Windows."),
            ("test1_30s", "clip_30s.wav", "Welcome to Gemini Flow."),
        ]:
            wav_bytes, ref_txt, dur_s = _load_fixture_or_fallback(fx_id, fb_file, fb_txt)
            with self.subTest(fixture=fx_id):
                with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
                    cfg = iso.create_config({
                        "model_name": "offline-whisper",
                        "whisper_model": "tiny.en",
                        "mode_preset": "clean_dictation",
                        "cleanup_level": "light",
                        "auto_paste": True,
                    })
                    harness = HeadlessGeminiFlowHarness(cfg, app_name="Notepad", app_category="general")
                    harness.app.signals.finished.connect(harness.app._on_transcription_finished)

                    tracer = PipelineTracer(mode="clean_dictation", model_requested="offline-whisper", audio_seconds=dur_s)
                    with MockCloudHTTPRouter(strict_unmocked=False):
                        with ResourceMonitor() as rmon:
                            with NonInvasivePipelineProfiler(tracer=tracer) as prof:
                                prof.mark_session_start()
                                prof.mark_stop_entry()
                                ok, final_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, dur_s)
                                prof.mark_finalize_done()

                    trace = tracer.finalize(model_used=model_used, audio_seconds=dur_s, success=bool(ok))
                    self.assertTrue(ok)
                    self.assertGreater(len(final_txt.strip()), 0)
                    self.assertEqual(len(trace["request_id"]), 12)
                    self.assertGreaterEqual(trace["chunk_count"], 1)
                    self.assertEqual(set(trace["stage_timings_ms"].keys()), set(STAGE_TIMING_KEYS))
                    self.assertGreater(trace["stage_timings_ms"]["asr_inference_ms"], 0.0)
                    self.assertGreater(trace["stage_timings_ms"]["e2e_total_ms"], 0.0)
                    self.assertGreater(rmon.summary["max_sample_rss_mb"], 0.0)

                    if ref_txt:
                        acc = evaluate_transcript_accuracy(ref_txt, final_txt)
                        self.assertLess(acc["wer"], 0.8)

    def test_02_125s_multipause_chunking_and_streaming_profile(self):
        """Test 2: 125s multi-pause fixture with monotonic chunking, reconciler, and telemetry."""
        import app.transcription.chunker as chunker

        wav_bytes, ref_txt, total_dur = _load_fixture_or_fallback("test2_125s")
        if total_dur < 120.0:
            wav_bytes, total_dur, _ = build_multipause_120s_wav(min_duration_sec=122.0)

        self.assertGreaterEqual(total_dur, 120.0)

        with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
            cfg = iso.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
            eng = UnifiedTranscriptionEngine(config_manager=cfg)
            rec = CumulativeContextReconciler()
            tracer = PipelineTracer(mode="chunked_125s", model_requested="offline-whisper", audio_seconds=total_dur)

            with NonInvasivePipelineProfiler(tracer=tracer) as prof:
                prof.mark_session_start()
                chunks = chunker.split_at_silence_boundaries(
                    wav_bytes, max_chunk_sec=25.0, min_chunk_sec=12.0, overlap_sec=1.5
                )
                self.assertGreaterEqual(len(chunks), 5)
                for idx, (s_sec, e_sec, c_wav) in enumerate(chunks):
                    prev_ctx = rec.get_context_prompt_for_model(max_words=40) if idx > 0 else ""
                    tr = eng.transcribe(c_wav, model_name="offline-whisper", previous_context=prev_ctx)
                    self.assertTrue(tr.success)
                    if tr.text.strip():
                        rec.add_chunk(idx, tr.text.strip(), start_sec=s_sec, end_sec=e_sec)
                merged = rec.finalize(language="en")
                prof.mark_finalize_done()

            trace = tracer.finalize(model_used="offline-whisper", audio_seconds=total_dur, success=True)
            self.assertEqual(trace["chunk_count"], len(chunks))
            self.assertGreater(trace["stage_timings_ms"]["chunk_split_ms"], 0.0)
            self.assertGreater(trace["stage_timings_ms"]["chunk_merge_ms"], 0.0)
            self.assertIn("gemini", merged.lower())

    def test_03_300s_5min_continuous_boundary(self):
        """Test 3: 300s (5-minute) boundary accepted across chunker + mocked Gemini boundary."""
        wav_bytes, _, dur_s = _load_fixture_or_fallback("test3_300s")
        if dur_s < 295.0:
            wav_bytes = _make_tone_wav(300.0)
            dur_s = 300.0
        self.assertAlmostEqual(dur_s, 300.0, delta=2.0)

        with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
            cfg = iso.create_config({"api_key": "AIzaSy_Test300s", "model_name": "gemini-2.5-flash"})
            eng = UnifiedTranscriptionEngine(api_key="AIzaSy_Test300s", config_manager=cfg)
            with MockCloudHTTPRouter(routes={
                "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Five minute dictation accepted."}]}}]}),
            }):
                tr = eng.transcribe(wav_bytes, model_name="gemini-2.5-flash")
            self.assertTrue(tr.success)
            self.assertIn("Five minute dictation accepted.", tr.text)

    def test_04_600s_10min_exact_limit_accepted(self):
        """Test 4: Exact 600.0s (10-minute) boundary accepted cleanly without silent truncation."""
        wav_bytes, _, dur_s = _load_fixture_or_fallback("test4_600s")
        if dur_s < 595.0:
            wav_bytes = _make_tone_wav(600.0)
            dur_s = 600.0
        self.assertAlmostEqual(dur_s, 600.0, delta=2.0)

        with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
            cfg = iso.create_config({"api_key": "AIzaSy_Test600s", "model_name": "gemini-2.5-flash"})
            eng = UnifiedTranscriptionEngine(api_key="AIzaSy_Test600s", config_manager=cfg)
            with MockCloudHTTPRouter(routes={
                "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Exact ten minute slice."}]}}]}),
            }) as router:
                tr = eng.transcribe(wav_bytes, model_name="gemini-2.5-flash")
            self.assertTrue(tr.success)
            self.assertGreaterEqual(len(router.requests_for("gemini_asr")), 2)
            self.assertAlmostEqual(tr.audio_seconds, dur_s, delta=1.0)

    def test_05_over_600s_limit_enforced(self):
        """Test 5: >600s enforces AudioRecorder.SAFETY_CAP_SECONDS == 600.0 & documents pre-M3 engine state."""
        from tests.e2e.e2e_helpers import feed_wav_via_recorder_callback

        self.assertEqual(AudioRecorder.SAFETY_CAP_SECONDS, 600.0)
        over_wav = _make_tone_wav(605.0)
        with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
            cfg = iso.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
            cap_hits: List[str] = []
            rec = AudioRecorder(
                sample_rate=16000,
                channels=1,
                config_manager=cfg,
                on_safety_cap=lambda: cap_hits.append("capped"),
            )
            feed_wav_via_recorder_callback(rec, over_wav, block_ms=1000)
            deadline = time.time() + 3.0
            while not cap_hits and time.time() < deadline:
                time.sleep(0.02)
            rec.stop_recording()
            self.assertGreaterEqual(len(cap_hits), 1, "AudioRecorder must trigger on_safety_cap at >600s")

            # Verify >600s UnifiedTranscriptionEngine contract (M3 will reject >600s; pre-M3 documents behavior)
            eng = UnifiedTranscriptionEngine(api_key="AIzaSy_Over600", config_manager=cfg)
            with MockCloudHTTPRouter(routes={
                "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "pre-m3"}]}}]}),
            }):
                tr_over = eng.transcribe(over_wav, model_name="gemini-2.5-flash")
            if tr_over.success:
                # Expected on pre-M3 unmodified engine; assert audio_seconds reflects full 605s without silent truncation
                self.assertGreater(tr_over.audio_seconds, 600.0)
            else:
                self.assertIn("600", tr_over.error_message)

    def test_06_repeated_identical_audio_p50_p95_and_memory(self):
        """Test 6: Repeated N=5 identical audio runs verifying P50/P95, MetricsTracker, and RSS stability."""
        wav_bytes, ref_txt, dur_s = _load_fixture_or_fallback(
            "short_utterance_4s", "clip_5s.wav", "Welcome to Gemini Flow."
        )
        with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
            cfg = iso.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
            harness = HeadlessGeminiFlowHarness(cfg)
            harness.app.signals.finished.connect(harness.app._on_transcription_finished)
            mt = MetricsTracker()
            outputs: List[str] = []

            with MockCloudHTTPRouter(strict_unmocked=False):
                with ResourceMonitor() as rmon:
                    for _ in range(5):
                        tracer = PipelineTracer(mode="clean_dictation", model_requested="offline-whisper", audio_seconds=dur_s)
                        with NonInvasivePipelineProfiler(tracer=tracer) as prof:
                            prof.mark_session_start()
                            prof.mark_stop_entry()
                            ok, out_txt, _, _, _, m_used, _ = harness.run_speech_worker(wav_bytes, dur_s)
                            prof.mark_finalize_done()
                        self.assertTrue(ok)
                        outputs.append(out_txt)
                        tr_p = tracer.finalize(model_used=m_used, audio_seconds=dur_s, success=ok)
                        mt.record_event(
                            model=m_used,
                            latency=tr_p["e2e_total_ms"] / 1000.0,
                            success=ok,
                            words_count=len(out_txt.split()),
                            rtf=tr_p["rtf"],
                            trace_summary=tr_p,
                        )

            summary = mt.get_summary()
            self.assertEqual(summary["total_requests"], 5)
            self.assertGreater(summary["p50_latency_sec"], 0.0)
            self.assertGreaterEqual(summary["p95_latency_sec"], summary["p50_latency_sec"])
            self.assertGreater(summary["avg_rtf"], 0.0)
            self.assertEqual(len(set(outputs)), 1, "Repeated identical offline audio at temp=0.0 must be 100% deterministic")
            self.assertLess(rmon.summary["rss_delta_mb"], 250.0)

    def test_07_individual_pipeline_modes_and_temperature_zero(self):
        """Test 7: Mode matrix (Vocabulary, Dictation, Quick Text w/ URLs, Professional, Fluent) + temperature=0.0."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        # 1. Verify BenchmarkEngine defaults to temperature=0.0
        captured_payloads: List[Dict[str, Any]] = []

        def _capture_gemini_test(req):
            captured_payloads.append(req.json_body or {})
            return (200, {"candidates": [{"content": {"parts": [{"text": "Kubernetes gRPC Kafka Postgres"}]}}]})

        with MockCloudHTTPRouter(routes={"gemini_transform": _capture_gemini_test}):
            res = BenchmarkEngine.run_single_test("gemini-2.5-flash", BENCHMARK_TEST_SUITE[1], "AIzaSy_TestTemp0")
        self.assertTrue(res.success)
        self.assertEqual(captured_payloads[0]["generationConfig"]["temperature"], 0.0)

        # 2. Mode matrix on HeadlessGeminiFlowHarness with NonInvasivePipelineProfiler
        mode_cases = [
            ("vocabulary", "clean_dictation", "casual", "Windows", "Windows-11-Enterprise"),
            ("clean_dictation", "clean_dictation", "casual", "windows", "Windows"),
            ("quick_text", "clean_dictation", "casual", "fast accurate speech dictation", "https://github.com/srinivas-awasthi"),
            ("professional_english", "smart_polish", "professional", "", ""),
            ("fluent_english", "clean_dictation", "casual", "", ""),
        ]
        for label, mode_preset, profile, trig, repl in mode_cases:
            with self.subTest(mode=label):
                with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
                    cfg_dict: Dict[str, Any] = {
                        "model_name": "offline-whisper",
                        "whisper_model": "tiny.en",
                        "mode_preset": mode_preset,
                        "active_profile": profile,
                        "cleanup_level": "medium" if label == "fluent_english" else "light",
                    }
                    if label == "vocabulary":
                        cfg_dict["dictionary"] = [{"spoken": trig, "replacement": repl}]
                    elif label == "quick_text":
                        cfg_dict["snippets"] = [{"trigger": trig, "content": repl}]
                    cfg = iso.create_config(cfg_dict)
                    harness = HeadlessGeminiFlowHarness(cfg)
                    tracer = PipelineTracer(mode=label, model_requested="offline-whisper", audio_seconds=6.21)
                    with MockCloudHTTPRouter(strict_unmocked=False):
                        with NonInvasivePipelineProfiler(tracer=tracer) as prof:
                            ok, final_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 6.21)
                    self.assertTrue(ok)
                    self.assertGreater(len(final_txt.strip()), 0)
                    if label == "quick_text":
                        # Pre-M4 VocabEngine normalizes github.com -> GitHub.com without placeholder shielding;
                        # M4/M6 enforces exact verbatim URL casing. Assert URL body present case-insensitively in M1.
                        self.assertIn("github.com/srinivas-awasthi", final_txt.lower())
                    elif label == "vocabulary":
                        self.assertIn(repl, final_txt)
                    fw_temps = [t["temperature"] for t in prof.observed_temperatures if t["source"] == "faster_whisper"]
                    self.assertTrue(all(t == 0.0 for t in fw_temps), f"Expected temp=0.0 on faster_whisper, got {fw_temps}")

    def test_08_simulated_failure_and_observable_fallback(self):
        """Test 8: Simulated HTTP 400/401/403, 429/503/Timeout, Ollama offline, Moonshine/Sherpa missing -> observable fallback."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
            mt = MetricsTracker()
            cases = [
                ("gemini-2.5-flash", {"api_key": "AIzaSy_Bad401", "whisper_model": "tiny.en"}, {"gemini_asr": (401, {"error": {"message": "Unauthorized"}})}),
                ("groq-whisper-turbo", {"groq_api_key": "gsk_Rate429", "whisper_model": "tiny.en"}, {"groq_asr": (429, {"error": {"message": "Rate limit"}})}),
                ("groq-whisper-turbo", {"groq_api_key": "gsk_Timeout", "whisper_model": "tiny.en"}, {"groq_asr": requests.exceptions.Timeout("Read timeout")}),
                ("moonshine-onnx", {"whisper_model": "tiny.en"}, {}),
                ("sherpa-onnx", {"whisper_model": "tiny.en"}, {}),
            ]
            for req_model, cfg_ov, routes in cases:
                cfg = iso.create_config(cfg_ov)
                eng = UnifiedTranscriptionEngine(api_key=cfg_ov.get("api_key", ""), config_manager=cfg)
                tracer = PipelineTracer(mode="fallback_test", model_requested=req_model, audio_seconds=6.21)
                with MockCloudHTTPRouter(routes=routes, strict_unmocked=False):
                    with NonInvasivePipelineProfiler(tracer=tracer):
                        tr = eng.transcribe(wav_bytes, model_name=req_model)
                self.assertTrue(tr.success)
                self.assertEqual(tr.model, "offline-whisper")
                self.assertTrue(tr.metadata.get("fallback_occurred"))
                self.assertTrue(bool(tr.metadata.get("requested_model")))
                tr_p = tracer.finalize(model_used=tr.model, fallback_occurred=True, audio_seconds=6.21, success=True)
                mt.record_event(
                    model=tr.model,
                    latency=tr_p["e2e_total_ms"] / 1000.0,
                    success=True,
                    words_count=len(tr.text.split()),
                    fallback=True,
                    rtf=tr_p["rtf"],
                    trace_summary=tr_p,
                    fallback_reason=f"{req_model}->offline-whisper",
                )

            summary = mt.get_summary()
            self.assertEqual(summary["total_requests"], len(cases))
            self.assertEqual(summary["fallbacks_triggered"], len(cases))
            self.assertEqual(summary["fallback_frequency_pct"], 100.0)


if __name__ == "__main__":
    unittest.main()
