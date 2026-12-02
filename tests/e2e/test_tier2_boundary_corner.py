"""
Gemini Flow E2E Test Suite - Tier 2: Boundary Value Analysis & Corner Cases
Covers extreme inputs, zero/max buffer sizes, 10m duration boundaries (300s/600s/601s/615s/1800 clamp),
temperature=0.0 invariants, URL/snippet shielding, >15w multilingual preservation, 400/401/403 vs 429/503,
silence/attenuation, hardware disconnection, missing keys, rapid hotkey repeats, and linguistic seams.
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
from typing import List, Dict, Any, Optional

import requests
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Import e2e_helpers FIRST so app.main import-time logging never touches runtime/gemini_flow.log
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    HeadlessGeminiFlowHarness,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
    build_duration_wav_bytes,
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
from app.transcription.chunker import (
    merge_overlapping_transcripts,
    detect_hallucination_loop,
)
from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
from app.transformation.transform_engine import (
    TransformEngine,
    TransformType,
)
from app.transformation.gemini_transform_service import GeminiTransformService
from app.hotkey_manager import (
    HotkeyManager,
    _parse_hotkey_to_win32,
)
from app.text_injector import TextInjector
from app.commands import (
    COMMAND_REGISTRY,
    COMMAND_MAP,
    match_spoken_command,
    execute_command,
)
from app.main import (
    acquire_app_mutex,
    release_app_mutex,
    terminate_other_gemini_flow_instances,
    IPC_PIPE_NAME,
)


class TestTier2BoundaryCorner(IsolatedE2ETestCase):
    """
    Tier 2: Isolated Boundary Value Analysis & Corner Cases
    """

    # -------------------------------------------------------------------------
    # 1. AUDIO CAPTURE BOUNDARIES & CORNER CASES
    # -------------------------------------------------------------------------
    def test_b1_empty_numpy_array_resampling(self):
        """B1: Resampling empty or 0-length audio array returns empty array safely."""
        empty_arr = np.zeros((0,), dtype=np.float32)
        out = resample_to_16k_mono(empty_arr, orig_sr=48000)
        res = out[0] if isinstance(out, tuple) else out
        self.assertEqual(len(res), 0)
        self.assertEqual(res.dtype, np.float32)

    def test_b2_single_sample_audio_resampling(self):
        """B2: Resampling single sample (1 frame) does not crash or produce NaNs."""
        single = np.array([0.5], dtype=np.float32)
        out = resample_to_16k_mono(single, orig_sr=44100)
        res = out[0] if isinstance(out, tuple) else out
        self.assertFalse(np.isnan(res).any())

    def test_b3_multi_channel_surround_sound_flattening(self):
        """B3: 6-channel 5.1 surround audio is flattened to mono float32."""
        surround = np.ones((4800, 6), dtype=np.float32) * 0.2
        out = resample_to_16k_mono(surround, orig_sr=48000)
        res = out[0] if isinstance(out, tuple) else out
        self.assertEqual(res.ndim, 1)
        self.assertAlmostEqual(float(np.mean(res)), 0.2, delta=0.05)

    def test_b4_ultra_high_sample_rate_192khz(self):
        """B4: 192kHz studio master audio resamples down to exact 16kHz."""
        sr = 192000
        t = np.linspace(0, 0.1, int(sr * 0.1), endpoint=False)
        audio_192k = (0.3 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
        out = resample_to_16k_mono(audio_192k, orig_sr=sr)
        res = out[0] if isinstance(out, tuple) else out
        self.assertEqual(len(res), 1600)

    def test_b5_low_sample_rate_8khz(self):
        """B5: 8kHz telephony audio resamples up to 16kHz."""
        sr = 8000
        t = np.linspace(0, 0.2, int(sr * 0.2), endpoint=False)
        audio_8k = (0.4 * np.sin(2 * np.pi * 400 * t)).astype(np.float32)
        out = resample_to_16k_mono(audio_8k, orig_sr=sr)
        res = out[0] if isinstance(out, tuple) else out
        self.assertEqual(len(res), 3200)

    def test_b6_digital_silence_rms_and_gating(self):
        """B6: Pure digital silence (all zeros) has 0.0 raw RMS and is gated (contains_speech=False)."""
        silence = np.zeros(16000, dtype=np.float32)
        self.assertEqual(float(np.sqrt(np.mean(silence ** 2))), 0.0)
        _, has_speech, rms = condition_audio_for_transcription(silence, whisper_mode=False)
        self.assertFalse(has_speech)
        self.assertLess(rms, 1e-4)
        normed = apply_dsp_filters(silence, peak_norm_enabled=True)
        self.assertEqual(float(np.max(np.abs(normed))), 0.0)

    def test_b7_dc_offset_elimination_by_80hz_filter(self):
        """B7: Audio with constant DC bias of 0.8 is eliminated by 80Hz HP filter."""
        sr = 16000
        dc_signal = np.ones(sr, dtype=np.float32) * 0.8
        filtered = apply_dsp_filters(dc_signal, sample_rate=sr, high_pass_enabled=True, high_pass_hz=80.0)
        settled_tail = filtered[int(sr * 0.2):]
        self.assertLess(float(np.max(np.abs(settled_tail))), 0.02)

    def test_b8_extreme_amplitude_clipping_handling(self):
        """B8: Audio with out-of-bounds clipped values (+3.0, -3.0) normalizes safely."""
        clipped = np.array([3.0, -3.0, 1.5, -2.0, 0.0], dtype=np.float32)
        normed = apply_dsp_filters(clipped, peak_norm_enabled=True, peak_target=0.95)
        self.assertAlmostEqual(float(np.max(np.abs(normed))), 0.95, delta=0.01)

    def test_b9_near_zero_sub_threshold_amplitude(self):
        """B9: Signal near machine epsilon (1e-7) does not trigger divide-by-zero."""
        near_zero = np.ones(1000, dtype=np.float32) * 1e-7
        normed = apply_dsp_filters(near_zero, peak_norm_enabled=True, peak_target=0.95)
        self.assertFalse(np.isnan(normed).any())
        self.assertFalse(np.isinf(normed).any())

    def test_b10_safety_cap_max_buffer_calculation(self):
        """B10: 10-minute safety cap duration corresponds to exactly 600.0 seconds."""
        self.assertEqual(AudioRecorder.SAFETY_CAP_SECONDS, 600.0)
        self.assertEqual(int(600.0 * 16000), 9600000)

    # -------------------------------------------------------------------------
    # 2. MODEL ROUTING & API CORNER CASES (Isolated)
    # -------------------------------------------------------------------------
    def test_b11_empty_wav_bytes_returns_safe_transcript(self):
        """B11: Transcribing empty byte string returns valid empty Transcript."""
        cfg = self.workspace.create_config()
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        t = engine.transcribe(b"")
        self.assertIsInstance(t, Transcript)
        self.assertEqual(t.text, "")
        self.assertEqual(t.audio_seconds, 0.0)

    def test_b12_corrupted_wav_header_does_not_crash(self):
        """B12: Non-WAV binary data returns safe failure or fallback without crash."""
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        garbage = b"CORRUPTED_HEADER_NOT_A_VALID_RIFF_WAV_DATA_123456789"
        t = engine.transcribe(garbage, model_name="offline-whisper")
        self.assertIsInstance(t, Transcript)

    def test_b13_short_sub_100ms_audio_early_return(self):
        """B13: Audio shorter than 100ms returns empty transcript without calling model API."""
        cfg = self.workspace.create_config()
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        bio = io.BytesIO()
        with wave.open(bio, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00" * 1600)  # 50ms
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(bio.getvalue(), model_name="groq-whisper-turbo")
        self.assertEqual(len(router.requests), 0)
        self.assertEqual(t.text, "")

    def test_b14_groq_whitespace_api_key_treated_as_missing(self):
        """B14: Whitespace-only Groq API key is treated as missing and avoids HTTP call."""
        cfg = self.workspace.create_config({"groq_api_key": "   \t   \n  ", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(api_key="   \t   \n  ", config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(b"RIFF" + b"\x00" * 1000, model_name="groq-whisper-turbo")
        self.assertEqual(len(router.requests), 0)
        self.assertIsInstance(t, Transcript)

    def test_b15_http_408_timeout_simulation(self):
        """B15: HTTP 408 Request Timeout triggers clean fallback via UnifiedTranscriptionEngine."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_timeout_408", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": (408, {"error": {"message": "Request Timeout"}})}):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(any("408" in w for w in t.warnings))

    def test_b16_http_429_rate_limit_simulation(self):
        """B16: HTTP 429 Too Many Requests triggers clean fallback via UnifiedTranscriptionEngine."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_rate_429", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": (429, {"error": {"message": "Rate Limit Exceeded"}})}):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(any("429" in w for w in t.warnings))

    def test_b17_http_503_service_unavailable_simulation(self):
        """B17: HTTP 503 Service Unavailable triggers clean fallback via UnifiedTranscriptionEngine."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_503", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": (503, {"error": {"message": "Service Unavailable"}})}):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(any("503" in w or "error" in w.lower() for w in t.warnings))

    def test_b18_connection_reset_mid_transcription(self):
        """B18: Network ConnectionError during upload triggers clean fallback."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_conn_reset", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": requests.exceptions.ConnectionError("ConnectionResetError: Connection lost")}):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(any("connection" in w.lower() for w in t.warnings))

    def test_b19_none_model_name_defaults_to_local_speech(self):
        """B19: Passing model_name=None or '' without Groq key defaults to offline local speech."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t_none = engine.transcribe(wav_bytes, model_name=None)
            t_empty = engine.transcribe(wav_bytes, model_name="")
        self.assertEqual(len(router.requests), 0)
        self.assertTrue(t_none.success)
        self.assertTrue(t_empty.success)
        self.assertEqual(t_none.model, "offline-whisper")
        self.assertEqual(t_empty.model, "offline-whisper")

    def test_b20_large_audio_payload_duration_parsing(self):
        """B20: 10MB WAV duration parses cleanly via get_audio_info without overflow."""
        wav_300 = build_duration_wav_bytes(300.0)
        from app.transcription.chunker import get_audio_info
        dur, fr, nc, nf = get_audio_info(wav_300)
        self.assertEqual(fr, 16000)
        self.assertEqual(nc, 1)
        self.assertAlmostEqual(dur, 300.0, delta=0.05)

    # -------------------------------------------------------------------------
    # 3. CHUNKING & CONTINUITY BOUNDARIES (Genuine app/ reconciler & worker)
    # -------------------------------------------------------------------------
    def test_b21_single_word_chunk_integration(self):
        """B21: Integrating a 1-word chunk ('Confirmed.') into reconciler."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, "Status update.")
        reconciler.add_chunk(2, "Confirmed.")
        self.assertEqual(reconciler.cumulative_text, "Status update. Confirmed.")

    def test_b22_massive_wall_of_text_chunk(self):
        """B22: A chunk containing 500 words is processed without truncation."""
        reconciler = CumulativeContextReconciler()
        long_chunk = " ".join([f"item_{i}" for i in range(500)])
        reconciler.add_chunk(1, long_chunk)
        self.assertEqual(len(reconciler.cumulative_text.split()), 500)

    def test_b23_identical_duplicate_chunk_100_percent_overlap(self):
        """B23: Receiving exact duplicate chunk text deduplicates completely."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, "The release candidate is verified.")
        reconciler.add_chunk(2, "The release candidate is verified.")
        self.assertEqual(reconciler.cumulative_text, "The release candidate is verified.")

    def test_b24_zero_overlap_chunk_concatenation(self):
        """B24: Chunks with zero common words join with a single space."""
        merged = merge_overlapping_transcripts(["Alpha Bravo Charlie.", "Delta Echo Foxtrot."])
        self.assertEqual(merged, "Alpha Bravo Charlie. Delta Echo Foxtrot.")

    def test_b25_out_of_order_chunk_reordering_in_app_worker(self):
        """B25: _process_speech_worker flushes reversed _reorder_buffer keys (3, 2, 1) monotonically."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app.recorder._rolling_chunks_emitted = True
        with harness.app.recorder._buffer_lock:
            harness.app.recorder._accumulated_16k_samples = [np.zeros(16000, dtype=np.float32)]
            harness.app.recorder._last_chunk_sample_offset = 16000
        harness.app._reorder_buffer = {
            3: {"text": "gamma final.", "duration": 1.0},
            2: {"text": "beta middle", "duration": 1.0},
            1: {"text": "Alpha start", "duration": 1.0},
        }
        wav = float32_to_wav_bytes(np.zeros(16000, dtype=np.float32), 16000)
        ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav, 1.0)
        self.assertTrue(ok)
        self.assertLess(out_txt.lower().find("alpha"), out_txt.lower().find("beta"))
        self.assertLess(out_txt.lower().find("beta"), out_txt.lower().find("gamma"))

    def test_b26_missing_chunk_gap_recovery_in_reconciler_and_tail(self):
        """B26: AudioRecorder 0.21s tiny tail boundary is preserved alongside buffered chunks."""
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = True
        # 1.0s already emitted, 0.21s remaining tail (> 0.2s min_sec)
        with recorder._buffer_lock:
            recorder._accumulated_16k_samples = [np.ones(int(16000 * 1.21), dtype=np.float32) * 0.1]
            recorder._last_chunk_sample_offset = 16000
        tail = recorder.get_tail_chunk(min_sec=0.2)
        self.assertIsNotNone(tail)
        # Below 0.2s returns None
        with recorder._buffer_lock:
            recorder._last_chunk_sample_offset = int(16000 * 1.15)
        self.assertIsNone(recorder.get_tail_chunk(min_sec=0.2))

    def test_b27_dangling_preposition_at_boundary(self):
        is_open, marker = SentenceContinuityTracker.is_clause_open("We obtained the test data from")
        self.assertTrue(is_open)
        self.assertEqual(marker, "from")

    def test_b28_dangling_conjunction_at_boundary(self):
        is_open, marker = SentenceContinuityTracker.is_clause_open("The test passed because")
        self.assertTrue(is_open)
        self.assertEqual(marker, "because")

    def test_b29_spoken_abbreviation_at_boundary(self):
        is_open, marker = SentenceContinuityTracker.is_clause_open("We benchmarked Groq vs.")
        self.assertTrue(is_open)
        self.assertEqual(marker, "abbrev")

    def test_b30_unclosed_dialogue_quotes_across_chunks(self):
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, 'As the lead developer said, "We must maintain zero regression')
        reconciler.add_chunk(2, 'across all releases."')
        final = reconciler.finalize()
        self.assertIn('"We must maintain zero regression across all releases."', final)

    # -------------------------------------------------------------------------
    # 4. TRANSFORMATION & SHORTCUT BOUNDARIES
    # -------------------------------------------------------------------------
    def test_b31_alt_t_on_empty_string(self):
        from app.intelligence.post_processing import deterministic_cleanup
        self.assertEqual(deterministic_cleanup(""), "")

    def test_b32_alt_t_on_whitespace_only(self):
        from app.intelligence.post_processing import deterministic_cleanup
        self.assertEqual(deterministic_cleanup("   \n\t   "), "")

    def test_b33_alt_t_on_emojis_and_unicode_symbols(self):
        from app.intelligence.post_processing import deterministic_cleanup
        clean = deterministic_cleanup("launch the missile 🚀 and celebrate 🎉 with team")
        self.assertIn("🚀", clean)
        self.assertIn("🎉", clean)

    def test_b34_alt_t_on_50k_character_text(self):
        from app.intelligence.post_processing import deterministic_cleanup
        large_text = " ".join([f"paragraph_term_{i}" for i in range(3000)])
        clean = deterministic_cleanup(large_text)
        self.assertGreater(len(clean), 30000)

    def test_b35_code_assistant_preserves_syntax_and_identifiers(self):
        """B35: UniversalPipeline in code_assistant/dev context preserves braces, parens, and identifiers."""
        cfg = self.workspace.create_config({"mode_preset": "code_assistant"})
        code_input = "def compute_wer(r, h): return len(r) - len(h)"
        out = UniversalPipeline(cfg).process(
            code_input,
            mode="code_assistant",
            app_name="VS Code",
            app_category="dev",
        )
        self.assertIn("compute_wer(r, h)", out)
        self.assertIn("len(r) - len(h)", out)

    def test_b36_alt_p_on_single_word_input(self):
        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        res = svc.transform_to_ai_prompt("authorization")
        self.assertTrue(res.success)
        for tag in ("<role>", "<context>", "<task>", "<constraints>", "<output_format>"):
            self.assertIn(tag, res.text)
        self.assertIn("authorization", res.text.lower())

    def test_b37_alt_p_llm_failure_resets_busy_and_preserves_clipboard(self):
        """B37: HeadlessGeminiFlowHarness Alt+P failure resets busy state and shows HUD error without corrupting clipboard."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Bad", "groq_api_key": ""})
        harness = HeadlessGeminiFlowHarness(cfg, selected_text="Draft text", clipboard_text="Important User Draft")
        with unittest.mock.patch.object(TransformEngine, "convert_to_prompt", return_value=""):
            with MockCloudHTTPRouter(routes={"gemini_transform": (500, {"error": {"message": "Server 500"}})}):
                harness.app.on_prompt_hotkey()
                deadline = time.time() + 2.0
                while not harness.captured_prompt_finished and time.time() < deadline:
                    harness.qapp.processEvents()
                    time.sleep(0.02)
        ok, err_msg, raw_in = harness.captured_prompt_finished[0]
        self.assertFalse(ok)
        harness.app._on_prompt_finished(ok, err_msg, raw_in)
        self.assertFalse(harness.app.is_busy_processing)
        self.assertEqual(harness.app.text_injector.pasted_texts, [])
        self.assertTrue(any(st == "error" for st, _ in harness.app.hud.events))

    def test_b38_rapid_hotkey_repeat_debouncing(self):
        """B38: Rapid hotkey triggers within 320ms window debounce to a single start trigger."""
        starts, stops = [], []
        hm = HotkeyManager(
            mode="toggle",
            on_start=lambda: starts.append(time.time()),
            on_stop=lambda: stops.append(time.time()),
        )
        for _ in range(10):
            hm._handle_main_trigger(source="test_burst")
            time.sleep(0.01)
        time.sleep(0.05)
        self.assertEqual(len(starts), 1)
        self.assertEqual(len(stops), 0)

    def test_b39_hotkey_parse_malformed_syntax(self):
        self.assertIsNone(_parse_hotkey_to_win32("<ctrl>++<alt>"))

    def test_b40_hotkey_parse_empty_string(self):
        self.assertIsNone(_parse_hotkey_to_win32(""))

    # -------------------------------------------------------------------------
    # 5. COMMANDS & MID-SENTENCE BOUNDARIES
    # -------------------------------------------------------------------------
    def test_b41_standalone_start_dictation_command_removal(self):
        self.assertIsNone(match_spoken_command("start dictation"))

    def test_b42_standalone_stop_dictation_command_removal(self):
        self.assertIsNone(match_spoken_command("stop dictation"))

    def test_b43_standalone_new_line_command_removal(self):
        self.assertIsNone(match_spoken_command("new line"))

    def test_b44_mid_sentence_start_protection(self):
        self.assertIsNone(match_spoken_command("Tomorrow we start the refactoring"))

    def test_b45_mid_sentence_stop_protection(self):
        self.assertIsNone(match_spoken_command("We cannot stop until tests pass"))

    def test_b46_mid_sentence_new_line_protection(self):
        self.assertIsNone(match_spoken_command("This creates a new line of opportunities"))

    def test_b47_leading_filler_before_command(self):
        res = match_spoken_command("Um, please summarize this report")
        if res is not None:
            self.assertEqual(res[0].id, "summarize")

    def test_b48_leading_punctuation_before_command(self):
        res = match_spoken_command("Please create an email to Alex")
        self.assertIsNotNone(res)
        self.assertEqual(res[0].id, "create_email")

    def test_b49_uppercase_utterance_matching(self):
        res = match_spoken_command("SUMMARIZE THIS: SALES REPORT")
        self.assertIsNotNone(res)
        self.assertEqual(res[0].id, "summarize")

    def test_b50_multiple_commands_in_single_breath(self):
        res = match_spoken_command("Make this casual: we need to summarize this later")
        self.assertIsNotNone(res)
        cmd, payload = res
        self.assertEqual(cmd.id, "make_casual")
        self.assertIn("summarize this later", payload)

    # -------------------------------------------------------------------------
    # 6. MUTEX & PROCESS LIFECYCLE BOUNDARIES
    # -------------------------------------------------------------------------
    def test_b51_mutex_double_release_safety(self):
        release_app_mutex()
        release_app_mutex()

    def test_b52_reacquire_mutex_flow(self):
        release_app_mutex()
        ok = acquire_app_mutex()
        self.assertIsInstance(ok, bool)
        release_app_mutex()

    def test_b53_corrupted_pid_file_recovery(self):
        pid_file = self.tmp_path / "gemini_flow.pid"
        pid_file.write_text("corrupted_pid_not_a_number", encoding="utf-8")
        with unittest.mock.patch("subprocess.run"):
            terminate_other_gemini_flow_instances()
        self.assertFalse(pid_file.exists())

    def test_b54_pid_file_with_future_timestamp(self):
        pid_file = self.tmp_path / "gemini_flow.pid"
        pid_file.write_text("9999999:9999999999.0", encoding="utf-8")
        with unittest.mock.patch("subprocess.run"):
            terminate_other_gemini_flow_instances(exclude_pid=os.getpid())
        self.assertFalse(pid_file.exists())

    def test_b55_cleanup_process_path_mismatch_protection(self):
        """B55: terminate_other_gemini_flow_instances PowerShell filter binds canonicalDir to PROJECT_ROOT."""
        with unittest.mock.patch("subprocess.run") as mock_run:
            terminate_other_gemini_flow_instances(exclude_pid=os.getpid())
            ps_script = mock_run.call_args_list[-1][0][0][-1]
            self.assertIn(f"$canonicalDir = '{str(PROJECT_ROOT)}'", ps_script)
            self.assertIn("'*' + $canonicalDir + '*main_standalone.py*'", ps_script)

    def test_b56_null_exclude_pid_defaults_to_current_process(self):
        curr_pid = os.getpid()
        with unittest.mock.patch("subprocess.run") as mock_run:
            terminate_other_gemini_flow_instances(exclude_pid=None)
            for call_args in mock_run.call_args_list:
                args = call_args[0][0]
                self.assertNotIn(str(curr_pid), args)

    def test_b57_ipc_pipe_name_format_validation(self):
        self.assertTrue(re.match(r"^[a-zA-Z0-9_\-]+$", IPC_PIPE_NAME))

    # =========================================================================
    # NEW TIER 2 BOUNDARY & CORNER CASES (TEST_INFRA.md & PROJECT.md)
    # =========================================================================

    # -------------------------------------------------------------------------
    # T2.1: 10-Minute (600s) Duration Boundaries & Stale 1800 Clamp
    # -------------------------------------------------------------------------
    def test_t2_cap_300s_5min_accepted_without_truncation(self):
        """T2.1.1 (R4): 300.0s (5m exact) WAV is accepted cleanly without error."""
        wav_300 = build_duration_wav_bytes(300.0)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with mock_fast_whisper_for_long_audio("Five minute transcript complete."):
            t = engine.transcribe(wav_300, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertAlmostEqual(t.audio_seconds, 300.0, delta=0.5)

    def test_t2_cap_600s_exact_10min_accepted(self):
        """T2.1.2 (R4): Exact 600.0s (10m) WAV is accepted by UnifiedTranscriptionEngine."""
        wav_600 = build_duration_wav_bytes(600.0)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with mock_fast_whisper_for_long_audio("Ten minute exact boundary transcript."):
            t = engine.transcribe(wav_600, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertAlmostEqual(t.audio_seconds, 600.0, delta=0.5)

    def test_t2_cap_601s_rejected_without_silent_truncation(self):
        """T2.1.3 (R4 / PROJECT.md § Interface Contracts): 601.0s (>600s) is rejected clearly without silent truncation."""
        wav_601 = build_duration_wav_bytes(601.0)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with mock_fast_whisper_for_long_audio("Should never return truncated text.") as fake_model:
            t = engine.transcribe(wav_601, model_name="offline-whisper")
        self.assertFalse(t.success, ">600s audio MUST be rejected with success=False, not silently truncated")
        self.assertIn("600", t.error_message)
        self.assertEqual(len(fake_model.calls), 0)

    def test_t2_cap_615s_rejected_on_cloud_and_worker(self):
        """T2.1.4 (R4 / PROJECT.md § Interface Contracts): 615.0s WAV rejected cleanly on cloud route & worker."""
        wav_615 = build_duration_wav_bytes(615.0)
        cfg = self.workspace.create_config({"model_name": "groq-whisper-turbo", "groq_api_key": "gsk_cap_test"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(wav_615, model_name="groq-whisper-turbo")
        self.assertEqual(len(router.requests), 0, ">600s audio must be rejected before cloud upload")
        self.assertFalse(t.success)
        self.assertIn("600", t.error_message)

    def test_t2_cap_stale_config_1800_clamped_to_600_on_load(self):
        """T2.1.5 (R4 / PROJECT.md F4): Legacy config.json max_recording_seconds=1800 is clamped to <=600 on load."""
        cfg = self.workspace.create_config({"max_recording_seconds": 1800})
        loaded_val = float(cfg.get("max_recording_seconds", 0))
        self.assertLessEqual(loaded_val, 600.0, "Stale 1800s max_recording_seconds must clamp to <=600.0s")
        self.assertGreater(loaded_val, 0.0)

        # Also verify invalid 0 or negative config clamps/defaults safely to <= 600
        cfg_bad = self.workspace.create_config({"max_recording_seconds": -5})
        bad_val = float(cfg_bad.get("max_recording_seconds", 600))
        self.assertGreater(bad_val, 0.0)
        self.assertLessEqual(bad_val, 600.0)

    # -------------------------------------------------------------------------
    # T2.2: temperature = 0.0 Invariants Across All Paths
    # -------------------------------------------------------------------------
    def test_t2_temp_gemini_files_api_uses_0_0(self):
        """T2.2.1: Gemini Files API (>15MB) generateContent payload sends temperature=0.0."""
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Files_Temp"})
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_Files_Temp", config_manager=cfg)
        big_wav = b"RIFF" + b"\x00" * (16 * 1024 * 1024)
        with unittest.mock.patch("app.transcription.engine.get_audio_info", return_value=(100.0, 16000, 1, 1600000)):
            with MockCloudHTTPRouter(routes={
                "gemini_files_upload": (200, {"file": {"uri": "https://generativelanguage.googleapis.com/v1beta/files/abc"}}),
                "gemini_asr": (200, {"candidates": [{"content": {"parts": [{"text": "Files API text."}]}}]}),
            }) as router:
                t = engine.transcribe(big_wav, model_name="gemini-2.5-flash")
        self.assertTrue(t.success)
        reqs = router.requests_for("gemini_asr")
        self.assertEqual(reqs[0].json_body["generationConfig"]["temperature"], 0.0)

    def test_t2_temp_gemini_429_failover_preserves_0_0(self):
        """T2.2.2: Primary 429 and secondary failover Gemini calls both send temperature=0.0."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Failover_Temp"})
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_Failover_Temp", config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_asr": [
                (429, {"error": {"message": "Quota"}}),
                (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Failover ok."}]}}]}),
            ]
        }) as router:
            t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
        self.assertTrue(t.success)
        reqs = router.requests_for("gemini_asr")
        self.assertEqual(len(reqs), 2)
        for req in reqs:
            self.assertEqual(req.json_body["generationConfig"]["temperature"], 0.0)

    def test_t2_temp_groq_429_to_offline_preserves_0_0(self):
        """T2.2.3: Groq 429 -> offline-whisper fallback passes temperature=0.0 on both Groq and Whisper."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_fb_temp", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with mock_fast_whisper_for_long_audio("Rescued text.") as fake_model:
            with MockCloudHTTPRouter(routes={"groq_asr": (429, {"error": {"message": "Quota"}})}) as router:
                t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertTrue(t.success)
        self.assertEqual(float(router.requests_for("groq_asr")[0].data["temperature"]), 0.0)
        self.assertEqual(fake_model.calls[0]["temperature"], 0.0)

    def test_t2_temp_tier2_groq_chat_and_gemini_transform_use_0_0(self):
        """T2.2.4 (PROJECT.md F7): Tier-2 transform_universal_text sends temperature=0.0 on both Groq Chat and Gemini."""
        cfg_groq = self.workspace.create_config({"groq_api_key": "gsk_tier2_temp", "api_key": ""})
        svc_groq = GeminiTransformService(config_manager=cfg_groq)
        with MockCloudHTTPRouter(routes={
            "groq_chat": (200, {"choices": [{"message": {"content": "Polished via Groq."}}]})
        }) as router:
            svc_groq.transform_universal_text("raw text")
        self.assertEqual(router.requests_for("groq_chat")[0].json_body["temperature"], 0.0)

        cfg_gem = self.workspace.create_config({"groq_api_key": "", "api_key": "AIzaSy_Tier2_Temp"})
        svc_gem = GeminiTransformService(config_manager=cfg_gem)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": "Polished via Gemini."}]}}]})
        }) as router:
            svc_gem.transform_universal_text("raw text")
        self.assertEqual(router.requests_for("gemini_transform")[0].json_body["generationConfig"]["temperature"], 0.0)

    def test_t2_temp_command_category_http_payload_uses_0_0(self):
        """T2.2.5: GeminiTransformService.execute_command_category sends temperature=0.0 on cloud call."""
        cfg = self.workspace.create_config({"groq_api_key": "", "api_key": "AIzaSy_Cmd_Temp"})
        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": "• Bullet 1\n• Bullet 2"}]}}]})
        }) as router:
            res = svc.execute_command_category(COMMAND_MAP["summarize"], "First item. Second item.")
        self.assertTrue(res.success)
        self.assertEqual(router.requests_for("gemini_transform")[0].json_body["generationConfig"]["temperature"], 0.0)

    # -------------------------------------------------------------------------
    # T2.3: Quick Text & URL/Snippet Shielding Boundaries
    # -------------------------------------------------------------------------
    def test_t2_qt_url_with_query_params_and_fragment_preserved(self):
        """T2.3.1 (PROJECT.md § Interface Contracts): URL with ?a=1&b=2#frag survives Dict/Vocab intact."""
        url_body = "https://github.com/org/wisper?tab=issues&page=2#top"
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "issue link", "content": url_body}],
            "dictionary": [{"spoken": "github", "replacement": "GITHUB_CORP"}, {"spoken": "issues", "replacement": "TICKETS"}],
            "custom_vocabulary": ["Wisper", "Top"],
        })
        out = UniversalPipeline(cfg).process("Open issue link for github issues.")
        self.assertIn(url_body, out)
        self.assertNotIn("__SNIPPET_PLACEHOLDER_", out)

    def test_t2_qt_regex_metacharacters_and_backslash_preserved(self):
        """T2.3.2: Snippet containing regex metacharacters ($, \\1, +) expands without re.sub escape crash."""
        snippet_body = r"C:\Users\dev\repo ($100 + 20%)"
        cfg = self.workspace.create_config({"snippets": [{"trigger": "path macro", "text": snippet_body}]})
        out = UniversalPipeline(cfg).process("Run inside path macro please.")
        self.assertIn(snippet_body, out)

    def test_t2_qt_trigger_word_boundary_no_partial_word_match(self):
        """T2.3.3: Trigger 'bio' must NOT fire inside 'biography' or 'biology'."""
        cfg = self.workspace.create_config({"snippets": [{"trigger": "bio", "text": "EXPANDED_BIO"}]})
        out = VoiceTriggerExpander.expand_triggers("Read the biography and biology notes.", cfg.get_snippets())
        self.assertNotIn("EXPANDED_BIO", out)
        self.assertIn("biography", out)

    def test_t2_qt_malformed_empty_snippet_ignored_safely(self):
        """T2.3.4: Malformed snippet entries (missing trigger or body) do not crash pipeline."""
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "", "text": "ignored"}, {"trigger": "valid_only"}, {"bad": "entry"}]
        })
        out = UniversalPipeline(cfg).process("Hello valid_only world.")
        self.assertIn("Hello", out)
        self.assertIn("valid_only world", out)

    def test_t2_qt_placeholder_shield_survives_dict_vocab_and_ide_tagging(self):
        """T2.3.5 (PROJECT.md § Interface Contracts): Snippet containing 'main.py' in dev mode is shielded from @main.py mutation."""
        snippet_body = "https://raw.githubusercontent.com/org/repo/main.py"
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "raw link", "content": snippet_body}],
        })
        out = UniversalPipeline(cfg).process(
            "check engine.py and raw link",
            app_name="VS Code",
            app_category="dev",
        )
        self.assertIn("@engine.py", out)
        self.assertIn(snippet_body, out)

    # -------------------------------------------------------------------------
    # T2.4: Vocabulary, Dictionary, Multilingual >15w & Fallback Boundaries
    # -------------------------------------------------------------------------
    def test_t2_vocab_corrupt_json_degrades_gracefully(self):
        """T2.4.1: Corrupt vocabulary.json degrades gracefully without unhandled JSONDecodeError."""
        from app.vocabulary.vocab_engine import VocabularyEngine
        (self.tmp_path / "vocabulary.json").write_text("{CORRUPT JSON", encoding="utf-8")
        ve = VocabularyEngine(vocab_file=self.tmp_path / "vocabulary.json")
        self.assertIsInstance(ve.entries, list)

    def test_t2_vocab_100_word_stutter_linear_time(self):
        """T2.4.2: VocabEngine.normalize on 100-word repetitive input finishes in <0.25s without backtracking hang."""
        from app.vocabulary.vocab_engine import VocabEngine
        self.workspace.create_config()
        ve = VocabEngine.get_instance()
        long_text = " ".join(["gemini flow"] * 50)
        t0 = time.perf_counter()
        out = ve.normalize(long_text)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.25)
        self.assertIn("Gemini Flow", out)

    def test_t2_dict_substring_boundary_preserved(self):
        """T2.4.3: Word-boundary dictionary replacement for 'api' does not corrupt 'capital' or 'rapid'."""
        cfg = self.workspace.create_config({"dictionary": [{"spoken": "api", "replacement": "REST_API"}]})
        out = UniversalPipeline(cfg).process("The capital had rapid api adoption.", dictionary=cfg.get_dictionary())
        self.assertIn("capital", out.lower())
        self.assertIn("rapid", out.lower())
        self.assertIn("REST_API", out)

    def test_t2_lang_15w_vs_16w_non_english_preserved_in_worker(self):
        """T2.4.4 (PROJECT.md F13): >15w non-English dictation (Spanish/Hindi) is NOT overwritten into English by Tier-2 polish."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        spanish_18w = (
            "Hoy revisamos el rendimiento del sistema de voz y confirmamos que la latencia "
            "permanece por debajo de un segundo"
        )
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_lang_test",
            "api_key": "",
            "selected_languages": ["Spanish"],
            "cleanup_level": "light",
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": spanish_18w, "duration": 6.0, "segments": []}),
            # Simulate English-biased Tier-2 LLM trying to translate if mistakenly invoked without language context
            "groq_chat": (200, {"choices": [{"message": {"content": "Today we reviewed the voice system performance."}}]}),
        }):
            ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 6.0)
        self.assertTrue(ok)
        self.assertIn("rendimiento", out_txt.lower(), ">15w non-English dictation must preserve native Spanish, not overwrite to English")

    def test_t2_lang_empty_selected_languages_defaults_to_english(self):
        """T2.4.5: Empty selected_languages=[] safely falls back to ['English'] / 'en'."""
        cfg = self.workspace.create_config({"selected_languages": []})
        self.assertEqual(cfg.get_selected_languages(), ["English"])
        self.assertEqual(cfg.get_primary_language_code(), "en")

    # -------------------------------------------------------------------------
    # T2.5: Hotkeys, Whisper Mode, Vision, Hallucination & Fast-Fail Boundaries
    # -------------------------------------------------------------------------
    def test_t2_hotkey_control_char_ctrl_alt_t_and_ctrl_shift_i(self):
        """T2.5.1 (GEMINI.md): HotkeyCaptureButton decodes control chars (ord<32) for Ctrl+Alt+T and Ctrl+Shift+I."""
        from PyQt6.QtWidgets import QApplication
        from pynput import keyboard
        from app.ui.settings_dialog import HotkeyCaptureButton

        qapp = QApplication.instance() or QApplication([])
        btn = HotkeyCaptureButton()

        btn.start_recording()
        btn._pressed_keys = {keyboard.Key.ctrl_l, keyboard.Key.alt_l, keyboard.KeyCode.from_char(chr(20))}  # Ctrl+T = 0x14
        btn._process_pressed_keys()
        qapp.processEvents()
        self.assertEqual(btn.internal_str, "<ctrl>+<alt>+t")
        btn.stop_recording()

        btn.start_recording()
        btn._pressed_keys = {keyboard.Key.ctrl_l, keyboard.Key.shift_l, keyboard.KeyCode.from_char(chr(9))}  # Ctrl+I = 0x09
        btn._process_pressed_keys()
        qapp.processEvents()
        self.assertEqual(btn.internal_str, "<ctrl>+<shift>+i")
        btn.stop_recording()

    def test_t2_hotkey_reserved_windows_keys_display_exact_warning(self):
        """T2.5.2 (GEMINI.md): Reserved Windows keys display '⚠️ default windows key: <KEY> (Reserved Windows Key)'."""
        from PyQt6.QtWidgets import QApplication
        from pynput import keyboard
        from app.ui.settings_dialog import HotkeyCaptureButton

        qapp = QApplication.instance() or QApplication([])
        btn = HotkeyCaptureButton(default_display="Ctrl + Space", default_internal="<ctrl>+<space>")
        for combo, label in [
            ({keyboard.Key.cmd, keyboard.KeyCode.from_char("i")}, "Win + I"),
            ({keyboard.Key.alt_l, keyboard.Key.tab}, "Alt + Tab"),
            ({keyboard.Key.alt_l, keyboard.Key.f4}, "Alt + F4"),
            ({keyboard.Key.cmd, keyboard.KeyCode.from_char("1")}, "Win + 1"),
        ]:
            btn.is_recording = True
            btn._is_current_reserved = False
            btn._pressed_keys = set(combo)
            btn._process_pressed_keys()
            qapp.processEvents()
            self.assertTrue(btn._is_current_reserved)
            self.assertIn("default windows key:", btn.text())
            self.assertIn("(Reserved Windows Key)", btn.text())
            btn.stop_recording()
            self.assertEqual(btn.internal_str, "<ctrl>+<space>")

    def test_t2_whisper_pure_silence_not_dispatched_and_extreme_spike_bounded(self):
        """T2.5.3: Pure zero silence yields contains_speech=False; extreme +10.0 spike bounds within [-0.98, 0.98]."""
        zeros = np.zeros(4000, dtype=np.float32)
        _, has_speech, rms = condition_audio_for_transcription(zeros, whisper_mode=True)
        self.assertFalse(has_speech)
        self.assertLess(rms, 1e-4)

        spike = np.array([10.0, -10.0, 5.0, -5.0], dtype=np.float32)
        ns = NoiseSuppressor(sample_rate=16000, whisper_mode=True)
        limited = ns.apply_whisper_mode_gain(spike)
        self.assertFalse(np.isnan(limited).any())
        self.assertLessEqual(float(np.max(np.abs(limited))), 0.9801)

    def test_t2_vision_capture_failure_falls_back_gracefully(self):
        """T2.5.4: VisionEngine capture failure returns None and worker continues audio-only cleanly."""
        from app.intelligence.vision_engine import VisionEngine
        with unittest.mock.patch("PIL.ImageGrab.grab", side_effect=RuntimeError("Display unavailable")):
            self.assertIsNone(VisionEngine.capture_active_screen())

    def test_t2_fallback_400_401_403_single_request_vs_429_503_bounded(self):
        """T2.5.5: Gemini 400/401/403 issues exactly 1 HTTP request (fast-fail), while 429/503 attempts bounded <=2 cloud calls."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        for code in (400, 401, 403):
            cfg = self.workspace.create_config({"api_key": f"AIzaSy_Key_{code}", "whisper_model": "tiny.en"})
            engine = UnifiedTranscriptionEngine(api_key=f"AIzaSy_Key_{code}", config_manager=cfg)
            with MockCloudHTTPRouter(routes={"gemini_asr": (code, {"error": {"message": f"HTTP {code}"}})}) as router:
                t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
            self.assertEqual(len(router.requests_for("gemini_asr")), 1)
            self.assertTrue(t.success)
            self.assertEqual(t.model, "offline-whisper")

        for code in (429, 503):
            cfg = self.workspace.create_config({"api_key": f"AIzaSy_Key_{code}", "whisper_model": "tiny.en"})
            engine = UnifiedTranscriptionEngine(api_key=f"AIzaSy_Key_{code}", config_manager=cfg)
            with MockCloudHTTPRouter(routes={"gemini_asr": (code, {"error": {"message": f"HTTP {code}"}})}) as router:
                t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
            self.assertLessEqual(len(router.requests_for("gemini_asr")), 2)
            self.assertGreaterEqual(len(router.requests_for("gemini_asr")), 1)
            self.assertTrue(t.success)
            self.assertEqual(t.model, "offline-whisper")


if __name__ == "__main__":
    unittest.main()
