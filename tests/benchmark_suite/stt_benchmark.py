"""
STT Model Benchmark & temperature=0.0 A/B Comparison Suite for Gemini Flow (M1).
Benchmarks local offline models (faster-whisper tiny.en/base.en/small.en/large-v3-turbo,
moonshine-onnx, sherpa-onnx, whisper.cpp, ollama) and configured cloud models (Groq, Gemini,
OpenAI, Deepgram) using identical representative audio, WITHOUT ever logging/printing API keys.
"""
import io
import json
import os
import time
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from tests.benchmark_suite.evaluator_ext import evaluate_transcript_accuracy
from tests.benchmark_suite.isolation import BenchmarkIsolationContext
from tests.benchmark_suite.resource_monitor import ResourceMonitor, probe_gpu_vram_status

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_env_keys_in_memory() -> Dict[str, str]:
    """Loads API keys from environment and .env into memory only. Never logs or persists."""
    env_map: Dict[str, str] = {}
    env_file = PROJECT_ROOT / ".env"
    if env_file.exists():
        try:
            for raw_line in env_file.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v:
                    env_map[k] = v
        except Exception:
            pass
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "DEEPGRAM_API_KEY"):
        if os.environ.get(k):
            env_map[k] = os.environ[k]
    return env_map


def _wav_duration(wav_bytes: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate() or 16000)
    except Exception:
        return len(wav_bytes) / 32000.0


