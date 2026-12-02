"""
Deterministic 16 kHz Mono PCM16 Audio Fixture Generator & Manifest Builder for M1.
Outputs fixtures + exact .txt ground truth + manifest.json (with SHA-256 hashes)
to C:\\Users\\sriaw\\.gemini\\antigravity\\brain\\3fb0dd2b-f5ed-43b1-9ab4-8b11aab8ee00\\scratch\\m1_artifacts\\fixtures\\

Uses offline SAPI.SpVoice + SAPI.SpFileStream (without GetVoices()) + scipy.signal.resample_poly
and stdlib wave + numpy (no soundfile dependency required to read or write).
"""
import argparse
import hashlib
import json
import math
import os
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import signal

from tests.benchmark_suite import DEFAULT_FIXTURES_DIR, DEFAULT_MANIFEST_PATH

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SYNTHETIC_DIR = PROJECT_ROOT / "tests" / "audio_synthetic"
BENCH600_DIR = PROJECT_ROOT / "tests" / "benchmark_600"
TARGET_SR = 16000


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_wav_float32_mono(wav_path: Path) -> Tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nc = wf.getnchannels()
        sw = wf.getsampwidth()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sw == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        arr = np.frombuffer(raw, dtype=np.float32)
    if nc > 1:
        arr = arr.reshape(-1, nc).mean(axis=1)
    return arr.astype(np.float32), int(sr)


def resample_to_16k(samples: np.ndarray, orig_sr: int, target_sr: int = TARGET_SR) -> np.ndarray:
    if orig_sr == target_sr or len(samples) == 0:
        return samples.astype(np.float32)
    g = math.gcd(int(orig_sr), int(target_sr))
    up = target_sr // g
    down = int(orig_sr) // g
    out = signal.resample_poly(samples.astype(np.float32), up, down)
    return np.clip(out, -1.0, 1.0).astype(np.float32)


def load_wav_16k(wav_path: Path) -> np.ndarray:
    arr, sr = read_wav_float32_mono(wav_path)
    return resample_to_16k(arr, sr, TARGET_SR)


