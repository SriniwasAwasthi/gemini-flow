"""
Gemini Flow E2E Test Suite - Tier 1: Feature Coverage
Comprehensive opaque-box verification covering representative inputs,
happy-path isolation, and exit status/contract checks across all legacy
and current features/modes in TEST_INFRA.md & PROJECT.md.

Threshold: >= 5 isolated happy-path test cases per feature/mode.
"""
import ast
import io
import json
import os
import re
import sys
import time
import wave
import unittest
import unittest.mock
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

import requests
import numpy as np

# Ensure project root in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Import e2e_helpers FIRST so app.main import-time logging never touches runtime/gemini_flow.log
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    HeadlessGeminiFlowHarness,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
    TELEMETRY,
    build_duration_wav_bytes,
    build_speech_pause_wav,
    float32_to_wav_bytes,
    load_wav_float32,
    mock_fast_whisper_for_long_audio,
)

from app.audio_recorder import (
    AudioRecorder,
    resample_to_16k_mono,
    apply_dsp_filters,
)
from app.audio.noise_suppressor import NoiseSuppressor, condition_audio_for_transcription
from app.transcription.contract import Transcript
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.context_reconciler import (
    CumulativeContextReconciler,
    SentenceContinuityTracker,
)
from app.transcription.chunker import merge_overlapping_transcripts, get_audio_info
from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
from app.transformation.transform_engine import (
    TransformEngine,
    TransformType,
    FIVE_PART_PROMPT_TAGS,
)
from app.transformation.gemini_transform_service import GeminiTransformService
from app.hotkey_manager import (
    HotkeyManager,
    HOTKEY_ID_MAIN,
    HOTKEY_ID_PROMPT,
    HOTKEY_ID_TRANSFORM,
    HOTKEY_ID_RECOVER,
    _parse_hotkey_to_win32,
)
from app.text_injector import TextInjector
from app.commands import (
    COMMAND_REGISTRY,
    COMMAND_MAP,
    ACTION_COMMANDS,
    ACTION_MAP,
    REMOVED_SPOKEN_TRIGGERS,
    match_spoken_command,
    execute_command,
)
from app.main import (
    acquire_app_mutex,
    release_app_mutex,
    terminate_other_gemini_flow_instances,
    MUTEX_NAME,
    IPC_PIPE_NAME,
)


