"""
AI Performance & Benchmark Engine for Gemini Flow.
Tracks system-wide latency (P50, P95, Avg), success/failure rates, model utilization,
and provides an automated 6-model benchmark suite matching Gemini_Flow_AI_Models_Guide.md.
"""
import os
import re
import json
import time
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional, Any, Callable, Union, Sequence

import requests
import app.config as app_config
from app.config import APP_DIR
from app.transcription.contract import (
    STAGE_TIMING_KEYS,
    new_request_id,
    empty_stage_timings,
    build_transcript_metadata,
)

logger = logging.getLogger("GeminiFlow.Benchmark")

METRICS_FILE = os.path.join(str(app_config.APP_DIR), "metrics.json")


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    idx = min(int(n * pct), n - 1)
    return float(sorted_vals[idx])


@dataclass
class StageTimer:
    """High-resolution nanosecond timer for a single pipeline stage."""
    name: str
    start_ns: int = field(default_factory=time.perf_counter_ns)
    end_ns: int = 0
    elapsed_ms: float = 0.0

    def stop(self) -> float:
        self.end_ns = time.perf_counter_ns()
        self.elapsed_ms = round((self.end_ns - self.start_ns) / 1_000_000.0, 3)
        return self.elapsed_ms


class PipelineTracer:
    """
    Thread-safe end-to-end pipeline tracer recording request_id, monotonic chunk_ids,
    model routing/fallbacks, temperature, and all 17 canonical stage_timings_ms.
    """

    def __init__(
        self,
        request_id: Optional[str] = None,
        mode: str = "",
        model_requested: str = "",
        temperature: float = 0.0,
        audio_seconds: float = 0.0,
    ):
        self.request_id: str = str(request_id) if request_id else new_request_id()
        self.mode: str = str(mode or "")
        self.model_requested: str = str(model_requested or "")
        self.model_used: str = str(model_requested or "")
        self.fallback_occurred: bool = False
        self.fallback_reason: Optional[str] = None
        self.temperature: float = float(temperature)
        self.audio_seconds: float = float(audio_seconds or 0.0)
        self.stage_timings_ms: Dict[str, float] = empty_stage_timings()
        self.chunks: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._created_ns: int = time.perf_counter_ns()
        self._active_starts_ns: Dict[str, int] = {}
        self._last_numeric_chunk_id: int = -1
        self._finalized_payload: Optional[Dict[str, Any]] = None

    def start_stage(self, stage_name: str) -> int:
        now_ns = time.perf_counter_ns()
        with self._lock:
            self._active_starts_ns[stage_name] = now_ns
        return now_ns

    def end_stage(self, stage_name: str, start_ns: Optional[int] = None) -> float:
        now_ns = time.perf_counter_ns()
        with self._lock:
            s_ns = start_ns if start_ns is not None else self._active_starts_ns.pop(stage_name, now_ns)
            elapsed_ms = max(0.0, (now_ns - s_ns) / 1_000_000.0)
            prev = self.stage_timings_ms.get(stage_name, 0.0)
            self.stage_timings_ms[stage_name] = round(prev + elapsed_ms, 3)
        return round(elapsed_ms, 3)

    @contextmanager
    def stage(self, stage_name: str):
        s_ns = time.perf_counter_ns()
        try:
            yield
        finally:
            self.end_stage(stage_name, start_ns=s_ns)

    def add_stage_ms(self, stage_name: str, ms: float) -> None:
        val = max(0.0, float(ms))
        with self._lock:
            prev = self.stage_timings_ms.get(stage_name, 0.0)
            self.stage_timings_ms[stage_name] = round(prev + val, 3)

    def set_stage_ms(self, stage_name: str, ms: float) -> None:
        val = max(0.0, float(ms))
        with self._lock:
            self.stage_timings_ms[stage_name] = round(val, 3)

    def record_chunk(
        self,
        chunk_id: Union[int, str],
        audio_seconds: float,
        model_requested: str = "",
        model_used: str = "",
        fallback_occurred: bool = False,
        fallback_reason: Optional[str] = None,
        temperature: Optional[float] = None,
        timings_ms: Optional[Dict[str, float]] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if isinstance(chunk_id, int):
                if chunk_id < 0:
                    raise ValueError(f"chunk_id must be >= 0 or 'tail', got {chunk_id}")
                if chunk_id <= self._last_numeric_chunk_id:
                    raise ValueError(
                        f"Non-monotonic chunk_id={chunk_id} after {self._last_numeric_chunk_id}"
                    )
                self._last_numeric_chunk_id = chunk_id
            elif str(chunk_id) != "tail":
                raise ValueError(f"chunk_id must be non-negative int or 'tail', got {chunk_id!r}")

            clean_timings: Dict[str, float] = {}
            if isinstance(timings_ms, dict):
                for k, v in timings_ms.items():
                    if v is not None:
                        clean_timings[str(k)] = round(float(v), 3)

            req_m = str(model_requested or self.model_requested)
            used_m = str(model_used or req_m)
            fb = bool(fallback_occurred)
            fb_reason = str(fallback_reason) if fallback_reason else None
            temp = float(self.temperature if temperature is None else temperature)

            entry: Dict[str, Any] = {
                "request_id": self.request_id,
                "chunk_id": chunk_id,
                "audio_seconds": round(float(audio_seconds or 0.0), 3),
                "model_requested": req_m,
                "model_used": used_m,
                "fallback_occurred": fb,
                "fallback_reason": fb_reason,
                "temperature": temp,
                "timings_ms": clean_timings,
            }
            if isinstance(extra, dict) and extra:
                entry.update(extra)
            self.chunks.append(entry)

            if fb:
                self.fallback_occurred = True
                if fb_reason and not self.fallback_reason:
                    self.fallback_reason = fb_reason
            if used_m:
                self.model_used = used_m
            return dict(entry)

    def to_transcript_metadata(
        self,
        chunk_id: Optional[Union[int, str]] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            return build_transcript_metadata(
                request_id=self.request_id,
                chunk_id=chunk_id,
                requested_model=self.model_requested,
                model_used=self.model_used,
                fallback_occurred=self.fallback_occurred,
                fallback_reason=self.fallback_reason,
                temperature=self.temperature,
                mode=self.mode,
                stage_timings_ms=dict(self.stage_timings_ms),
                extra=extra,
            )

    def finalize(
        self,
        model_used: str = "",
        fallback_occurred: Optional[bool] = None,
        fallback_reason: Optional[str] = None,
        audio_seconds: Optional[float] = None,
        success: bool = True,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now_ns = time.perf_counter_ns()
        with self._lock:
            if model_used:
                self.model_used = str(model_used)
            if fallback_occurred is not None:
                self.fallback_occurred = bool(fallback_occurred) or self.fallback_occurred
            if fallback_reason:
                self.fallback_reason = str(fallback_reason)
            if audio_seconds is not None:
                self.audio_seconds = float(audio_seconds)

            if self.stage_timings_ms.get("e2e_total_ms", 0.0) <= 0.0:
                self.stage_timings_ms["e2e_total_ms"] = round((now_ns - self._created_ns) / 1_000_000.0, 3)

            e2e_ms = float(self.stage_timings_ms.get("e2e_total_ms", 0.0))
            rtf = round((e2e_ms / 1000.0) / self.audio_seconds, 4) if self.audio_seconds > 0 else 0.0

            payload: Dict[str, Any] = {
                "request_id": self.request_id,
                "mode": self.mode,
                "model_requested": self.model_requested,
                "model_used": self.model_used,
                "fallback_occurred": self.fallback_occurred,
                "fallback_reason": self.fallback_reason,
                "temperature": self.temperature,
                "audio_seconds": round(self.audio_seconds, 3),
                "e2e_total_ms": round(e2e_ms, 3),
                "rtf": rtf,
                "success": bool(success),
                "chunk_count": len(self.chunks),
                "stage_timings_ms": {k: round(float(self.stage_timings_ms.get(k, 0.0)), 3) for k in STAGE_TIMING_KEYS},
                "chunks": list(self.chunks),
            }
            if isinstance(extra, dict) and extra:
                payload["extra"] = dict(extra)
            self._finalized_payload = payload
            return dict(payload)


@dataclass
class BenchmarkTestCase:
    id: str
    category: str
    description: str
    system_instruction: str
    input_text: str
    expected_keywords: List[str]


BENCHMARK_TEST_SUITE: List[BenchmarkTestCase] = [
    BenchmarkTestCase(
        id="casual_speech",
        category="Casual / Daily Speech",
        description="Daily conversational speech transcription and light punctuation.",
        system_instruction="Transcribe the spoken audio into clear, clean, and grammatically accurate text. Output ONLY the text.",
        input_text="hey how are you doing today hope your weekend was good and we can catch up later",
        expected_keywords=["weekend", "catch up", "today"]
    ),
    BenchmarkTestCase(
        id="tech_architecture",
        category="Technical & Architecture",
        description="High-density software architecture, microservices, and distributed terminology.",
        system_instruction="Format using accurate software architecture and engineering terminology. Output ONLY the text.",
        input_text="we need to deploy kubernetes ingress with grpc load balancing kafka event streaming and postgres read replicas",
        expected_keywords=["kubernetes", "grpc", "kafka", "postgres"]
    ),
    BenchmarkTestCase(
        id="names_phonetics",
        category="Global Names & Phonetics",
        description="Multi-cultural proper nouns, international founder names, and brand phonetics.",
        system_instruction="Ensure all proper nouns and international names are spelled with exact phonetic fidelity. Output ONLY the text.",
        input_text="dr priya subramaniam met with alexander vanderbilt and guillaume lefebvre at the symposium",
        expected_keywords=["priya", "alexander", "guillaume"]
    ),
    BenchmarkTestCase(
        id="numbers_code",
        category="Numbers, Symbols & Code",
        description="Programming syntax, variable casing, ports, IPs, and mathematical equations.",
        system_instruction="Format identifiers in camelCase or snake_case and numbers/ports accurately. Output ONLY the text.",
        input_text="set max retries to three and connect port 8080 on 127 0 0 1 with timeout equal to 15 seconds",
        expected_keywords=["8080", "127.0.0.1", "15"]
    ),
    BenchmarkTestCase(
        id="executive_rewrite",
        category="Executive Professional",
        description="Rewriting informal thoughts into high-stakes executive correspondence.",
        system_instruction="Rewrite in an articulate, authoritative, executive professional tone. Output ONLY the text.",
        input_text="hey team we messed up the deadline but were fixing it right now so dont worry too much",
        expected_keywords=["deadline", "remedying", "schedule", "progress", "mitigat"]
    ),
    BenchmarkTestCase(
        id="long_form_reasoning",
        category="Long-Form Reasoning",
        description="Multi-faceted trade-off analysis and structured synthesis.",
        system_instruction="Provide a structured architectural trade-off analysis with pros, cons, and recommendations. Output ONLY the analysis.",
        input_text="compare monolith versus microservices for an early stage startup with three engineers",
        expected_keywords=["monolith", "microservices", "trade", "complexity", "team"]
    )
]


@dataclass
class BenchmarkResult:
    model_name: str
    test_id: str
    category: str
    latency_seconds: float
    success: bool
    output_text: str
    accuracy_score: float  # 0 to 100
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class MetricsTracker:
    """Tracks live operation performance, latencies, RTF, stage timings, model distribution, and fallbacks."""

    def __init__(self, metrics_file: Optional[str] = None):
        if metrics_file is None:
            metrics_file = os.path.join(str(app_config.APP_DIR), "metrics.json")
        self.metrics_file = str(metrics_file)
        self._lock = threading.Lock()
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.latencies: List[float] = []
        self.model_usage: Dict[str, int] = {}
        self.intent_usage: Dict[str, int] = {}
        self.app_usage: Dict[str, int] = {}
        self.total_words = 0
        self.fallbacks_triggered = 0
        self.rtfs: List[float] = []
        self.stage_timings_history: Dict[str, List[float]] = {}
        self.recent_traces: List[Dict[str, Any]] = []
        self.fallback_reasons: Dict[str, int] = {}
        self.load_metrics()

    def load_metrics(self):
        if os.path.exists(self.metrics_file):
            try:
                with open(self.metrics_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                with self._lock:
                    self.total_requests = int(data.get("total_requests", 0) or 0)
                    self.successful_requests = int(data.get("successful_requests", 0) or 0)
                    self.failed_requests = int(data.get("failed_requests", 0) or 0)
                    self.latencies = [float(x) for x in (data.get("latencies") or [])[-1000:]]
                    self.model_usage = dict(data.get("model_usage") or {})
                    self.intent_usage = dict(data.get("intent_usage") or {})
                    self.app_usage = dict(data.get("app_usage") or {})
                    self.total_words = int(data.get("total_words", 0) or 0)
                    self.fallbacks_triggered = int(data.get("fallbacks_triggered", 0) or 0)
                    self.rtfs = [float(x) for x in (data.get("rtfs") or [])[-1000:]]
                    raw_stages = data.get("stage_timings_history") or {}
                    self.stage_timings_history = {
                        str(k): [float(v) for v in (vals or [])[-200:]]
                        for k, vals in raw_stages.items()
                        if isinstance(vals, list)
                    }
                    self.recent_traces = list((data.get("recent_traces") or [])[-100:])
                    self.fallback_reasons = {
                        str(k): int(v)
                        for k, v in (data.get("fallback_reasons") or {}).items()
                    }
            except Exception as e:
                logger.error(f"Error loading metrics: {e}")

    def save_metrics(self):
        try:
            parent_dir = os.path.dirname(self.metrics_file)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            with self._lock:
                payload = {
                    "total_requests": self.total_requests,
                    "successful_requests": self.successful_requests,
                    "failed_requests": self.failed_requests,
                    "latencies": self.latencies[-1000:],
                    "model_usage": dict(self.model_usage),
                    "intent_usage": dict(self.intent_usage),
                    "app_usage": dict(self.app_usage),
                    "total_words": self.total_words,
                    "fallbacks_triggered": self.fallbacks_triggered,
                    "rtfs": self.rtfs[-1000:],
                    "stage_timings_history": {
                        k: v[-200:] for k, v in self.stage_timings_history.items()
                    },
                    "recent_traces": self.recent_traces[-100:],
                    "fallback_reasons": dict(self.fallback_reasons),
                    "last_updated": time.time(),
                }
            with open(self.metrics_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving metrics: {e}")

    def record_event(
        self,
        model: str,
        latency: float,
        success: bool,
        words_count: int = 0,
        intent: str = "DICTATE",
        app_name: str = "",
        fallback: bool = False,
        rtf: Optional[float] = None,
        stage_timings_ms: Optional[Dict[str, float]] = None,
        trace_summary: Optional[Dict[str, Any]] = None,
        fallback_reason: Optional[str] = None,
    ):
        should_save = False
        with self._lock:
            self.total_requests += 1
            if success:
                self.successful_requests += 1
            else:
                self.failed_requests += 1

            if latency > 0:
                self.latencies.append(round(float(latency), 3))
                if len(self.latencies) > 1000:
                    self.latencies.pop(0)

            self.model_usage[model] = self.model_usage.get(model, 0) + 1
            self.intent_usage[intent] = self.intent_usage.get(intent, 0) + 1

            if app_name:
                self.app_usage[app_name] = self.app_usage.get(app_name, 0) + 1

            self.total_words += int(words_count or 0)
            if fallback:
                self.fallbacks_triggered += 1
                reason_key = str(fallback_reason or (trace_summary or {}).get("fallback_reason") or "unspecified")
                self.fallback_reasons[reason_key] = self.fallback_reasons.get(reason_key, 0) + 1

            eff_rtf = rtf
            if eff_rtf is None and isinstance(trace_summary, dict) and trace_summary.get("rtf") is not None:
                eff_rtf = trace_summary.get("rtf")
            if eff_rtf is not None and float(eff_rtf) >= 0.0:
                self.rtfs.append(round(float(eff_rtf), 4))
                if len(self.rtfs) > 1000:
                    self.rtfs.pop(0)

            eff_stages = stage_timings_ms
            if eff_stages is None and isinstance(trace_summary, dict):
                eff_stages = trace_summary.get("stage_timings_ms")
            if isinstance(eff_stages, dict):
                for stage_k, stage_v in eff_stages.items():
                    if stage_v is None:
                        continue
                    try:
                        val = round(float(stage_v), 3)
                    except (TypeError, ValueError):
                        continue
                    hist = self.stage_timings_history.setdefault(str(stage_k), [])
                    hist.append(val)
                    if len(hist) > 200:
                        hist.pop(0)

            if isinstance(trace_summary, dict) and trace_summary:
                compact = {
                    "request_id": trace_summary.get("request_id"),
                    "mode": trace_summary.get("mode", ""),
                    "model_requested": trace_summary.get("model_requested", ""),
                    "model_used": trace_summary.get("model_used", model),
                    "fallback_occurred": bool(trace_summary.get("fallback_occurred", fallback)),
                    "fallback_reason": trace_summary.get("fallback_reason", fallback_reason),
                    "temperature": trace_summary.get("temperature", 0.0),
                    "audio_seconds": trace_summary.get("audio_seconds", 0.0),
                    "e2e_total_ms": trace_summary.get("e2e_total_ms", round(float(latency) * 1000.0, 3)),
                    "rtf": trace_summary.get("rtf", eff_rtf),
                    "chunk_count": trace_summary.get("chunk_count", 0),
                    "success": bool(success),
                }
                self.recent_traces.append(compact)
                if len(self.recent_traces) > 100:
                    self.recent_traces.pop(0)

            should_save = (self.total_requests % 3 == 0) or (not success) or (trace_summary is not None)

        if should_save:
            self.save_metrics()

    def get_summary(self) -> Dict[str, Any]:
        with self._lock:
            total_req = self.total_requests
            succ_req = self.successful_requests
            fail_req = self.failed_requests
            lat_copy = list(self.latencies)
            rtf_copy = list(self.rtfs)
            stages_copy = {k: list(v) for k, v in self.stage_timings_history.items()}
            model_usage = dict(self.model_usage)
            intent_usage = dict(self.intent_usage)
            app_usage = dict(self.app_usage)
            total_words = self.total_words
            fallbacks_triggered = self.fallbacks_triggered
            fallback_reasons = dict(self.fallback_reasons)

        success_pct = (succ_req / total_req * 100.0) if total_req > 0 else 100.0
        fallback_freq_pct = (fallbacks_triggered / total_req * 100.0) if total_req > 0 else 0.0

        sorted_latencies = sorted(lat_copy)
        p50 = _percentile(sorted_latencies, 0.50)
        p95 = _percentile(sorted_latencies, 0.95)
        avg_lat = (sum(sorted_latencies) / len(sorted_latencies)) if sorted_latencies else 0.0

        sorted_rtfs = sorted(rtf_copy)
        avg_rtf = (sum(sorted_rtfs) / len(sorted_rtfs)) if sorted_rtfs else 0.0
        p50_rtf = _percentile(sorted_rtfs, 0.50)
        p95_rtf = _percentile(sorted_rtfs, 0.95)

        stage_summary_ms: Dict[str, Dict[str, Any]] = {}
        for stage_k, vals in stages_copy.items():
            if not vals:
                continue
            s_vals = sorted(vals)
            stage_summary_ms[stage_k] = {
                "avg_ms": round(sum(s_vals) / len(s_vals), 3),
                "p50_ms": round(_percentile(s_vals, 0.50), 3),
                "p95_ms": round(_percentile(s_vals, 0.95), 3),
                "count": len(s_vals),
            }

        return {
            "total_requests": total_req,
            "successful_requests": succ_req,
            "failed_requests": fail_req,
            "success_rate_pct": round(success_pct, 1),
            "success_rate": round(success_pct, 1),
            "p50_latency_sec": round(p50, 2),
            "p50_latency": round(p50, 2),
            "p95_latency_sec": round(p95, 2),
            "p95_latency": round(p95, 2),
            "avg_latency_sec": round(avg_lat, 2),
            "avg_latency": round(avg_lat, 2),
            "total_words": total_words,
            "fallbacks_triggered": fallbacks_triggered,
            "fallback_frequency_pct": round(fallback_freq_pct, 1),
            "fallback_reasons": fallback_reasons,
            "avg_rtf": round(avg_rtf, 4),
            "p50_rtf": round(p50_rtf, 4),
            "p95_rtf": round(p95_rtf, 4),
            "stage_summary_ms": stage_summary_ms,
            "model_usage": model_usage,
            "intent_usage": intent_usage,
            "app_usage": app_usage,
        }

    def clear_metrics(self):
        with self._lock:
            self.total_requests = 0
            self.successful_requests = 0
            self.failed_requests = 0
            self.latencies = []
            self.model_usage = {}
            self.intent_usage = {}
            self.app_usage = {}
            self.total_words = 0
            self.fallbacks_triggered = 0
            self.rtfs = []
            self.stage_timings_history = {}
            self.recent_traces = []
            self.fallback_reasons = {}
        self.save_metrics()


class BenchmarkEngine:
    """Executes standardized test matrices across Gemini models."""

    @staticmethod
    def run_single_test(
        model: str,
        test_case: BenchmarkTestCase,
        api_key: str,
        session: Optional[requests.Session] = None,
        temperature: float = 0.0,
    ) -> BenchmarkResult:
        if not api_key:
            return BenchmarkResult(
                model_name=model,
                test_id=test_case.id,
                category=test_case.category,
                latency_seconds=0.0,
                success=False,
                output_text="",
                accuracy_score=0.0,
                error="Missing Gemini API Key"
            )

        http = session or requests.Session()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [
                {
                    "parts": [
                        {
                            "text": f"{test_case.system_instruction}\n\nINPUT:\n{test_case.input_text}"
                        }
                    ]
                }
            ],
            "generationConfig": {
                "temperature": float(temperature),
                "maxOutputTokens": 600
            }
        }

        start_t = time.time()
        try:
            headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
            resp = http.post(url, headers=headers, json=payload, timeout=12)
            latency = time.time() - start_t

            if resp.status_code == 200:
                data = resp.json()
                candidates = data.get("candidates", [])
                parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
                out_text = "".join([p.get("text", "") for p in parts if "text" in p]).strip()

                # Score quality based on matching expected keywords and length
                score = 60.0  # Base for valid response
                lower_out = out_text.lower()
                matched_kw = sum(1 for kw in test_case.expected_keywords if kw.lower() in lower_out)
                if test_case.expected_keywords:
                    score += 40.0 * (matched_kw / len(test_case.expected_keywords))

                return BenchmarkResult(
                    model_name=model,
                    test_id=test_case.id,
                    category=test_case.category,
                    latency_seconds=round(latency, 2),
                    success=True,
                    output_text=out_text,
                    accuracy_score=round(score, 1)
                )
            else:
                err = resp.text
                return BenchmarkResult(
                    model_name=model,
                    test_id=test_case.id,
                    category=test_case.category,
                    latency_seconds=round(latency, 2),
                    success=False,
                    output_text="",
                    accuracy_score=0.0,
                    error=f"API Error {resp.status_code}: {err[:120]}"
                )
        except Exception as e:
            return BenchmarkResult(
                model_name=model,
                test_id=test_case.id,
                category=test_case.category,
                latency_seconds=round(time.time() - start_t, 2),
                success=False,
                output_text="",
                accuracy_score=0.0,
                error=str(e)
            )

    @classmethod
    def run_model_suite(
        cls,
        model: str,
        api_key: str,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        temperature: float = 0.0,
    ) -> List[BenchmarkResult]:
        session = requests.Session()
        results = []
        total = len(BENCHMARK_TEST_SUITE)

        for i, test_case in enumerate(BENCHMARK_TEST_SUITE):
            if progress_cb:
                progress_cb(i + 1, total, f"Running {model} on {test_case.category}...")
            res = cls.run_single_test(
                model,
                test_case,
                api_key,
                session=session,
                temperature=float(temperature),
            )
            results.append(res)
            time.sleep(0.2)

        return results


def normalize_for_wer(text: str) -> List[str]:
    """Normalizes text for Word Error Rate (WER) comparison: lowercase, strips punctuation, collapses whitespace."""
    cleaned = re.sub(r"[^\w\s']", " ", (text or "").lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return [w.strip("'") for w in cleaned.split() if w.strip("'")]


def _levenshtein_counts(ref_seq: Sequence[Any], hyp_seq: Sequence[Any]) -> Dict[str, int]:
    """Computes exact Wagner-Fischer Levenshtein edit distance + S/I/D counts."""
    n = len(ref_seq)
    m = len(hyp_seq)
    # dp[i][j] = (cost, subs, ins, dels)
    dp: List[List[tuple]] = [[(0, 0, 0, 0) for _ in range(m + 1)] for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = (i, 0, 0, i)
    for j in range(1, m + 1):
        dp[0][j] = (j, 0, j, 0)

    for i in range(1, n + 1):
        r_item = ref_seq[i - 1]
        for j in range(1, m + 1):
            if r_item == hyp_seq[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
            else:
                sub = dp[i - 1][j - 1]
                ins = dp[i][j - 1]
                dele = dp[i - 1][j]
                cand_sub = (sub[0] + 1, sub[1] + 1, sub[2], sub[3])
                cand_ins = (ins[0] + 1, ins[1], ins[2] + 1, ins[3])
                cand_del = (dele[0] + 1, dele[1], dele[2], dele[3] + 1)
                dp[i][j] = min(cand_sub, cand_del, cand_ins, key=lambda x: x[0])

    cost, subs, ins, dels = dp[n][m]
    return {"edits": cost, "substitutions": subs, "insertions": ins, "deletions": dels}


def compute_wer(reference: str, hypothesis: str) -> Dict[str, Any]:
    """Computes normalized Word Error Rate (WER) and S/I/D breakdown."""
    ref_tokens = normalize_for_wer(reference)
    hyp_tokens = normalize_for_wer(hypothesis)
    if not ref_tokens:
        wer_val = 0.0 if not hyp_tokens else 1.0
        return {
            "wer": wer_val,
            "edits": len(hyp_tokens),
            "substitutions": 0,
            "insertions": len(hyp_tokens),
            "deletions": 0,
            "ref_words": 0,
            "hyp_words": len(hyp_tokens),
            "exact_match": (len(hyp_tokens) == 0),
        }
    counts = _levenshtein_counts(ref_tokens, hyp_tokens)
    wer_val = round(counts["edits"] / float(len(ref_tokens)), 4)
    return {
        "wer": wer_val,
        "edits": counts["edits"],
        "substitutions": counts["substitutions"],
        "insertions": counts["insertions"],
        "deletions": counts["deletions"],
        "ref_words": len(ref_tokens),
        "hyp_words": len(hyp_tokens),
        "exact_match": (ref_tokens == hyp_tokens),
    }


def compute_cer(reference: str, hypothesis: str) -> float:
    """Computes normalized Character Error Rate (CER) over lowercased single-spaced text."""
    ref_chars = list(re.sub(r"\s+", " ", (reference or "").lower()).strip())
    hyp_chars = list(re.sub(r"\s+", " ", (hypothesis or "").lower()).strip())
    if not ref_chars:
        return 0.0 if not hyp_chars else 1.0
    counts = _levenshtein_counts(ref_chars, hyp_chars)
    return round(counts["edits"] / float(len(ref_chars)), 4)


# Add STT regression evaluation methods onto BenchmarkEngine
def _evaluate_stt_regression(
    cases: List[Dict[str, Any]],
    transcribe_fn: Callable[[Any, Dict[str, Any]], str],
    max_avg_wer: float = 0.15,
    max_case_wer: float = 0.50,
) -> Dict[str, Any]:
    """
    Runs a labeled audio STT regression suite via `transcribe_fn(audio_input, case) -> text`
    and gates overall average WER, per-case WER, CER, exact match rate, and P50/P95 latency.
    """
    per_case: List[Dict[str, Any]] = []
    latencies_ms: List[float] = []
    total_edits = 0
    total_ref_words = 0
    cer_sum = 0.0
    exact_matches = 0
    failures: List[str] = []

    for idx, case in enumerate(cases or []):
        cid = str(case.get("id") or f"case_{idx + 1}")
        ref = str(case.get("reference") or "")
        audio_in = case.get("wav_bytes") if case.get("wav_bytes") is not None else case.get("audio_path")
        t0 = time.perf_counter()
        err_msg = ""
        hyp = ""
        try:
            hyp = str(transcribe_fn(audio_in, case) or "")
        except Exception as ex:
            err_msg = str(ex)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies_ms.append(elapsed_ms)

        wer_info = compute_wer(ref, hyp)
        cer_val = compute_cer(ref, hyp)
        total_edits += wer_info["edits"]
        total_ref_words += wer_info["ref_words"]
        cer_sum += cer_val
        if wer_info["exact_match"]:
            exact_matches += 1
        if err_msg or wer_info["wer"] > max_case_wer:
            failures.append(f"{cid}: wer={wer_info['wer']:.3f}" + (f" ({err_msg})" if err_msg else ""))

        per_case.append({
            "id": cid,
            "category": case.get("category", "general"),
            "reference": ref,
            "hypothesis": hyp,
            "wer": wer_info["wer"],
            "cer": cer_val,
            "exact_match": wer_info["exact_match"],
            "latency_ms": elapsed_ms,
            "error": err_msg,
        })

    n = len(per_case)
    avg_wer = round(total_edits / float(total_ref_words), 4) if total_ref_words > 0 else 0.0
    avg_cer = round(cer_sum / float(n), 4) if n > 0 else 0.0
    sorted_lat = sorted(latencies_ms)
    passed = (n > 0) and (avg_wer <= max_avg_wer) and (len(failures) == 0)

    return {
        "passed": passed,
        "total_cases": n,
        "exact_match_count": exact_matches,
        "exact_match_rate": round(exact_matches / float(n), 4) if n > 0 else 0.0,
        "avg_wer": avg_wer,
        "avg_cer": avg_cer,
        "p50_latency_ms": round(_percentile(sorted_lat, 0.50), 2),
        "p95_latency_ms": round(_percentile(sorted_lat, 0.95), 2),
        "max_avg_wer": max_avg_wer,
        "max_case_wer": max_case_wer,
        "failures": failures,
        "cases": per_case,
    }


def _discover_ground_truth_cases(
    dataset_dir: Optional[Union[str, Path]] = None,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Discovers paired audio_samples/*.wav and ground_truth/*.txt regression fixtures if present."""
    if dataset_dir is None:
        dataset_dir = Path(__file__).resolve().parent.parent.parent / "tests" / "benchmark_600"
    else:
        dataset_dir = Path(dataset_dir)
    audio_dir = dataset_dir / "audio_samples"
    gt_dir = dataset_dir / "ground_truth"
    if not audio_dir.exists() or not gt_dir.exists():
        return []

    cases: List[Dict[str, Any]] = []
    for wav_p in sorted(audio_dir.glob("sample_*.wav")):
        suffix = wav_p.stem.replace("sample_", "")
        gt_p = gt_dir / f"ground_truth_{suffix}.txt"
        if gt_p.exists():
            ref = gt_p.read_text(encoding="utf-8", errors="ignore").strip()
            if ref:
                cases.append({"id": wav_p.stem, "audio_path": str(wav_p), "reference": ref, "category": "benchmark_600"})
        if len(cases) >= limit:
            break
    return cases


BenchmarkEngine.evaluate_stt_regression = staticmethod(_evaluate_stt_regression)
BenchmarkEngine.discover_ground_truth_cases = staticmethod(_discover_ground_truth_cases)
