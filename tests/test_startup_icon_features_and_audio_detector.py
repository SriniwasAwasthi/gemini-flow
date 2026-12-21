"""
Verification tests for:
1. Multi-resolution application icon & AppUserModelID / SettingsDialog icon setup.
2. Three core Windows features: auto_paste, play_sounds (start/stop/cancel cues), and start_with_windows.
3. Intelligent audio input device detection (wired USB-C/C-Pin, 3.5mm jack, USB-A, wireless earbuds vs headphones,
   no external device -> built-in mic, no device connected, and clutter filtering/deduplication).
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class TestAppIconAndLaunch(unittest.TestCase):
    def test_ico_contains_multi_resolution_sizes(self):
        from PIL import Image
        for rel in ("app_icon.ico", os.path.join("assets", "app_icon.ico")):
            p = PROJECT_ROOT / rel
            self.assertTrue(p.exists(), f"Missing icon file: {p}")
            with Image.open(p) as im:
                sizes = im.info.get("sizes", set())
                for expected in ((16, 16), (32, 32), (48, 48), (256, 256)):
                    self.assertIn(expected, sizes, f"{rel} missing size {expected}")

    def test_build_app_icon_and_settings_dialog_icon(self):
        import shutil
        import tempfile
        from PyQt6.QtWidgets import QApplication
        import app.config as cfg_mod
        from app.main import build_app_icon
        from app.config import ConfigManager
        from app.gemini_engine import GeminiEngine
        from app.ui.settings_dialog import SettingsDialog

        app = QApplication.instance() or QApplication(sys.argv)
        icon = build_app_icon()
        self.assertFalse(icon.isNull())
        self.assertGreaterEqual(len(icon.availableSizes()), 4)

        with tempfile.TemporaryDirectory() as td:
            tmp_cfg = Path(td) / "config.json"
            if cfg_mod.CONFIG_FILE.exists():
                shutil.copy2(cfg_mod.CONFIG_FILE, tmp_cfg)
            with mock.patch.object(cfg_mod, "CONFIG_FILE", tmp_cfg):
                cfg = ConfigManager()
                eng = GeminiEngine(api_key=cfg.get_api_key())
                dlg = SettingsDialog(cfg, eng)
                self.assertFalse(dlg.windowIcon().isNull())
                self.assertTrue(hasattr(dlg, "mic_status_badge"))
                self.assertTrue(hasattr(dlg, "lbl_spec_status"))
                self.assertTrue(hasattr(dlg, "lbl_spec_conn_type"))
                self.assertTrue(hasattr(dlg, "lbl_spec_category"))
                self.assertTrue(hasattr(dlg, "lbl_spec_device"))
                self.assertGreaterEqual(dlg.mic_combo.count(), 1)
                self.assertIn("Auto-Detect", dlg.mic_combo.itemText(0))
                dlg.close()


class TestCoreFeatures(unittest.TestCase):
    def test_sound_cues_non_blocking_for_start_stop_cancel(self):
        from app.main import _build_tone_wav, _play_sound_cue
        for cue in ("start", "stop", "cancel"):
            wav = _build_tone_wav([(660.0, 0.04)])
            self.assertTrue(wav.startswith(b"RIFF"))
        # Verify _play_sound_cue never raises even if PlaySound & Beep fail
        with mock.patch("winsound.PlaySound", side_effect=RuntimeError("no audio")), \
             mock.patch("winsound.Beep", side_effect=RuntimeError("no beep")):
            _play_sound_cue("start")
            _play_sound_cue("stop")
            _play_sound_cue("cancel")

    def test_windows_startup_command_resolution_and_validation(self):
        from app.config import _resolve_startup_command, setup_windows_startup, is_windows_startup_enabled
        cmd = _resolve_startup_command()
        self.assertIsNotNone(cmd)
        self.assertIn("--startup", cmd)

        # Mock HKCU Run registry so test validates real command persistence & path checks safely
        reg_store = {}

        class _FakeKey:
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_set(key, name, res, typ, val):
            reg_store[name] = val

        def fake_query(key, name):
            if name not in reg_store:
                raise FileNotFoundError(name)
            return (reg_store[name], 1)

        with mock.patch("winreg.OpenKey", return_value=_FakeKey()), \
             mock.patch("winreg.SetValueEx", side_effect=fake_set), \
             mock.patch("winreg.QueryValueEx", side_effect=fake_query):
            self.assertTrue(setup_windows_startup(True))
            self.assertIn("GeminiFlow", reg_store)
            self.assertIn("--startup", reg_store["GeminiFlow"])
            self.assertTrue(is_windows_startup_enabled())

            # Stale/broken path in registry must report False so warmup repairs it
            reg_store["GeminiFlow"] = '"Z:\\NonExistent\\Gemini Flow.exe" --startup'
            self.assertFalse(is_windows_startup_enabled())

    def test_auto_paste_clipboard_and_sendinput(self):
        from app.text_injector import TextInjector
        inj = TextInjector()
        with mock.patch.object(inj, "focus_target_window"), \
             mock.patch.object(inj, "is_terminal_target", return_value=False), \
             mock.patch.object(inj, "_safe_set_clipboard", return_value=True) as mock_clip, \
             mock.patch("app.text_injector.release_held_modifiers", return_value=[]), \
             mock.patch("app.text_injector.send_atomic_paste") as mock_paste:
            ok = inj.paste_text("Hello world.")
            self.assertTrue(ok)
            mock_clip.assert_called_once()
            mock_paste.assert_called_once_with(is_terminal=False)


class TestIntelligentAudioDetector(unittest.TestCase):
    def test_classify_wireless_earbuds_vs_headphones(self):
        from app.audio.device_detector import classify_audio_endpoint

        c1 = classify_audio_endpoint("Headset (AirPods Pro Hands-Free AG Audio)", enumerator="BTHHFENUM")
        self.assertEqual(c1[:2], ("Wireless", "Earbuds"))
        self.assertTrue(c1[3])

        c2 = classify_audio_endpoint("Galaxy Buds2 Pro", enumerator="BTHENUM")
        self.assertEqual(c2[:2], ("Wireless", "Earbuds"))

        c3 = classify_audio_endpoint("Sony WH-1000XM5 Hands-Free", enumerator="BTHHFENUM")
        self.assertEqual(c3[:2], ("Wireless", "Headphones"))

        # Bluetooth COD minor class 0x06 (Headphones) when name is generic
        cod_headphones = (0x04 << 8) | (0x06 << 2)
        c4 = classify_audio_endpoint("Bose Studio Audio", enumerator="BTHENUM", bt_cod=cod_headphones)
        self.assertEqual(c4[:2], ("Wireless", "Headphones"))

    def test_classify_wired_connectors_and_builtin(self):
        from app.audio.device_detector import classify_audio_endpoint

        c_usbc = classify_audio_endpoint("USB-C Headset Microphone", enumerator="USB")
        self.assertEqual(c_usbc[:2], ("Wired", "USB-C (C-Pin)"))
        self.assertTrue(c_usbc[3])

        c_cpin_desc = classify_audio_endpoint(
            "Digital Audio Headset",
            enumerator="USB",
            usb_desc="USB Type-C Audio Adapter",
        )
        self.assertEqual(c_cpin_desc[:2], ("Wired", "USB-C (C-Pin)"))

        c_jack = classify_audio_endpoint("Headset Microphone (Realtek(R) Audio)", enumerator="INTELAUDIO")
        self.assertEqual(c_jack[:2], ("Wired", "3.5mm Audio Jack (TRRS/Pin)"))
        self.assertTrue(c_jack[3])

        c_usba = classify_audio_endpoint("Blue Yeti USB Microphone", enumerator="USB")
        self.assertEqual(c_usba[:2], ("Wired", "USB Audio (USB-A)"))

        c_internal = classify_audio_endpoint(
            "Microphone Array (Intel(R) Smart Sound Technology for Digital Microphones)",
            enumerator="INTELAUDIO",
            wave_path="...\\intcdmicwave_0",
        )
        self.assertEqual(c_internal[:2], ("Built-in", "Built-in PC Microphone"))
        self.assertFalse(c_internal[3])

    def test_analyze_environment_scenarios_and_clutter_filtering(self):
        from app.audio.device_detector import AudioDeviceDetector

        hostapis = [
            {"name": "MME", "default_input_device": 1},
            {"name": "Windows DirectSound", "default_input_device": 3},
            {"name": "Windows WASAPI", "default_input_device": 5},
        ]

        # Scenario A: No audio device connected at all
        with mock.patch("app.audio.device_detector._query_mmdevices_capture_endpoints", return_value=[]):
            env_none = AudioDeviceDetector.analyze_environment(portaudio_devices=[], hostapis=hostapis)
            self.assertEqual(env_none["connection_status"], "no_device")
            self.assertIsNone(env_none["recommended_device"])

        # Scenario B: Clutter + Built-in only (No external device connected)
        devs_internal = [
            {"name": "Microsoft Sound Mapper - Input", "max_input_channels": 2, "hostapi": 0, "default_samplerate": 44100},
            {"name": "Microphone Array (Intel(R) Smart ", "max_input_channels": 2, "hostapi": 0, "default_samplerate": 44100},
            {"name": "Primary Sound Capture Driver", "max_input_channels": 2, "hostapi": 1, "default_samplerate": 44100},
            {"name": "Microphone Array (Intel(R) Smart Sound Technology for Digital Microphones)", "max_input_channels": 2, "hostapi": 1, "default_samplerate": 48000},
            {"name": "Stereo Mix (Realtek HD Audio Stereo input)", "max_input_channels": 2, "hostapi": 2, "default_samplerate": 48000},
            {"name": "PC Speaker (Realtek HD Audio output with SST)", "max_input_channels": 2, "hostapi": 2, "default_samplerate": 48000},
            {"name": "Microphone Array (Intel(R) Smart Sound Technology for Digital Microphones)", "max_input_channels": 2, "hostapi": 2, "default_samplerate": 48000},
        ]
        with mock.patch("app.audio.device_detector._query_mmdevices_capture_endpoints", return_value=[]), \
             mock.patch("app.audio.device_detector._get_default_windows_capture_guids", return_value=("", "")):
            env_int = AudioDeviceDetector.analyze_environment(portaudio_devices=devs_internal, hostapis=hostapis)
            self.assertEqual(env_int["connection_status"], "internal_only")
            self.assertEqual(len(env_int["devices"]), 1)
            self.assertEqual(env_int["recommended_device"]["index"], 6)

        # Scenario C: Wired USB-C (C-Pin) device connected alongside internal mic
        devs_wired = devs_internal + [
            {"name": "USB-C Earphones Microphone", "max_input_channels": 1, "hostapi": 2, "default_samplerate": 48000},
        ]
        with mock.patch("app.audio.device_detector._query_mmdevices_capture_endpoints", return_value=[]), \
             mock.patch("app.audio.device_detector._get_default_windows_capture_guids", return_value=("", "")):
            env_wired = AudioDeviceDetector.analyze_environment(portaudio_devices=devs_wired, hostapis=hostapis)
            self.assertEqual(env_wired["connection_status"], "wired_connected")
            self.assertEqual(env_wired["recommended_device"]["connection_type"], "Wired")
            self.assertEqual(env_wired["recommended_device"]["device_category"], "USB-C (C-Pin)")
            self.assertEqual(env_wired["recommended_device"]["index"], 7)

        # Scenario D: Wireless Earbuds connected alongside internal mic
        devs_wireless = devs_internal + [
            {"name": "AirPods Pro Hands-Free AG Audio", "max_input_channels": 1, "hostapi": 2, "default_samplerate": 16000},
        ]
        with mock.patch("app.audio.device_detector._query_mmdevices_capture_endpoints", return_value=[]), \
             mock.patch("app.audio.device_detector._get_default_windows_capture_guids", return_value=("", "")):
            env_wl = AudioDeviceDetector.analyze_environment(portaudio_devices=devs_wireless, hostapis=hostapis)
            self.assertEqual(env_wl["connection_status"], "wireless_connected")
            self.assertEqual(env_wl["recommended_device"]["connection_type"], "Wireless")
            self.assertEqual(env_wl["recommended_device"]["device_category"], "Earbuds")
            self.assertEqual(env_wl["recommended_device"]["index"], 7)

    def test_dsp_noise_gate_highpass_and_whisper_mode(self):
        import numpy as np
        from app.audio_recorder import AudioRecorder, apply_dsp_filters

        # Verify Config defaults and AudioRecorder wiring
        mock_cfg = mock.MagicMock()
        cfg_map = {
            "dsp_fan_filter_enabled": True,
            "dsp_noise_gate_enabled": True,
            "dsp_noise_gate_threshold_db": -40.0,
            "whisper_mode": True,
            "whisper_mode_enabled": True,
            "enable_denoise": False,
        }
        mock_cfg.get.side_effect = lambda k, d=None: cfg_map.get(k, d)
        rec = AudioRecorder(config_manager=mock_cfg)
        self.assertTrue(rec.enable_dsp)
        self.assertTrue(rec.enable_noise_gate)
        self.assertEqual(rec.noise_gate_threshold_db, -40.0)
        self.assertTrue(rec.whisper_mode)

        # Noise gate attenuates low-level background hiss/rumble while preserving speech peaks
        np.random.seed(42)
        hiss = np.random.normal(0.0, 0.0025, 16000).astype(np.float32)
        gated = apply_dsp_filters(
            hiss,
            sample_rate=16000,
            high_pass_enabled=True,
            peak_norm_enabled=False,
            whisper_mode=False,
            noise_gate_enabled=True,
            noise_gate_threshold_db=-40.0,
        )
        self.assertLess(float(np.sqrt(np.mean(gated ** 2))), float(np.sqrt(np.mean(hiss ** 2))) * 0.35)

        # Whisper mode boosts quiet speech (> 2.5x) via +9dB to +12dB soft tanh limiter
        t = np.linspace(0, 1.0, 16000, endpoint=False)
        quiet_speech = (0.06 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        boosted = apply_dsp_filters(
            quiet_speech,
            sample_rate=16000,
            high_pass_enabled=True,
            peak_norm_enabled=False,
            whisper_mode=True,
            noise_gate_enabled=False,
        )
        self.assertGreater(float(np.max(np.abs(boosted))), float(np.max(np.abs(quiet_speech))) * 2.5)

    def test_offline_fallback_toggle_controls_faster_whisper_rescue(self):
        import io
        import wave
        import numpy as np
        from app.transcription.engine import UnifiedTranscriptionEngine

        bio = io.BytesIO()
        with wave.open(bio, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes((np.zeros(8000, dtype=np.int16)).tobytes())
        wav_bytes = bio.getvalue()

        cfg_off = mock.MagicMock()
        cfg_off.get.side_effect = lambda k, d=None: False if k == "offline_fallback_enabled" else d
        eng_off = UnifiedTranscriptionEngine(api_key="AIzaSyDisabledFallbackTest", config_manager=cfg_off)
        mock_sess = mock.MagicMock()
        resp_503 = mock.MagicMock(status_code=503, text='{"error": {"message": "Service unavailable"}}')
        mock_sess.post.return_value = resp_503
        eng_off.session = mock_sess

        with mock.patch.object(eng_off, "_transcribe_faster_whisper") as mock_fw:
            res = eng_off.transcribe(wav_bytes, model_name="gemini-2.5-flash", language="en")
            self.assertFalse(res.success)
            mock_fw.assert_not_called()

        # When enabled, cloud failure falls back to local Faster-Whisper
        cfg_on = mock.MagicMock()
        cfg_on.get.side_effect = lambda k, d=None: True if k == "offline_fallback_enabled" else d
        eng_on = UnifiedTranscriptionEngine(api_key="AIzaSyEnabledFallbackTest", config_manager=cfg_on)
        eng_on.session = mock_sess
        with mock.patch.object(eng_on, "_transcribe_faster_whisper") as mock_fw_on:
            mock_fw_on.return_value = mock.MagicMock(success=True, text="fallback ok", model="offline-whisper", warnings=[], metadata={})
            res_on = eng_on.transcribe(wav_bytes, model_name="gemini-2.5-flash", language="en")
            self.assertTrue(res_on.success)
            mock_fw_on.assert_called_once()

    def test_curated_supported_languages_and_unselected_english_translation_wiring(self):
        from app.languages import LANGUAGES_DB, get_language_by_name, is_language_supported_by_backend
        from app.audio.device_detector import classify_audio_endpoint
        from app.main import GeminiFlowApp
        from app.transformation.gemini_transform_service import GeminiTransformService
        import requests

        # Verify curated catalog excludes undefined/unsupported dialects and retains core supported set
        self.assertGreaterEqual(len(LANGUAGES_DB), 90)
        self.assertLessEqual(len(LANGUAGES_DB), 120)
        for excluded in ("Kodava", "Saurashtra", "Gondi", "Bundeli", "Cherokee", "Inuktitut", "Sidama", "Bhojpuri", "Tulu"):
            self.assertIsNone(get_language_by_name(excluded), f"Unsupported dialect '{excluded}' must be removed")
        for kept in ("English", "Hindi", "Kannada", "Marathi", "French", "Spanish", "Tamil", "Telugu", "German", "Japanese"):
            self.assertIsNotNone(get_language_by_name(kept), f"Supported language '{kept}' missing")

        # Verify phone/mobile bridge detection works cleanly
        c_phone_wl = classify_audio_endpoint("DroidCam Virtual Audio")
        self.assertEqual(c_phone_wl[:2], ("Wireless", "Phone / Mobile Mic"))
        self.assertTrue(c_phone_wl[3])
        c_phone_usb = classify_audio_endpoint("iPhone Microphone", enumerator="USB")
        self.assertEqual(c_phone_usb[:2], ("Wired", "Phone / Mobile Mic (USB)"))
        self.assertTrue(c_phone_usb[3])

        # Verify deep-switching: Auto-Detect (None) re-evaluates newly plugged mic on next recording
        from app.audio_recorder import AudioRecorder
        rec_hot = AudioRecorder()
        with mock.patch("app.audio.device_detector.AudioDeviceDetector.select_best_microphone") as mock_sel, \
             mock.patch("app.audio_recorder.sd") as mock_sd:
            mock_sd.query_devices.side_effect = lambda idx=None, kind=None: {"max_input_channels": 1, "default_samplerate": 16000, "index": idx}
            mock_stream = mock.MagicMock()
            mock_sd.InputStream.return_value = mock_stream

            mock_sel.return_value = {"index": 9, "connection_type": "Built-in", "device_category": "Built-in PC Microphone", "friendly_name": "Built-in Mic"}
            self.assertTrue(rec_hot.start_recording())
            self.assertEqual(rec_hot.device_index, 9)
            rec_hot.stop_recording(fast_streaming=True)
            self.assertIsNone(rec_hot.device_index)

            mock_sel.return_value = {"index": 14, "connection_type": "Wireless", "device_category": "Earbuds", "friendly_name": "Earbuds"}
            self.assertTrue(rec_hot.start_recording())
            self.assertEqual(rec_hot.device_index, 14)
            rec_hot.stop_recording(fast_streaming=True)

        # Verify Deepgram unsupported language (Kannada) auto-upgrades to Gemini/Groq
        self.assertFalse(is_language_supported_by_backend("Kannada", "deepgram"))
        self.assertTrue(is_language_supported_by_backend("Kannada", "gemini"))
        self.assertTrue(is_language_supported_by_backend("Kannada", "groq"))
        dg_stub = mock.MagicMock()
        dg_stub.config.get_selected_languages.return_value = ["Kannada"]
        dg_stub.config.get_asr_provider.return_value = "deepgram"
        dg_stub.config.get.side_effect = lambda k, d=None: "deepgram-nova-3" if k == "model_name" else d
        dg_stub.config.get_api_key.return_value = ""
        dg_stub.config.get_groq_api_key.return_value = "gsk_AutoUpgradeDeepgramUnsupported"
        self.assertEqual(GeminiFlowApp._resolve_active_asr_model(dg_stub), "groq-whisper-turbo")

        # 1. Multilingual detection & auto-upgrade off .en-only local model when cloud key exists
        for sel, expected_multi in (
            (["English"], False),
            (["Hindi"], True),
            (["Kannada"], True),
            (["Marathi"], True),
            (["French"], True),
            (["Spanish"], True),
            (["English", "Kannada"], True),
        ):
            app_stub = mock.MagicMock()
            app_stub.config.get_selected_languages.return_value = sel
            app_stub.config.get_asr_provider.return_value = "auto"
            app_stub.config.get.side_effect = lambda k, d=None: "Offline Local Speech (Whisper AI)" if k == "model_name" else d
            app_stub.config.get_api_key.return_value = "AIzaSyMultilingualTestKey"
            app_stub.config.get_groq_api_key.return_value = ""
            app_stub._is_multilingual_selection = lambda s=app_stub: GeminiFlowApp._is_multilingual_selection(s)

            self.assertEqual(GeminiFlowApp._is_multilingual_selection(app_stub), expected_multi)
            resolved = GeminiFlowApp._resolve_active_asr_model(app_stub)
            if expected_multi:
                self.assertEqual(resolved, "gemini-2.5-flash")
            else:
                self.assertEqual(resolved, "Offline Local Speech (Whisper AI)")

            instr = GeminiFlowApp._get_language_system_instruction(app_stub)
            self.assertIn("100% FIDELITY", instr.upper())
            if expected_multi:
                self.assertIn(sel[0].split()[0], instr)
                self.assertIn("TRANSLATE THE SPOKEN THOUGHTS INTO ENGLISH", instr.upper())

        # 2. Enforce-language service preserves selected language and translates unselected language to English
        session = mock.MagicMock(spec=requests.Session)
        ok_resp = mock.MagicMock()
        ok_resp.status_code = 200
        ok_resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Hello, how are you?"}]}}]}
        session.post.return_value = ok_resp

        svc = GeminiTransformService(api_key="AIzaSyLangEnforceKey", session=session)
        res = svc.enforce_language_selection(
            "ನಮಸ್ಕಾರ, ಹೇಗಿದ್ದೀರಾ?",
            selected_languages=["French"],
            detected_language="kn",
        )
        self.assertTrue(res.success)
        self.assertEqual(res.text, "Hello, how are you?")
        _, kwargs = session.post.call_args
        sys_txt = kwargs["json"]["system_instruction"]["parts"][0]["text"]
        self.assertIn("French", sys_txt)
        self.assertIn("kn", sys_txt)
        self.assertIn("ENGLISH", sys_txt.upper())


if __name__ == "__main__":
    unittest.main(verbosity=2)