def write_wav_16k_pcm16(wav_path: Path, samples: np.ndarray, sr: int = TARGET_SR) -> float:
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    pcm16 = (np.clip(samples.astype(np.float32), -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return len(pcm16) / float(sr)


def synthesize_sapi_16k(text: str, rate: int = 0) -> np.ndarray:
    """
    Synthesizes spoken English offline using SAPI.SpVoice + SAPI.SpFileStream
    (strictly avoiding GetVoices() which fails in sandbox COM) and resamples to 16kHz mono float32.
    Falls back to PowerShell SAPI.SpVoice if win32com.client is absent.
    """
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        com_ok = False
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            try:
                voice = win32com.client.Dispatch("SAPI.SpVoice")
                if rate:
                    voice.Rate = int(rate)
                stream = win32com.client.Dispatch("SAPI.SpFileStream")
                # SSFMCreateForWrite = 3
                stream.Open(str(tmp_path), 3)
                voice.AudioOutputStream = stream
                voice.Speak(text)
                stream.Close()
                com_ok = tmp_path.exists() and tmp_path.stat().st_size > 100
            finally:
                pythoncom.CoUninitialize()
        except Exception:
            com_ok = False

        if not com_ok:
            escaped = text.replace("'", "''")
            ps_path = str(tmp_path).replace("\\", "/")
            ps_script = (
                f"$sp = New-Object -ComObject SAPI.SpVoice; "
                f"$sp.Rate = {int(rate)}; "
                f"$fs = New-Object -ComObject SAPI.SpFileStream; "
                f"$fs.Open('{ps_path}', 3); "
                f"$sp.AudioOutputStream = $fs; "
                f"$sp.Speak('{escaped}'); "
                f"$fs.Close();"
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True,
                timeout=60,
                check=False,
            )

        if tmp_path.exists() and tmp_path.stat().st_size > 100:
            return load_wav_16k(tmp_path)

        # Deterministic speech-like modulated fallback tone if SAPI unavailable
        dur = max(2.0, len(text.split()) * 0.42)
        t = np.linspace(0, dur, int(TARGET_SR * dur), endpoint=False, dtype=np.float32)
        env = 0.5 + 0.5 * np.sin(2.0 * np.pi * 3.0 * t)
        return (0.18 * env * np.sin(2.0 * np.pi * 240.0 * t)).astype(np.float32)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def _trim_or_pad_duration(samples: np.ndarray, target_sec: float, sr: int = TARGET_SR) -> np.ndarray:
    target_n = int(round(target_sec * sr))
    if len(samples) > target_n:
        return samples[:target_n].astype(np.float32)
    if len(samples) < target_n:
        pad = np.zeros(target_n - len(samples), dtype=np.float32)
        return np.concatenate([samples.astype(np.float32), pad], axis=0)
    return samples.astype(np.float32)


def _concat_with_pauses(
    parts: List[Tuple[np.ndarray, str]],
    pause_sec: float = 0.9,
    sr: int = TARGET_SR,
) -> Tuple[np.ndarray, str, int]:
    arrays: List[np.ndarray] = []
    texts: List[str] = []
    pause_arr = np.zeros(int(round(pause_sec * sr)), dtype=np.float32)
    pause_count = 0
    for idx, (arr, txt) in enumerate(parts):
        if idx > 0 and pause_sec > 0:
            arrays.append(pause_arr)
            pause_count += 1
        arrays.append(arr.astype(np.float32))
        if txt.strip():
            texts.append(txt.strip())
    combined = np.concatenate(arrays, axis=0) if arrays else np.zeros(0, dtype=np.float32)
    return combined, " ".join(texts), pause_count


def _build_exact_duration_speech(
    base_blocks: List[Tuple[np.ndarray, str]],
    target_sec: float,
    pause_sec: float = 0.9,
    sr: int = TARGET_SR,
) -> Tuple[np.ndarray, str, int]:
    """
    Concatenates speech blocks with natural silence pauses cleanly until reaching target_sec,
    trimming/padding only trailing silence to match exact duration without clipping speech.
    """
    chosen: List[Tuple[np.ndarray, str]] = []
    pause_n = int(round(pause_sec * sr))
    total_n = 0
    target_n = int(round(target_sec * sr))
    idx = 0

    while total_n < target_n - int(1.0 * sr):
        arr, txt = base_blocks[idx % len(base_blocks)]
        add_n = len(arr) + (pause_n if chosen else 0)
        if chosen and (total_n + add_n) > target_n:
            # Find smaller block if available, else stop adding blocks and pad silence
            smaller = [b for b in base_blocks if (total_n + len(b[0]) + pause_n) <= target_n]
            if smaller:
                arr, txt = smaller[0]
                add_n = len(arr) + pause_n
            else:
                break
        chosen.append((arr, txt))
        total_n += add_n
        idx += 1

    combined, ref_text, pause_count = _concat_with_pauses(chosen, pause_sec=pause_sec, sr=sr)
    final_arr = _trim_or_pad_duration(combined, target_sec=target_sec, sr=sr)
    return final_arr, ref_text, pause_count


def generate_all_fixtures(
    output_dir: Path = DEFAULT_FIXTURES_DIR,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Generates all M1 deterministic 16kHz PCM16 WAV fixtures, ground-truth .txt files,
    and manifest.json with SHA-256 checksums.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists() and not force:
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            if existing.get("version") == "1.0" and len(existing.get("fixtures", [])) >= 18:
                return existing
        except Exception:
            pass

    synth_meta = json.loads((SYNTHETIC_DIR / "metadata.json").read_text(encoding="utf-8"))

    # Load existing workspace synthetic clips (resampled to 16kHz)
    clip5 = load_wav_16k(SYNTHETIC_DIR / "clip_5s.wav")
    clip5_txt = synth_meta["clip_5s"]["text"]
    clip30 = load_wav_16k(SYNTHETIC_DIR / "clip_30s.wav")
    clip30_txt = synth_meta["clip_30s"]["text"]
    clip60 = load_wav_16k(SYNTHETIC_DIR / "clip_60s.wav")
    clip60_txt = synth_meta["clip_60s"]["text"]
    clip120 = load_wav_16k(SYNTHETIC_DIR / "clip_120s.wav")
    clip120_txt = synth_meta["clip_120s"]["text"]
    clip_nc = load_wav_16k(SYNTHETIC_DIR / "clip_numbers_code.wav")
    clip_nc_txt = synth_meta["clip_numbers_code"]["text"]
    silence_10s = load_wav_16k(SYNTHETIC_DIR / "silence_10s.wav")
    noise_10s = load_wav_16k(SYNTHETIC_DIR / "noise_10s.wav")

    entries: List[Dict[str, Any]] = []

    def _save_fixture(
        fid: str,
        category: str,
        samples: np.ndarray,
        ref_text: str,
        pause_count: int = 0,
        mode_target: str = "clean_dictation",
        required_terms: Optional[List[str]] = None,
        notes: str = "",
    ) -> Dict[str, Any]:
        wav_p = output_dir / f"{fid}.wav"
        txt_p = output_dir / f"{fid}.txt"
        dur_sec = write_wav_16k_pcm16(wav_p, samples, sr=TARGET_SR)
        txt_p.write_text(ref_text, encoding="utf-8")
        item = {
            "id": fid,
            "category": category,
            "wav_path": str(wav_p),
            "txt_path": str(txt_p),
            "sha256_wav": sha256_file(wav_p),
            "sha256_txt": sha256_file(txt_p),
            "duration_sec": round(float(dur_sec), 3),
            "sample_rate": TARGET_SR,
            "channels": 1,
            "sample_width_bytes": 2,
            "word_count": len(ref_text.split()) if ref_text.strip() else 0,
            "pause_count": int(pause_count),
            "mode_target": mode_target,
            "required_terms": list(required_terms or []),
            "notes": notes,
        }
        entries.append(item)
        return item

    # 1. short_utterance_4s (3.5 - 5.0s)
    short_txt = "Um, yesterday I go to the office and open my developer bio."
    short_arr = synthesize_sapi_16k(short_txt, rate=1)
    if len(short_arr) < int(3.5 * TARGET_SR):
        short_arr = _trim_or_pad_duration(short_arr, 4.2)
    elif len(short_arr) > int(5.0 * TARGET_SR):
        short_arr = short_arr[: int(4.8 * TARGET_SR)]
    _save_fixture(
        "short_utterance_4s",
        "short",
        short_arr,
        short_txt,
        mode_target="clean_dictation",
        required_terms=["yesterday", "office", "developer", "bio"],
        notes="3.5-5.0s SAPI utterance testing sub-1s target, filler removal, tense repair, Quick Text.",
    )

    # 2. test1_30s (30.0s +/- 1.0s)
    _save_fixture(
        "test1_30s",
        "duration_30s",
        _trim_or_pad_duration(clip30, 30.0),
        clip30_txt,
        mode_target="clean_dictation",
        required_terms=["Gemini Flow", "thirty seconds", "Windows"],
        notes="Test 1 (30s) resampled 16kHz PCM16 from clip_30s.wav.",
    )

    # 3. test2_125s (125.0s multi-pause >=120s)
    t2_arr, t2_txt, t2_pauses = _concat_with_pauses(
        [
            (clip60, clip60_txt),
            (clip30, clip30_txt),
            (clip_nc, clip_nc_txt),
            (clip5, clip5_txt),
            (clip5, clip5_txt),
        ],
        pause_sec=1.0,
    )
    t2_arr = _trim_or_pad_duration(t2_arr, 125.0)
    _save_fixture(
        "test2_125s",
        "duration_2m",
        t2_arr,
        t2_txt,
        pause_count=t2_pauses,
        mode_target="clean_dictation",
        required_terms=["Gemini Flow", "Windows", "2026", "3.14"],
        notes="Test 2 (125s multi-pause >=120s) reproducing 2.8s streaming chunk storm vs single-shot.",
    )

    # 4. test3_300s (300.0s, 5m)
    t3_arr, t3_txt, t3_pauses = _build_exact_duration_speech(
        [
            (clip120, clip120_txt),
            (clip60, clip60_txt),
            (clip30, clip30_txt),
            (clip_nc, clip_nc_txt),
            (clip5, clip5_txt),
        ],
        target_sec=300.0,
        pause_sec=0.9,
    )
    _save_fixture(
        "test3_300s",
        "duration_5m",
        t3_arr,
        t3_txt,
        pause_count=t3_pauses,
        mode_target="clean_dictation",
        required_terms=["Gemini Flow", "dictation"],
        notes="Test 3 (300s / 5m continuous boundary).",
    )

    # 5. test4_600s (600.0s, exact 10m)
    t4_arr, t4_txt, t4_pauses = _build_exact_duration_speech(
        [
            (clip120, clip120_txt),
            (clip60, clip60_txt),
            (clip30, clip30_txt),
            (clip_nc, clip_nc_txt),
            (clip5, clip5_txt),
        ],
        target_sec=600.0,
        pause_sec=0.9,
    )
    _save_fixture(
        "test4_600s",
        "duration_10m",
        t4_arr,
        t4_txt,
        pause_count=t4_pauses,
        mode_target="clean_dictation",
        required_terms=["Gemini Flow", "dictation"],
        notes="Test 4 (600.0s exact 10m maximum allowed limit).",
    )

    # 6. test5_615s (615.0s, >10m)
    tail15_txt = (
        "This final segment extends past the ten minute boundary to verify strict limit enforcement "
        "and clear notification without silent truncation."
    )
    tail15_arr = synthesize_sapi_16k(tail15_txt)
    t5_arr = np.concatenate([t4_arr, np.zeros(int(0.8 * TARGET_SR), dtype=np.float32), tail15_arr], axis=0)
    t5_arr = _trim_or_pad_duration(t5_arr, 615.0)
    _save_fixture(
        "test5_615s",
        "duration_over_10m",
        t5_arr,
        f"{t4_txt} {tail15_txt}",
        pause_count=t4_pauses + 1,
        mode_target="clean_dictation",
        required_terms=["ten minute boundary"],
        notes="Test 5 (615.0s >10m cap enforcement fixture).",
    )

    # 7. domain_vocab_numbers_code
    sapi_code_txt = (
        "Deploy FastAPI with PostgreSQL, PyTorch, and TypeScript using camelCase and snake_case "
        "on localhost port 11434."
    )
    sapi_code_arr = synthesize_sapi_16k(sapi_code_txt)
    dom_arr, dom_txt, dom_pauses = _concat_with_pauses(
        [(clip_nc, clip_nc_txt), (sapi_code_arr, sapi_code_txt)],
        pause_sec=0.8,
    )
    _save_fixture(
        "domain_vocab_numbers_code",
        "domain_vocab_numbers_code",
        dom_arr,
        dom_txt,
        pause_count=dom_pauses,
        mode_target="clean_dictation",
        required_terms=["2026", "1,500", "18%", "3.14", "FastAPI", "PostgreSQL", "PyTorch", "TypeScript", "11434"],
        notes="Numbers, currency, percentages, floats, and developer technical terms.",
    )

    # 8. Indian English & Multilingual Accent fixtures
    _save_fixture(
        "accent_india_question",
        "accent_indian_english",
        load_wav_16k(PROJECT_ROOT / "tests" / "test_question_india.wav"),
        "What is the capital of India?",
        mode_target="clean_dictation",
        required_terms=["capital", "India"],
        notes="Resampled 16kHz from tests/test_question_india.wav.",
    )
    _save_fixture(
        "accent_india_20s",
        "accent_indian_english",
        load_wav_16k(PROJECT_ROOT / "tests" / "test_20s_speech.wav"),
        (
            "Yesterday we started migrating the database and wrote the new tests for all the endpoints in our service. "
            "Hey guys, I am Srinivas. Welcome to today's session on AI pipelines. "
            "We deployed FastAPI with Postgres and Redis on Kubernetes. My social links. "
            "And thank you everyone for joining today."
        ),
        mode_target="clean_dictation",
        required_terms=["Srinivas", "FastAPI", "Postgres", "Redis", "Kubernetes"],
        notes="Resampled 16kHz from tests/test_20s_speech.wav.",
    )
    _save_fixture(
        "accent_india_meeting",
        "accent_indian_english",
        load_wav_16k(PROJECT_ROOT / "test_audio_sample.wav"),
        (
            "Yesterday we had a client meeting with Google team. We discussed three main things. "
            "First we need to deploy the new Gemini model by Friday. Second we have to fix the latency issue on Windows. "
            "And third Srinivas will prepare the presentation for the stakeholders. "
            "Also we should make sure that the budget is under $5,000."
        ),
        mode_target="clean_dictation",
        required_terms=["Google", "Gemini", "Windows", "Srinivas", "5,000"],
        notes="Resampled 16kHz from test_audio_sample.wav.",
    )

    for sid in ("096", "097", "098", "099", "100"):
        wav_src = BENCH600_DIR / "audio_samples" / f"sample_{sid}.wav"
        txt_src = BENCH600_DIR / "ground_truth" / f"ground_truth_{sid}.txt"
        if wav_src.exists() and txt_src.exists():
            _save_fixture(
                f"multilingual_{sid}",
                "accent_indian_english",
                load_wav_16k(wav_src),
                txt_src.read_text(encoding="utf-8").strip(),
                mode_target="clean_dictation",
                notes=f"Multilingual benchmark_600 sample_{sid}.",
            )

    # 9. Acoustic quiet / noisy / silence fixtures
    _save_fixture(
        "acoustic_silence_10s",
        "acoustic_quiet_noisy_silence",
        silence_10s,
        "",
        mode_target="clean_dictation",
        notes="10s pure silence for hallucination / zero-silence VAD testing.",
    )
    _save_fixture(
        "acoustic_noise_10s",
        "acoustic_quiet_noisy_silence",
        noise_10s,
        "",
        mode_target="clean_dictation",
        notes="10s background noise without speech for hallucination testing.",
    )

    clean_probe_txt = "Please transcribe this clear status update accurately even with background laptop fan noise."
    clean_probe_arr = synthesize_sapi_16k(clean_probe_txt)
    rng = np.random.default_rng(20261127)
    sig_rms = float(np.sqrt(np.mean(clean_probe_arr ** 2) + 1e-12))
    # +12 dB SNR => noise_rms = sig_rms / 10^(12/20)
    noise_rms = sig_rms / (10.0 ** (12.0 / 20.0))
    raw_noise = rng.normal(0.0, 1.0, size=len(clean_probe_arr)).astype(np.float32)
    raw_noise = raw_noise * (noise_rms / float(np.sqrt(np.mean(raw_noise ** 2) + 1e-12)))
    noisy_12db = np.clip(clean_probe_arr + raw_noise, -1.0, 1.0).astype(np.float32)
    _save_fixture(
        "acoustic_noisy_12db",
        "acoustic_quiet_noisy_silence",
        noisy_12db,
        clean_probe_txt,
        mode_target="clean_dictation",
        required_terms=["transcribe", "status update", "fan noise"],
        notes="Deterministic seeded (20261127) +12 dB SNR noisy speech.",
    )

    quiet_txt = "Testing whisper mode gain boost for low volume late night dictation."
    quiet_arr = synthesize_sapi_16k(quiet_txt)
    cur_rms = float(np.sqrt(np.mean(quiet_arr ** 2) + 1e-12))
    target_rms = 10.0 ** (-22.0 / 20.0)  # -22 dBFS
    quiet_scaled = np.clip(quiet_arr * (target_rms / cur_rms), -1.0, 1.0).astype(np.float32)
    _save_fixture(
        "acoustic_whisper_quiet",
        "acoustic_quiet_noisy_silence",
        quiet_scaled,
        quiet_txt,
        mode_target="clean_dictation",
        required_terms=["whisper mode", "dictation"],
        notes="-22 dBFS RMS quiet speech for Whisper-Mode gain testing.",
    )

    # 10. Mode-specific fixtures
    mode_specs = [
        (
            "mode_vocabulary",
            "vocabulary",
            "We benchmarked Antigravity, Faster-Whisper, Wispr Flow, Gemini Flow, PyTorch, and TypeScript using camelCase and snake_case.",
            ["Antigravity", "Faster-Whisper", "Wispr Flow", "Gemini Flow", "PyTorch", "TypeScript", "camelCase", "snake_case"],
            "Canonical developer terms & custom dictionary normalization.",
        ),
        (
            "mode_dictation",
            "clean_dictation",
            "Um, yesterday I go to the meeting on Monday, no, wait, Tuesday, and uh we will deploy tomorrow.",
            ["Tuesday", "deploy"],
            "Hesitation removal, compound self-correction override, mixed tense repair.",
        ),
        (
            "mode_quick_text",
            "quick_text",
            "Hello team, please insert my developer bio and also attach my social links below.",
            ["Srinivas", "linkedin.com", "github.com"],
            "Quick Text trigger expansion preserving verbatim URLs and casing.",
        ),
        (
            "mode_professional_english",
            "smart_polish",
            "hey guys so like we messed up the release schedule a bit today but yeah we are fixing the latency bug right now and will ship before friday",
            ["schedule", "latency", "Friday"],
            "Professional English / smart_polish casual-to-executive transformation.",
        ),
        (
            "mode_fluent_english",
            "fluent_english",
            "Uh, basically yesterday I have went to the client office for discuss the new pipeline and uh they was very happy with speed.",
            ["client", "pipeline", "speed"],
            "Fluent English non-native tense/grammar smoothing.",
        ),
    ]
    for fid, m_target, m_txt, m_terms, m_notes in mode_specs:
        _save_fixture(
            fid,
            "mode_specific",
            synthesize_sapi_16k(m_txt),
            m_txt,
            mode_target=m_target,
            required_terms=m_terms,
            notes=m_notes,
        )

    manifest = {
        "version": "1.0",
        "sample_rate": TARGET_SR,
        "channels": 1,
        "sample_width_bytes": 2,
        "fixtures_dir": str(output_dir),
        "total_fixtures": len(entries),
        "fixtures": entries,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load_manifest(manifest_path: Path = DEFAULT_MANIFEST_PATH) -> Dict[str, Any]:
    return json.loads(Path(manifest_path).read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate M1 deterministic audio fixtures.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    manifest = generate_all_fixtures(output_dir=args.output_dir, force=args.force)
    print(f"Generated {manifest['total_fixtures']} fixtures -> {args.output_dir / 'manifest.json'}")


if __name__ == "__main__":
    main()