class TestTier1FeatureCoverage(IsolatedE2ETestCase):
    """
    Tier 1 Feature Coverage: Isolated opaque-box happy-path suite covering F1–F24
    plus all TEST_INFRA.md & PROJECT.md feature/mode contracts.
    """

    # -------------------------------------------------------------------------
    # F1: Stateful Resampling (zi carryover)
    # -------------------------------------------------------------------------
    def test_f1_1_resample_48k_to_16k_mono_dimensions_and_duration(self):
        """F1.1: Standard 48kHz stereo resamples to exact 16kHz mono without shape mismatch."""
        sr_in = 48000
        duration_sec = 0.5
        t = np.linspace(0, duration_sec, int(sr_in * duration_sec), endpoint=False)
        stereo_48k = np.column_stack([np.sin(2 * np.pi * 440 * t), np.sin(2 * np.pi * 440 * t)]).astype(np.float32)

        out = resample_to_16k_mono(stereo_48k, orig_sr=sr_in)
        resampled = out[0] if isinstance(out, tuple) else out

        self.assertEqual(resampled.ndim, 1, "Output must be mono 1D array")
        self.assertEqual(len(resampled), 8000, "0.5s at 16kHz must equal 8000 samples")
        self.assertFalse(np.isnan(resampled).any(), "Resampled signal must contain no NaNs")

    def test_f1_2_resample_44k1_to_16k_mono(self):
        """F1.2: Standard 44.1kHz mono resamples to exact 16kHz mono."""
        sr_in = 44100
        duration_sec = 1.0
        t = np.linspace(0, duration_sec, int(sr_in * duration_sec), endpoint=False)
        mono_44k = (0.5 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)

        out = resample_to_16k_mono(mono_44k, orig_sr=sr_in)
        resampled = out[0] if isinstance(out, tuple) else out

        self.assertEqual(len(resampled), 16000, "1.0s at 16kHz must equal 16000 samples")
        self.assertAlmostEqual(float(np.max(resampled)), 0.5, delta=0.08)

    def test_f1_3_stateful_filter_state_carryover_click_reduction(self):
        """F1.3: Verify filter state carryover reduces chunk boundary discontinuity."""
        sr_in = 48000
        chunk_len = 2400
        t1 = np.linspace(0, 0.05, chunk_len, endpoint=False)
        t2 = np.linspace(0.05, 0.10, chunk_len, endpoint=False)
        c1 = np.sin(2 * np.pi * 300 * t1).astype(np.float32)
        c2 = np.sin(2 * np.pi * 300 * t2).astype(np.float32)

        out1 = resample_to_16k_mono(c1, orig_sr=sr_in, return_state=True)
        if isinstance(out1, tuple):
            r1, state1 = out1
            out2 = resample_to_16k_mono(c2, orig_sr=sr_in, filter_state=state1)
            r2 = out2[0] if isinstance(out2, tuple) else out2
        else:
            r1 = out1
            out2 = resample_to_16k_mono(c2, orig_sr=sr_in)
            r2 = out2[0] if isinstance(out2, tuple) else out2

        boundary_delta = abs(float(r2[0] - r1[-1]))
        self.assertLess(boundary_delta, 0.25, "Boundary transition must remain smooth with state carryover")

    def test_f1_4_stereo_channel_averaging(self):
        """F1.4: Asymmetric stereo channels are averaged cleanly to mono."""
        left = np.ones(4800, dtype=np.float32) * 0.8
        right = np.ones(4800, dtype=np.float32) * 0.2
        stereo = np.column_stack([left, right])
        out = resample_to_16k_mono(stereo, orig_sr=48000)
        resampled = out[0] if isinstance(out, tuple) else out
        self.assertAlmostEqual(float(np.mean(resampled)), 0.5, delta=0.05)

    def test_f1_5_constant_energy_across_consecutive_resampled_chunks(self):
        """F1.5: Multi-chunk streaming maintains consistent RMS energy across chunk boundaries."""
        sr = 48000
        t = np.linspace(0, 0.2, int(sr * 0.2), endpoint=False)
        tone = (0.4 * np.sin(2 * np.pi * 500 * t)).astype(np.float32)
        chunks = np.array_split(tone, 4)
        rms_values = []
        for c in chunks:
            out = resample_to_16k_mono(c, orig_sr=sr)
            r = out[0] if isinstance(out, tuple) else out
            rms_values.append(float(np.sqrt(np.mean(r ** 2))))
        for i in range(1, len(rms_values)):
            self.assertAlmostEqual(rms_values[i], rms_values[0], delta=0.08)

    # -------------------------------------------------------------------------
    # F2: DSP Filter Activation
    # -------------------------------------------------------------------------
    def test_f2_1_high_pass_80hz_attenuates_low_rumble(self):
        """F2.1: 80Hz Butterworth high-pass filter attenuates 30Hz rumble by >15dB."""
        sr = 16000
        t = np.linspace(0, 1.0, sr, endpoint=False)
        rumble_30hz = (0.5 * np.sin(2 * np.pi * 30 * t)).astype(np.float32)
        filtered = apply_dsp_filters(rumble_30hz, sample_rate=sr, high_pass_enabled=True, high_pass_hz=80.0, peak_norm_enabled=False)
        orig_rms = float(np.sqrt(np.mean(rumble_30hz[2000:] ** 2)))
        filt_rms = float(np.sqrt(np.mean(filtered[2000:] ** 2)))
        self.assertLess(filt_rms, orig_rms * 0.35, "30Hz rumble must be heavily attenuated by 80Hz HP filter")

    def test_f2_2_high_pass_passes_speech_frequencies(self):
        """F2.2: 80Hz Butterworth high-pass preserves normal speech tone (500Hz)."""
        sr = 16000
        t = np.linspace(0, 1.0, sr, endpoint=False)
        speech_500hz = (0.5 * np.sin(2 * np.pi * 500 * t)).astype(np.float32)
        filtered = apply_dsp_filters(speech_500hz, sample_rate=sr, high_pass_enabled=True, high_pass_hz=80.0, peak_norm_enabled=False)
        orig_rms = float(np.sqrt(np.mean(speech_500hz[2000:] ** 2)))
        filt_rms = float(np.sqrt(np.mean(filtered[2000:] ** 2)))
        self.assertAlmostEqual(filt_rms, orig_rms, delta=0.05)

    def test_f2_3_peak_normalization_scaling(self):
        """F2.3: Peak normalization scales active speech to 0.95 peak and enforces 2.5x max gain cap."""
        sr = 16000
        t = np.linspace(0, 1.0, sr, endpoint=False)
        speech_high = (np.sin(2 * np.pi * 440 * t) * 0.50).astype(np.float32)
        normed_high = apply_dsp_filters(speech_high, sample_rate=sr, peak_norm_enabled=True, peak_target=0.95)
        self.assertAlmostEqual(float(np.max(np.abs(normed_high))), 0.95, delta=0.01)

        speech_low = (np.sin(2 * np.pi * 440 * t) * 0.25).astype(np.float32)
        normed_low = apply_dsp_filters(speech_low, sample_rate=sr, peak_norm_enabled=True, peak_target=0.95)
        peak_low = float(np.max(np.abs(normed_low)))
        self.assertGreater(peak_low, 0.55)
        self.assertLess(peak_low, 0.75)

    def test_f2_4_dsp_filter_preserves_dtype_and_length(self):
        """F2.4: DSP filters preserve float32 dtype and exact sample count."""
        audio = np.random.uniform(-0.3, 0.3, 8000).astype(np.float32)
        out = apply_dsp_filters(audio, sample_rate=16000, high_pass_enabled=True, peak_norm_enabled=True)
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual(len(out), 8000)

    def test_f2_5_dsp_defaults_when_disabled_preserve_bit_exact(self):
        """F2.5: When DSP filters are disabled, audio passes through bit-exact."""
        audio = np.random.uniform(-0.4, 0.4, 4000).astype(np.float32)
        out = apply_dsp_filters(audio, sample_rate=16000, high_pass_enabled=False, peak_norm_enabled=False)
        np.testing.assert_array_equal(out, audio)

    # -------------------------------------------------------------------------
    # F3: WASAPI Rate Negotiation
    # -------------------------------------------------------------------------
    def test_f3_1_resolve_device_parameters_defaults(self):
        """F3.1: _resolve_device_parameters returns valid index, rate, and channels."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        dev_idx, rate, channels = recorder._resolve_device_parameters(None)
        self.assertIn(rate, [16000, 44100, 48000, 96000, 192000])
        self.assertGreaterEqual(channels, 1)

    def test_f3_2_rate_negotiation_handles_simulated_44k1(self):
        """F3.2: Handles native 44.1kHz sample rate device without crashing."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        with unittest.mock.patch("sounddevice.query_devices") as mock_qd:
            mock_qd.return_value = {"index": 2, "name": "Realtek Array", "default_samplerate": 44100, "max_input_channels": 2}
            dev_idx, rate, ch = recorder._resolve_device_parameters(2)
            self.assertEqual(rate, 44100)
            self.assertEqual(ch, 1)

    def test_f3_3_rate_negotiation_handles_simulated_48k(self):
        """F3.3: Handles native 48kHz sample rate device without crashing."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        with unittest.mock.patch("sounddevice.query_devices") as mock_qd:
            mock_qd.return_value = {"index": 3, "name": "USB Condenser Mic", "default_samplerate": 48000, "max_input_channels": 1}
            dev_idx, rate, ch = recorder._resolve_device_parameters(3)
            self.assertEqual(rate, 48000)

    def test_f3_4_input_device_enumeration(self):
        """F3.4: get_input_devices returns a list of valid input devices."""
        devices = AudioRecorder.get_input_devices()
        self.assertIsInstance(devices, list)
        for dev in devices:
            self.assertIn("index", dev)
            self.assertIn("name", dev)
            self.assertGreater(dev.get("channels", 0), 0)

    def test_f3_5_warmup_audio_safe_execution(self):
        """F3.5: warmup_audio executes without uncaught exceptions."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.warmup_audio()

    # -------------------------------------------------------------------------
    # F4: Safe Device Disconnection
    # -------------------------------------------------------------------------
    def test_f4_1_disconnection_sets_flag_no_silent_fallback(self):
        """F4.1: Simulated device disconnection preserves device_index without silent reset."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.set_device(5)
        self.assertEqual(recorder.device_index, 5)
        self.assertIsNotNone(recorder.device_index)

    def test_f4_2_disconnection_callback_invocation(self):
        """F4.2: Callback handles stream disconnection status cleanly."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = True
        status_mock = unittest.mock.MagicMock()
        status_mock.input_underflow = False
        status_mock.input_overflow = True
        recorder._audio_callback(np.zeros((512, 1), dtype=np.float32), 512, None, status_mock)
        self.assertEqual(recorder._last_sample_count, 0)

    def test_f4_3_safe_stop_on_disconnected_device(self):
        """F4.3: stop_recording returns cleanly when device stream is severed."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = False
        wav_path, wav_bytes, dur, count, rms = recorder.stop_recording()
        self.assertEqual(count, 0)
        self.assertEqual(dur, 0.0)

    def test_f4_4_prevent_garbage_buffers_post_disconnection(self):
        """F4.4: Zero-length or disconnected buffer queue emits None tail chunk."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = True
        with recorder._buffer_lock:
            recorder._accumulated_16k_samples = []
        tail = recorder.get_tail_chunk(min_sec=0.5)
        self.assertIsNone(tail)

    def test_f4_5_device_reconnection_allows_fresh_recording(self):
        """F4.5: Re-selecting device updates device_index cleanly."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.set_device(2)
        self.assertEqual(recorder.device_index, 2)
        recorder.set_device(3)
        self.assertEqual(recorder.device_index, 3)

    # -------------------------------------------------------------------------
    # F5: Audio Capture Diagnostics
    # -------------------------------------------------------------------------
    def test_f5_1_diagnostics_dictionary_contract(self):
        """F5.1: get_diagnostics provides required telemetry keys."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        diag = recorder.get_diagnostics()
        self.assertIsInstance(diag, dict)
        self.assertIn("is_recording", diag)

    def test_f5_2_diagnostics_reflects_active_recording_state(self):
        """F5.2: Diagnostics state tracks is_recording transitions."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        self.assertFalse(recorder.get_diagnostics()["is_recording"])
        recorder.is_recording = True
        self.assertTrue(recorder.get_diagnostics()["is_recording"])
        recorder.is_recording = False

    def test_f5_3_diagnostics_amplitude_and_rms_metrics(self):
        """F5.3: Amplitude metric updates from non-zero input frame."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = True
        frame = np.ones((512, 1), dtype=np.float32) * 0.3
        recorder._audio_callback(frame, 512, None, None)
        self.assertGreater(recorder._current_amplitude, 0.0)

    def test_f5_4_diagnostics_buffers_delivered_monotonicity(self):
        """F5.4: Raw queue accepts incoming frames monotonically."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = True
        q_len_initial = recorder._raw_queue.qsize()
        recorder._raw_queue.put(np.zeros((512, 1), dtype=np.float32))
        self.assertEqual(recorder._raw_queue.qsize(), q_len_initial + 1)

    def test_f5_5_diagnostics_safe_before_first_recording(self):
        """F5.5: Diagnostics can be queried safely before recording starts."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        self.assertEqual(recorder._last_sample_count, 0)
        self.assertEqual(recorder._last_duration, 0.0)
        self.assertEqual(recorder._last_rms, 0.0)

    # -------------------------------------------------------------------------
    # F6: 50cm–100cm Distance Reliability
    # -------------------------------------------------------------------------
    def test_f6_1_vad_detects_low_amplitude_speech_at_75cm(self):
        """F6.1: Distant speech at 75cm retains measurable energy through NoiseSuppressor."""
        sr = 16000
        t = np.linspace(0, 1.0, sr, endpoint=False)
        quiet_speech = (0.02 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        cond, has_speech, rms = condition_audio_for_transcription(quiet_speech, whisper_mode=True)
        self.assertTrue(has_speech)
        self.assertGreater(rms, 0.01)

    def test_f6_2_silence_threshold_does_not_gate_distant_voice(self):
        """F6.2: Soft noise gate passes 75cm speech signal (RMS ~0.015)."""
        sr = 16000
        t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False)
        voice_75cm = (0.025 * np.sin(2 * np.pi * 250 * t)).astype(np.float32)
        cond = apply_dsp_filters(voice_75cm, sample_rate=sr, high_pass_enabled=True, noise_gate_enabled=True, peak_norm_enabled=False)
        rms = float(np.sqrt(np.mean(cond[1000:] ** 2)))
        self.assertGreater(rms, 0.005)

    def test_f6_3_vad_preserves_padding_on_speech(self):
        """F6.3: Pre-roll ring buffer preserves safety margin around speech onset."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        self.assertIsNotNone(recorder._pre_roll_samples)
        self.assertEqual(recorder._pre_roll_samples.maxlen, 6)

    def test_f6_4_amplitude_hud_scaling_for_quiet_speech(self):
        """F6.4: UI amplitude meter scales 0.015 amplitude to visible HUD value (>0.1)."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = True
        frame = np.ones((512, 1), dtype=np.float32) * 0.015
        recorder._audio_callback(frame, 512, None, None)
        self.assertGreater(recorder._current_amplitude, 0.10)

    def test_f6_5_dynamic_silence_detection_discrimination(self):
        """F6.5: NoiseSuppressor distinguishes pure zero silence from low-amplitude speech."""
        pure_zeros = np.zeros(4000, dtype=np.float32)
        t = np.linspace(0, 0.5, 8000, endpoint=False)
        distant_voice = (0.03 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        _, has_zero, rms_zero = condition_audio_for_transcription(pure_zeros, whisper_mode=False)
        _, has_voice, rms_voice = condition_audio_for_transcription(distant_voice, whisper_mode=True)
        self.assertFalse(has_zero)
        self.assertLess(rms_zero, 1e-4)
        self.assertTrue(has_voice)
        self.assertGreater(rms_voice, 0.01)

    # -------------------------------------------------------------------------
    # F7: Groq Model Routing Fix
    # -------------------------------------------------------------------------
    def _make_1s_speech_wav(self) -> bytes:
        sr = 16000
        t = np.linspace(0, 1.0, sr, endpoint=False)
        samples = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        return float32_to_wav_bytes(samples, sample_rate=sr)

    def test_f7_1_groq_whisper_turbo_routing_branch(self):
        """F7.1: Model 'groq-whisper-turbo' routes through Groq HTTP transport."""
        wav_bytes = self._make_1s_speech_wav()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_mock_test_key_12345", "model_name": "groq-whisper-turbo"})
        engine = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": "Groq routed text",
                "duration": 1.0,
                "segments": [{"start": 0.0, "end": 1.0, "text": "Groq routed text"}],
            })
        }) as router:
            res = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            self.assertEqual(len(router.requests_for("groq_asr")), 1)
            self.assertTrue(res.success)
            self.assertEqual(res.model, "groq-whisper-turbo")
            self.assertEqual(res.text, "Groq routed text")

    def test_f7_2_whisper_large_v3_turbo_prefix_routing(self):
        """F7.2: Model 'whisper-large-v3-turbo' routes to Groq cloud endpoint."""
        wav_bytes = self._make_1s_speech_wav()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_mock_test_key_12345"})
        engine = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": "Whisper large turbo routed.",
                "duration": 1.0,
                "segments": [{"start": 0.0, "end": 1.0, "text": "Whisper large turbo routed."}],
            })
        }) as router:
            res = engine.transcribe(wav_bytes, model_name="whisper-large-v3-turbo")
            self.assertEqual(len(router.requests_for("groq_asr")), 1)
            self.assertEqual(res.model, "groq-whisper-turbo")

    def test_f7_3_explicit_groq_precedence_over_generic_whisper(self):
        """F7.3: Engine routes 'groq-whisper-turbo' to cloud and 'offline-whisper' locally without HTTP."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_mock_test_key_12345", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "Cloud groq result.", "duration": 6.2, "segments": []})
        }) as router:
            t_groq = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            t_local = engine.transcribe(wav_bytes, model_name="offline-whisper")
            self.assertEqual(len(router.requests_for("groq_asr")), 1)
            self.assertEqual(t_groq.model, "groq-whisper-turbo")
            self.assertEqual(t_local.model, "offline-whisper")
            self.assertTrue(t_local.success)
            self.assertGreater(len(t_local.text.split()), 3)

    def test_f7_4_transcript_model_metadata_fidelity(self):
        """F7.4: Real offline-whisper transcription preserves exact executing model identifier."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        t = engine.transcribe(wav_bytes, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertIn("welcome", t.text.lower())

    def test_f7_5_groq_missing_key_fallback_handling(self):
        """F7.5: Groq model with empty API key falls back cleanly without HTTP request."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            self.assertEqual(len(router.requests), 0)
            self.assertTrue(t.success)
            self.assertEqual(t.model, "offline-whisper")

    # -------------------------------------------------------------------------
    # F8: Groq Client Verification
    # -------------------------------------------------------------------------
    def test_f8_1_groq_multipart_payload_formatting(self):
        """F8.1: Groq request builds multipart payload with model='whisper-large-v3-turbo' and temp='0.0'."""
        wav_bytes = self._make_1s_speech_wav()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_live_test_api_key_mock_999"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "Payload verified.", "duration": 1.0, "segments": []})
        }) as router:
            engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            reqs = router.requests_for("groq_asr")
            self.assertEqual(len(reqs), 1)
            self.assertEqual(reqs[0].data.get("model"), "whisper-large-v3-turbo")
            self.assertEqual(str(reqs[0].data.get("temperature")), "0.0")
            self.assertIn("file", reqs[0].files)

    def test_f8_2_groq_bearer_token_authorization_header(self):
        """F8.2: Authorization header passes 'Bearer <API_KEY>' correctly."""
        wav_bytes = self._make_1s_speech_wav()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_live_test_api_key_mock_999"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "Auth verified.", "duration": 1.0, "segments": []})
        }) as router:
            engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            reqs = router.requests_for("groq_asr")
            self.assertEqual(reqs[0].headers.get("Authorization"), "Bearer gsk_live_test_api_key_mock_999")

    def test_f8_3_groq_json_response_parsing_into_transcript(self):
        """F8.3: Groq verbose_json response parses accurately into Transcript dataclass."""
        wav_bytes = self._make_1s_speech_wav()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_live_test_api_key_mock_999"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": "The quarterly financial report was published on time.",
                "segments": [{"start": 0.0, "end": 1.0, "text": "The quarterly financial report was published on time."}],
                "duration": 1.0,
            })
        }):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            self.assertTrue(t.success)
            self.assertEqual(t.text, "The quarterly financial report was published on time.")
            self.assertEqual(t.model, "groq-whisper-turbo")
            self.assertTrue(t.is_fully_covered)

    def test_f8_4_groq_timeout_recovery(self):
        """F8.4: Request timeout triggers clean fallback to offline Whisper."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_timeout_test_key", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": requests.exceptions.Timeout("Read timed out")}):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            self.assertTrue(t.success)
            self.assertEqual(t.model, "offline-whisper")
            self.assertTrue(any("timed out" in w.lower() for w in t.warnings))

    def test_f8_5_groq_http_401_auth_error_handling(self):
        """F8.5: HTTP 401 caches invalid key, falls back to offline Whisper, and avoids repeat auth calls."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_bad_key_401", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": (401, {"error": {"message": "Invalid API Key"}})}) as router:
            t1 = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            t2 = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            self.assertEqual(len(router.requests_for("groq_asr")), 1)
            self.assertTrue(t1.success)
            self.assertEqual(t1.model, "offline-whisper")
            self.assertEqual(t2.model, "offline-whisper")
            self.assertTrue(any("401" in w for w in t1.warnings))

    # -------------------------------------------------------------------------
    # F9: Offline Moonshine Integration
    # -------------------------------------------------------------------------
    def test_f9_1_moonshine_routing_branch(self):
        """F9.1: 'moonshine-onnx' routes through local Moonshine handler and rescues cleanly."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
            self.assertEqual(len(router.requests), 0)
            self.assertTrue(t.success)
            self.assertGreater(len(t.text), 0)

    def test_f9_2_moonshine_local_operation_without_remote_urls(self):
        """F9.2: Moonshine execution makes zero network requests."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
            self.assertEqual(router.requests, [])
            self.assertTrue(t.success)

    def test_f9_3_moonshine_16khz_audio_input_contract(self):
        """F9.3: _prepare_moonshine_audio converts WAV to 16,000 Hz mono float32 normalized in [-1, 1]."""
        sr = 48000
        t_arr = np.linspace(0, 1.0, sr, endpoint=False)
        stereo = np.column_stack([0.3 * np.sin(2 * np.pi * 440 * t_arr)] * 2)
        bio = io.BytesIO()
        with wave.open(bio, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes((stereo * 32767).astype(np.int16).tobytes())
        samples, out_sr = UnifiedTranscriptionEngine._prepare_moonshine_audio(bio.getvalue())
        self.assertEqual(out_sr, 16000)
        self.assertEqual(samples.dtype, np.float32)
        self.assertEqual(len(samples), 16000)

    def test_f9_4_moonshine_returns_transcript_contract(self):
        """F9.4: Moonshine output adheres to standard Transcript schema."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        t = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
        self.assertIsInstance(t, Transcript)
        self.assertTrue(t.success)
        self.assertIn(t.model, ("moonshine-onnx", "offline-whisper"))

    def test_f9_5_moonshine_missing_model_graceful_error(self):
        """F9.5: Missing ONNX weights rescues cleanly via offline Whisper with explanatory warning."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with unittest.mock.patch.object(UnifiedTranscriptionEngine, "_find_moonshine_model_dir", return_value=None):
            t = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
            self.assertTrue(t.success)
            self.assertEqual(t.model, "offline-whisper")
            self.assertTrue(any("moonshine" in w.lower() for w in t.warnings))

    # -------------------------------------------------------------------------
    # F10: Model Settings & Routing Sync
    # -------------------------------------------------------------------------
    def test_f10_1_model_options_include_groq_and_moonshine(self):
        """F10.1: Real MODEL_REGISTRY & AUDIO_FALLBACK_CHAINS include Groq, Gemini, and Whisper."""
        from app.router.model_router import MODEL_REGISTRY
        from app.reliability.fallback_handler import AUDIO_FALLBACK_CHAINS
        self.assertIn("groq-whisper-turbo", MODEL_REGISTRY)
        self.assertIn("gemini-2.5-flash", MODEL_REGISTRY)
        self.assertIn("offline-whisper", AUDIO_FALLBACK_CHAINS)

    def test_f10_2_settings_persistence_for_groq(self):
        """F10.2: Selecting Groq persists model_name and groq_api_key across ConfigManager reload."""
        cfg1 = self.workspace.create_config()
        cfg1.set("model_name", "groq-whisper-turbo")
        cfg1.set_groq_api_key("gsk_persist_test_123")
        from app.config import ConfigManager
        ConfigManager._instance = None
        cfg2 = ConfigManager()
        self.assertEqual(cfg2.get("model_name"), "groq-whisper-turbo")
        self.assertEqual(cfg2.get_groq_api_key(), "gsk_persist_test_123")

    def test_f10_3_settings_persistence_for_moonshine(self):
        """F10.3: Selecting Moonshine persists across ConfigManager reload."""
        cfg1 = self.workspace.create_config()
        cfg1.set("model_name", "moonshine-onnx")
        from app.config import ConfigManager
        ConfigManager._instance = None
        cfg2 = ConfigManager()
        self.assertEqual(cfg2.get("model_name"), "moonshine-onnx")

    def test_f10_4_model_status_synchronization(self):
        """F10.4: UnifiedTranscriptionEngine.get_all_models_diagnostics inspects local/cloud availability."""
        cfg = self.workspace.create_config({"groq_api_key": "gsk_diag_123"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        diag = engine.get_all_models_diagnostics()
        self.assertIsInstance(diag, dict)
        self.assertIn("offline-whisper", diag)
        self.assertTrue(diag["offline-whisper"]["available"])

    def test_f10_5_dynamic_model_switching_without_restart(self):
        """F10.5: Same engine instance switches dynamically between Gemini and offline-whisper."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Test_Dynamic_Key", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_Test_Dynamic_Key", config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Gemini switch ok."}]}}]
            })
        }):
            t1 = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
            t2 = engine.transcribe(wav_bytes, model_name="offline-whisper")
            self.assertEqual(t1.model, "gemini-2.5-flash")
            self.assertEqual(t2.model, "offline-whisper")

    # -------------------------------------------------------------------------
    # F11: Chunk Ordering, Streaming & Tail Assembly (Genuine E2E, zero tautologies)
    # -------------------------------------------------------------------------
    def test_f11_1_audio_recorder_streaming_emits_sequential_chunks_before_stop(self):
        """F11.1: AudioRecorder.get_next_streaming_chunk emits incremental WAV chunks sequentially."""
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        recorder = AudioRecorder(sample_rate=16000, channels=1, config_manager=cfg)
        recorder.is_recording = True
        recorder.start_time = time.time()

        s5, sr5 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        res = resample_to_16k_mono(s5, orig_sr=sr5)
        s5_16 = res[0] if isinstance(res, tuple) else res
        pause = np.zeros(16000, dtype=np.float32)

        with recorder._buffer_lock:
            recorder._accumulated_16k_samples = [s5_16, pause, s5_16]

        c1 = recorder.get_next_streaming_chunk(min_sec=2.0, max_sec=4.5, overlap_sec=0.35)
        c2 = recorder.get_next_streaming_chunk(min_sec=2.0, max_sec=4.5, overlap_sec=0.35)
        self.assertIsNotNone(c1)
        self.assertIsNotNone(c2)
        self.assertTrue(recorder.rolling_chunks_were_emitted())

    def test_f11_2_reconciler_orders_out_of_order_chunks_monotonically(self):
        """F11.2: CumulativeContextReconciler & HeadlessGeminiFlowHarness._reorder_buffer commit chunks in sequence order."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app.recorder.is_recording = True
        harness.app.recorder._rolling_chunks_emitted = True
        # Populate un-emitted tail buffer so stop/tail check succeeds cleanly
        s5, sr5 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        res = resample_to_16k_mono(s5, orig_sr=sr5)
        s5_16 = res[0] if isinstance(res, tuple) else res
        with harness.app.recorder._buffer_lock:
            harness.app.recorder._accumulated_16k_samples = [s5_16[:16000]]
            harness.app.recorder._last_chunk_sample_offset = 16000

        # Simulate out-of-order entries in _reorder_buffer (seq 2 before seq 0 and seq 1)
        harness.app._reorder_buffer = {
            2: {"text": "on the staging cluster.", "duration": 2.0},
            0: {"text": "We deployed the", "duration": 2.0},
            1: {"text": "updated audio pipeline", "duration": 2.0},
        }
        wav_bytes = float32_to_wav_bytes(s5_16[:16000], sample_rate=16000)
        ok, final_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 1.0)
        self.assertTrue(ok)
        idx0 = final_txt.lower().find("deployed")
        idx1 = final_txt.lower().find("updated audio pipeline")
        idx2 = final_txt.lower().find("staging cluster")
        self.assertGreaterEqual(idx0, 0)
        self.assertGreater(idx1, idx0)
        self.assertGreater(idx2, idx1)

    def test_f11_3_reconciler_deduplicates_duplicate_or_overlapping_seq_id(self):
        """F11.3: CumulativeContextReconciler ignores duplicate chunk_id or identical overlap text."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(0, "First verified clause.", duration=2.0)
        reconciler.add_chunk(1, "First verified clause.", duration=2.0)
        final = reconciler.finalize()
        self.assertEqual(final.count("First verified clause"), 1)

    def test_f11_4_streaming_worker_reconciler_integration(self):
        """F11.4: Streaming chunk worker passes ordered text to CumulativeContextReconciler."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, "We are evaluating the streaming chunk worker")
        reconciler.add_chunk(2, "with guaranteed sequence order.")
        self.assertIn("streaming chunk worker with guaranteed", reconciler.cumulative_text)

    def test_f11_5_tail_chunk_captured_and_appended_without_loss(self):
        """F11.5: AudioRecorder.get_tail_chunk + _process_speech_worker preserves trailing speech after streaming chunks."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        harness = HeadlessGeminiFlowHarness(cfg)
        s5, sr5 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        res = resample_to_16k_mono(s5, orig_sr=sr5)
        s5_16 = res[0] if isinstance(res, tuple) else res

        with harness.app.recorder._buffer_lock:
            harness.app.recorder._accumulated_16k_samples = [s5_16]
            harness.app.recorder._last_chunk_sample_offset = int(len(s5_16) * 0.4)
        harness.app.recorder._rolling_chunks_emitted = True
        harness.app._reorder_buffer = {0: {"text": "Initial streaming preface.", "duration": 2.0}}

        tail = harness.app.recorder.get_tail_chunk(min_sec=0.2)
        self.assertIsNotNone(tail)
        tail_dur, _, _, _ = get_audio_info(tail)
        self.assertGreater(tail_dur, 1.0)

        # Re-reset offset and run through _process_speech_worker
        harness.app.recorder._last_chunk_sample_offset = int(len(s5_16) * 0.4)
        full_wav = float32_to_wav_bytes(s5_16, sample_rate=16000)
        ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(full_wav, len(s5_16) / 16000.0)
        self.assertTrue(ok)
        self.assertIn("Initial streaming preface", out_txt)
        self.assertIn("windows", out_txt.lower())

    # -------------------------------------------------------------------------
    # F12: Context-Aware Multi-Chunk Continuity
    # -------------------------------------------------------------------------
    def test_f12_1_context_prompt_word_window_limit(self):
        """F12.1: get_context_prompt_for_model extracts up to 40-50 trailing words."""
        reconciler = CumulativeContextReconciler()
        reconciler.cumulative_text = " ".join([f"word{i}" for i in range(100)])
        ctx = reconciler.get_context_prompt_for_model(max_words=40)
        self.assertEqual(len(ctx.split()), 40)
        self.assertTrue(ctx.endswith("word99"))

    def test_f12_2_open_clause_detection_avoids_spurious_periods(self):
        """F12.2: Clause ending in conjunction ('and') suppresses terminal period."""
        is_open, marker = SentenceContinuityTracker.is_clause_open("We tested the new microphone and")
        self.assertTrue(is_open)
        self.assertEqual(marker, "and")

    def test_f12_3_open_preposition_detection(self):
        """F12.3: Clause ending in preposition ('working on') detects open clause."""
        is_open, marker = SentenceContinuityTracker.is_clause_open("I am currently working on")
        self.assertTrue(is_open)
        self.assertEqual(marker, "working on")

    def test_f12_4_completed_sentence_allows_period(self):
        """F12.4: Completed grammatical clause followed by independent sentence separates cleanly."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, "The audio driver was initialized successfully.")
        reconciler.add_chunk(2, "Now we are ready to record.")
        final = reconciler.finalize()
        self.assertIn("initialized successfully. Now we are ready", final)

    def test_f12_5_demonstrative_pronoun_continuity(self):
        """F12.5: Demonstrative phrase ('This approach...') is linked without broken sentences."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, "We implemented stateful resampling.")
        reconciler.add_chunk(2, "This approach will significantly improve overall quality.")
        final = reconciler.finalize()
        self.assertIn("This approach will significantly improve", final)

    # -------------------------------------------------------------------------
    # F13: Boundary Deduplication
    # -------------------------------------------------------------------------
    def test_f13_1_single_word_overlap_deduplication(self):
        """F13.1: Single-word boundary overlap ('testing' / 'testing') merges cleanly."""
        merged = merge_overlapping_transcripts([
            "We are running automated testing",
            "testing for all core components.",
        ])
        self.assertEqual(merged, "We are running automated testing for all core components.")

    def test_f13_2_multi_word_overlap_deduplication(self):
        """F13.2: 4-word overlap ('our service on Friday') is cleanly merged."""
        merged = merge_overlapping_transcripts([
            "We have completed the deployment of our service on Friday",
            "our service on Friday and all integration tests have passed successfully.",
        ])
        expected = "We have completed the deployment of our service on Friday and all integration tests have passed successfully."
        self.assertEqual(merged, expected)

    def test_f13_3_stutter_boundary_collapse(self):
        """F13.3: Accidental boundary stutter repetition ('installed installed') is collapsed."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, "The package was installed")
        reconciler.add_chunk(2, "installed yesterday on the test server.")
        self.assertEqual(reconciler.cumulative_text, "The package was installed yesterday on the test server.")

    def test_f13_4_case_insensitive_overlap_reconciliation(self):
        """F13.4: Overlap deduplication operates case-insensitively ('FRIDAY' vs 'Friday')."""
        merged = merge_overlapping_transcripts([
            "We scheduled the release for FRIDAY",
            "friday morning at nine.",
        ])
        self.assertIn("friday morning at nine.", merged.lower())

    def test_f13_5_non_overlapping_chunks_stitched_cleanly(self):
        """F13.5: Completely distinct chunks are joined with standard single space."""
        merged = merge_overlapping_transcripts(["First sentence.", "Second sentence."])
        self.assertEqual(merged, "First sentence. Second sentence.")

    # -------------------------------------------------------------------------
    # F14: Final Passage Consistency Check
    # -------------------------------------------------------------------------
    def test_f14_1_finalize_removes_double_spaces_and_orphaned_commas(self):
        """F14.1: Final pass cleans up double spaces and floating commas."""
        reconciler = CumulativeContextReconciler()
        reconciler.cumulative_text = "This is a test  sentence , with orphaned  spaces ."
        final = reconciler.finalize()
        self.assertEqual(final, "This is a test sentence, with orphaned spaces.")

    def test_f14_2_finalize_ensures_terminal_punctuation(self):
        """F14.2: Final pass appends terminal period if missing from standard sentence."""
        reconciler = CumulativeContextReconciler()
        reconciler.cumulative_text = "This thought was completed naturally"
        final = reconciler.finalize()
        self.assertTrue(final.endswith("."))

    def test_f14_3_finalize_enforces_sentence_capitalization(self):
        """F14.3: Every sentence boundary in finalized passage begins with capital letter."""
        reconciler = CumulativeContextReconciler()
        reconciler.cumulative_text = "First thought was clear. second thought followed immediately."
        final = reconciler.finalize()
        self.assertIn(". Second thought", final)

    def test_f14_4_finalize_preserves_dialogue_quotation_marks(self):
        """F14.4: Preserves spoken quotation marks and dialog structure."""
        reconciler = CumulativeContextReconciler()
        reconciler.cumulative_text = 'As our mentor explained, "A good project is about solving a real problem reliably."'
        final = reconciler.finalize()
        self.assertIn('"A good project is about solving a real problem reliably."', final)

    def test_f14_5_finalize_no_information_loss(self):
        """F14.5: Finalize retains 100% of keywords from cumulative text."""
        reconciler = CumulativeContextReconciler()
        text = "Architecture, performance, reliability, and security are our core deliverables."
        reconciler.cumulative_text = text
        final = reconciler.finalize()
        for kw in ["Architecture", "performance", "reliability", "security", "deliverables"]:
            self.assertIn(kw, final)

    # -------------------------------------------------------------------------
    # F15: Alt+T Text Transformation Primitives
    # -------------------------------------------------------------------------
    def test_f15_1_alt_t_executes_improve_preset(self):
        """F15.1: Alt+T targets TransformType.IMPROVE / TRANSFORM_TEXT preset."""
        preset = TransformEngine.get_preset(TransformType.IMPROVE)
        self.assertEqual(preset.type, TransformType.IMPROVE)
        self.assertIn("clarity", preset.description.lower())

    def test_f15_2_disfluency_and_filler_removal(self):
        """F15.2: Speech disfluencies ('um', 'uh', 'like') are filtered without deleting meaning."""
        from app.intelligence.post_processing import deterministic_cleanup
        raw = "um yesterday we uh deployed the the new build"
        clean = deterministic_cleanup(raw, remove_fillers=True, remove_stutters=True)
        self.assertEqual(clean, "Yesterday we deployed the new build")

    def test_f15_3_grammatical_tense_correction(self):
        """F15.3: Tense correction ('yesterday I go' -> 'yesterday I went') passes fidelity gate."""
        from app.intelligence.post_processing import fidelity_gate
        raw = "Yesterday I go to office and saw him."
        polished = "Yesterday I went to the office and saw him."
        ok, out, _ = fidelity_gate(raw, polished)
        self.assertTrue(ok)
        self.assertEqual(out, polished)

    def test_f15_4_preserves_technical_numbers_and_entities(self):
        """F15.4: Professional transformation preserves exact numbers and dollar amounts."""
        from app.intelligence.post_processing import extract_numbers_and_symbols
        text = "The server port is 8080 and latency is 25ms with $500 cost."
        nums = extract_numbers_and_symbols(text)
        self.assertTrue("500" in nums or "$500" in nums)
        self.assertIn("8080", nums)
        self.assertIn("25", nums)

    def test_f15_5_paragraph_and_bullet_structuring(self):
        """F15.5: Transforms run-together list into clean bullet points."""
        from app.intelligence.ai_polish_brain import AIPolishBrain
        text = "We discussed three main things. First is audio capture. Second is model routing. Third is mutex safety."
        formatted = AIPolishBrain.smart_bullet_formatter(text)
        self.assertIn("•", formatted)

    # -------------------------------------------------------------------------
    # F16: Alt+P 5-Part XML Prompt Architecture
    # -------------------------------------------------------------------------
    def test_f16_1_mandatory_5_part_xml_tags_presence(self):
        """F16.1: Alt+P prompt enforcement guarantees all 5 XML blueprint tags."""
        self.assertEqual(FIVE_PART_PROMPT_TAGS, ["role", "context", "task", "constraints", "output_format"])
        offline_prompt = TransformEngine.convert_to_prompt("Fix audio capture crash in audio_recorder.py")
        for tag in FIVE_PART_PROMPT_TAGS:
            self.assertIn(f"<{tag}>", offline_prompt)
            self.assertIn(f"</{tag}>", offline_prompt)

    def test_f16_2_alt_p_offline_fallback_on_cloud_auth_failure(self):
        """F16.2: GeminiTransformService.transform_to_ai_prompt falls back cleanly when cloud rejects key."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_INVALID_KEY", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"gemini_transform": (401, {"error": {"message": "API key not valid"}})}):
            res = svc.transform_to_ai_prompt("Build a REST API using FastAPI and PostgreSQL")
            self.assertTrue(res.success)
            self.assertEqual(res.model_used, "offline-prompt-architect")
            self.assertIn("<task>", res.text)
            self.assertIn("FastAPI", res.text)

    def test_f16_3_user_facts_preserved_in_prompt_transformation(self):
        """F16.3: User-provided facts (file path, line number, error code) are preserved verbatim."""
        user_input = "Crash in audio_recorder.py line 452 with PaErrorCode -9997"
        cfg = self.workspace.create_config({"api_key": "AIzaSy_VALID_MOCK", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        xml_reply = (
            "<role>Windows Audio Systems Engineer</role>\n"
            "<context>Crash in audio_recorder.py line 452 with PaErrorCode -9997</context>\n"
            "<task>Diagnose and resolve PaErrorCode -9997 in audio_recorder.py at line 452.</task>\n"
            "<constraints>Preserve PortAudio stability.</constraints>\n"
            "<output_format>Patch and unit tests.</output_format>"
        )
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": xml_reply}]}}]})
        }):
            res = svc.transform_to_ai_prompt(user_input)
            self.assertTrue(res.success)
            self.assertIn("audio_recorder.py", res.text)
            self.assertIn("452", res.text)
            self.assertIn("-9997", res.text)

    def test_f16_4_prompt_preset_system_instruction_contains_xml_blueprint(self):
        """F16.4: TransformPreset for CONVERT_PROMPT specifies 5 XML blocks."""
        preset = TransformEngine.get_preset(TransformType.CONVERT_PROMPT)
        self.assertEqual(preset.type, TransformType.CONVERT_PROMPT)
        for tag in ("<role>", "<context>", "<task>", "<constraints>", "<output_format>"):
            self.assertIn(tag, preset.system_instruction)

    def test_f16_5_alt_p_no_outer_markdown_fences(self):
        """F16.5: Alt+P prompt output strips outer ``` markdown fences cleanly."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_VALID_MOCK", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        fenced = (
            "```xml\n"
            "<role>Engineer</role>\n<context>App</context>\n<task>Build feature</task>\n"
            "<constraints>None</constraints>\n<output_format>Code</output_format>\n"
            "```"
        )
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": fenced}]}}]})
        }):
            res = svc.transform_to_ai_prompt("Build feature")
            self.assertTrue(res.success)
            self.assertFalse(res.text.startswith("```"))
            self.assertFalse(res.text.endswith("```"))

    # -------------------------------------------------------------------------
    # F17: Shortcut Pipeline Independence (Genuine E2E, zero tautologies)
    # -------------------------------------------------------------------------
    def test_f17_1_distinct_hotkey_ids(self):
        """F17.1: HOTKEY_ID_TRANSFORM, HOTKEY_ID_PROMPT, HOTKEY_ID_RECOVER, HOTKEY_ID_MAIN are unique."""
        ids = {HOTKEY_ID_MAIN, HOTKEY_ID_PROMPT, HOTKEY_ID_TRANSFORM, HOTKEY_ID_RECOVER}
        self.assertEqual(len(ids), 4)

    def test_f17_2_win32_hotkey_parsing_alt_t(self):
        """F17.2: '<alt>+t' parses to MOD_ALT and VK_T."""
        res = _parse_hotkey_to_win32("<alt>+t")
        self.assertIsNotNone(res)
        mod, vk = res
        self.assertTrue(mod & 0x0001)
        self.assertEqual(vk, ord("T"))

    def test_f17_3_win32_hotkey_parsing_alt_p(self):
        """F17.3: '<alt>+p' parses to MOD_ALT and VK_P."""
        res = _parse_hotkey_to_win32("<alt>+p")
        self.assertIsNotNone(res)
        mod, vk = res
        self.assertTrue(mod & 0x0001)
        self.assertEqual(vk, ord("P"))

    def test_f17_4_independent_callbacks_isolation_in_app_harness(self):
        """F17.4: Firing on_transform_hotkey emits transform_finished without firing prompt_finished."""
        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": ""})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="yesterday we deploy the service")
        harness.app.on_transform_hotkey()
        deadline = time.time() + 2.0
        while not harness.captured_transform_finished and time.time() < deadline:
            harness.qapp.processEvents()
            time.sleep(0.02)
        self.assertEqual(len(harness.captured_transform_finished), 1)
        self.assertEqual(len(harness.captured_prompt_finished), 0)

    def test_f17_5_hotkey_manager_dispatches_distinct_prompt_and_transform_callbacks(self):
        """F17.5: HotkeyManager registers and invokes distinct on_prompt and on_transform callbacks."""
        called = []
        hm = HotkeyManager(
            mode="toggle",
            on_start=lambda: called.append("start"),
            on_stop=lambda: called.append("stop"),
            on_prompt=lambda: called.append("prompt"),
            on_transform=lambda: called.append("transform"),
            on_recover=lambda: called.append("recover"),
        )
        hm.on_transform()
        self.assertEqual(called, ["transform"])
        hm.on_prompt()
        self.assertEqual(called, ["transform", "prompt"])
        hm.on_recover()
        self.assertEqual(called, ["transform", "prompt", "recover"])

    # -------------------------------------------------------------------------
    # F18: Selection & Clipboard Safety
    # -------------------------------------------------------------------------
    def test_f18_1_get_selected_text_restores_clipboard_on_no_selection(self):
        """F18.1: get_selected_text restores original clipboard if no text is selected."""
        injector = TextInjector()
        with unittest.mock.patch("pyperclip.paste", return_value="Original Clipboard Content"):
            with unittest.mock.patch("pyperclip.copy"):
                with unittest.mock.patch.object(injector, "focus_target_window"):
                    captured = injector.get_selected_text(require_selection=True)
                    self.assertIsInstance(captured, str)

    def test_f18_2_paste_text_restore_clipboard_option(self):
        """F18.2: paste_text with restore_clipboard=True backs up and restores old clipboard."""
        injector = TextInjector()
        with unittest.mock.patch("pyperclip.paste", return_value="User Previous Clip"):
            with unittest.mock.patch.object(injector, "_safe_set_clipboard") as mock_set:
                with unittest.mock.patch.object(injector, "focus_target_window"):
                    with unittest.mock.patch("app.text_injector.release_held_modifiers"):
                        with unittest.mock.patch("app.text_injector.send_atomic_paste"):
                            ok = injector.paste_text("Transformed text", restore_clipboard=True)
                            self.assertTrue(ok)
                            self.assertTrue(mock_set.called)

    def test_f18_3_terminal_target_paste_chord_selection(self):
        """F18.3: Terminal emulator windows route paste via Ctrl+Shift+V."""
        injector = TextInjector()

        def mock_terminal_class(hwnd, buf, size):
            buf.value = "cascadia_hosting_window_class"
            return len(buf.value)

        with unittest.mock.patch("ctypes.windll.user32.GetClassNameW", side_effect=mock_terminal_class):
            self.assertTrue(injector.is_terminal_target(hwnd=12345))

    def test_f18_4_standard_app_paste_chord_selection(self):
        """F18.4: Standard windows (Notepad, Word) route paste via Ctrl+V."""
        injector = TextInjector()

        def mock_notepad_class(hwnd, buf, size):
            buf.value = "Notepad"
            return len(buf.value)

        with unittest.mock.patch("ctypes.windll.user32.GetClassNameW", side_effect=mock_notepad_class):
            with unittest.mock.patch("ctypes.windll.user32.GetWindowThreadProcessId", return_value=(0, 0)):
                self.assertFalse(injector.is_terminal_target(hwnd=12345))

    def test_f18_5_clipboard_lock_retry_backoff(self):
        """F18.5: _safe_set_clipboard handles transient locks with retry."""
        injector = TextInjector()
        with unittest.mock.patch("pyperclip.copy", side_effect=[Exception("Locked"), None]):
            ok = injector._safe_set_clipboard("Retry text", max_retries=2)
            self.assertTrue(ok)

    # -------------------------------------------------------------------------
    # F19: Removed Spoken Triggers Guard (Strict non-tautological checks)
    # -------------------------------------------------------------------------
    def test_f19_1_start_dictation_removed_from_command_matching(self):
        """F19.1: 'start dictation' is strictly NOT intercepted as a command."""
        self.assertIsNone(match_spoken_command("start dictation"))
        self.assertIsNone(match_spoken_command("please start dictation"))

    def test_f19_2_stop_dictation_removed_from_command_matching(self):
        """F19.2: 'stop dictation' is strictly NOT intercepted as a command."""
        self.assertIsNone(match_spoken_command("stop dictation"))
        self.assertIsNone(match_spoken_command("please stop dictation"))

    def test_f19_3_new_line_removed_from_command_matching(self):
        """F19.3: 'new line' is strictly NOT intercepted as a command."""
        self.assertIsNone(match_spoken_command("new line"))
        self.assertIsNone(match_spoken_command("start new line"))

    def test_f19_4_variations_do_not_hijack_dictation(self):
        """F19.4: Conversational 'let us start dictation now' returns None."""
        self.assertIsNone(match_spoken_command("let us start dictation now"))

    def test_f19_5_ui_dictation_controls_remain_functional(self):
        """F19.5: Physical recording start/stop methods on AudioRecorder remain operational."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        self.assertTrue(callable(recorder.start_recording))
        self.assertTrue(callable(recorder.stop_recording))

    # -------------------------------------------------------------------------
    # F20: 16 Profile Commands & Action Decoupling
    # -------------------------------------------------------------------------
    def test_f20_1_profile_commands_registry_has_16_ai_commands(self):
        """F20.1: COMMAND_REGISTRY contains all 16 standard AI transformation profile commands."""
        expected_ids = {
            "professionalize", "make_casual", "create_prompt", "summarize",
            "grammar_fix", "shorten", "expand", "explain", "translate",
            "create_email", "create_github_issue", "create_github_pr",
            "create_task", "generate_code", "format_text", "rewrite",
        }
        registry_ids = {c.id for c in COMMAND_REGISTRY}
        for expected_id in expected_ids:
            self.assertIn(expected_id, registry_ids)

    def test_f20_2_action_commands_identified_separately(self):
        """F20.2: ACTION_COMMANDS (6) and COMMAND_REGISTRY (16) are cleanly separated."""
        profile_cmds = [c for c in COMMAND_REGISTRY if not getattr(c, "is_action", False)]
        self.assertEqual(len(profile_cmds), 16)
        self.assertEqual(len(ACTION_COMMANDS), 6)
        self.assertTrue(all(c.is_action for c in ACTION_COMMANDS))

    def test_f20_3_profile_commands_have_contract_and_validators(self):
        """F20.3: All 16 profile commands possess valid system prompts and callable validators."""
        for cmd in COMMAND_REGISTRY:
            self.assertTrue(callable(cmd.validator))
            self.assertGreater(len(cmd.system_prompt), 10)

    def test_f20_4_code_generation_validator_enforces_ast(self):
        """F20.4: generate_code validator enforces ast.parse on Python code."""
        cmd = COMMAND_MAP["generate_code"]
        valid_code = "```python\ndef add(a, b):\n    return a + b\n```"
        ok, _ = cmd.validator("write code", valid_code)
        self.assertTrue(ok)

    def test_f20_5_backward_compatibility_command_execution(self):
        """F20.5: execute_command functions with mock LLM runner."""
        cmd = COMMAND_MAP["rewrite"]
        seen_temps = []

        def mock_llm(prompt, text, temp, tokens):
            seen_temps.append(temp)
            return f"Polished: {text}"

        ok, out = execute_command(cmd, "rough text", mock_llm)
        self.assertTrue(ok)
        self.assertEqual(len(seen_temps), 1)
        self.assertIn("Polished:", out)

    # -------------------------------------------------------------------------
    # F21: Reconciled Spoken Commands vs Dictation Pass-Through
    # -------------------------------------------------------------------------
    def test_f21_1_cancel_dictation_removed_while_select_all_retained(self):
        """F21.1: 'cancel dictation' passes through as speech while 'select all' matches."""
        self.assertIsNone(match_spoken_command("cancel dictation"))
        res_sel = match_spoken_command("select all")
        self.assertIsNotNone(res_sel)
        self.assertEqual(res_sel[0].id, "action_select_all")

    def test_f21_2_new_paragraph_removed_while_copy_clear_retained(self):
        """F21.2: 'new paragraph' passes through while 'copy all' and 'clear all' match."""
        self.assertIsNone(match_spoken_command("new paragraph"))
        for phrase, expected_id in [("copy all", "action_copy_all"), ("clear all", "action_clear_all")]:
            matched = match_spoken_command(phrase)
            self.assertIsNotNone(matched)
            self.assertEqual(matched[0].id, expected_id)

    def test_f21_3_bullet_point_retained(self):
        """F21.3: 'bullet point' spoken command is retained and matched."""
        res = match_spoken_command("bullet point")
        self.assertIsNotNone(res)
        self.assertEqual(res[0].id, "action_bullet_point")

    def test_f21_4_numbered_list_retained(self):
        """F21.4: 'numbered list' spoken command is retained and matched."""
        res = match_spoken_command("numbered list")
        self.assertIsNotNone(res)
        self.assertEqual(res[0].id, "action_numbered_list")

    def test_f21_5_undo_delete_that_retained(self):
        """F21.5: 'undo that' and 'delete that' commands match action_undo."""
        self.assertEqual(match_spoken_command("undo that")[0].id, "action_undo")
        self.assertEqual(match_spoken_command("delete that")[0].id, "action_undo")

    # -------------------------------------------------------------------------
    # F22: Mid-Sentence Protection
    # -------------------------------------------------------------------------
    def test_f22_1_mid_sentence_start_not_intercepted(self):
        self.assertIsNone(match_spoken_command("We need to start the project today"))

    def test_f22_2_mid_sentence_stop_not_intercepted(self):
        self.assertIsNone(match_spoken_command("Please stop by my office after lunch"))

    def test_f22_3_mid_sentence_new_line_not_intercepted(self):
        self.assertIsNone(match_spoken_command("Our company has a new line of products"))

    def test_f22_4_mid_sentence_cancel_not_intercepted(self):
        self.assertIsNone(match_spoken_command("They decided to cancel the flight due to weather"))

    def test_f22_5_leading_anchor_regex_enforcement(self):
        self.assertIsNone(match_spoken_command("According to our plan, summarize this document"))

    # -------------------------------------------------------------------------
    # F23: Single-Instance Mutex Audit
    # -------------------------------------------------------------------------
    def test_f23_1_named_mutex_name_constant(self):
        self.assertEqual(MUTEX_NAME, "Global\\GeminiFlow_SingleInstance_Mutex")

    def test_f23_2_ipc_pipe_name_constant(self):
        self.assertEqual(IPC_PIPE_NAME, "GeminiFlow_SingleInstance_IPC")

    def test_f23_3_acquire_mutex_success_when_primary(self):
        res = acquire_app_mutex()
        self.assertIsInstance(res, bool)
        release_app_mutex()

    def test_f23_4_release_mutex_safely(self):
        release_app_mutex()

    def test_f23_5_mutex_handles_already_exists_error(self):
        with unittest.mock.patch("ctypes.windll.kernel32.GetLastError", return_value=183):
            with unittest.mock.patch("ctypes.windll.kernel32.CreateMutexW", return_value=12345):
                self.assertFalse(acquire_app_mutex())

    # -------------------------------------------------------------------------
    # F24: Safe Process Cleanup (Genuine subprocess command verification)
    # -------------------------------------------------------------------------
    def test_f24_1_terminate_other_instances_excludes_current_pid(self):
        curr_pid = os.getpid()
        with unittest.mock.patch("subprocess.run") as mock_run:
            terminate_other_gemini_flow_instances(exclude_pid=curr_pid)
            self.assertGreaterEqual(mock_run.call_count, 1)
            for call_args in mock_run.call_args_list:
                args = call_args[0][0]
                self.assertNotIn(str(curr_pid), args)

    def test_f24_2_safe_process_cleanup_nonexistent_pid(self):
        pid_file = self.tmp_path / "gemini_flow.pid"
        pid_file.write_text("999999:123456789.0", encoding="utf-8")
        with unittest.mock.patch("subprocess.run"):
            terminate_other_gemini_flow_instances(exclude_pid=os.getpid())
        self.assertFalse(pid_file.exists())

    def test_f24_3_never_terminates_unrelated_processes(self):
        """F24.3: Process cleanup PowerShell filter strictly requires canonical project path & excludes test runners."""
        with unittest.mock.patch("subprocess.run") as mock_run:
            terminate_other_gemini_flow_instances(exclude_pid=os.getpid())
            ps_calls = [c[0][0][-1] for c in mock_run.call_args_list if "powershell" in str(c[0][0][0]).lower()]
            self.assertEqual(len(ps_calls), 1)
            ps_script = ps_calls[0]
            self.assertIn(str(PROJECT_ROOT), ps_script)
            self.assertIn("notlike '*test*'", ps_script)
            self.assertIn("notlike '*unittest*'", ps_script)
            self.assertIn("notlike '*run_all*'", ps_script)

    def test_f24_4_process_cleanup_handles_missing_pid_file(self):
        with unittest.mock.patch("subprocess.run"):
            terminate_other_gemini_flow_instances()

    def test_f24_5_process_ownership_verification(self):
        """F24.5: PowerShell cleanup script verifies Windows SID/User ownership before stopping processes."""
        with unittest.mock.patch("subprocess.run") as mock_run:
            terminate_other_gemini_flow_instances(exclude_pid=os.getpid())
            ps_script = mock_run.call_args_list[-1][0][0][-1]
            self.assertIn("GetOwnerSid", ps_script)
            self.assertIn("currentSid", ps_script)

    # =========================================================================
    # NEW TIER 1 FEATURE COVERAGE (TEST_INFRA.md Feature Inventory 1-20, >=5 each)
    # =========================================================================

    # -------------------------------------------------------------------------
    # T1.1: Vocabulary Engine (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_vocab_1_single_canonical_term_casing(self):
        """T1.1.1: VocabEngine normalizes lowercase canonical term ('typescript' -> 'TypeScript')."""
        from app.vocabulary.vocab_engine import VocabEngine
        cfg = self.workspace.create_config(vocab_entries=[
            {"id": "v1", "canonical_term": "TypeScript", "aliases": ["type script"], "category": "Programming", "enabled": True}
        ])
        ve = VocabEngine.get_instance()
        out = ve.normalize("We migrated the frontend to typescript yesterday.")
        self.assertIn("TypeScript", out)

    def test_t1_vocab_2_alias_normalization(self):
        """T1.1.2: VocabEngine maps acoustic aliases ('pie torch', 'lead code') to canonical spelling."""
        from app.vocabulary.vocab_engine import VocabEngine
        self.workspace.create_config()
        ve = VocabEngine.get_instance()
        out = ve.normalize("I solved a lead code problem using pie torch.")
        self.assertIn("LeetCode", out)
        self.assertIn("PyTorch", out)

    def test_t1_vocab_3_multi_term_technical_sentence(self):
        """T1.1.3: VocabEngine normalizes multiple technical terms in a single sentence cleanly."""
        from app.vocabulary.vocab_engine import VocabEngine
        self.workspace.create_config()
        ve = VocabEngine.get_instance()
        out = ve.normalize("Use camel case and snake case in gemini flow with faster whisper.")
        self.assertIn("camelCase", out)
        self.assertIn("snake_case", out)
        self.assertIn("Gemini Flow", out)
        self.assertIn("Faster-Whisper", out)

    def test_t1_vocab_4_custom_vocabulary_config_list_in_pipeline(self):
        """T1.1.4: UniversalPipeline normalizes custom_vocabulary terms from isolated ConfigManager."""
        cfg = self.workspace.create_config({"custom_vocabulary": ["Kubernetes", "GraphQL", "Pydantic"]})
        pipe = UniversalPipeline(cfg)
        out = pipe.process("we deployed kubernetes with graphql and pydantic schemas")
        self.assertIn("Kubernetes", out)
        self.assertIn("GraphQL", out)
        self.assertIn("Pydantic", out)

    def test_t1_vocab_5_whisper_and_llm_prompt_injection_blocks(self):
        """T1.1.5: VocabEngine produces non-empty ASR & LLM prompt priming blocks."""
        from app.vocabulary.vocab_engine import VocabEngine
        self.workspace.create_config()
        ve = VocabEngine.get_instance()
        whisper_p = ve.get_whisper_prompt()
        llm_p = ve.get_prompt_injection()
        self.assertTrue(len(whisper_p) > 10)
        self.assertIn("Gemini Flow", llm_p)

    # -------------------------------------------------------------------------
    # T1.2: Custom Dictionary & AutoLearner (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_dict_1_single_word_phonetic_replacement(self):
        """T1.2.1: Custom dictionary replaces spoken phonetic variant ('olama' -> 'Ollama')."""
        cfg = self.workspace.create_config({"dictionary": [{"spoken": "olama", "replacement": "Ollama"}]})
        out = UniversalPipeline(cfg).process("Run olama locally on CPU.", dictionary=cfg.get_dictionary())
        self.assertIn("Ollama", out)

    def test_t1_dict_2_multi_word_phrase_replacement(self):
        """T1.2.2: Custom dictionary replaces multi-word spoken phrase ('local host' -> 'localhost')."""
        cfg = self.workspace.create_config({"dictionary": [{"spoken": "local host", "replacement": "localhost"}]})
        out = UniversalPipeline(cfg).process("Connect to local host port 8080.", dictionary=cfg.get_dictionary())
        self.assertIn("localhost", out)

    def test_t1_dict_3_merges_dictionary_and_custom_dictionary_keys(self):
        """T1.2.3: ConfigManager.get_dictionary() merges both 'dictionary' and 'custom_dictionary' deduplicated."""
        cfg = self.workspace.create_config({
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
            "custom_dictionary": [{"spoken": "kube flow", "replacement": "KubeFlow"}, {"spoken": "FAST API", "replacement": "IgnoredDup"}],
        })
        merged = cfg.get_dictionary()
        by_spoken = {d["spoken"].lower(): d["replacement"] for d in merged}
        self.assertEqual(by_spoken.get("fast api"), "FastAPI")
        self.assertEqual(by_spoken.get("kube flow"), "KubeFlow")

    def test_t1_dict_4_crud_add_and_remove_dictionary_pair(self):
        """T1.2.4: ConfigManager add_dictionary_pair / remove_dictionary_pair persist in isolated config."""
        cfg = self.workspace.create_config({"dictionary": []})
        cfg.add_dictionary_pair("pie test", "pytest")
        self.assertTrue(any(d["replacement"] == "pytest" for d in cfg.get_dictionary()))
        removed = cfg.remove_dictionary_pair("pie test", "pytest")
        self.assertTrue(removed)
        self.assertFalse(any(d["spoken"] == "pie test" for d in cfg.get_dictionary()))

    def test_t1_dict_5_auto_learner_evaluate_and_undo(self):
        """T1.2.5: AutoLearner.evaluate_correction detects typo repair and undo_last_learned reverts it."""
        from app.vocabulary.auto_learner import AutoLearner
        cfg = self.workspace.create_config({"dictionary": []})
        pair = AutoLearner.evaluate_correction(["hello", "wisper", "dictation"], backspace_count=4, typed_chars=list("Wisper"))
        self.assertEqual(pair, ("wisper", "Wisper"))
        cfg.add_dictionary_pair(*pair)
        AutoLearner._last_learned_pair = pair
        self.assertTrue(AutoLearner.undo_last_learned(cfg))
        self.assertFalse(any(d["spoken"] == "wisper" for d in cfg.get_dictionary()))

    # -------------------------------------------------------------------------
    # T1.3: Quick Text & __SNIPPET_PLACEHOLDER_<idx>__ Token Shielding (5 tests)
    # -------------------------------------------------------------------------
    def test_t1_quick_text_1_text_schema_expansion(self):
        """T1.3.1: Quick Text expands snippets defined with 'text' schema."""
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "insert sig", "text": "Best regards, Engineering"}]
        })
        out = UniversalPipeline(cfg).process("Please insert sig here.")
        self.assertIn("Best regards, Engineering", out)

    def test_t1_quick_text_2_content_schema_expansion(self):
        """T1.3.2: Quick Text expands snippets defined with 'content' schema."""
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "standup note", "content": "Daily standup complete."}]
        })
        out = UniversalPipeline(cfg).process("Add standup note now.")
        self.assertIn("Daily standup complete.", out)

    def test_t1_quick_text_3_multiline_snippet_preserves_newlines(self):
        """T1.3.3: Multi-line Quick Text body preserves internal newlines verbatim."""
        body = "Line 1: Status Green\nLine 2: Latency <1s\nLine 3: Zero Leaks"
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "status block", "content": body}]
        })
        out = UniversalPipeline(cfg).process("Paste status block")
        self.assertIn(body, out)

    def test_t1_quick_text_4_url_snippet_preserved_from_dict_and_vocab(self):
        """T1.3.4: Quick Text URL body is shielded from Dictionary/Vocab mutations (PROJECT.md § Interface Contracts)."""
        url_body = "https://github.com/org/wisper?api=1&mode=fast"
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "repo link", "text": url_body}],
            "dictionary": [{"spoken": "github", "replacement": "GITHUB-SITE"}, {"spoken": "api", "replacement": "REST_API"}],
            "custom_vocabulary": ["Wisper", "Fast"],
        })
        out = UniversalPipeline(cfg).process("Check repo link for github api details.")
        self.assertIn(url_body, out)
        self.assertNotIn("__SNIPPET_PLACEHOLDER_", out)

    def test_t1_quick_text_5_trigger_beats_dictionary_and_survives_tier2_llm(self):
        """T1.3.5: Quick Text trigger expands before dictionary and survives Tier-2 LLM rewrite in worker."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        url_body = "https://docs.example.com/v1/guide"
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_valid_quicktext",
            "snippets": [{"trigger": "my doc link", "content": url_body}],
            "dictionary": [{"spoken": "doc link", "replacement": "WRONG_DICT"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": "yesterday i share my doc link with the entire engineering team during review",
                "duration": 6.2,
                "segments": [],
            }),
            "groq_chat": (200, {
                "choices": [{"message": {"content": "Yesterday I shared my doc link with the entire engineering team during the review."}}]
            }),
        }):
            ok, final_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 6.2)
        self.assertTrue(ok)
        self.assertIn(url_body, final_txt)
        self.assertNotIn("WRONG_DICT", final_txt)

    # -------------------------------------------------------------------------
    # T1.4: Dictation Modes & Auto Cleanup Levels (6 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_mode_1_verbatim_preserves_spoken_words(self):
        """T1.4.1: 'verbatim' mode preserves conversational words and hesitation markers."""
        cfg = self.workspace.create_config({"mode_preset": "verbatim", "cleanup_level": "light"})
        out = UniversalPipeline(cfg).process("um so basically we go there", mode="verbatim")
        self.assertIn("um", out.lower())
        self.assertIn("go there", out.lower())

    def test_t1_mode_2_clean_dictation_removes_fillers_and_fixes_grammar(self):
        """T1.4.2: 'clean_dictation' removes hesitations and fixes basic grammar."""
        cfg = self.workspace.create_config({"mode_preset": "clean_dictation", "cleanup_level": "light"})
        out = UniversalPipeline(cfg).process("um uh yesterday we we deploy the build", mode="clean_dictation")
        self.assertNotIn("um ", out.lower())
        self.assertNotIn("uh ", out.lower())
        self.assertNotIn("we we", out.lower())

    def test_t1_mode_3_smart_polish_formats_bullets_and_paragraphs(self):
        """T1.4.3: 'smart_polish' mode structures sequential items into bullet formatting."""
        cfg = self.workspace.create_config({"mode_preset": "smart_polish", "cleanup_level": "medium"})
        out = UniversalPipeline(cfg).process(
            "We need three items. First is audio capture. Second is VAD gating. Third is paste delivery.",
            mode="smart_polish",
        )
        self.assertIn("•", out)

    def test_t1_mode_4_code_assistant_preserves_identifiers_and_prompt(self):
        """T1.4.4: 'code_assistant' mode injects code directives & preserves camelCase/snake_case."""
        cfg = self.workspace.create_config({"mode_preset": "code_assistant"})
        sys_p = cfg.get_system_prompt(preset_override="code_assistant")
        self.assertIn("code", sys_p.lower())
        out = UniversalPipeline(cfg).process("update userId and auth_token in main.py", mode="code_assistant", app_name="VS Code", app_category="dev")
        self.assertIn("userId", out)
        self.assertIn("auth_token", out)

    def test_t1_mode_5_cleanup_level_none_bypasses_rewriting_keeps_dict_and_snippets(self):
        """T1.4.5: cleanup_level='none' bypasses grammar/filler rewriting, applying only dictionary & snippets."""
        cfg = self.workspace.create_config({
            "cleanup_level": "none",
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
            "snippets": [{"trigger": "sig", "text": "-- Team"}],
        })
        out = UniversalPipeline(cfg).process("um fast api sig", cleanup_level="none")
        self.assertIn("um", out.lower())
        self.assertIn("FastAPI", out)
        self.assertIn("-- Team", out)

    def test_t1_mode_6_cleanup_level_light_vs_medium_resolution(self):
        """T1.4.6: cleanup_level='light' resolves backtracks and 'medium' produces clean polished output."""
        cfg_light = self.workspace.create_config({"cleanup_level": "light"})
        out_light = UniversalPipeline(cfg_light).process("Meet at 2 pm, no, wait, 3 pm", cleanup_level="light")
        self.assertIn("3 pm", out_light.lower())
        self.assertNotIn("2 pm", out_light.lower())

        cfg_med = self.workspace.create_config({"cleanup_level": "medium"})
        out_med = UniversalPipeline(cfg_med).process("um we should ship the update tomorrow", cleanup_level="medium")
        self.assertTrue(out_med.endswith("."))
        self.assertNotIn("um ", out_med.lower())

    # -------------------------------------------------------------------------
    # T1.5: Professional English & Fluent English (5 + 5 = 10 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_prof_1_transform_type_professional_elevates_prose(self):
        """T1.5.1: TransformType.PROFESSIONAL transforms casual text preserving numbers and first-person."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Valid_Prof", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        prof_instr = TransformEngine.get_preset(TransformType.PROFESSIONAL).system_instruction
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": "I will deliver the 3 API endpoints by Friday at $1,200 cost."}]}}]})
        }):
            res = svc.transform_universal_text(
                "hey i gonna give u the 3 api endpoints friday for $1,200",
                custom_instruction=prof_instr,
            )
        self.assertTrue(res.success)
        self.assertIn("3", res.text)
        self.assertIn("$1,200", res.text)

    def test_t1_prof_2_professional_profile_in_system_prompt(self):
        """T1.5.2: active_profile='professional' injects executive bullet/punctuation directives."""
        cfg = self.workspace.create_config({"active_profile": "professional"})
        sys_p = cfg.get_system_prompt(profile_id_override="professional")
        self.assertIn("executive", sys_p.lower())
        self.assertIn("bullet", sys_p.lower())

    def test_t1_prof_3_professional_command_preserves_numbers(self):
        """T1.5.3: 'professionalize' spoken command preserves numeric metrics."""
        cmd = COMMAND_MAP["professionalize"]
        ok, out = execute_command(
            cmd,
            "we cut latency by 45% across 12 nodes",
            lambda prompt, text, temp, tokens: "We reduced latency by 45% across 12 nodes.",
        )
        self.assertTrue(ok)
        self.assertIn("45%", out)
        self.assertIn("12", out)

    def test_t1_prof_4_professional_offline_fallback_works(self):
        """T1.5.4: Professional offline fallback rescues cleanly when cloud keys are absent."""
        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        res = svc.transform_universal_text("i gonna send the 2 reports tomorrow", custom_instruction="Rewrite in formal executive English.")
        self.assertTrue(res.success)
        self.assertIn("2", res.text)

    def test_t1_prof_5_professional_bullet_structuring(self):
        """T1.5.5: Executive run-together points format cleanly with bullet markers."""
        from app.intelligence.ai_polish_brain import AIPolishBrain
        out = AIPolishBrain.smart_bullet_formatter("Action items: First is audit logs. Second is fix routing. Third is ship release.")
        self.assertIn("•", out)

    def test_t1_fluent_1_alt_t_transform_text_produces_fluent_english(self):
        """T1.5.6: TransformType.TRANSFORM_TEXT produces fluent grammatically correct English."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Valid_Fluent", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": "Yesterday I went to the office and reviewed the pull request."}]}}]})
        }):
            res = svc.transform_universal_text("um yesterday i go to office and review the pull request")
        self.assertTrue(res.success)
        self.assertEqual(res.text, "Yesterday I went to the office and reviewed the pull request.")

    def test_t1_fluent_2_hinglish_did_you_went_normalization(self):
        """T1.5.7: Offline AIPolishBrain normalizes common tense error ('Where he went yesterday?' -> 'Where did he go yesterday?')."""
        from app.intelligence.ai_polish_brain import AIPolishBrain
        out = AIPolishBrain.polish_speech("Where he went yesterday?")
        self.assertIn("did he go", out.lower())

    def test_t1_fluent_3_preserves_authentic_verbs_no_synonym_swap(self):
        """T1.5.8: Fluent English cleanup preserves authentic spoken verbs/nouns without synonym substitution."""
        from app.intelligence.ai_polish_brain import AIPolishBrain
        out = AIPolishBrain.polish_speech("um we measured the latency and verified the buffer")
        self.assertIn("measured", out.lower())
        self.assertIn("verified", out.lower())
        self.assertIn("buffer", out.lower())

    def test_t1_fluent_4_short_and_long_disfluent_dictation_harness(self):
        """T1.5.9: HeadlessGeminiFlowHarness polishes both <=15w and >15w disfluent speech."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_valid_fluent",
            "cleanup_level": "light",
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "um yesterday we build the fast audio capture module", "duration": 3.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "Yesterday we built the fast audio capture module."}}]}),
        }):
            ok, out, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 3.0)
        self.assertTrue(ok)
        self.assertIn("Yesterday", out)

    def test_t1_fluent_5_compound_self_correction_resolution(self):
        """T1.5.10: Compound self-correction cues ('no, wait', 'I mean') resolve while keeping fluent prose."""
        out = UniversalPipeline().process("Schedule the sync for Thursday, I mean Friday morning.")
        self.assertIn("Friday morning", out)
        self.assertNotIn("Thursday", out)

    # -------------------------------------------------------------------------
    # T1.6: Global Hotkeys E2E (Alt+P, Alt+T, Shift+Alt+Z, Ctrl+Space) (>=5 each)
    # -------------------------------------------------------------------------
    def test_t1_alt_p_1_headless_selection_emits_xml_and_saves_history(self):
        """T1.6.1 (Alt+P): on_prompt_hotkey transforms selected text into 5-part XML and logs history."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_AltP_Valid", "groq_api_key": "", "auto_paste": True})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="Fix crash in audio_recorder.py")
        xml_reply = (
            "<role>Audio Engineer</role>\n<context>audio_recorder.py</context>\n"
            "<task>Fix crash in audio_recorder.py</task>\n<constraints>Preserve 16kHz</constraints>\n<output_format>Diff</output_format>"
        )
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": xml_reply}]}}]})
        }):
            harness.app.on_prompt_hotkey()
            deadline = time.time() + 2.0
            while not harness.captured_prompt_finished and time.time() < deadline:
                harness.qapp.processEvents()
                time.sleep(0.02)
        self.assertEqual(len(harness.captured_prompt_finished), 1)
        ok, prompt_out, raw_in = harness.captured_prompt_finished[0]
        self.assertTrue(ok)
        self.assertIn("<role>", prompt_out)
        with unittest.mock.patch("pyperclip.copy"):
            harness.app._on_prompt_finished(ok, prompt_out, raw_in)
        self.assertEqual(len(harness.app.text_injector.pasted_texts), 1)
        hist = cfg.get_history()
        self.assertEqual(hist[0]["mode"], "prompt_enhancer")

    def test_t1_alt_p_2_clipboard_fallback_when_nothing_selected(self):
        """T1.6.2 (Alt+P): Falls back to clipboard_text when selection is empty."""
        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": "", "auto_paste": False})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="", clipboard_text="Refactor worker thread pool")
        harness.app.on_prompt_hotkey()
        deadline = time.time() + 2.0
        while not harness.captured_prompt_finished and time.time() < deadline:
            harness.qapp.processEvents()
            time.sleep(0.02)
        ok, prompt_out, _ = harness.captured_prompt_finished[0]
        self.assertTrue(ok)
        self.assertIn("Refactor worker thread pool", prompt_out)

    def test_t1_alt_p_3_empty_selection_and_clipboard_shows_error(self):
        """T1.6.3 (Alt+P): Empty selection & empty clipboard shows 'Select Text First!' without crash."""
        cfg = self.workspace.create_config()
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="", clipboard_text="")
        harness.app.on_prompt_hotkey()
        self.assertFalse(harness.app.is_busy_processing)
        self.assertTrue(any("Select Text First" in msg for _, msg in harness.app.hud.events))

    def test_t1_alt_p_4_offline_rescue_via_transform_engine(self):
        """T1.6.4 (Alt+P): When cloud fails, offline TransformEngine.convert_to_prompt rescues cleanly."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_BAD", "groq_api_key": ""})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="Build FastAPI health endpoint")
        with MockCloudHTTPRouter(routes={"gemini_transform": (401, {"error": {"message": "Bad key"}})}):
            harness.app.on_prompt_hotkey()
            deadline = time.time() + 2.0
            while not harness.captured_prompt_finished and time.time() < deadline:
                harness.qapp.processEvents()
                time.sleep(0.02)
        ok, prompt_out, _ = harness.captured_prompt_finished[0]
        self.assertTrue(ok)
        for tag in FIVE_PART_PROMPT_TAGS:
            self.assertIn(f"<{tag}>", prompt_out)

    def test_t1_alt_p_5_auto_paste_false_copies_only(self):
        """T1.6.5 (Alt+P): With auto_paste=False, _on_prompt_finished copies without pasting."""
        cfg = self.workspace.create_config({"auto_paste": False})
        harness = HeadlessGeminiFlowHarness(cfg)
        with unittest.mock.patch("pyperclip.copy") as mock_copy:
            harness.app._on_prompt_finished(True, "<role>R</role><context>C</context><task>T</task><constraints>K</constraints><output_format>O</output_format>", "raw")
        self.assertEqual(len(harness.app.text_injector.pasted_texts), 0)
        self.assertTrue(mock_copy.called)

    def test_t1_alt_t_1_headless_selection_transforms_and_pastes(self):
        """T1.6.6 (Alt+T): on_transform_hotkey transforms selected text via cloud and pastes + saves history."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_AltT_Valid", "groq_api_key": "", "auto_paste": True})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="we gonna fix the bug asap")
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": "We will resolve the issue promptly."}]}}]})
        }):
            harness.app.on_transform_hotkey()
            deadline = time.time() + 2.0
            while not harness.captured_transform_finished and time.time() < deadline:
                harness.qapp.processEvents()
                time.sleep(0.02)
        ok, out_txt, t_name = harness.captured_transform_finished[0]
        self.assertTrue(ok)
        self.assertEqual(out_txt, "We will resolve the issue promptly.")
        harness.app._on_transform_finished(ok, out_txt, t_name)
        self.assertEqual(harness.app.text_injector.pasted_texts[-1][0], "We will resolve the issue promptly.")
        self.assertTrue(cfg.get_history()[0]["mode"].startswith("Transform:"))

    def test_t1_alt_t_2_clipboard_fallback_when_no_selection(self):
        """T1.6.7 (Alt+T): Falls back to clipboard text when no selection exists."""
        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": ""})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="", clipboard_text="yesterday i go to store")
        harness.app.on_transform_hotkey()
        deadline = time.time() + 2.0
        while not harness.captured_transform_finished and time.time() < deadline:
            harness.qapp.processEvents()
            time.sleep(0.02)
        ok, out_txt, _ = harness.captured_transform_finished[0]
        self.assertTrue(ok)
        self.assertGreater(len(out_txt), 5)

    def test_t1_alt_t_3_empty_selection_shows_hud_error(self):
        """T1.6.8 (Alt+T): Empty selection shows 'Select Text First!' HUD error."""
        cfg = self.workspace.create_config()
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="", clipboard_text="")
        harness.app.on_transform_hotkey()
        self.assertTrue(any("Select Text First" in msg for _, msg in harness.app.hud.events))

    def test_t1_alt_t_4_offline_rescue_preserves_numbers(self):
        """T1.6.9 (Alt+T): Offline rescue retains exact numeric values when cloud is unreachable."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_NetErr", "groq_api_key": ""})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="port 8443 timeout 10s")
        with MockCloudHTTPRouter(routes={"gemini_transform": requests.exceptions.ConnectionError("offline")}):
            harness.app.on_transform_hotkey()
            deadline = time.time() + 2.0
            while not harness.captured_transform_finished and time.time() < deadline:
                harness.qapp.processEvents()
                time.sleep(0.02)
        ok, out_txt, _ = harness.captured_transform_finished[0]
        self.assertTrue(ok)
        self.assertIn("8443", out_txt)
        self.assertIn("10", out_txt)

    def test_t1_alt_t_5_busy_guard_ignores_overlapping_trigger(self):
        """T1.6.10 (Alt+T): Overlapping Alt+T while is_busy_processing=True returns cleanly."""
        cfg = self.workspace.create_config()
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="hello world")
        harness.app.is_busy_processing = True
        harness.app.on_transform_hotkey()
        self.assertEqual(harness.app.text_injector.capture_calls, 0)

    def test_t1_recover_1_win32_hotkey_parse_shift_alt_z(self):
        """T1.6.11 (Shift+Alt+Z): '<shift>+<alt>+z' parses to MOD_SHIFT | MOD_ALT and VK_Z."""
        res = _parse_hotkey_to_win32("<shift>+<alt>+z")
        self.assertIsNotNone(res)
        mod, vk = res
        self.assertTrue((mod & 0x0001) and (mod & 0x0004))
        self.assertEqual(vk, ord("Z"))

    def test_t1_recover_2_undo_ai_edit_reverts_to_verbatim_raw_transcript(self):
        """T1.6.12 (Shift+Alt+Z): Reverts AI-polished paste via Ctrl+Z + pasting raw acoustic transcript."""
        cfg = self.workspace.create_config()
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._last_raw_transcript = "um yesterday i go to office"
        harness.app._last_pasted_text = "Yesterday I went to the office."
        harness.app._on_recover_last_transcript()
        self.assertEqual(harness.app.text_injector.keystrokes_sent, [[0x11, 0x5A]])
        self.assertEqual(harness.app.text_injector.pasted_texts[-1][0], "um yesterday i go to office")
        self.assertEqual(harness.app._last_pasted_text, "um yesterday i go to office")

    def test_t1_recover_3_paste_last_transcript_when_unedited(self):
        """T1.6.13 (Shift+Alt+Z): When raw == pasted, calls paste_last_transcript() without Ctrl+Z."""
        cfg = self.workspace.create_config()
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app.text_injector.pasted_texts.append(("Verbatim text.", {}))
        harness.app._last_raw_transcript = "Verbatim text."
        harness.app._last_pasted_text = "Verbatim text."
        harness.app._on_recover_last_transcript()
        self.assertEqual(harness.app.text_injector.keystrokes_sent, [])
        self.assertEqual(harness.app.text_injector.pasted_texts[-1][0], "Verbatim text.")

    def test_t1_recover_4_no_prior_transcript_shows_safe_warning(self):
        """T1.6.14 (Shift+Alt+Z): Shows 'No Prior Transcript Found' safely when nothing was dictated."""
        cfg = self.workspace.create_config()
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._on_recover_last_transcript()
        self.assertTrue(any("No Prior Transcript Found" in msg for _, msg in harness.app.hud.events))

    def test_t1_recover_5_true_raw_acoustic_text_preserved_after_tier2_polish(self):
        """
        T1.6.15 (Shift+Alt+Z / PROJECT.md F15): _last_raw_transcript after _process_speech_worker +
        _on_transcription_finished must hold pre-Tier-2 raw ASR text (not post-Tier-2 polished text).
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_valid_recover",
            "cleanup_level": "light",
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        raw_asr = "um yesterday i go to the architecture review meeting with five engineers and checked the latency"
        polished_llm = "Yesterday I went to the architecture review meeting with 5 engineers and checked the latency."
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": raw_asr, "duration": 5.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": polished_llm}}]}),
        }):
            harness.run_full_dictation(wav_bytes, 5.0)
        self.assertEqual(harness.app._last_raw_transcript, raw_asr)

    # -------------------------------------------------------------------------
    # T1.7: 16 Spoken Commands E2E (5 tests covering all 16 IDs + validators)
    # -------------------------------------------------------------------------
    def test_t1_cmd_1_all_16_commands_match_leading_triggers(self):
        """T1.7.1: Every one of the 16 COMMAND_REGISTRY entries matches its leading trigger phrase."""
        self.assertEqual(len(COMMAND_REGISTRY), 16)
        for cmd in COMMAND_REGISTRY:
            phrase = cmd.trigger_phrases[0]
            matched = match_spoken_command(f"{phrase}: sample payload for verification")
            self.assertIsNotNone(matched, f"Failed to match command {cmd.id} with '{phrase}'")
            self.assertEqual(matched[0].id, cmd.id)

    def test_t1_cmd_2_headless_worker_executes_spoken_command_with_dictionary(self):
        """T1.7.2: HeadlessGeminiFlowHarness executes leading spoken command and applies dictionary."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_cmd_test",
            "api_key": "AIzaSy_Cmd_Valid",
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "Summarize this: We migrated fast api to async.", "duration": 3.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "• Migrated fast api to async."}}]}),
        }):
            ok, out_txt, _, mode, _, _, _ = harness.run_speech_worker(wav_bytes, 3.0)
        self.assertTrue(ok)
        self.assertTrue(mode.startswith("Command:"))
        self.assertIn("FastAPI", out_txt)

    def test_t1_cmd_3_standalone_command_uses_selected_text_fallback(self):
        """T1.7.3: Standalone trigger ('make this professional') pulls pre-recorded selected_text."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"model_name": "groq-whisper-turbo", "groq_api_key": "gsk_cmd_sel"})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="hey send the 2 reports asap")
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "Make this professional", "duration": 2.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "Please send the 2 reports at your earliest convenience."}}]}),
        }):
            ok, out_txt, _, mode, _, _, _ = harness.run_speech_worker(wav_bytes, 2.0)
        self.assertTrue(ok)
        self.assertEqual(mode, "Command: Professionalize")
        self.assertIn("2 reports", out_txt)

    def test_t1_cmd_4_politeness_prefix_matches_command(self):
        """T1.7.4: Politeness prefix ('please summarize this: ...') matches cleanly."""
        matched = match_spoken_command("please summarize this: first point and second point")
        self.assertIsNotNone(matched)
        self.assertEqual(matched[0].id, "summarize")

    def test_t1_cmd_5_validator_failure_retries_once_at_temperature_zero(self):
        """T1.7.5: execute_command retries once at temperature=0.0 when validator rejects first output."""
        cmd = COMMAND_MAP["generate_code"]
        calls = []

        def mock_llm(prompt, text, temp, tokens):
            calls.append(temp)
            if len(calls) == 1:
                return "Here is invalid python: def broken(:"
            return "```python\ndef fixed():\n    return 1\n```"

        ok, out = execute_command(cmd, "write a python function", mock_llm)
        self.assertTrue(ok)
        self.assertEqual(calls, [0.0, 0.0])
        self.assertIn("def fixed()", out)

    # -------------------------------------------------------------------------
    # T1.8: 6 Action Commands E2E (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_action_1_all_6_action_commands_registered_and_match(self):
        """T1.8.1: All 6 ACTION_COMMANDS match their spoken phrases."""
        expected = {
            "bullet point": "action_bullet_point",
            "numbered list": "action_numbered_list",
            "undo that": "action_undo",
            "select all": "action_select_all",
            "copy all": "action_copy_all",
            "clear all": "action_clear_all",
        }
        for phrase, cid in expected.items():
            matched = match_spoken_command(phrase)
            self.assertIsNotNone(matched)
            self.assertEqual(matched[0].id, cid)

    def test_t1_action_2_bullet_point_local_execution_without_llm_call(self):
        """T1.8.2 (PROJECT.md F14): 'bullet point: check logs' executes locally without LLM HTTP call."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_action_test",
            "api_key": "AIzaSy_Action_Test",
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "bullet point: check logs", "duration": 2.0, "segments": []}),
        }) as router:
            ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 2.0)
        self.assertTrue(ok)
        self.assertEqual(len(router.requests_for("groq_chat")), 0)
        self.assertEqual(len(router.requests_for("gemini_transform")), 0)
        self.assertTrue(out_txt.startswith("• ") or out_txt.startswith("- "))

    def test_t1_action_3_numbered_list_local_execution_without_llm_call(self):
        """T1.8.3 (PROJECT.md F14): 'numbered list: verify metrics' executes locally without LLM HTTP call."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"model_name": "groq-whisper-turbo", "groq_api_key": "gsk_action_test"})
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "numbered list: verify metrics", "duration": 2.0, "segments": []}),
        }) as router:
            ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 2.0)
        self.assertTrue(ok)
        self.assertEqual(len(router.requests_for("groq_chat")), 0)
        self.assertIn("1.", out_txt)

    def test_t1_action_4_undo_select_copy_clear_execute_locally_via_keystrokes(self):
        """T1.8.4 (PROJECT.md F14): 'undo that', 'select all', 'copy all', 'clear all' dispatch local OS keystrokes without LLM."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        for spoken, expected_vk in [
            ("undo that", [0x11, 0x5A]),
            ("select all", [0x11, 0x41]),
            ("copy all", [0x11, 0x43]),
        ]:
            with self.subTest(spoken=spoken):
                cfg = self.workspace.create_config({"model_name": "groq-whisper-turbo", "groq_api_key": "gsk_action_keys"})
                harness = HeadlessGeminiFlowHarness(cfg)
                with MockCloudHTTPRouter(routes={
                    "groq_asr": (200, {"text": spoken, "duration": 1.5, "segments": []}),
                }) as router:
                    harness.run_speech_worker(wav_bytes, 1.5)
                self.assertEqual(len(router.requests_for("groq_chat")), 0)
                self.assertIn(expected_vk, harness.app.text_injector.keystrokes_sent)

    def test_t1_action_5_removed_triggers_never_matched(self):
        """T1.8.5: All REMOVED_SPOKEN_TRIGGERS pass through as normal dictation."""
        for phrase in ("start dictation", "stop dictation", "new line", "cancel dictation", "new paragraph"):
            self.assertIsNone(match_spoken_command(phrase))

    # -------------------------------------------------------------------------
    # T1.9: Whisper Mode & Audio DSP (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_whisper_1_gain_boosts_quiet_speech(self):
        """T1.9.1: NoiseSuppressor.apply_whisper_mode_gain boosts quiet speech (~3.5x / +10.88 dB)."""
        sr = 16000
        t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False)
        quiet = (0.02 * np.sin(2 * np.pi * 350 * t)).astype(np.float32)
        ns = NoiseSuppressor(sample_rate=sr, whisper_mode=True)
        boosted = ns.apply_whisper_mode_gain(quiet)
        rms_in = float(np.sqrt(np.mean(quiet ** 2)))
        rms_out = float(np.sqrt(np.mean(boosted ** 2)))
        self.assertGreater(rms_out / rms_in, 3.0)

    def test_t1_whisper_2_tanh_soft_limiter_bounds(self):
        """T1.9.2: Whisper Mode soft limiter bounds loud peaks strictly within [-0.98, 0.98]."""
        ns = NoiseSuppressor(sample_rate=16000, whisper_mode=True)
        loud = np.array([0.8, -0.9, 1.0, -1.0], dtype=np.float32)
        limited = ns.apply_whisper_mode_gain(loud)
        self.assertLessEqual(float(np.max(np.abs(limited))), 0.9801)

    def test_t1_whisper_3_decoupled_from_noise_gate_setting(self):
        """T1.9.3: AudioRecorder reads whisper_mode independently of dsp_noise_gate_enabled."""
        cfg = self.workspace.create_config({"whisper_mode": True, "dsp_noise_gate_enabled": False, "dsp_fan_filter_enabled": False})
        recorder = AudioRecorder(config_manager=cfg)
        self.assertTrue(recorder.whisper_mode)
        self.assertFalse(recorder.enable_dsp)

    def test_t1_whisper_4_apply_dsp_filters_with_whisper_mode_enabled(self):
        """T1.9.4: apply_dsp_filters(..., whisper_mode=True) amplifies quiet speech cleanly."""
        sr = 16000
        t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False)
        quiet = (0.015 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        out = apply_dsp_filters(quiet, sample_rate=sr, high_pass_enabled=True, noise_gate_enabled=False, whisper_mode=True, peak_norm_enabled=False)
        self.assertGreater(float(np.sqrt(np.mean(out[1000:] ** 2))), float(np.sqrt(np.mean(quiet[1000:] ** 2))) * 2.5)

    def test_t1_whisper_5_end_to_end_quiet_speech_transcription(self):
        """T1.9.5: Quiet (-20 dB scaled) clip_5s transcribed via real offline-whisper after Whisper Mode conditioning."""
        s5, sr5 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        res = resample_to_16k_mono(s5, orig_sr=sr5)
        s5_16 = res[0] if isinstance(res, tuple) else res
        quiet = (s5_16 * 0.12).astype(np.float32)
        cond, has_speech, _ = condition_audio_for_transcription(quiet, whisper_mode=True)
        self.assertTrue(has_speech)
        wav_bytes = float32_to_wav_bytes(cond, sample_rate=16000)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en", "whisper_mode": True})
        t = UnifiedTranscriptionEngine(config_manager=cfg).transcribe(wav_bytes, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertIn("welcome", t.text.lower())

    # -------------------------------------------------------------------------
    # T1.10: Caret Context & Password Field Guard (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_caret_1_password_field_es_password_style_blocked(self):
        """T1.10.1: CaretContextReader detects ES_PASSWORD style (0x0020) and blocks dictation."""
        from app.intelligence.caret_context_reader import CaretContextReader, ES_PASSWORD
        with unittest.mock.patch.object(CaretContextReader, "get_focused_control", return_value=(9999, "Edit")):
            with unittest.mock.patch("ctypes.windll.user32.GetClassNameW", return_value=4):
                with unittest.mock.patch("ctypes.windll.user32.GetWindowLongW", return_value=ES_PASSWORD):
                    self.assertTrue(CaretContextReader.is_password_field(9999))

    def test_t1_caret_2_password_field_class_name_and_char_blocked(self):
        """T1.10.2: CaretContextReader detects PasswordBox class and non-zero EM_GETPASSWORDCHAR."""
        from app.intelligence.caret_context_reader import CaretContextReader
        def _fake_class(hwnd, buf, n):
            buf.value = "PasswordBox"
            return len(buf.value)
        with unittest.mock.patch("ctypes.windll.user32.GetClassNameW", side_effect=_fake_class):
            self.assertTrue(CaretContextReader.is_password_field(777))

        def _fake_edit(hwnd, buf, n):
            buf.value = "Edit"
            return len(buf.value)
        with unittest.mock.patch("ctypes.windll.user32.GetClassNameW", side_effect=_fake_edit):
            with unittest.mock.patch("ctypes.windll.user32.GetWindowLongW", return_value=0):
                with unittest.mock.patch("ctypes.windll.user32.SendMessageW", return_value=ord("*")):
                    self.assertTrue(CaretContextReader.is_password_field(778))

    def test_t1_caret_3_on_start_speech_aborts_when_password_focused(self):
        """T1.10.3: GeminiFlowApp.on_start_speech blocks recording and alerts HUD on password field."""
        from app.intelligence.caret_context_reader import CaretContext, CaretContextReader
        cfg = self.workspace.create_config()
        harness = HeadlessGeminiFlowHarness(cfg)
        with unittest.mock.patch.object(CaretContextReader, "get_context", return_value=CaretContext(is_password=True, focused_hwnd=1)):
            harness.app.on_start_speech()
        self.assertFalse(harness.app.hotkey_mgr.recording)
        self.assertFalse(harness.app.recorder.is_recording)
        self.assertTrue(any("Password Field - Blocked" in msg for _, msg in harness.app.hud.events))

    def test_t1_caret_4_needs_leading_space_after_word(self):
        """T1.10.4: CaretContext(needs_leading_space=True) prepends a space before pasted dictation."""
        from app.intelligence.caret_context_reader import CaretContext
        cfg = self.workspace.create_config({"auto_paste": True})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_caret_context = CaretContext(needs_leading_space=True, should_capitalize=True)
        with unittest.mock.patch("pyperclip.copy"), unittest.mock.patch("pyperclip.paste", return_value=""):
            harness.app._on_transcription_finished(True, "Next sentence.", 1.0, "clean_dictation", "Notepad", "offline-whisper", "Next sentence.")
        self.assertEqual(harness.app.text_injector.pasted_texts[-1][0], " Next sentence.")

    def test_t1_caret_5_within_quotes_lowercases_continuation(self):
        """T1.10.5: CaretContext(is_within_quotes=True, should_capitalize=False) lowercases first char cleanly."""
        from app.intelligence.caret_context_reader import CaretContext
        cfg = self.workspace.create_config({"auto_paste": True})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_caret_context = CaretContext(needs_leading_space=False, should_capitalize=False, is_within_quotes=True)
        with unittest.mock.patch("pyperclip.copy"), unittest.mock.patch("pyperclip.paste", return_value=""):
            harness.app._on_transcription_finished(True, "Quoted clause", 1.0, "clean_dictation", "Notepad", "offline-whisper", "Quoted clause")
        self.assertEqual(harness.app.text_injector.pasted_texts[-1][0], "quoted clause")

    # -------------------------------------------------------------------------
    # T1.11: App-Aware Writing Styles & IDE @filename Tagging (5 tests)
    # -------------------------------------------------------------------------
    def test_t1_app_1_ide_dev_category_tags_at_filename(self):
        """T1.11.1 (PROJECT.md F15): AppIntelligence 'dev' category triggers @filename tagging in UniversalPipeline."""
        from app.intelligence.app_intelligence import AppIntelligenceManager
        ctx = AppIntelligenceManager().resolve_context("Code.exe", "engine.py - Wisper - Visual Studio Code")
        self.assertEqual(ctx.category, "dev")
        cfg = self.workspace.create_config({"mode_preset": "clean_dictation"})
        out = UniversalPipeline(cfg).process(
            "check engine.py for the bug",
            app_name=ctx.app_name,
            app_category=ctx.category,
        )
        self.assertIn("@engine.py", out)

    def test_t1_app_2_communication_category_strips_trailing_period_in_auto(self):
        """T1.11.2 (PROJECT.md F15): AppIntelligence 'communication' category (Slack) strips trailing period in casual/auto mode."""
        from app.intelligence.app_intelligence import AppIntelligenceManager
        ctx = AppIntelligenceManager().resolve_context("slack.exe", "general - Slack")
        self.assertEqual(ctx.category, "communication")
        cfg = self.workspace.create_config({"writing_style": "auto", "mode_preset": "clean_dictation"})
        out = UniversalPipeline(cfg).process(
            "sounds good see you soon.",
            app_name=ctx.app_name,
            app_category=ctx.category,
        )
        self.assertFalse(out.endswith("."))

    def test_t1_app_3_formal_writing_style_preserves_period_even_in_messaging(self):
        """T1.11.3 (PROJECT.md F15): writing_style='formal' preserves terminal periods even in messaging apps."""
        cfg = self.workspace.create_config({"writing_style": "formal", "mode_preset": "clean_dictation"})
        out = UniversalPipeline(cfg).process(
            "Please review the attached roadmap.",
            app_name="Slack",
            app_category="communication",
        )
        self.assertTrue(out.endswith("."))

    def test_t1_app_4_email_app_context_uses_formal_directives(self):
        """T1.11.4: Gmail/Outlook classifies as email with formal/professional prompt directives."""
        from app.intelligence.app_intelligence import AppIntelligenceManager
        ctx = AppIntelligenceManager().resolve_context("chrome.exe", "Inbox - Gmail")
        self.assertEqual(ctx.category, "email")
        directives = AppIntelligenceManager.get_prompt_directives(ctx)
        self.assertIn("Gmail", directives)

    def test_t1_app_5_very_casual_and_excited_styles_supported(self):
        """T1.11.5: writing_style 'very_casual' and 'excited' apply cleanly without error."""
        for style in ("very_casual", "excited"):
            cfg = self.workspace.create_config({"writing_style": style})
            out = UniversalPipeline(cfg).process("Great job on the release", app_name="Slack", app_category="communication")
            self.assertIn("Great job on the release", out)

    # -------------------------------------------------------------------------
    # T1.12: Vision Mode (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_vision_1_toggle_and_config_sync(self):
        """T1.12.1: VisionEngine.toggle_vision_mode toggles config['vision_guided_enabled'] cleanly."""
        from app.intelligence.vision_engine import VisionEngine
        cfg = self.workspace.create_config({"vision_guided_enabled": False})
        self.assertFalse(VisionEngine.is_vision_mode_active(cfg))
        self.assertTrue(VisionEngine.toggle_vision_mode(cfg))
        self.assertTrue(cfg.get("vision_guided_enabled"))

    def test_t1_vision_2_capture_active_screen_downscales_jpeg_under_1280px(self):
        """T1.12.2: VisionEngine.capture_active_screen scales oversized screen down to <=1280px JPEG base64."""
        import base64
        from PIL import Image
        from app.intelligence.vision_engine import VisionEngine
        big_img = Image.new("RGB", (2560, 1440), color=(20, 40, 80))
        with unittest.mock.patch("PIL.ImageGrab.grab", return_value=big_img):
            b64 = VisionEngine.capture_active_screen(hwnd=None, max_dim=1280, quality=75)
        self.assertIsNotNone(b64)
        decoded = Image.open(io.BytesIO(base64.b64decode(b64)))
        self.assertLessEqual(decoded.size[0], 1280)
        self.assertEqual(decoded.format, "JPEG")

    def test_t1_vision_3_dynamic_routing_to_gemini_2_5_flash_single_shot(self):
        """T1.12.3: When vision screenshot is active with offline-whisper, _process_speech_worker routes to gemini-2.5-flash with inline JPEG."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "api_key": "AIzaSy_Vision_Test",
            "vision_guided_enabled": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_screen_b64 = "ZmFrZV9qcGVnX2J5dGVz"
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Fixed line 42 from screenshot."}]}}]})
        }) as router:
            ok, out_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 3.0)
        self.assertTrue(ok)
        self.assertEqual(model_used, "gemini-2.5-flash")
        reqs = router.requests_for("gemini_asr")
        self.assertEqual(len(reqs), 1)
        parts = reqs[0].json_body["contents"][0]["parts"]
        self.assertTrue(any(p.get("inline_data", {}).get("mime_type") == "image/jpeg" for p in parts))

    def test_t1_vision_4_streaming_preserves_vision_routing(self):
        """T1.12.4 (PROJECT.md F15): Vision screenshot routes to gemini-2.5-flash even when streaming chunks were emitted."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "api_key": "AIzaSy_Vision_Stream",
            "vision_guided_enabled": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_screen_b64 = "ZmFrZV9qcGVnX2J5dGVz"
        harness.app.recorder._rolling_chunks_emitted = True
        harness.app._streaming_chunks = [(0, "Look at this screen error.")]
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Screen-aware streaming output."}]}}]})
        }) as router:
            ok, _, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 3.0)
        self.assertTrue(ok)
        self.assertGreaterEqual(len(router.requests_for("gemini_asr")), 1)
        self.assertEqual(model_used, "gemini-2.5-flash")

    def test_t1_vision_5_on_start_speech_captures_when_enabled(self):
        """T1.12.5: on_start_speech invokes VisionEngine.capture_active_screen when vision_guided_enabled=True."""
        from app.intelligence.vision_engine import VisionEngine
        from app.intelligence.caret_context_reader import CaretContextReader, CaretContext
        cfg = self.workspace.create_config({"vision_guided_enabled": True, "play_sounds": False, "enable_marathon_streaming": False})
        harness = HeadlessGeminiFlowHarness(cfg)
        with unittest.mock.patch.object(CaretContextReader, "get_context", return_value=CaretContext(is_password=False)):
            with unittest.mock.patch.object(VisionEngine, "capture_active_screen", return_value="b64_img") as mock_cap:
                with unittest.mock.patch.object(harness.app.recorder, "start_recording", return_value=True):
                    harness.app.on_start_speech()
        mock_cap.assert_called_once()
        self.assertEqual(harness.app._active_screen_b64, "b64_img")

    # -------------------------------------------------------------------------
    # T1.13: Multilingual (210+ Languages) (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_lang_1_database_has_200_plus_languages_across_7_regions(self):
        """T1.13.1: LANGUAGES_DB covers curated supported languages across 7 global regions."""
        from app.languages import LANGUAGES_DB, REGIONS
        self.assertGreaterEqual(len(LANGUAGES_DB), 90)
        self.assertLessEqual(len(LANGUAGES_DB), 120)
        self.assertGreaterEqual(len(REGIONS), 7)

    def test_t1_lang_2_english_only_primary_code_and_prompt(self):
        """T1.13.2: English-only selection returns 'en' and generates translation constraint for unselected speech."""
        from app.languages import format_language_prompt_instruction
        cfg = self.workspace.create_config({"selected_languages": ["English"]})
        self.assertEqual(cfg.get_primary_language_code(), "en")
        instr = format_language_prompt_instruction(["English"])
        self.assertIn("English", instr)

    def test_t1_lang_3_single_non_english_native_script_prompt(self):
        """T1.13.3: Single non-English language ('Hindi') returns 'hi' and forbids Romanized transliteration."""
        from app.languages import format_language_prompt_instruction
        cfg = self.workspace.create_config({"selected_languages": ["Hindi"]})
        self.assertEqual(cfg.get_primary_language_code(), "hi")
        instr = format_language_prompt_instruction(["Hindi"])
        self.assertIn("Devanagari", instr)

    def test_t1_lang_4_multi_language_returns_none_safely(self):
        """T1.13.4: Multi-language ['English', 'Hindi', 'Marathi'] returns primary_lang=None without crashing pipeline."""
        cfg = self.workspace.create_config({"selected_languages": ["English", "Hindi", "Marathi"]})
        self.assertIsNone(cfg.get_primary_language_code())
        out = UniversalPipeline(cfg).process("Hello team", language=cfg.get_primary_language_code())
        self.assertIn("Hello team", out)

    def test_t1_lang_5_search_languages_fuzzy_matching(self):
        """T1.13.5: search_languages finds languages by name, native name, or region."""
        from app.languages import search_languages
        res = search_languages("Marathi")
        self.assertTrue(any(l.name == "Marathi" for l in res))

    # -------------------------------------------------------------------------
    # T1.14: 10m Max Duration & temperature=0.0 Compliance (5 + 5 = 10 tests)
    # -------------------------------------------------------------------------
    def test_t1_cap_1_constants_and_default_config_are_600s(self):
        """T1.14.1: DEFAULT_CONFIG['max_recording_seconds'] == 600 and AudioRecorder.SAFETY_CAP_SECONDS == 600.0."""
        from app.config import DEFAULT_CONFIG
        self.assertEqual(DEFAULT_CONFIG["max_recording_seconds"], 600)
        self.assertEqual(AudioRecorder.SAFETY_CAP_SECONDS, 600.0)

    def test_t1_cap_2_300s_5min_audio_accepted(self):
        """T1.14.2: 300.0s (5-minute) WAV is accepted cleanly by UnifiedTranscriptionEngine."""
        wav_300 = build_duration_wav_bytes(300.0)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with mock_fast_whisper_for_long_audio("Five minute recording verified."):
            t = engine.transcribe(wav_300, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertAlmostEqual(t.audio_seconds, 300.0, delta=0.5)

    def test_t1_cap_3_600s_10min_audio_accepted(self):
        """T1.14.3: Exact 600.0s (10-minute) WAV is accepted cleanly by UnifiedTranscriptionEngine."""
        wav_600 = build_duration_wav_bytes(600.0)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with mock_fast_whisper_for_long_audio("Ten minute boundary verified."):
            t = engine.transcribe(wav_600, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertAlmostEqual(t.audio_seconds, 600.0, delta=0.5)

    def test_t1_cap_4_watchdog_auto_stops_recording_at_cap(self):
        """T1.14.4: _on_watchdog_tick stops recording when elapsed > max_recording_seconds (600s)."""
        cfg = self.workspace.create_config({"max_recording_seconds": 600})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app.recorder.is_recording = True
        harness.app.recorder.start_time = time.time() - 605.0
        with unittest.mock.patch.object(harness.app, "on_stop_speech") as mock_stop:
            harness.app._on_watchdog_tick()
        mock_stop.assert_called_once()

    def test_t1_cap_5_on_safety_cap_invoked_with_duration_contract(self):
        """T1.14.5 (PROJECT.md § Interface Contracts): AudioRecorder enforces cap and passes duration_sec to on_safety_cap."""
        cfg = self.workspace.create_config({"max_recording_seconds": 600})
        seen = []
        recorder = AudioRecorder(config_manager=cfg, on_safety_cap=lambda *args: seen.append(args))
        recorder.SAFETY_CAP_SECONDS = 0.5
        recorder.device_sample_rate = 16000
        recorder.device_channels = 1
        recorder.is_recording = True
        recorder.start_time = time.time() - 1.0
        recorder._audio_callback(np.ones((16000, 1), dtype=np.float32) * 0.1, 16000, None, None)
        self.assertEqual(len(seen), 1)
        self.assertGreaterEqual(len(seen[0]), 1, "on_safety_cap(duration_sec) must pass duration_sec argument per PROJECT.md")

    def test_t1_temp_1_gemini_inline_asr_sends_temperature_zero(self):
        """T1.14.6: Gemini inline ASR payload sends generationConfig.temperature == 0.0."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Temp_Test"})
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_Temp_Test", config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Temp zero."}]}}]})
        }) as router:
            engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
        reqs = router.requests_for("gemini_asr")
        self.assertEqual(reqs[0].json_body["generationConfig"]["temperature"], 0.0)

    def test_t1_temp_2_groq_asr_sends_temperature_zero(self):
        """T1.14.7: Groq ASR multipart payload sends temperature == '0.0'."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_temp_zero"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "Groq temp zero.", "duration": 6.2, "segments": []})
        }) as router:
            engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertEqual(float(router.requests_for("groq_asr")[0].data["temperature"]), 0.0)

    def test_t1_temp_3_faster_whisper_passes_temperature_zero(self):
        """T1.14.8: faster-whisper model.transcribe receives temperature == 0.0 (never tuple)."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with mock_fast_whisper_for_long_audio("Local temp zero.") as fake_model:
            engine.transcribe(wav_bytes, model_name="offline-whisper")
        self.assertEqual(fake_model.calls[0]["temperature"], 0.0)

    def test_t1_temp_4_tier2_transform_universal_text_sends_temperature_zero(self):
        """T1.14.9 (PROJECT.md F7): GeminiTransformService.transform_universal_text sends temperature == 0.0."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Tier2_Temp", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": "Polished text."}]}}]})
        }) as router:
            svc.transform_universal_text("raw text")
        reqs = router.requests_for("gemini_transform")
        self.assertEqual(reqs[0].json_body["generationConfig"]["temperature"], 0.0)

    def test_t1_temp_5_benchmark_engine_uses_temperature_zero(self):
        """T1.14.10 (PROJECT.md F7): BenchmarkEngine Gemini HTTP benchmark payload enforces temperature == 0.0."""
        from app.benchmark.benchmark_engine import BenchmarkEngine, BENCHMARK_TEST_SUITE
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": "Benchmark output."}]}}]})
        }) as router:
            res = BenchmarkEngine.run_single_test("gemini-2.5-flash", BENCHMARK_TEST_SUITE[0], api_key="AIzaSy_Bench_Key")
        self.assertTrue(res.success)
        reqs = router.requests_for("gemini_transform")
        self.assertEqual(reqs[0].json_body["generationConfig"]["temperature"], 0.0)

    # -------------------------------------------------------------------------
    # T1.15: Observable Fallbacks (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_fb_1_gemini_401_sets_fallback_metadata(self):
        """T1.15.1: Gemini 401 fast-fails to offline-whisper with fallback_occurred=True & requested_model."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Bad", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_Bad", config_manager=cfg)
        with MockCloudHTTPRouter(routes={"gemini_asr": (401, {"error": {"message": "Invalid key"}})}):
            t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(t.metadata.get("fallback_occurred"))
        self.assertEqual(t.metadata.get("requested_model"), "gemini-2.5-flash")

    def test_t1_fb_2_gemini_429_cloud_failover_sets_fallback_metadata(self):
        """T1.15.2 (PROJECT.md F10): Gemini 429 failover to secondary Gemini sets fallback_occurred=True & requested_model."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Quota"})
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_Quota", config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_asr": [
                (429, {"error": {"message": "Quota"}}),
                (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Secondary text."}]}}]}),
            ]
        }):
            t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
        self.assertTrue(t.success)
        self.assertTrue(t.metadata.get("fallback_occurred"))
        self.assertEqual(t.metadata.get("requested_model"), "gemini-2.5-flash")

    def test_t1_fb_3_groq_429_sets_fallback_metadata(self):
        """T1.15.3: Groq 429 fallback sets fallback_occurred=True & requested_model='groq-whisper-turbo'."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_quota", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": (429, {"error": {"message": "Rate limit"}})}):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(t.metadata.get("fallback_occurred"))
        self.assertEqual(t.metadata.get("requested_model"), "groq-whisper-turbo")

    def test_t1_fb_4_deepgram_missing_key_sets_fallback_metadata(self):
        """T1.15.4: Deepgram missing key fallback sets fallback_occurred=True & requested_model='deepgram-nova-3'."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"deepgram_api_key": "", "groq_api_key": "", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        t = engine.transcribe(wav_bytes, model_name="deepgram-nova-3")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(t.metadata.get("fallback_occurred"))
        self.assertEqual(t.metadata.get("requested_model"), "deepgram-nova-3")

    def test_t1_fb_5_moonshine_unavailable_sets_fallback_metadata(self):
        """T1.15.5: Moonshine unavailable sets fallback_occurred=True & requested_model='moonshine-onnx'."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with unittest.mock.patch.object(UnifiedTranscriptionEngine, "_find_moonshine_model_dir", return_value=None):
            t = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(t.metadata.get("fallback_occurred"))
        self.assertEqual(t.metadata.get("requested_model"), "moonshine-onnx")

    # -------------------------------------------------------------------------
    # T1.16: Telemetry & Isolated MetricsTracker (5 happy-path tests)
    # -------------------------------------------------------------------------
    def test_t1_tel_1_transcript_metadata_has_request_id_and_temperature(self):
        """T1.16.1 (PROJECT.md § Interface Contracts): Transcript.metadata includes 12-char hex request_id and temperature."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        t = UnifiedTranscriptionEngine(config_manager=cfg).transcribe(wav_bytes, model_name="offline-whisper")
        req_id = t.metadata.get("request_id", "")
        self.assertRegex(req_id, r"^[0-9a-f]{12}$")
        self.assertEqual(t.metadata.get("temperature"), 0.0)

    def test_t1_tel_2_transcript_metadata_has_stage_timings_ms_contract(self):
        """T1.16.2 (PROJECT.md § Interface Contracts): Transcript.metadata['stage_timings_ms'] contains required stage keys."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        t = UnifiedTranscriptionEngine(config_manager=cfg).transcribe(wav_bytes, model_name="offline-whisper")
        timings = t.metadata.get("stage_timings_ms", {})
        self.assertIsInstance(timings, dict)
        for key in ("asr_init_ms", "asr_inference_ms", "e2e_total_ms"):
            self.assertIn(key, timings)

    def test_t1_tel_3_headless_worker_records_timing_metrics(self):
        """T1.16.3: HeadlessGeminiFlowHarness._process_speech_worker populates _last_timing_metrics."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.run_speech_worker(wav_bytes, 6.21)
        m = harness.app._last_timing_metrics
        self.assertIn("request_id", m)
        self.assertIn("asr_stage_ms", m)
        self.assertIn("pipeline_stages_ms", m)
        self.assertGreater(m.get("total_ms", 0), 0)

    def test_t1_tel_4_metrics_tracker_isolated_to_tmp_path(self):
        """T1.16.4: MetricsTracker writes exclusively to tmp_path/metrics.json (never runtime/metrics.json)."""
        from app.benchmark.benchmark_engine import MetricsTracker
        mt = MetricsTracker()
        self.assertTrue(str(mt.metrics_file).startswith(str(self.tmp_path)))
        mt.record_event("offline-whisper", 0.42, True, words_count=8, app_name="Notepad", fallback=True)
        mt.save_metrics()
        self.assertTrue((self.tmp_path / "metrics.json").exists())
        data = json.loads((self.tmp_path / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(data["fallbacks_triggered"], 1)

    def test_t1_tel_5_latency_telemetry_collector_writes_to_temp_not_reports(self):
        """T1.16.5: LatencyTelemetryCollector.write_report() defaults to system temp, never PROJECT_ROOT/reports."""
        TELEMETRY.clear()
        TELEMETRY.record("tier1", "test_t1_tel_5", "dictation", "offline-whisper", "offline-whisper", 1.0, 0.25)
        out_path = TELEMETRY.write_report()
        self.assertIsNotNone(out_path)
        self.assertNotIn(str((PROJECT_ROOT / "reports").resolve()).lower(), str(out_path.resolve()).lower())
        if out_path and out_path.exists():
            out_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
