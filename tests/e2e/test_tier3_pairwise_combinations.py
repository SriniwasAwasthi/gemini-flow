"""
Gemini Flow E2E Test Suite - Tier 3: Pairwise Combinations
Systematic 2-way combinatorial interaction testing across major system dimensions:
1. Microphone Device Types x Model Routing Engines (4 devices x 3 models = 12 pairs)
2. Shortcut Pipelines x Clipboard States (2 shortcuts x 4 clipboard states = 8 pairs)
3. Streaming Dictation Pipeline x Background Worker Threading Patterns (4 pairs)
4. Feature Cross-Interactions: QuickText/Vocab/Modes x AppCategories, Provider x Error,
   WhisperMode x DSP, Vision x Streaming/Model, ActionCommand x Terminal, Multilingual x Dict (21 pairs)

Total: 45 cross-feature interaction verification tests.
"""
import io
import os
import re
import sys
import time
import wave
import unittest
import unittest.mock
from pathlib import Path
from typing import Dict, Any, Optional, List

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
    float32_to_wav_bytes,
    load_wav_float32,
)

from app.audio_recorder import (
    AudioRecorder,
    resample_to_16k_mono,
)
from app.audio.noise_suppressor import condition_audio_for_transcription
from app.transcription.contract import Transcript
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.context_reconciler import CumulativeContextReconciler
from app.transcription.universal_pipeline import UniversalPipeline
from app.transformation.transform_engine import TransformType
from app.transformation.gemini_transform_service import GeminiTransformService
from app.text_injector import TextInjector


