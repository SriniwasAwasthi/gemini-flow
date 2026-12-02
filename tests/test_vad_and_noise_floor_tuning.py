"""
Tests for Phase 3 (Solution #2): VAD Padding & Acoustic/Noise-Floor Front-End Tuning.
Verifies:
1. NoiseSuppressor.apply_whisper_mode_gain caps gain at <=2.5x and skips amplification below SNR floor.
2. UnifiedTranscriptionEngine passes threshold=0.18, min_silence_duration_ms=600, speech_pad_ms=350,
   with vad_filter=False for <3.5s and vad_filter=True for >=3.5s.
3. AudioRecorder._check_speech_vad uses threshold=0.18, min_silence_duration_ms=600, speech_pad_ms=350.
"""
import io
import sys
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.audio.noise_suppressor import NoiseSuppressor
from app.audio_recorder import AudioRecorder
from app.transcription.engine import UnifiedTranscriptionEngine


def _make_sine_wav(duration_sec: float, sample_rate: int = 16000) -> bytes:
    t = np.linspace(0, duration_sec, int(sample_rate * duration_sec), endpoint=False)
    pcm = (np.sin(2 * np.pi * 220.0 * t) * 8000).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class TestVadAndNoiseFloorTuning(unittest.TestCase):
    def test_noise_suppressor_gain_cap_and_snr_floor_guard(self):
        ns = NoiseSuppressor(sample_rate=16000, whisper_mode=True)
        # 1. Below SNR floor (e.g. faint fan hiss rms ~0.001) must NOT be amplified
        faint_noise = np.full(1600, 0.001, dtype=np.float32)
        out_noise = ns.apply_whisper_mode_gain(faint_noise, gain_db=14.0)
        np.testing.assert_allclose(out_noise, faint_noise, atol=1e-6)

        # 2. Active quiet speech (rms ~0.02) must be capped at <= 2.5x even if gain_db=14.0 (~5x)
        quiet_speech = np.full(1600, 0.02, dtype=np.float32)
        out_speech = ns.apply_whisper_mode_gain(quiet_speech, gain_db=14.0)
        effective_ratio = float(np.max(np.abs(out_speech))) / 0.02
        self.assertLessEqual(effective_ratio, 2.51)
        self.assertGreater(effective_ratio, 2.0)

    def test_engine_vad_parameters_short_vs_long(self):
        captured_kwargs = []

        class FakeWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                captured_kwargs.append(kwargs)
                return iter([SimpleNamespace(start=0.0, end=1.0, text="Walked.")]), SimpleNamespace(language="en")

        engine = UnifiedTranscriptionEngine()
        short_wav = _make_sine_wav(2.0)
        long_wav = _make_sine_wav(4.0)

        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=FakeWhisperModel()):
            engine.transcribe(short_wav, model_name="tiny.en", decode_mode="streaming")
            engine.transcribe(long_wav, model_name="tiny.en", decode_mode="final")

        self.assertFalse(captured_kwargs[0]["vad_filter"])
        self.assertTrue(captured_kwargs[1]["vad_filter"])
        for kw in captured_kwargs:
            self.assertAlmostEqual(kw["vad_parameters"]["threshold"], 0.18)
            self.assertEqual(kw["vad_parameters"]["min_silence_duration_ms"], 600)
            self.assertEqual(kw["vad_parameters"]["speech_pad_ms"], 350)

    def test_audio_recorder_vad_threshold_and_padding(self):
        recorder = AudioRecorder()
        recorder.whisper_mode = False
        samples = (np.sin(2 * np.pi * 240.0 * np.linspace(0, 1.0, 16000)) * 0.1).astype(np.float32)

        captured_opts = []

        def fake_get_ts(arr, opt):
            captured_opts.append(opt)
            return [{"start": 0, "end": len(arr)}]

        with patch("faster_whisper.vad.get_speech_timestamps", side_effect=fake_get_ts):
            has_speech, ts = recorder._check_speech_vad(samples)

        self.assertTrue(has_speech)
        self.assertEqual(len(captured_opts), 1)
        self.assertAlmostEqual(captured_opts[0].threshold, 0.18)
        self.assertEqual(captured_opts[0].min_silence_duration_ms, 600)
        self.assertEqual(captured_opts[0].speech_pad_ms, 350)


if __name__ == "__main__":
    unittest.main()
