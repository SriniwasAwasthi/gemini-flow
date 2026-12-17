"""
Multi-Condition WER & Completeness Benchmark Suite for Gemini Flow (Step 6).
Measures:
- Word Error Rate (WER) via normalized Levenshtein word edit distance
- Word Recall / Completeness (%)
- Protected Proper-Noun / Technical Vocabulary Accuracy (%)
Across five real-audio and acoustic-perturbation conditions:
1. Clean dictation (test_audio_sample.wav)
2. Noisy room / fan-mixed audio conditioned via NoiseSuppressor (GTCRN/Wiener)
3. Whispered / quiet speech (-16 dB attenuation + Whisper Mode 2.5x soft-limited boost)
4. Technical jargon & phonetic repair (UniversalPipeline + VocabEngine + phonetic_repair_uncertain_terms)
5. Long multi-clause dictation (tests/test_20s_speech.wav)
"""
import io
import json
import re
import time
import wave
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.audio.noise_suppressor import NoiseSuppressor


def normalize_words(text: str) -> List[str]:
    """Normalizes text into lowercase word tokens for fair WER and recall scoring."""
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "").lower()
    t = t.replace("$", " ").replace("%", " percent ").replace(",", "")
    t = re.sub(r"[^\w\s]", " ", t)
    return [w for w in t.split() if w]


def compute_wer_and_recall(reference: str, hypothesis: str) -> Tuple[float, float]:
    """
    Computes (WER, word_recall_pct) using Levenshtein word edit distance
    and multiset/sequence word coverage.
    """
    ref_words = normalize_words(reference)
    hyp_words = normalize_words(hypothesis)
    if not ref_words:
        return (0.0 if not hyp_words else 1.0), (100.0 if not hyp_words else 0.0)

    n = len(ref_words)
    m = len(hyp_words)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if ref_words[i - 1] == hyp_words[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j] + 1,      # deletion
                dp[i][j - 1] + 1,      # insertion
                dp[i - 1][j - 1] + cost,  # substitution
            )
    wer = round(dp[n][m] / float(n), 4)

    # Sequence alignment match count for word recall / completeness %
    i, j = n, m
    matched = 0
    while i > 0 and j > 0:
        if ref_words[i - 1] == hyp_words[j - 1]:
            matched += 1
            i -= 1
            j -= 1
        elif dp[i - 1][j - 1] <= dp[i - 1][j] and dp[i - 1][j - 1] <= dp[i][j - 1]:
            i -= 1
            j -= 1
        elif dp[i - 1][j] <= dp[i][j - 1]:
            i -= 1
        else:
            j -= 1
    recall_pct = round((matched / float(n)) * 100.0, 2)
    return wer, recall_pct


def compute_term_accuracy(text: str, expected_terms: List[str]) -> float:
    """Returns percentage (0-100) of expected proper nouns / technical terms present."""
    if not expected_terms:
        return 100.0
    low = (text or "").lower()
    hits = sum(1 for term in expected_terms if term.lower() in low)
    return round((hits / float(len(expected_terms))) * 100.0, 2)


def _read_wav_float32(wav_bytes: bytes) -> Tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        nc = wf.getnchannels()
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    if nc > 1:
        pcm = pcm.reshape(-1, nc).mean(axis=1)
    return pcm, sr


def _encode_wav_float32(samples: np.ndarray, sr: int = 16000) -> bytes:
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        pcm16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        wf.writeframes(pcm16.tobytes())
    return bio.getvalue()


def mix_noise_wav(wav_bytes: bytes, snr_db: float = 12.0, seed: int = 42) -> bytes:
    """Adds deterministic broadband ambient noise at a controlled SNR (dB) to real speech WAV."""
    samples, sr = _read_wav_float32(wav_bytes)
    rng = np.random.default_rng(seed)
    sig_rms = float(np.sqrt(np.mean(samples ** 2) + 1e-9))
    target_noise_rms = sig_rms / (10.0 ** (snr_db / 20.0))
    noise = rng.normal(0.0, target_noise_rms, size=len(samples)).astype(np.float32)
    return _encode_wav_float32(samples + noise, sr=sr)


def attenuate_whisper_wav(wav_bytes: bytes, gain_db: float = -16.0) -> bytes:
    """Attenuates speech WAV to simulate quiet/whispered microphone dictation."""
    samples, sr = _read_wav_float32(wav_bytes)
    factor = 10.0 ** (gain_db / 20.0)
    return _encode_wav_float32(samples * factor, sr=sr)


@dataclass
class ConditionBenchmarkResult:
    condition: str
    model: str
    wer: float
    completeness_pct: float
    term_accuracy_pct: float
    latency_ms: float
    audio_seconds: float
    transcript_preview: str


