"""
Regression tests for:
1. Clear 'Invalid API key' error surfacing across FallbackHandler, UnifiedTranscriptionEngine,
   GeminiTransformService, GeminiFlowApp HUD/Tray notifications, and SettingsDialog.
2. Moonshine ONNX native execution with models/moonshine/ and runtime moonshine_voice.
3. Ollama Qwen3 1.7B auto-start & diagnostics accuracy.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.reliability.fallback_handler import FallbackHandler, APIErrorType
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transformation.gemini_transform_service import GeminiTransformService
from app.intelligence.ollama_engine import OllamaEngine


class TestInvalidAPIKeyMessaging(unittest.TestCase):
    def setUp(self):
        UnifiedTranscriptionEngine.invalidate_auth_cache()
        GeminiTransformService.invalidate_auth_cache()

    def tearDown(self):
        UnifiedTranscriptionEngine.invalidate_auth_cache()
        GeminiTransformService.invalidate_auth_cache()

    def test_fallback_handler_classify_error_starts_with_invalid_api_key(self):
        for status in (401, 403):
            err_type, msg = FallbackHandler.classify_error(status, "Unauthorized")
            self.assertEqual(err_type, APIErrorType.INVALID_KEY)
            self.assertTrue(msg.startswith("Invalid API key"), msg)

        err_type, msg = FallbackHandler.classify_error(400, "API_KEY_INVALID: API key not valid")
        self.assertEqual(err_type, APIErrorType.INVALID_KEY)
        self.assertTrue(msg.startswith("Invalid API key"), msg)

    def test_groq_401_sets_auth_error_metadata_and_diagnostics(self):
        wav_bytes = (ROOT / "test_audio_sample.wav").read_bytes()
        cfg = MagicMock()
        cfg.get_groq_api_key.return_value = "gsk_invalid_test_key_401"
        cfg.get.side_effect = lambda k, d=None: {
            "groq_api_key": "gsk_invalid_test_key_401",
            "whisper_model": "tiny.en",
        }.get(k, d)

        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        mock_resp = MagicMock(status_code=401, text='{"error":{"message":"Invalid API Key"}}')
        with patch.object(engine.session, "post", return_value=mock_resp):
            t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")

        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertTrue(t.metadata.get("fallback_occurred"))
        self.assertIn("Invalid API key", t.metadata.get("auth_error", ""))
        self.assertTrue(any("Invalid API key" in w for w in t.warnings))

        diag = engine.get_all_models_diagnostics()["groq-whisper-turbo"]
        self.assertFalse(diag["available"])
        self.assertIn("Invalid API key", diag["details"])

    def test_gemini_401_sets_auth_error_metadata(self):
        wav_bytes = (ROOT / "test_audio_sample.wav").read_bytes()
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {"whisper_model": "tiny.en"}.get(k, d)
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_INVALID_TEST_401", config_manager=cfg)
        mock_resp = MagicMock(status_code=401, text='{"error":{"message":"API key not valid"}}')
        with patch.object(engine.session, "post", return_value=mock_resp):
            t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")

        self.assertTrue(t.success)
        self.assertEqual(t.model, "offline-whisper")
        self.assertIn("Invalid API key", t.metadata.get("auth_error", ""))

    def test_main_app_surfaces_invalid_api_key_on_hud_and_tray(self):
        from PyQt6.QtWidgets import QApplication
        from app.main import GeminiFlowApp, _is_invalid_key_message
        from app.ui.floating_hud import FloatingHUD

        self.assertTrue(_is_invalid_key_message("Invalid API key: Current Groq key not recognized"))
        self.assertTrue(_is_invalid_key_message("Groq API 401 Unauthorized"))

        _ = QApplication.instance() or QApplication([])
        fake_app = GeminiFlowApp.__new__(GeminiFlowApp)
        fake_app.is_busy_processing = True
        fake_app._busy_start_time = 1.0
        fake_app._is_cancelled = False
        fake_app._notified_invalid_keys = set()
        fake_app._last_auth_error = "Invalid API key: Current Groq API key is not recognized (HTTP 401)."
        fake_app.hotkey_mgr = MagicMock()
        fake_app.recorder = MagicMock()
        fake_app.recorder.rolling_chunks_were_emitted.return_value = False
        fake_app.hud = MagicMock()
        fake_app.tray = MagicMock()
        fake_app.text_injector = MagicMock()
        fake_app.text_injector.paste_text.return_value = True
        fake_app.text_injector._last_injected_text = "hello world"
        fake_app.settings_dialog = None
        fake_app._active_caret_context = None
        fake_app._last_saved_audio_path = ""
        fake_app.config = MagicMock()
        fake_app.config.get.side_effect = lambda k, d=None: {
            "hotkey_display": "Ctrl + Space",
            "auto_paste": True,
            "auto_learn_enabled": False,
        }.get(k, d)

        fake_app._on_transcription_finished(True, "hello world", 1.2, "clean_dictation", "Notepad", "offline-whisper", "hello world")

        hud_calls = [c.args for c in fake_app.hud.show_state.call_args_list]
        self.assertTrue(any(st == FloatingHUD.STATE_ERROR and "Invalid API key" in msg for st, msg in hud_calls), hud_calls)
        tray_calls = [c.args[0] for c in fake_app.tray.update_status.call_args_list]
        self.assertTrue(any("Invalid API key" in t for t in tray_calls), tray_calls)
        fake_app.tray.showMessage.assert_called_once()


class TestMoonshineAndOllamaFixes(unittest.TestCase):
    def test_moonshine_voice_installed_and_transcribes_natively(self):
        import moonshine_voice  # noqa: F401
        wav_bytes = (ROOT / "test_audio_sample.wav").read_bytes()
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {"whisper_model": "tiny.en"}.get(k, d)
        engine = UnifiedTranscriptionEngine(config_manager=cfg)

        m_dir = engine._find_moonshine_model_dir()
        self.assertIsNotNone(m_dir)
        t = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
        self.assertTrue(t.success)
        self.assertEqual(t.model, "moonshine-onnx")
        self.assertFalse(t.metadata.get("fallback_occurred"))
        self.assertGreater(len(t.text.strip()), 10)

        diag = engine.get_all_models_diagnostics()["moonshine-onnx"]
        self.assertTrue(diag["installed"])
        self.assertTrue(diag["weights_present"])
        self.assertTrue(diag["available"])

    def test_ollama_qwen_calls_ensure_daemon_running(self):
        wav_bytes = (ROOT / "test_audio_sample.wav").read_bytes()
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {"whisper_model": "tiny.en"}.get(k, d)
        engine = UnifiedTranscriptionEngine(config_manager=cfg)

        with patch.object(OllamaEngine, "ensure_daemon_running", return_value=True) as mock_start, \
             patch.object(OllamaEngine, "is_available", return_value=True), \
             patch.object(OllamaEngine, "get_preferred_model", return_value="qwen3:1.7b"), \
             patch.object(OllamaEngine, "polish_text", side_effect=lambda raw, **kw: (True, raw.strip())) as mock_polish:
            t = engine.transcribe(wav_bytes, model_name="ollama-qwen3")

        mock_start.assert_called_once()
        mock_polish.assert_called_once()
        self.assertTrue(t.success)
        self.assertTrue(len(t.text.strip()) > 10)
        self.assertEqual(t.model, "ollama-qwen3:1.7b")


class TestDenoisingSmallEnAndUncertainSpans(unittest.TestCase):
    def test_small_en_installed_and_detected_in_diagnostics(self):
        self.assertTrue((ROOT / "models" / "small.en" / "model.bin").exists())
        diag = UnifiedTranscriptionEngine().get_all_models_diagnostics()["offline-whisper"]
        self.assertTrue(diag["available"])
        self.assertIn("small.en", diag["details"])

    def test_spectral_denoise_reduces_stationary_noise_and_preserves_speech(self):
        import numpy as np
        from app.audio.noise_suppressor import NoiseSuppressor
        from app.audio_recorder import apply_dsp_filters

        sr = 16000
        t = np.linspace(0, 1.2, int(sr * 1.2), endpoint=False)
        rng = np.random.default_rng(42)
        noise = rng.normal(0.0, 0.015, size=len(t)).astype(np.float32)
        speech_burst = np.zeros_like(noise)
        # Active speech segment in the middle [0.4s .. 0.9s]
        speech_burst[int(0.4 * sr):int(0.9 * sr)] = (0.18 * np.sin(2 * np.pi * 320 * t[int(0.4 * sr):int(0.9 * sr)])).astype(np.float32)
        noisy = noise + speech_burst

        ns = NoiseSuppressor(sample_rate=sr)
        cleaned = ns.apply_spectral_denoise(noisy)
        self.assertEqual(cleaned.dtype, np.float32)
        self.assertEqual(len(cleaned), len(noisy))
        self.assertTrue(np.all(np.isfinite(cleaned)))

        noise_in_rms = float(np.sqrt(np.mean(noisy[:int(0.3 * sr)] ** 2)))
        noise_out_rms = float(np.sqrt(np.mean(cleaned[:int(0.3 * sr)] ** 2)))
        self.assertLess(noise_out_rms, noise_in_rms * 0.65)

        speech_out_rms = float(np.sqrt(np.mean(cleaned[int(0.45 * sr):int(0.85 * sr)] ** 2)))
        self.assertGreater(speech_out_rms, 0.08)

        # Opt-out identity invariant
        passthru = apply_dsp_filters(noisy, sample_rate=sr, high_pass_enabled=False, peak_norm_enabled=False, denoise_enabled=False)
        np.testing.assert_array_equal(noisy, passthru)

    def test_polish_strict_verbatim_uncertain_spans_json_and_fallback(self):
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {"gemini_transform_model": "gemini-2.5-flash"}.get(k, d)
        cfg.get_api_key.return_value = "AIzaSy_Test_Uncertain"
        cfg.get_groq_api_key.return_value = ""
        svc = GeminiTransformService(config_manager=cfg)

        json_payload = '{"cleaned_text": "The new policy will affect their release.", "uncertain_spans": ["affect", "their"]}'
        mock_resp = MagicMock(
            status_code=200,
            json=lambda: {"candidates": [{"content": {"parts": [{"text": json_payload}]}}]},
        )
        with patch.object(svc.session, "post", return_value=mock_resp):
            res = svc.polish_strict_verbatim("the new policy will affect their release", detect_uncertain=True)
        self.assertTrue(res.success)
        self.assertEqual(res.text, "The new policy will affect their release.")
        self.assertEqual(res.uncertain_spans, ["affect", "their"])

        # Heuristic fallback when plain text is returned
        plain_resp = MagicMock(
            status_code=200,
            json=lambda: {"candidates": [{"content": {"parts": [{"text": "The change will affect the principle."}]}}]},
        )
        with patch.object(svc.session, "post", return_value=plain_resp):
            res2 = svc.polish_strict_verbatim("the change will effect the principal", detect_uncertain=True)
        self.assertTrue(res2.success)
        self.assertIn("affect", [u.lower() for u in res2.uncertain_spans])


if __name__ == "__main__":
    unittest.main()