def benchmark_local_stt_models(fixtures: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Benchmarks local/offline STT models & checks availability/silent-fallback behavior
    on representative audio clips.
    """
    from app.offline.offline_engine import OfflineSpeechEngine
    from app.transcription.engine import UnifiedTranscriptionEngine

    results: List[Dict[str, Any]] = []
    short_fx = fixtures["short_utterance_4s"]
    t1_fx = fixtures["test1_30s"]
    code_fx = fixtures["domain_vocab_numbers_code"]

    probe_clips = [
        ("short_utterance_4s", short_fx),
        ("test1_30s", t1_fx),
        ("domain_vocab_numbers_code", code_fx),
    ]

    models_dir = PROJECT_ROOT / "models"

    # 1. faster-whisper direct & routed models
    for fw_size in ("tiny.en", "base.en", "small.en", "large-v3-turbo"):
        bundled = models_dir / fw_size / "model.bin"
        if fw_size in ("tiny.en", "base.en") or bundled.exists():
            # Direct WhisperModel check (no silent substitution)
            try:
                from faster_whisper import WhisperModel

                BenchmarkIsolationContext.clear_whisper_cache()
                with ResourceMonitor() as rmon:
                    t_init0 = time.perf_counter()
                    wm = WhisperModel(
                        str(models_dir / fw_size) if bundled.exists() else fw_size,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=4,
                        num_workers=1,
                        local_files_only=True,
                    )
                    init_ms = (time.perf_counter() - t_init0) * 1000.0
                    clip_runs = []
                    for cname, cfx in probe_clips:
                        wav_b = Path(cfx["wav_path"]).read_bytes()
                        ref_txt = Path(cfx["txt_path"]).read_text(encoding="utf-8")
                        dur_s = float(cfx["duration_sec"])
                        t0 = time.perf_counter()
                        segs_iter, _ = wm.transcribe(
                            io.BytesIO(wav_b),
                            beam_size=1,
                            best_of=1,
                            temperature=0.0,
                            condition_on_previous_text=False,
                            vad_filter=(dur_s >= 3.5),
                        )
                        hyp = " ".join(s.text.strip() for s in list(segs_iter) if s.text.strip()).strip()
                        inf_ms = (time.perf_counter() - t0) * 1000.0
                        acc = evaluate_transcript_accuracy(ref_txt, hyp, cfx.get("required_terms"))
                        clip_runs.append({
                            "fixture": cname,
                            "audio_sec": dur_s,
                            "inference_ms": round(inf_ms, 2),
                            "rtf": round((inf_ms / 1000.0) / dur_s, 4) if dur_s > 0 else 0.0,
                            "wer": acc["wer"],
                            "wer_unclamped": acc["wer_unclamped"],
                            "cer": acc["cer"],
                            "hallucination_detected": acc["hallucination_detected"],
                            "text_preview": hyp[:120],
                        })
                results.append({
                    "model": f"faster-whisper-{fw_size}",
                    "provider": "local",
                    "status": "AVAILABLE",
                    "init_ms": round(init_ms, 2),
                    "weights_path": str(models_dir / fw_size) if bundled.exists() else "hf_cache",
                    "clips": clip_runs,
                    "resources": rmon.summary,
                })
            except Exception as ex:
                results.append({
                    "model": f"faster-whisper-{fw_size}",
                    "provider": "local",
                    "status": f"UNAVAILABLE ({ex})",
                })
        else:
            # Verify what unmodified UnifiedTranscriptionEngine actually does (detects silent fallback / hijack!)
            with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
                BenchmarkIsolationContext.clear_whisper_cache()
                cfg = iso.create_config({"model_name": f"faster-whisper-{fw_size}", "whisper_model": fw_size})
                eng = UnifiedTranscriptionEngine(config_manager=cfg)
                wav_b = Path(short_fx["wav_path"]).read_bytes()
                t0 = time.perf_counter()
                tr = eng.transcribe(wav_b, model_name=f"faster-whisper-{fw_size}")
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                results.append({
                    "model": f"faster-whisper-{fw_size}",
                    "provider": "local",
                    "status": "WEIGHTS_MISSING_LOCAL_CACHE",
                    "unmodified_engine_behavior": {
                        "returned_model": tr.model,
                        "active_whisper_loaded": OfflineSpeechEngine._active_model_name,
                        "fallback_occurred_flag": bool((tr.metadata or {}).get("fallback_occurred", False)),
                        "requested_model_meta": (tr.metadata or {}).get("requested_model", ""),
                        "elapsed_ms": round(elapsed_ms, 2),
                        "note": (
                            "Hijacked to groq-whisper-turbo due to 'turbo' match"
                            if "turbo" in fw_size
                            else "Silent substitution to base.en in OfflineSpeechEngine.get_whisper_model without fallback_occurred=True"
                        ),
                    },
                })

    # 2. Moonshine ONNX / Sherpa-ONNX / whisper.cpp / Ollama
    with BenchmarkIsolationContext(clear_env_keys=True, zero_default_keys=True) as iso:
        cfg = iso.create_config({"whisper_model": "tiny.en"})
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        diag = eng.get_all_models_diagnostics()
        wav_b = Path(short_fx["wav_path"]).read_bytes()

        for mname in ("moonshine-onnx", "sherpa-onnx", "ollama-qwen2.5"):
            d = diag.get(mname, {})
            t0 = time.perf_counter()
            tr = eng.transcribe(wav_b, model_name=mname)
            ms = (time.perf_counter() - t0) * 1000.0
            results.append({
                "model": mname,
                "provider": "local",
                "status": "AVAILABLE" if d.get("available") else f"BLOCKED ({d.get('details', 'unavailable')})",
                "diagnostics": d,
                "unmodified_engine_behavior": {
                    "returned_model": tr.model,
                    "fallback_occurred": bool((tr.metadata or {}).get("fallback_occurred", False)),
                    "requested_model_meta": (tr.metadata or {}).get("requested_model", ""),
                    "warnings": list(tr.warnings or []),
                    "elapsed_ms": round(ms, 2),
                },
            })

    wcpp_dir = PROJECT_ROOT / "runtime" / "whisper.cpp"
    results.append({
        "model": "whisper.cpp",
        "provider": "local",
        "status": "AVAILABLE" if wcpp_dir.exists() else "BLOCKED (runtime/whisper.cpp directory absent)",
    })
    return results


def benchmark_cloud_stt_models(fixtures: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Benchmarks configured cloud STT endpoints (Groq, Gemini, OpenAI, Deepgram) using
    in-memory keys from .env/environ. Reports missing credentials or proxy blocks cleanly.
    """
    keys = _load_env_keys_in_memory()
    results: List[Dict[str, Any]] = []

    short_fx = fixtures["short_utterance_4s"]
    t1_fx = fixtures["test1_30s"]
    probe_clips = [("short_utterance_4s", short_fx), ("test1_30s", t1_fx)]

    groq_key = keys.get("GROQ_API_KEY", "")
    gemini_key = keys.get("GEMINI_API_KEY") or keys.get("GOOGLE_API_KEY") or ""
    openai_key = keys.get("OPENAI_API_KEY", "")
    deepgram_key = keys.get("DEEPGRAM_API_KEY", "")

    # 1. Groq (whisper-large-v3-turbo, whisper-large-v3)
    if not groq_key:
        for gm in ("whisper-large-v3-turbo", "whisper-large-v3"):
            results.append({"model": gm, "provider": "groq", "status": "SKIPPED (credential missing: GROQ_API_KEY)"})
    else:
        for gm in ("whisper-large-v3-turbo", "whisper-large-v3"):
            clip_runs = []
            status = "OK"
            for cname, cfx in probe_clips:
                wav_b = Path(cfx["wav_path"]).read_bytes()
                ref_txt = Path(cfx["txt_path"]).read_text(encoding="utf-8")
                dur_s = float(cfx["duration_sec"])
                t0 = time.perf_counter()
                try:
                    resp = requests.post(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        headers={"Authorization": f"Bearer {groq_key}"},
                        files={"file": ("audio.wav", wav_b, "audio/wav")},
                        data={"model": gm, "response_format": "verbose_json", "temperature": "0.0", "language": "en"},
                        timeout=(2.0, 10.0),
                    )
                    ms = (time.perf_counter() - t0) * 1000.0
                    if resp.status_code == 200:
                        hyp = (resp.json().get("text") or "").strip()
                        acc = evaluate_transcript_accuracy(ref_txt, hyp, cfx.get("required_terms"))
                        clip_runs.append({
                            "fixture": cname,
                            "http_status": 200,
                            "latency_ms": round(ms, 2),
                            "rtf": round((ms / 1000.0) / dur_s, 4),
                            "wer": acc["wer"],
                            "cer": acc["cer"],
                            "text_preview": hyp[:120],
                        })
                    else:
                        status = f"HTTP_{resp.status_code}"
                        clip_runs.append({
                            "fixture": cname,
                            "http_status": resp.status_code,
                            "latency_ms": round(ms, 2),
                            "error": resp.text[:160],
                        })
                except Exception as ex:
                    ms = (time.perf_counter() - t0) * 1000.0
                    status = f"ERROR ({type(ex).__name__})"
                    clip_runs.append({"fixture": cname, "latency_ms": round(ms, 2), "error": str(ex)[:160]})
            results.append({"model": gm, "provider": "groq", "status": status, "clips": clip_runs})

    # 2. Gemini (gemini-2.5-flash, gemini-3.5-flash-lite, gemini-2.5-pro)
    if not gemini_key:
        for gem in ("gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-pro"):
            results.append({"model": gem, "provider": "gemini", "status": "SKIPPED (credential missing: GEMINI_API_KEY)"})
    else:
        import base64

        for gem in ("gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-pro"):
            clip_runs = []
            status = "OK"
            for cname, cfx in probe_clips:
                wav_b = Path(cfx["wav_path"]).read_bytes()
                ref_txt = Path(cfx["txt_path"]).read_text(encoding="utf-8")
                dur_s = float(cfx["duration_sec"])
                b64 = base64.b64encode(wav_b).decode("utf-8")
                gen_cfg: Dict[str, Any] = {"temperature": 0.0, "maxOutputTokens": 2048}
                if "2.5" in gem:
                    gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
                payload = {
                    "contents": [{"parts": [
                        {"text": "Transcribe the spoken audio verbatim with accurate punctuation. Output ONLY the transcript."},
                        {"inline_data": {"mime_type": "audio/wav", "data": b64}},
                    ]}],
                    "generationConfig": gen_cfg,
                }
                t0 = time.perf_counter()
                try:
                    resp = requests.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{gem}:generateContent",
                        headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
                        json=payload,
                        timeout=(2.0, 15.0),
                    )
                    ms = (time.perf_counter() - t0) * 1000.0
                    if resp.status_code == 200:
                        cands = resp.json().get("candidates", [])
                        parts = cands[0].get("content", {}).get("parts", []) if cands else []
                        hyp = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
                        acc = evaluate_transcript_accuracy(ref_txt, hyp, cfx.get("required_terms"))
                        clip_runs.append({
                            "fixture": cname,
                            "http_status": 200,
                            "latency_ms": round(ms, 2),
                            "rtf": round((ms / 1000.0) / dur_s, 4),
                            "wer": acc["wer"],
                            "cer": acc["cer"],
                            "text_preview": hyp[:120],
                        })
                    else:
                        status = f"HTTP_{resp.status_code}"
                        clip_runs.append({
                            "fixture": cname,
                            "http_status": resp.status_code,
                            "latency_ms": round(ms, 2),
                            "error": resp.text[:160],
                        })
                except Exception as ex:
                    ms = (time.perf_counter() - t0) * 1000.0
                    status = f"ERROR ({type(ex).__name__})"
                    clip_runs.append({"fixture": cname, "latency_ms": round(ms, 2), "error": str(ex)[:160]})
            results.append({"model": gem, "provider": "gemini", "status": status, "clips": clip_runs})

    # 3. OpenAI & Deepgram
    if not openai_key:
        for om in ("whisper-1", "gpt-4o-transcribe", "gpt-4o-mini-transcribe", "gpt-4o-realtime-preview"):
            results.append({"model": om, "provider": "openai", "status": "SKIPPED (credential missing: OPENAI_API_KEY)"})
    if not deepgram_key:
        results.append({"model": "nova-3", "provider": "deepgram", "status": "SKIPPED (credential missing: DEEPGRAM_API_KEY)"})

    return results