class WerBenchmarkSuite:
    """Runs multi-condition WER, completeness, and jargon accuracy checks."""

    SAMPLE1_REF = (
        "Yesterday we had a client meeting with Google team. We discussed three main things. "
        "First we need to deploy the new Gemini model by Friday. Second we have to fix the latency "
        "issue on Windows. And third Srinivas will prepare the presentation for the stakeholders. "
        "Also we should make sure that the budget is under $5,000."
    )
    SAMPLE1_TERMS = ["Google", "Gemini", "Friday", "Windows", "Srinivas", "5,000"]

    SAMPLE2_REF = (
        "Yesterday we started migrating the database and wrote the new tests for all the endpoints "
        "in our service. Hey guys, I am Srinivas, welcome to today's session on AI pipelines. "
        "We deployed FastAPI with Postgres and Redis on Kubernetes. My social links. "
        "And thank you everyone for joining today."
    )
    SAMPLE2_TERMS = ["FastAPI", "Postgres", "Redis", "Kubernetes"]

    def __init__(self, project_root: Optional[Path] = None, config_manager: Any = None):
        self.root = project_root or Path(__file__).resolve().parent.parent.parent
        if config_manager is None:
            from app.config import ConfigManager
            config_manager = ConfigManager.get_instance()
        self.config = config_manager

    def run_all_conditions(
        self,
        model_name: str = "offline-whisper",
        save_report: bool = False,
    ) -> Dict[str, Any]:
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transcription.universal_pipeline import UniversalPipeline

        engine = UnifiedTranscriptionEngine(config_manager=self.config)
        pipeline = UniversalPipeline(self.config)
        results: List[ConditionBenchmarkResult] = []

        sample1_path = self.root / "test_audio_sample.wav"
        sample2_path = self.root / "tests" / "test_20s_speech.wav"
        sample1_wav = sample1_path.read_bytes()
        sample2_wav = sample2_path.read_bytes()

        # 1. Clean dictation
        results.append(self._eval_audio_condition(
            "clean", engine, pipeline, sample1_wav, self.SAMPLE1_REF, self.SAMPLE1_TERMS, model_name
        ))

        # 2. Noisy dictation (+12 dB SNR noise conditioned via NoiseSuppressor)
        noisy_wav = mix_noise_wav(sample1_wav, snr_db=12.0)
        noisy_arr, sr = _read_wav_float32(noisy_wav)
        ns_noisy = NoiseSuppressor(sample_rate=sr, whisper_mode=False)
        cond_noisy, _, _ = ns_noisy.process(noisy_arr, apply_gate=True, apply_denoise=True, bypass_clean_denoise=False)
        results.append(self._eval_audio_condition(
            "noisy_denoised", engine, pipeline, _encode_wav_float32(cond_noisy, sr), self.SAMPLE1_REF, self.SAMPLE1_TERMS, model_name
        ))

        # 3. Whispered / quiet speech (-16 dB attenuated + Whisper Mode 2.5x boost)
        quiet_wav = attenuate_whisper_wav(sample1_wav, gain_db=-16.0)
        quiet_arr, q_sr = _read_wav_float32(quiet_wav)
        ns_whisper = NoiseSuppressor(sample_rate=q_sr, whisper_mode=True)
        cond_quiet, _, _ = ns_whisper.process(quiet_arr, is_whisper_mode=True, apply_gate=False, apply_denoise=True)
        results.append(self._eval_audio_condition(
            "whispered", engine, pipeline, _encode_wav_float32(cond_quiet, q_sr), self.SAMPLE1_REF, self.SAMPLE1_TERMS, model_name
        ))

        # 4. Technical jargon & phonetic repair on UniversalPipeline
        t_j0 = time.perf_counter()
        raw_jargon = "We deployed fast api with post gres and redis on Srinewasz cluster"
        jargon_out = pipeline.process(
            raw_text=raw_jargon,
            mode="quick_grammar",
            language="en",
            snippets=[],
            dictionary=self.config.get_dictionary() if hasattr(self.config, "get_dictionary") else [],
            app_name="VS Code",
            app_category="code",
        )
        j_ms = round((time.perf_counter() - t_j0) * 1000.0, 2)
        j_ref = "We deployed FastAPI with Postgres and Redis on Srinivas cluster."
        j_wer, j_rec = compute_wer_and_recall(j_ref, jargon_out)
        j_term = compute_term_accuracy(jargon_out, ["FastAPI", "Postgres", "Redis"])
        results.append(ConditionBenchmarkResult(
            condition="technical_jargon",
            model="UniversalPipeline+Vocab",
            wer=j_wer,
            completeness_pct=j_rec,
            term_accuracy_pct=j_term,
            latency_ms=j_ms,
            audio_seconds=0.0,
            transcript_preview=jargon_out[:120],
        ))

        # 5. Long multi-clause dictation
        results.append(self._eval_audio_condition(
            "long_multi_clause", engine, pipeline, sample2_wav, self.SAMPLE2_REF, self.SAMPLE2_TERMS, model_name
        ))

        summary = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "model": model_name,
            "avg_wer": round(sum(r.wer for r in results) / len(results), 4),
            "avg_completeness_pct": round(sum(r.completeness_pct for r in results) / len(results), 2),
            "avg_term_accuracy_pct": round(sum(r.term_accuracy_pct for r in results) / len(results), 2),
            "conditions": [asdict(r) for r in results],
        }
        if save_report:
            rep_dir = self.root / "reports"
            rep_dir.mkdir(parents=True, exist_ok=True)
            (rep_dir / "wer_benchmark_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary

    def _eval_audio_condition(
        self,
        condition: str,
        engine: Any,
        pipeline: Any,
        wav_bytes: bytes,
        reference: str,
        expected_terms: List[str],
        model_name: str,
    ) -> ConditionBenchmarkResult:
        t0 = time.perf_counter()
        tr = engine.transcribe(wav_bytes, model_name=model_name, decode_mode="final", app_category="code", app_name="VS Code")
        out = pipeline.process(
            raw_text=tr.text,
            mode="quick_grammar",
            language="en",
            snippets=[],
            dictionary=self.config.get_dictionary() if hasattr(self.config, "get_dictionary") else [],
            app_name="VS Code",
            app_category="code",
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        wer, rec = compute_wer_and_recall(reference, out)
        term_acc = compute_term_accuracy(out, expected_terms)
        return ConditionBenchmarkResult(
            condition=condition,
            model=tr.model or model_name,
            wer=wer,
            completeness_pct=rec,
            term_accuracy_pct=term_acc,
            latency_ms=elapsed_ms,
            audio_seconds=round(float(tr.audio_seconds or 0.0), 2),
            transcript_preview=out[:120],
        )
