"""Unit tests verifying Step 1 Clean Audio Front-End improvements."""
import io
import sys
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.audio.noise_suppressor import NoiseSuppressor, condition_audio_for_transcription
from app.audio_recorder import AudioRecorder, apply_dsp_filters
from app.transcription.engine import UnifiedTranscriptionEngine


def _make_wav_bytes(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class TestStep1AudioFrontend(unittest.TestCase):
    def test_persistent_noise_suppressor_adapts_noise_floor(self):
        ns = NoiseSuppressor(sample_rate=16000)
        initial_floor = ns._noise_floor_rms

        # Alternating quiet noise (0.015) and speech burst (0.20)
        rng = np.random.default_rng(42)
        quiet = (rng.normal(0.0, 0.015, 8000)).astype(np.float32)
        t = np.linspace(0, 0.5, 8000, endpoint=False)
        speech = (0.20 * np.sin(2 * np.pi * 250 * t)).astype(np.float32)
        mixed = np.concatenate([quiet, speech])

        for _ in range(4):
            condition_audio_for_transcription(mixed, suppressor=ns)

        # Noise floor should adapt smoothly upward from default 0.005 toward 0.015
        self.assertGreater(ns._noise_floor_rms, initial_floor)
        self.assertLess(ns._noise_floor_rms, 0.025)

        ns.reset_noise_floor()
        self.assertAlmostEqual(ns._noise_floor_rms, 0.005, places=6)

    def test_snr_clean_mic_bypass_preserves_clean_speech_and_denoises_noisy_speech(self):
        sr = 16000
        t = np.linspace(0, 0.6, int(sr * 0.6), endpoint=False)
        quiet_part = np.full(int(sr * 0.3), 0.0008, dtype=np.float32)
        clean_part = (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        clean_signal = np.concatenate([quiet_part, clean_part])

        ns_clean = NoiseSuppressor(sample_rate=sr)
        ns_clean._noise_floor_rms = 0.001
        self.assertTrue(ns_clean.should_bypass_denoise(clean_signal))

        with patch.object(ns_clean, "apply_spectral_denoise", wraps=ns_clean.apply_spectral_denoise) as spy_denoise:
            ns_clean.process(clean_signal, apply_gate=False, apply_denoise=True, bypass_clean_denoise=True)
            spy_denoise.assert_not_called()

        # Now noisy signal (low SNR: 0.025 broadband floor + 0.05 tone -> ~6 dB SNR)
        rng = np.random.default_rng(7)
        noise_bg = rng.normal(0.0, 0.025, len(clean_signal)).astype(np.float32)
        noisy_signal = noise_bg.copy()
        noisy_signal[len(quiet_part):] += (0.05 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)

        ns_noisy = NoiseSuppressor(sample_rate=sr)
        ns_noisy._noise_floor_rms = 0.025
        self.assertFalse(ns_noisy.should_bypass_denoise(noisy_signal))

        if ns_noisy._gtcrn_denoiser is not None or ns_noisy._rnnoise_session is not None:
            with patch.object(ns_noisy, "_apply_rnnoise_onnx", wraps=ns_noisy._apply_rnnoise_onnx) as spy_neural:
                ns_noisy.process(noisy_signal, apply_gate=False, apply_denoise=True, bypass_clean_denoise=True)
                spy_neural.assert_called_once()
        else:
            with patch.object(ns_noisy, "apply_spectral_denoise", wraps=ns_noisy.apply_spectral_denoise) as spy_denoise:
                ns_noisy.process(noisy_signal, apply_gate=False, apply_denoise=True, bypass_clean_denoise=True)
                spy_denoise.assert_called_once()

    def test_apply_dsp_filters_reuses_persistent_suppressor(self):
        ns = NoiseSuppressor(sample_rate=16000)
        recorder = AudioRecorder()
        self.assertIsNotNone(recorder._noise_suppressor)

        t = np.linspace(0, 0.5, 8000, endpoint=False)
        tone = (0.15 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        out = apply_dsp_filters(
            tone,
            sample_rate=16000,
            high_pass_enabled=True,
            peak_norm_enabled=False,
            whisper_mode=True,
            denoise_enabled=True,
            suppressor=ns,
        )
        self.assertEqual(len(out), len(tone))
        self.assertTrue(ns.whisper_mode)

    def test_rate_independent_preroll_buffer_at_48khz(self):
        recorder = AudioRecorder()
        recorder.device_sample_rate = 48000
        recorder.is_recording = False

        # Feed 25 callbacks of 1024 samples @ 48kHz (~533ms total idle pre-roll)
        block_48k = np.full((1024, 1), 0.05, dtype=np.float32)
        for _ in range(25):
            recorder._audio_callback(block_48k, 1024, None, None)

        self.assertEqual(recorder._pre_roll_samples.maxlen, 6)
        self.assertEqual(len(recorder._pre_roll_samples), 6)
        total_preroll = sum(len(c) for c in recorder._pre_roll_samples) + recorder._preroll_pending_count
        # 6 * 960 = 5760 samples = 360ms at 16kHz (plus partial tail)
        self.assertGreaterEqual(total_preroll, 5760)

        # Verify start_recording flushes all pre-roll + pending samples into _accumulated_16k_samples
        fake_stream = MagicMock()
        with patch("app.audio_recorder.sd") as mock_sd:
            mock_sd.query_devices.return_value = {"index": 0, "default_samplerate": 48000, "max_input_channels": 1}
            mock_sd.InputStream.return_value = fake_stream
            started = recorder.start_recording()
        try:
            self.assertTrue(started)
            self.assertGreaterEqual(recorder._total_16k_samples, total_preroll)
            self.assertEqual(len(recorder._pre_roll_samples), 0)
            self.assertEqual(recorder._preroll_pending_count, 0)
        finally:
            recorder.stop_recording(fast_streaming=True)

    def test_engine_skips_double_vad_when_pre_vad_trimmed(self):
        captured_kwargs = []

        class FakeWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                captured_kwargs.append(kwargs)
                return iter([SimpleNamespace(start=0.0, end=4.0, text="Clean single VAD pass.")]), SimpleNamespace(language="en")

        sr = 16000
        t = np.linspace(0, 4.0, sr * 4, endpoint=False)
        wav_4s = _make_wav_bytes((0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr)
        engine = UnifiedTranscriptionEngine()

        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=FakeWhisperModel()):
            res_default = engine.transcribe(wav_4s, model_name="tiny.en", decode_mode="final", pre_vad_trimmed=False)
            res_trimmed = engine.transcribe(wav_4s, model_name="tiny.en", decode_mode="final", pre_vad_trimmed=True)

        self.assertTrue(res_default.success)
        self.assertTrue(res_trimmed.success)
        self.assertTrue(captured_kwargs[0]["vad_filter"])
        self.assertFalse(captured_kwargs[1]["vad_filter"])


if __name__ == "__main__":
    unittest.main()