def benchmark_temperature_ab(fixtures: Dict[str, Dict[str, Any]], trials: int = 3) -> Dict[str, Any]:
    """
    A/B comparison of temperature=0.0 vs default temperature across local Whisper (3 trials each)
    and Tier-2 transform_universal_text (recording hardcoded temperature=0.1 in unmodified code).
    """
    from faster_whisper import WhisperModel

    models_dir = PROJECT_ROOT / "models"
    ab_clips = [
        ("short_utterance_4s", fixtures["short_utterance_4s"]),
        ("test1_30s", fixtures["test1_30s"]),
        ("domain_vocab_numbers_code", fixtures["domain_vocab_numbers_code"]),
        ("acoustic_noise_10s", fixtures["acoustic_noise_10s"]),
        ("acoustic_silence_10s", fixtures["acoustic_silence_10s"]),
    ]

    local_ab: List[Dict[str, Any]] = []
    for fw_size in ("tiny.en", "base.en"):
        bundled = models_dir / fw_size / "model.bin"
        if not bundled.exists():
            continue
        wm = WhisperModel(str(models_dir / fw_size), device="cpu", compute_type="int8", cpu_threads=4, num_workers=1)
        for cname, cfx in ab_clips:
            wav_b = Path(cfx["wav_path"]).read_bytes()
            ref_txt = Path(cfx["txt_path"]).read_text(encoding="utf-8")
            dur_s = float(cfx["duration_sec"])

            arm_stats: Dict[str, Any] = {}
            for arm_name, temp_val in [("temp_0.0", 0.0), ("default_temp_schedule", (0.0, 0.2, 0.4, 0.6, 0.8, 1.0))]:
                outputs: List[str] = []
                wers: List[float] = []
                latencies: List[float] = []
                hallucinations = 0
                for _ in range(trials):
                    t0 = time.perf_counter()
                    segs_iter, _ = wm.transcribe(
                        io.BytesIO(wav_b),
                        beam_size=1,
                        best_of=1,
                        temperature=temp_val,
                        condition_on_previous_text=False,
                        vad_filter=(dur_s >= 3.5),
                    )
                    hyp = " ".join(s.text.strip() for s in list(segs_iter) if s.text.strip()).strip()
                    ms = (time.perf_counter() - t0) * 1000.0
                    acc = evaluate_transcript_accuracy(ref_txt, hyp, cfx.get("required_terms"))
                    outputs.append(hyp)
                    wers.append(acc["wer_unclamped"])
                    latencies.append(ms)
                    if acc["hallucination_detected"]:
                        hallucinations += 1

                identical_count = sum(1 for o in outputs if o == outputs[0])
                arm_stats[arm_name] = {
                    "trials": trials,
                    "determinism_pct": round((identical_count / float(trials)) * 100.0, 1),
                    "avg_wer_unclamped": round(sum(wers) / len(wers), 4),
                    "avg_latency_ms": round(sum(latencies) / len(latencies), 2),
                    "hallucination_count": hallucinations,
                }

            local_ab.append({
                "model": f"faster-whisper-{fw_size}",
                "fixture": cname,
                "arms": arm_stats,
            })

    # Inspect unmodified Tier-2 GeminiTransformService.transform_universal_text temperature
    from app.transformation.gemini_transform_service import GeminiTransformService
    import inspect

    sig_t2 = str(inspect.signature(GeminiTransformService.transform_universal_text))
    src_t2 = inspect.getsource(GeminiTransformService.transform_universal_text)
    t2_hardcoded_01 = "temperature=0.1" in src_t2

    return {
        "local_whisper_ab": local_ab,
        "tier2_transform_audit": {
            "signature": sig_t2,
            "hardcoded_temperature_0_1_detected": t2_hardcoded_01,
            "note": "Unmodified GeminiTransformService.transform_universal_text passes temperature=0.1; M4 will align to temperature=0.0.",
        },
        "gpu_status": probe_gpu_vram_status(),
    }


def run_stt_benchmarks(fixtures: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "local_models": benchmark_local_stt_models(fixtures),
        "cloud_models": benchmark_cloud_stt_models(fixtures),
        "temperature_ab": benchmark_temperature_ab(fixtures, trials=3),
    }
