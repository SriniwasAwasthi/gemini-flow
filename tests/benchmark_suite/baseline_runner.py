"""
M1 Before-Optimization Baseline Runner.
Executes unmodified Gemini Flow pipeline & AudioRecorder & UnifiedTranscriptionEngine
under BenchmarkIsolationContext + NonInvasivePipelineProfiler and writes
m1_artifacts/baseline_before.json.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.benchmark.benchmark_engine import MetricsTracker, PipelineTracer
from tests.benchmark_suite import DEFAULT_BASELINE_PATH, DEFAULT_FIXTURES_DIR, DEFAULT_MANIFEST_PATH
from tests.benchmark_suite.evaluator_ext import evaluate_transcript_accuracy
from tests.benchmark_suite.fixtures import generate_all_fixtures
from tests.benchmark_suite.isolation import BenchmarkIsolationContext
from tests.benchmark_suite.resource_monitor import ResourceMonitor, probe_gpu_vram_status
from tests.benchmark_suite.stt_benchmark import _load_env_keys_in_memory, run_stt_benchmarks
from tests.benchmark_suite.telemetry_hooks import NonInvasivePipelineProfiler
from tests.e2e.e2e_helpers import HeadlessGeminiFlowHarness, MockCloudHTTPRouter, feed_wav_via_recorder_callback


def _percentile(vals: List[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return float(s[min(int(len(s) * pct), len(s) - 1)])


def _run_headless_single_shot(
    wav_path: Path,
    ref_text: str,
    required_terms: List[str],
    mode_preset: str = "clean_dictation",
    active_profile: str = "casual",
    whisper_model: str = "tiny.en",
    snippets: List[Dict[str, Any]] = None,
    dictionary: List[Dict[str, Any]] = None,
    reset_cold: bool = False,
) -> Dict[str, Any]:
    """Runs an audio WAV end-to-end through unmodified HeadlessGeminiFlowHarness + _on_transcription_finished."""
    wav_bytes = wav_path.read_bytes()
    with BenchmarkIsolationContext(
        clear_env_keys=True,
        zero_default_keys=True,
        reset_whisper_cache=reset_cold,
    ) as iso:
        cfg_overrides: Dict[str, Any] = {
            "model_name": "offline-whisper",
            "whisper_model": whisper_model,
            "mode_preset": mode_preset,
            "active_profile": active_profile,
            "cleanup_level": "medium" if mode_preset == "fluent_english" else "light",
            "auto_paste": True,
            "enable_marathon_streaming": False,
        }
        if snippets is not None:
            cfg_overrides["snippets"] = snippets
        if dictionary is not None:
            cfg_overrides["dictionary"] = dictionary
            cfg_overrides["custom_dictionary"] = dictionary

        cfg = iso.create_config(cfg_overrides)
        harness = HeadlessGeminiFlowHarness(cfg, app_name="Notepad", app_category="general")
        # Connect signals.finished -> real _on_transcription_finished to capture history + UI delivery
        harness.app.signals.finished.connect(harness.app._on_transcription_finished)

        from app.transcription.chunker import get_audio_info
        dur_s, _, _, _ = get_audio_info(wav_bytes)

        tracer = PipelineTracer(
            mode=mode_preset,
            model_requested="offline-whisper",
            temperature=0.0,
            audio_seconds=dur_s,
        )

        with MockCloudHTTPRouter(strict_unmocked=False):
            with ResourceMonitor() as rmon:
                with NonInvasivePipelineProfiler(tracer=tracer) as prof:
                    prof.mark_session_start()
                    prof.mark_stop_entry()
                    ok, final_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, dur_s)
                    prof.mark_finalize_done()

        trace = tracer.finalize(model_used=model_used, audio_seconds=dur_s, success=bool(ok))
        acc = evaluate_transcript_accuracy(ref_text, final_txt, required_terms=required_terms)

        # Verify MetricsTracker isolation & recording
        mt = MetricsTracker()
        mt.record_event(
            model=model_used,
            latency=trace["e2e_total_ms"] / 1000.0,
            success=bool(ok),
            words_count=len((final_txt or "").split()),
            intent=mode_preset,
            app_name="Notepad",
            fallback=trace["fallback_occurred"],
            rtf=trace["rtf"],
            trace_summary=trace,
        )

        return {
            "success": bool(ok),
            "model_used": model_used,
            "fallback_occurred": bool(trace["fallback_occurred"]),
            "fallback_reason": trace["fallback_reason"],
            "audio_seconds": round(dur_s, 3),
            "e2e_total_ms": trace["e2e_total_ms"],
            "rtf": trace["rtf"],
            "stage_timings_ms": trace["stage_timings_ms"],
            "chunk_count": trace["chunk_count"],
            "observed_temperatures": prof.observed_temperatures,
            "accuracy": acc,
            "resources": rmon.summary,
            "output_preview": (final_txt or "")[:160],
        }


def _run_test2_streaming_chunk_storm(wav_path: Path, ref_text: str, required_terms: List[str]) -> Dict[str, Any]:
    """
    Reproduces the unmodified 2.8s streaming chunk storm on Test 2 (125s multi-pause audio):
    - Feeds 125s WAV into AudioRecorder via feed_wav_via_recorder_callback (measures resample_ms + capture)
    - Emits all <=2.8s streaming chunks + tail using the exact unmodified tiny.en window (1.8s-2.8s)
    - Transcribes chunks sequentially via UnifiedTranscriptionEngine + VocabEngine + VoiceTriggerExpander
      + CumulativeContextReconciler + UniversalPipeline + history + UI delivery
    """
    wav_bytes = wav_path.read_bytes()
    with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
        cfg = iso.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "mode_preset": "clean_dictation",
            "cleanup_level": "light",
            "auto_paste": True,
            "enable_marathon_streaming": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg, app_name="Notepad", app_category="general")
        harness.app.signals.finished.connect(harness.app._on_transcription_finished)

        tracer = PipelineTracer(
            mode="streaming_2.8s_tiny",
            model_requested="offline-whisper",
            temperature=0.0,
            audio_seconds=125.0,
        )

        with MockCloudHTTPRouter(strict_unmocked=False):
            with ResourceMonitor() as rmon:
                with NonInvasivePipelineProfiler(tracer=tracer) as prof:
                    prof.mark_session_start()

                    # 1. Feed audio through real AudioRecorder callback + writer_worker
                    dur_s = feed_wav_via_recorder_callback(harness.app.recorder, wav_bytes, block_ms=200)

                    # 2. Emit 1.8s-2.8s rolling chunks identically to app/main.py:925
                    chunks: List[bytes] = []
                    while True:
                        c = harness.app.recorder.get_next_streaming_chunk(min_sec=1.8, max_sec=2.8, overlap_sec=0.35)
                        if not c:
                            break
                        chunks.append(c)

                    prof.mark_stop_entry()
                    _, full_wav_bytes, stop_dur, _, _ = harness.app.recorder.stop_recording()
                    tail_wav = harness.app.recorder.get_tail_chunk(min_sec=0.2)

                    # 3. Sequential chunk ASR + VocabEngine + VoiceTriggerExpander + Reconciler (matches main.py:950-994)
                    from app.transcription.chunker import get_audio_info
                    from app.vocabulary.vocab_engine import VocabEngine

                    reconciler = harness.app._context_reconciler
                    reconciler.reset()
                    for cid, c_bytes in enumerate(chunks):
                        c_dur, _, _, _ = get_audio_info(c_bytes)
                        ctx_prompt = reconciler.get_context_prompt_for_model(max_words=60) if cid > 0 else ""
                        tr = harness.app.transcription_engine.transcribe(
                            c_bytes,
                            model_name="offline-whisper",
                            language="en",
                            previous_context=ctx_prompt,
                        )
                        c_txt = tr.text.strip() if (tr and tr.success) else ""
                        if c_txt:
                            c_txt = VocabEngine.get_instance().normalize(c_txt)
                            reconciler.add_chunk(chunk_id=cid, raw_text=c_txt, language="en", duration=c_dur)

                    if tail_wav and len(tail_wav) > 100:
                        t_dur, _, _, _ = get_audio_info(tail_wav)
                        ctx_prompt = reconciler.get_context_prompt_for_model(max_words=40)
                        t_tr = harness.app.transcription_engine.transcribe(
                            tail_wav,
                            model_name="offline-whisper",
                            language="en",
                            previous_context=ctx_prompt,
                        )
                        if t_tr and t_tr.success and t_tr.text.strip():
                            reconciler.add_chunk(
                                chunk_id=999999,
                                raw_text=t_tr.text.strip(),
                                language="en",
                                duration=t_dur,
                            )

                    merged_text = reconciler.finalize(language="en")

                    # 4. Run UniversalPipeline + _on_transcription_finished
                    from app.transcription.universal_pipeline import UniversalPipeline
                    pipe = UniversalPipeline(cfg)
                    final_txt = pipe.process(merged_text, language="en")
                    harness.app._on_transcription_finished(
                        True, final_txt, stop_dur or dur_s, "clean_dictation", "Notepad", "offline-whisper", merged_text
                    )
                    prof.mark_finalize_done()

        trace = tracer.finalize(model_used="offline-whisper", audio_seconds=dur_s, success=bool(final_txt))
        acc = evaluate_transcript_accuracy(ref_text, final_txt, required_terms=required_terms)
        return {
            "path": "streaming_2.8s_chunks",
            "streaming_chunks_emitted": len(chunks),
            "tail_emitted": bool(tail_wav),
            "audio_seconds": round(dur_s, 3),
            "e2e_total_ms": trace["e2e_total_ms"],
            "rtf": trace["rtf"],
            "stage_timings_ms": trace["stage_timings_ms"],
            "accuracy": acc,
            "resources": rmon.summary,
            "output_preview": (final_txt or "")[:160],
        }


def _run_repeated_stats(fixture: Dict[str, Any], iterations: int = 5) -> Dict[str, Any]:
    wav_p = Path(fixture["wav_path"])
    ref_txt = Path(fixture["txt_path"]).read_text(encoding="utf-8")
    req_terms = fixture.get("required_terms") or []

    # Warm run once so steady-state P50/P95 reflects warm model, while first cold run is captured separately
    cold_run = _run_headless_single_shot(wav_p, ref_txt, req_terms, reset_cold=True)
    warm_runs: List[Dict[str, Any]] = []
    for _ in range(iterations):
        warm_runs.append(_run_headless_single_shot(wav_p, ref_txt, req_terms, reset_cold=False))

    e2es = [r["e2e_total_ms"] for r in warm_runs]
    rtfs = [r["rtf"] for r in warm_runs]
    wers = [r["accuracy"]["wer"] for r in warm_runs]
    failures = sum(1 for r in warm_runs if not r["success"])
    fallbacks = sum(1 for r in warm_runs if r.get("fallback_occurred"))

    # Stage averages
    stage_avgs: Dict[str, float] = {}
    if warm_runs:
        keys = list(warm_runs[0]["stage_timings_ms"].keys())
        for k in keys:
            vals = [r["stage_timings_ms"][k] for r in warm_runs]
            stage_avgs[k] = round(sum(vals) / len(vals), 3)

    return {
        "fixture_id": fixture["id"],
        "audio_seconds": fixture["duration_sec"],
        "iterations": iterations,
        "cold_start_run": cold_run,
        "avg_e2e_ms": round(sum(e2es) / len(e2es), 2),
        "p50_e2e_ms": round(_percentile(e2es, 0.50), 2),
        "p95_e2e_ms": round(_percentile(e2es, 0.95), 2),
        "avg_rtf": round(sum(rtfs) / len(rtfs), 4),
        "avg_wer": round(sum(wers) / len(wers), 4),
        "failure_rate_pct": round((failures / float(iterations)) * 100.0, 2),
        "fallback_frequency_pct": round((fallbacks / float(iterations)) * 100.0, 2),
        "stage_averages_ms": stage_avgs,
        "sample_resources": warm_runs[-1]["resources"],
    }


def _run_test5_over_10m_probe(fixture_615: Dict[str, Any]) -> Dict[str, Any]:
    """
    Checks unmodified AudioRecorder.SAFETY_CAP_SECONDS (600.0s) cap behavior and
    unmodified UnifiedTranscriptionEngine behavior on >600s audio (pre-M3 baseline!).
    """
    from app.audio_recorder import AudioRecorder
    from app.transcription.engine import UnifiedTranscriptionEngine

    wav_p = Path(fixture_615["wav_path"])
    wav_bytes = wav_p.read_bytes()

    with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
        cfg = iso.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        cap_events: List[str] = []
        rec = AudioRecorder(sample_rate=16000, channels=1, config_manager=cfg, on_safety_cap=lambda: cap_events.append("capped"))
        safety_cap_val = float(AudioRecorder.SAFETY_CAP_SECONDS)

        # Feed real 615s WAV in 1000ms blocks via _audio_callback -> _writer_worker to trigger 600.0s cap naturally
        feed_wav_via_recorder_callback(rec, wav_bytes, block_ms=1000)
        deadline = time.time() + 3.0
        while not cap_events and time.time() < deadline:
            time.sleep(0.02)
        rec.stop_recording()

        # Check unmodified engine on full 615s WAV
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        t0 = time.perf_counter()
        tr = eng.transcribe(wav_bytes, model_name="offline-whisper")
        eng_ms = (time.perf_counter() - t0) * 1000.0

        return {
            "audio_recorder_safety_cap_seconds": safety_cap_val,
            "on_safety_cap_triggered": len(cap_events) >= 1,
            "unmodified_engine_on_615s": {
                "success": tr.success,
                "audio_seconds": round(tr.audio_seconds, 3),
                "covered_seconds": round(tr.covered_seconds, 3),
                "error_message": tr.error_message,
                "elapsed_ms": round(eng_ms, 2),
                "note": "Unmodified UnifiedTranscriptionEngine does NOT yet reject >600s (expected pre-M3 gap).",
            },
        }


def capture_baseline(
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    output_path: Path = DEFAULT_BASELINE_PATH,
    skip_cloud: bool = False,
) -> Dict[str, Any]:
    manifest = generate_all_fixtures(output_dir=fixtures_dir, force=False)
    fixtures = {f["id"]: f for f in manifest["fixtures"]}

    keys = _load_env_keys_in_memory()
    cred_presence = {
        "GEMINI_API_KEY": bool(keys.get("GEMINI_API_KEY") or keys.get("GOOGLE_API_KEY")),
        "GROQ_API_KEY": bool(keys.get("GROQ_API_KEY")),
        "OPENAI_API_KEY": bool(keys.get("OPENAI_API_KEY")),
        "DEEPGRAM_API_KEY": bool(keys.get("DEEPGRAM_API_KEY")),
    }

    baseline: Dict[str, Any] = {
        "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python_executable": sys.executable,
        "python_version": sys.version,
        "hardware": probe_gpu_vram_status(),
        "credentials_present": cred_presence,
        "manifest_path": str(fixtures_dir / "manifest.json"),
        "total_fixtures": manifest["total_fixtures"],
    }

    # E2E baselines
    baseline["short_utterance_4s_n5"] = _run_repeated_stats(fixtures["short_utterance_4s"], iterations=5)
    baseline["test1_30s_n5"] = _run_repeated_stats(fixtures["test1_30s"], iterations=5)

    t2_fx = fixtures["test2_125s"]
    t2_ref = Path(t2_fx["txt_path"]).read_text(encoding="utf-8")
    baseline["test2_125s"] = {
        "streaming_2.8s_chunk_storm": _run_test2_streaming_chunk_storm(
            Path(t2_fx["wav_path"]), t2_ref, t2_fx.get("required_terms", [])
        ),
        "single_shot": _run_headless_single_shot(
            Path(t2_fx["wav_path"]), t2_ref, t2_fx.get("required_terms", [])
        ),
    }

    for key in ("test3_300s", "test4_600s"):
        fx = fixtures[key]
        ref = Path(fx["txt_path"]).read_text(encoding="utf-8")
        baseline[key] = _run_headless_single_shot(Path(fx["wav_path"]), ref, fx.get("required_terms", []))

    baseline["test5_615s"] = _run_test5_over_10m_probe(fixtures["test5_615s"])

    # Representative accent, domain & acoustic probes
    extra_probes: Dict[str, Any] = {}
    for pid in (
        "domain_vocab_numbers_code",
        "accent_india_question",
        "accent_india_20s",
        "accent_india_meeting",
        "acoustic_silence_10s",
        "acoustic_noise_10s",
        "acoustic_noisy_12db",
        "acoustic_whisper_quiet",
        "mode_vocabulary",
        "mode_dictation",
        "mode_quick_text",
        "mode_professional_english",
        "mode_fluent_english",
    ):
        fx = fixtures[pid]
        ref = Path(fx["txt_path"]).read_text(encoding="utf-8")
        extra_probes[pid] = _run_headless_single_shot(
            Path(fx["wav_path"]),
            ref,
            fx.get("required_terms", []),
            mode_preset=fx.get("mode_target", "clean_dictation"),
        )
    baseline["diagnostic_fixtures"] = extra_probes

    # STT model benchmarks (local + cloud + temp=0.0 A/B)
    stt_data = run_stt_benchmarks(fixtures)
    if skip_cloud:
        stt_data["cloud_models"] = [{"status": "SKIPPED_BY_FLAG"}]
    baseline["stt_benchmarks"] = stt_data

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(baseline, indent=2), encoding="utf-8")
    return baseline


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture M1 before-optimization baseline.")
    parser.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_BASELINE_PATH)
    parser.add_argument("--skip-cloud", action="store_true")
    args = parser.parse_args()
    data = capture_baseline(fixtures_dir=args.fixtures_dir, output_path=args.output, skip_cloud=args.skip_cloud)
    print(f"Baseline captured -> {args.output}")
    print(
        f"  short_4s avg={data['short_utterance_4s_n5']['avg_e2e_ms']}ms "
        f"p95={data['short_utterance_4s_n5']['p95_e2e_ms']}ms | "
        f"test1_30s avg={data['test1_30s_n5']['avg_e2e_ms']}ms | "
        f"test2_125s stream={data['test2_125s']['streaming_2.8s_chunk_storm']['e2e_total_ms']}ms "
        f"vs single={data['test2_125s']['single_shot']['e2e_total_ms']}ms"
    )


if __name__ == "__main__":
    main()