def generate_simulated_mic_audio(sample_rate: int, channels: int, duration_sec: float = 1.5) -> np.ndarray:
    """Generates realistic simulated mic audio from speech clip resampled to target device rate/channels."""
    from scipy import signal
    import math
    speech_f32, src_sr = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
    max_src_samples = int(min(len(speech_f32), src_sr * duration_sec))
    speech_slice = speech_f32[:max_src_samples]
    if sample_rate != src_sr:
        gcd = math.gcd(src_sr, sample_rate)
        tone = signal.resample_poly(speech_slice, sample_rate // gcd, src_sr // gcd).astype(np.float32)
    else:
        tone = speech_slice.astype(np.float32)
    if channels == 1:
        return tone
    return np.column_stack([tone] * channels)


class TestTier3PairwiseCombinations(IsolatedE2ETestCase):
    """
    Tier 3: Pairwise Combinatorial Verification (45 Interaction Tests)
    """

    # -------------------------------------------------------------------------
    # PAIR 1: Microphone Devices x Model Routing (12 Combinations)
    # -------------------------------------------------------------------------
    def _run_mic_x_groq(self, sample_rate: int, channels: int, label: str):
        raw_audio = generate_simulated_mic_audio(sample_rate, channels, 1.5)
        resampled = resample_to_16k_mono(raw_audio, sample_rate)
        chunk = resampled[0] if isinstance(resampled, tuple) else resampled
        self.assertEqual(chunk.ndim, 1)
        self.assertAlmostEqual(len(chunk), 24000, delta=16)
        wav_bytes = float32_to_wav_bytes(chunk, sample_rate=16000)

        cfg = self.workspace.create_config({"groq_api_key": "gsk_mock_valid_key"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": f"{label} groq transcription",
                "duration": 1.5,
                "segments": [{"start": 0.0, "end": 1.5, "text": f"{label} groq transcription"}],
            })
        }) as router:
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            self.assertEqual(len(router.requests_for("groq_asr")), 1)
            self.assertTrue(t.success)
            self.assertEqual(t.model, "groq-whisper-turbo")
            self.assertTrue(t.is_fully_covered)

    def _run_mic_x_moonshine(self, sample_rate: int, channels: int):
        raw_audio = generate_simulated_mic_audio(sample_rate, channels, 1.5)
        resampled = resample_to_16k_mono(raw_audio, sample_rate)
        chunk = resampled[0] if isinstance(resampled, tuple) else resampled
        self.assertEqual(chunk.ndim, 1)
        wav_bytes = float32_to_wav_bytes(chunk, sample_rate=16000)

        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
            self.assertEqual(len(router.requests), 0)
            self.assertTrue(t.success)
            self.assertIn(t.model, ("moonshine-onnx", "offline-whisper"))

    def _run_mic_x_offline_whisper(self, sample_rate: int, channels: int):
        raw_audio = generate_simulated_mic_audio(sample_rate, channels, 2.0)
        resampled = resample_to_16k_mono(raw_audio, sample_rate)
        chunk = resampled[0] if isinstance(resampled, tuple) else resampled
        self.assertEqual(chunk.ndim, 1)
        wav_bytes = float32_to_wav_bytes(chunk, sample_rate=16000)

        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with MockCloudHTTPRouter() as router:
            t = engine.transcribe(wav_bytes, model_name="offline-whisper")
            self.assertEqual(len(router.requests), 0)
            self.assertTrue(t.success)
            self.assertEqual(t.model, "offline-whisper")
            self.assertGreater(len(t.text.strip()), 0)

    def test_pair_1_default_mic_x_groq_whisper_turbo(self):
        self._run_mic_x_groq(44100, 1, "Default mic")

    def test_pair_2_default_mic_x_moonshine_onnx(self):
        self._run_mic_x_moonshine(44100, 1)

    def test_pair_3_default_mic_x_offline_faster_whisper(self):
        self._run_mic_x_offline_whisper(44100, 1)

    def test_pair_4_usb_condenser_mic_48k_x_groq_whisper_turbo(self):
        self._run_mic_x_groq(48000, 2, "USB condenser mic")

    def test_pair_5_usb_condenser_mic_48k_x_moonshine_onnx(self):
        self._run_mic_x_moonshine(48000, 2)

    def test_pair_6_usb_condenser_mic_48k_x_offline_faster_whisper(self):
        self._run_mic_x_offline_whisper(48000, 2)

    def test_pair_7_bluetooth_earphones_16k_x_groq_whisper_turbo(self):
        self._run_mic_x_groq(16000, 1, "Bluetooth earphones")

    def test_pair_8_bluetooth_earphones_16k_x_moonshine_onnx(self):
        self._run_mic_x_moonshine(16000, 1)

    def test_pair_9_bluetooth_earphones_16k_x_offline_faster_whisper(self):
        self._run_mic_x_offline_whisper(16000, 1)

    def test_pair_10_studio_highres_mic_96k_x_groq_whisper_turbo(self):
        self._run_mic_x_groq(96000, 2, "Studio mic")

    def test_pair_11_studio_highres_mic_96k_x_moonshine_onnx(self):
        self._run_mic_x_moonshine(96000, 2)

    def test_pair_12_studio_highres_mic_96k_x_offline_faster_whisper(self):
        self._run_mic_x_offline_whisper(96000, 2)

    # -------------------------------------------------------------------------
    # PAIR 2: Shortcuts x Clipboard States (8 Combinations)
    # -------------------------------------------------------------------------
    def test_pair_13_alt_t_x_normal_highlighted_text(self):
        injector = TextInjector()
        with unittest.mock.patch("pyperclip.paste", return_value="yesterday i see the problem"):
            with unittest.mock.patch.object(injector, "focus_target_window"):
                text = injector.get_selected_text(require_selection=False)
                from app.intelligence.post_processing import deterministic_cleanup
                clean = deterministic_cleanup(text)
                self.assertIn("Yesterday", clean)

    def test_pair_14_alt_t_x_empty_clipboard_no_selection(self):
        injector = TextInjector()
        with unittest.mock.patch("pyperclip.paste", return_value=""):
            with unittest.mock.patch.object(injector, "focus_target_window"):
                text = injector.get_selected_text(require_selection=True)
                self.assertEqual(text, "")

    def test_pair_15_alt_t_x_multiparagraph_10kb_text(self):
        para = "We conducted the integration test with zero regression.\n\n" * 150
        from app.intelligence.post_processing import deterministic_cleanup
        clean = deterministic_cleanup(para)
        self.assertGreater(len(clean), 5000)

    def test_pair_16_alt_t_x_locked_clipboard_transient_error(self):
        injector = TextInjector()
        with unittest.mock.patch("pyperclip.copy", side_effect=Exception("Lock")):
            ok = injector._safe_set_clipboard("Test", max_retries=1)
            self.assertIsInstance(ok, bool)

    def test_pair_17_alt_p_x_short_feature_request(self):
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Test_Key", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        xml_reply = (
            "<role>Frontend Architect</role>\n"
            "<context>Gemini Flow PyQt6 desktop app</context>\n"
            "<task>Add dark mode theme toggle</task>\n"
            "<constraints>Preserve QSS accessibility</constraints>\n"
            "<output_format>QSS stylesheet and toggle handler</output_format>"
        )
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": xml_reply}]}}]})
        }):
            res = svc.transform_to_ai_prompt("add dark mode")
            self.assertTrue(res.success)
            self.assertIn("<role>", res.text)
            self.assertIn("<output_format>", res.text)
            self.assertIn("dark mode", res.text.lower())

    def test_pair_18_alt_p_x_empty_clipboard_no_selection(self):
        injector = TextInjector()
        with unittest.mock.patch("pyperclip.paste", return_value=""):
            with unittest.mock.patch.object(injector, "focus_target_window"):
                text = injector.get_selected_text(require_selection=True)
                self.assertEqual(text, "")

    def test_pair_19_alt_p_x_complex_multisection_bug_report(self):
        bug_notes = "Crash in audio recorder line 340 with sounddevice.PortAudioError: error -9997"
        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        res = svc.transform_to_ai_prompt(bug_notes)
        self.assertTrue(res.success)
        self.assertIn("340", res.text)
        self.assertIn("-9997", res.text)

    def test_pair_20_alt_p_x_terminal_emulator_destination(self):
        injector = TextInjector()

        def mock_class(hwnd, buf, size):
            buf.value = "cascadia_hosting_window_class"
            return len(buf.value)

        with unittest.mock.patch("ctypes.windll.user32.GetClassNameW", side_effect=mock_class):
            self.assertTrue(injector.is_terminal_target(hwnd=999))

    # -------------------------------------------------------------------------
    # PAIR 3: Streaming Dictation x Chunk Worker Threading (Genuine app/)
    # -------------------------------------------------------------------------
    def test_pair_21_streaming_x_sequential_fast_speech_chunks(self):
        """Pair 21: Fast Speech Stream x Sequential Background Commitment."""
        reconciler = CumulativeContextReconciler()
        reconciler.add_chunk(1, "The audio was captured cleanly", start_sec=0.0, end_sec=2.0)
        reconciler.add_chunk(2, "and processed in background threads", start_sec=2.0, end_sec=4.0)
        final = reconciler.finalize()
        self.assertIn("captured cleanly and processed in background", final)

    def test_pair_22_streaming_x_out_of_order_worker_arrival(self):
        """Pair 22: Real _process_speech_worker flushes out-of-order _reorder_buffer (2 before 1) monotonically."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app.recorder._rolling_chunks_emitted = True
        with harness.app.recorder._buffer_lock:
            harness.app.recorder._accumulated_16k_samples = [np.zeros(16000, dtype=np.float32)]
            harness.app.recorder._last_chunk_sample_offset = 16000
        harness.app._reorder_buffer = {
            2: {"text": "second clause.", "duration": 1.0},
            1: {"text": "First clause,", "duration": 1.0},
        }
        wav = float32_to_wav_bytes(np.zeros(16000, dtype=np.float32), 16000)
        ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav, 1.0)
        self.assertTrue(ok)
        self.assertLess(out_txt.lower().find("first clause"), out_txt.lower().find("second clause"))

    def test_pair_23_streaming_x_delayed_chunk_with_fast_subsequent(self):
        """Pair 23: CumulativeContextReconciler + _reorder_buffer handles delayed seq 2 arriving after 1,3,4."""
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en"})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app.recorder._rolling_chunks_emitted = True
        with harness.app.recorder._buffer_lock:
            harness.app.recorder._accumulated_16k_samples = [np.zeros(16000, dtype=np.float32)]
            harness.app.recorder._last_chunk_sample_offset = 16000
        harness.app._context_reconciler.add_chunk(1, "Alpha", duration=1.0)
        harness.app._reorder_buffer = {
            3: {"text": "Charlie", "duration": 1.0},
            4: {"text": "Delta.", "duration": 1.0},
            2: {"text": "Bravo", "duration": 1.0},
        }
        wav = float32_to_wav_bytes(np.zeros(16000, dtype=np.float32), 16000)
        ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav, 1.0)
        self.assertTrue(ok)
        positions = [out_txt.lower().find(w.lower()) for w in ("Alpha", "Bravo", "Charlie", "Delta")]
        self.assertTrue(all(p >= 0 for p in positions))
        self.assertEqual(positions, sorted(positions))

    def test_pair_24_streaming_x_final_tail_slicing_and_reconciliation(self):
        """Pair 24: Fast Speech Stream x Final 0.5s Tail Slicing on Hotkey Release."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.is_recording = True
        sample_block = np.ones(16000, dtype=np.float32) * 0.1
        with recorder._buffer_lock:
            recorder._accumulated_16k_samples = [sample_block]
            recorder._last_chunk_sample_offset = 8000
        tail = recorder.get_tail_chunk(min_sec=0.2)
        self.assertIsNotNone(tail)
        self.assertGreater(len(tail), 16000)

    # -------------------------------------------------------------------------
    # PAIR 4: Feature & Mode Cross-Interactions (21 Combinations)
    # -------------------------------------------------------------------------
    def test_pair_25_quick_text_url_x_professional_english(self):
        """Pair 25: Quick Text URL snippet + Professional English Tier-2 polish preserves URL verbatim."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        url_body = "https://github.com/wisper/core?v=2&api=true"
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_pair_qt_prof",
            "active_profile": "professional",
            "mode_preset": "smart_polish",
            "snippets": [{"trigger": "core repo", "content": url_body}],
            "dictionary": [{"spoken": "github", "replacement": "GITHUB_MUTATED"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg, app_name="Gmail", app_category="email")
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "hey team please check core repo for the 3 performance fixes we shipped", "duration": 5.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "Please review core repo for the 3 performance fixes we deployed."}}]}),
        }):
            ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 5.0)
        self.assertTrue(ok)
        self.assertIn(url_body, out_txt)
        self.assertIn("3", out_txt)
        self.assertNotIn("GITHUB_MUTATED", out_txt)

    def test_pair_26_quick_text_multiline_x_smart_polish(self):
        """Pair 26: Multi-line Quick Text body + smart_polish retains newlines."""
        body = "Step 1: Capture\nStep 2: Polish"
        cfg = self.workspace.create_config({
            "mode_preset": "smart_polish",
            "snippets": [{"trigger": "steps block", "content": body}],
        })
        out = UniversalPipeline(cfg).process("Insert steps block into notes.", mode="smart_polish")
        self.assertIn(body, out)

    def test_pair_27_vocabulary_x_whisper_mode(self):
        """Pair 27: Quiet -20 dB clip_5s conditioned with Whisper Mode + VocabEngine normalizes Gemini Flow."""
        s5, sr5 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        res = resample_to_16k_mono(s5, orig_sr=sr5)
        s5_16 = res[0] if isinstance(res, tuple) else res
        cond, has_speech, _ = condition_audio_for_transcription((s5_16 * 0.12).astype(np.float32), whisper_mode=True)
        self.assertTrue(has_speech)
        wav_bytes = float32_to_wav_bytes(cond, 16000)
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "whisper_model": "tiny.en", "whisper_mode": True, "custom_vocabulary": ["Gemini Flow"]})
        harness = HeadlessGeminiFlowHarness(cfg)
        ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, len(cond) / 16000.0)
        self.assertTrue(ok)
        self.assertIn("Gemini Flow", out_txt)

    def test_pair_28_fluent_english_x_messaging_app_auto_style(self):
        """Pair 28: Fluent English in Slack ('communication', writing_style='auto') strips trailing period."""
        cfg = self.workspace.create_config({"writing_style": "auto", "mode_preset": "clean_dictation"})
        out = UniversalPipeline(cfg).process(
            "um yesterday i go to office and we agreed.",
            app_name="Slack",
            app_category="communication",
        )
        self.assertIn("went", out.lower())
        self.assertFalse(out.endswith("."))

    def test_pair_29_fluent_english_x_messaging_app_formal_override(self):
        """Pair 29 (PROJECT.md F15): Fluent English in Slack with writing_style='formal' preserves trailing period."""
        cfg = self.workspace.create_config({"writing_style": "formal", "mode_preset": "clean_dictation"})
        out = UniversalPipeline(cfg).process(
            "Please review the Q4 engineering milestone.",
            app_name="Slack",
            app_category="communication",
        )
        self.assertTrue(out.endswith("."))

    def test_pair_30_clean_dictation_x_dev_ide_tags_filename(self):
        """Pair 30 (PROJECT.md F15): clean_dictation in VS Code ('dev') converts file ref to @filename without trailing period."""
        cfg = self.workspace.create_config({"mode_preset": "clean_dictation"})
        out = UniversalPipeline(cfg).process(
            "check main.py for the bug",
            app_name="VS Code",
            app_category="dev",
        )
        self.assertIn("@main.py", out)
        self.assertFalse(out.endswith("."))

    def test_pair_31_code_assistant_x_dev_ide_preserves_syntax(self):
        """Pair 31: code_assistant in Cursor ('dev') preserves snake_case and @filename."""
        cfg = self.workspace.create_config({"mode_preset": "code_assistant"})
        out = UniversalPipeline(cfg).process(
            "refactor process_chunk in engine.py",
            mode="code_assistant",
            app_name="Cursor",
            app_category="dev",
        )
        self.assertIn("process_chunk", out)
        self.assertIn("@engine.py", out)

    def test_pair_32_smart_polish_x_email_app(self):
        """Pair 32: smart_polish in Gmail ('email') formats structured executive points."""
        cfg = self.workspace.create_config({"mode_preset": "smart_polish", "writing_style": "formal"})
        out = UniversalPipeline(cfg).process(
            "Here is the update. First is audio speedup. Second is fallback safety.",
            mode="smart_polish",
            app_name="Gmail",
            app_category="email",
        )
        self.assertIn("•", out)

    def test_pair_33_verbatim_x_general_notepad(self):
        """Pair 33: verbatim in Notepad preserves spoken hesitations."""
        cfg = self.workspace.create_config({"mode_preset": "verbatim"})
        out = UniversalPipeline(cfg).process("um actually we keep it verbatim", mode="verbatim", app_name="Notepad", app_category="general")
        self.assertIn("um", out.lower())

    def test_pair_34_multilingual_gt15w_x_custom_dictionary(self):
        """Pair 34 (PROJECT.md F13): >15w non-English dictation + Custom Dictionary preserves language & applies replacement."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        spanish_text = (
            "Estamos probando la arquitectura de fast api hoy con diez ingenieros para validar "
            "que el servicio responda muy rapido"
        )
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_multi_dict",
            "selected_languages": ["Spanish"],
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": spanish_text, "duration": 6.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "English overwrite if wrongly called."}}]}),
        }):
            ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 6.0)
        self.assertTrue(ok)
        self.assertIn("ingenieros", out_txt.lower())
        self.assertIn("FastAPI", out_txt)

    def test_pair_35_action_command_x_terminal_app(self):
        """Pair 35 (PROJECT.md F14): Action command ('select all') in Windows Terminal executes locally without LLM call."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"model_name": "groq-whisper-turbo", "groq_api_key": "gsk_term_act"})
        harness = HeadlessGeminiFlowHarness(cfg, app_name="WindowsTerminal", app_category="dev")
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "select all", "duration": 1.2, "segments": []}),
        }) as router:
            harness.run_speech_worker(wav_bytes, 1.2)
        self.assertEqual(len(router.requests_for("groq_chat")), 0)
        self.assertIn([0x11, 0x41], harness.app.text_injector.keystrokes_sent)

    def test_pair_36_gemini_401_fallback_x_full_pipeline(self):
        """Pair 36: Gemini 401 fast-fail -> offline-whisper + Quick Text + Dictionary + Vocab."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_Bad_401",
            "whisper_model": "tiny.en",
            "snippets": [{"trigger": "fast accurate speech dictation", "content": "SHIELDED_SNIP"}],
            "dictionary": [{"spoken": "windows", "replacement": "Win11"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={"gemini_asr": (401, {"error": {"message": "Unauthorized"}})}) as router:
            ok, out_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(len(router.requests_for("gemini_asr")), 1)
        self.assertEqual(model_used, "offline-whisper")
        self.assertIn("SHIELDED_SNIP", out_txt)
        self.assertIn("Win11", out_txt)

    def test_pair_37_groq_429_fallback_x_full_pipeline(self):
        """Pair 37: Groq 429 -> offline-whisper + full post-processing."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_429_pair",
            "whisper_model": "tiny.en",
            "dictionary": [{"spoken": "windows", "replacement": "Windows-Pro"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={"groq_asr": (429, {"error": {"message": "Rate limit"}})}):
            ok, out_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(model_used, "offline-whisper")
        self.assertIn("Windows-Pro", out_txt)

    def test_pair_38_deepgram_401_fallback_x_full_pipeline(self):
        """Pair 38: Deepgram 401 -> offline-whisper + full post-processing."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "deepgram-nova-3",
            "deepgram_api_key": "dg_bad_key",
            "whisper_model": "tiny.en",
            "dictionary": [{"spoken": "windows", "replacement": "Windows-DG"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={"deepgram_asr": (401, {"err_msg": "Invalid key"})}):
            ok, out_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(model_used, "offline-whisper")
        self.assertIn("Windows-DG", out_txt)

    def test_pair_39_ollama_offline_fallback_x_full_pipeline(self):
        """Pair 39: Ollama offline -> faster-whisper + full pipeline without double corruption."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "ollama-qwen3",
            "whisper_model": "tiny.en",
            "dictionary": [{"spoken": "windows", "replacement": "Windows-Ollama"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with unittest.mock.patch("app.intelligence.ollama_engine.OllamaEngine.ensure_daemon_running", return_value=False):
            with unittest.mock.patch("app.intelligence.ollama_engine.OllamaEngine.is_available", return_value=False):
                ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertIn("Windows-Ollama", out_txt)

    def test_pair_40_streaming_x_fallback_x_full_pipeline(self):
        """Pair 40: Streaming chunk emission + cloud 401 fallback + full pipeline post-processing."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_stream_fb",
            "whisper_model": "tiny.en",
            "dictionary": [{"spoken": "windows", "replacement": "Windows-StreamFB"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app.recorder._rolling_chunks_emitted = True
        s5, sr5 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        res = resample_to_16k_mono(s5, orig_sr=sr5)
        s5_16 = res[0] if isinstance(res, tuple) else res
        with harness.app.recorder._buffer_lock:
            harness.app.recorder._accumulated_16k_samples = [s5_16]
            harness.app.recorder._last_chunk_sample_offset = int(len(s5_16) * 0.4)
        harness.app._reorder_buffer = {0: {"text": "Streamed preface for windows.", "duration": 2.0}}
        with MockCloudHTTPRouter(routes={"groq_asr": (401, {"error": {"message": "Bad key"}})}):
            ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertIn("Windows-StreamFB", out_txt)

    def test_pair_41_vision_mode_x_offline_whisper_routes_to_gemini(self):
        """Pair 41: Vision Mode + offline-whisper dynamically switches to gemini-2.5-flash with JPEG."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "api_key": "AIzaSy_Vis_Pair", "vision_guided_enabled": True})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_screen_b64 = "ZmFrZV9qcGVn"
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Vision reply."}]}}]})
        }):
            ok, out_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 3.0)
        self.assertTrue(ok)
        self.assertEqual(model_used, "gemini-2.5-flash")
        self.assertIn("Vision reply", out_txt)

    def test_pair_42_vision_mode_x_streaming_preserves_image_b64(self):
        """Pair 42 (PROJECT.md F15): Vision Mode + active streaming preserves image_b64 multimodal routing."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"model_name": "offline-whisper", "api_key": "AIzaSy_Vis_Stream", "vision_guided_enabled": True})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_screen_b64 = "ZmFrZV9qcGVn"
        harness.app.recorder._rolling_chunks_emitted = True
        harness.app._streaming_chunks = [(0, "Look at screen")]
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Multimodal stream answer."}]}}]})
        }) as router:
            ok, _, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 3.0)
        self.assertTrue(ok)
        self.assertEqual(model_used, "gemini-2.5-flash")
        self.assertGreaterEqual(len(router.requests_for("gemini_asr")), 1)

    def test_pair_43_whisper_mode_x_fan_filter_x_5s_clip(self):
        """Pair 43: Whisper Mode + 80Hz Fan Filter + 5s clip produces clean transcription."""
        from app.audio_recorder import apply_dsp_filters
        s5, sr5 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        res = resample_to_16k_mono(s5, orig_sr=sr5)
        s5_16 = res[0] if isinstance(res, tuple) else res
        conditioned = apply_dsp_filters(s5_16 * 0.15, sample_rate=16000, high_pass_enabled=True, noise_gate_enabled=False, whisper_mode=True)
        wav_bytes = float32_to_wav_bytes(conditioned, 16000)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en", "dsp_fan_filter_enabled": True, "whisper_mode": True})
        t = UnifiedTranscriptionEngine(config_manager=cfg).transcribe(wav_bytes, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertIn("welcome", t.text.lower())

    def test_pair_44_password_guard_x_vision_mode_blocks_before_capture(self):
        """Pair 44: Focused password field blocks on_start_speech BEFORE Vision capture or recording."""
        from app.intelligence.caret_context_reader import CaretContext, CaretContextReader
        from app.intelligence.vision_engine import VisionEngine
        cfg = self.workspace.create_config({"vision_guided_enabled": True})
        harness = HeadlessGeminiFlowHarness(cfg)
        with unittest.mock.patch.object(CaretContextReader, "is_password_field", return_value=True), \
             unittest.mock.patch.object(CaretContextReader, "get_context", return_value=CaretContext(is_password=True, focused_hwnd=42)):
            with unittest.mock.patch.object(VisionEngine, "capture_active_screen") as mock_cap:
                harness.app.on_start_speech()
        mock_cap.assert_not_called()
        self.assertFalse(harness.app.recorder.is_recording)

    def test_pair_45_cleanup_none_x_quick_text_x_dictionary(self):
        """Pair 45: cleanup_level='none' + Quick Text + Dictionary applies both without altering raw wording."""
        cfg = self.workspace.create_config({
            "cleanup_level": "none",
            "snippets": [{"trigger": "my repo", "content": "https://github.com/org/app"}],
            "dictionary": [{"spoken": "pie test", "replacement": "pytest"}],
        })
        out = UniversalPipeline(cfg).process("uh run pie test on my repo", cleanup_level="none")
        self.assertIn("uh", out.lower())
        self.assertIn("pytest", out)
        self.assertIn("https://github.com/org/app", out)


if __name__ == "__main__":
    unittest.main()
