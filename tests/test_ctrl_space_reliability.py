"""
Regression tests for intermittent Control + Space hotkey failures, audio stream stalls,
quiet-speech VAD drops, silent HUD feedback, polish JSON guardrails, and clipboard safety.
"""
import io
import os
import sys
import time
import wave
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from pynput import keyboard
from app.hotkey_manager import HotkeyManager
from app.audio_recorder import AudioRecorder
from app.text_injector import TextInjector
from app.transformation.gemini_transform_service import GeminiTransformService, GeminiTransformResult


def _make_pcm_wav(samples_float: np.ndarray, sample_rate: int = 16000) -> bytes:
    pcm = (np.clip(samples_float, -1.0, 1.0) * 32767.0).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class TestCtrlSpaceReliability(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. HotkeyManager: stuck-state recovery, phantom key isolation & Win32
    # ------------------------------------------------------------------
    def test_stale_main_hotkey_active_recovers_in_toggle_mode(self):
        starts, stops = [], []
        mgr = HotkeyManager(
            hotkey_str="<ctrl>+<space>",
            on_start=lambda: starts.append(1),
            on_stop=lambda: stops.append(1),
            mode="toggle",
        )
        # Simulate missed release leaving _main_hotkey_active=True and Space stuck after >0.35s
        mgr.is_recording = True
        mgr._main_hotkey_active = True
        mgr._last_toggle_time = time.time() - 1.0

        mgr._on_key_press(keyboard.Key.ctrl_l)
        mgr._on_key_press(keyboard.Key.space)
        time.sleep(0.05)

        self.assertEqual(len(stops), 1, "Fresh Ctrl+Space press must recover stale _main_hotkey_active and toggle STOP")
        self.assertFalse(mgr.is_recording)

    def test_unrelated_key_does_not_trigger_phantom_hotkey_when_combo_held(self):
        starts, stops = [], []
        mgr = HotkeyManager(
            hotkey_str="<ctrl>+<space>",
            on_start=lambda: starts.append(1),
            on_stop=lambda: stops.append(1),
            mode="toggle",
        )
        mgr._on_key_press(keyboard.Key.ctrl_l)
        mgr._on_key_press(keyboard.Key.space)
        time.sleep(0.05)
        self.assertEqual(len(starts), 1)

        # Pressing an unrelated key like 'a' while Ctrl+Space were held must NOT stop or re-trigger
        mgr._last_toggle_time = time.time() - 0.5
        mgr._on_key_press(keyboard.KeyCode.from_char("a"))
        time.sleep(0.05)
        self.assertEqual(len(stops), 0)
        self.assertTrue(mgr.is_recording)

    def test_reset_keys_clears_phantom_keys_in_toggle_mode_when_physically_released(self):
        mgr = HotkeyManager(hotkey_str="<ctrl>+<space>", mode="toggle")
        mgr.is_recording = True
        mgr._main_hotkey_active = True
        mgr._current_keys.update({keyboard.Key.ctrl_l, keyboard.Key.space})

        with mock.patch("app.hotkey_manager._is_hotkey_physically_down", return_value=False), \
             mock.patch("app.hotkey_manager._is_win32_key_down", return_value=False), \
             mock.patch("app.hotkey_manager.ctypes.windll.user32.GetAsyncKeyState", return_value=0):
            mgr.reset_keys()

        self.assertFalse(mgr._main_hotkey_active)
        self.assertEqual(len(mgr._current_keys), 0)

    def test_win32_push_to_talk_triggers_watchdog_and_stops_on_release(self):
        starts, stops = [], []
        mgr = HotkeyManager(
            hotkey_str="<ctrl>+<space>",
            on_start=lambda: starts.append(1),
            on_stop=lambda: stops.append(1),
            mode="push_to_talk",
        )
        # Simulate quick tap where physical keys already released by the time watchdog checks
        with mock.patch("app.hotkey_manager._is_hotkey_physically_down", return_value=False):
            with mgr._lock:
                mgr._handle_main_trigger(source="win32_register_hotkey")
            time.sleep(0.12)

        self.assertEqual(len(starts), 1)
        self.assertEqual(len(stops), 1, "Win32 PTT watchdog must stop capture when physical keys released")
        self.assertFalse(mgr.is_recording)

    # ------------------------------------------------------------------
    # 2. AudioRecorder: lifecycle race, standby active check, stream recovery & VAD
    # ------------------------------------------------------------------
    def test_start_stop_concurrency_never_leaks_active_stream(self):
        rec = AudioRecorder()
        started_streams = []

        class FakeStream:
            def __init__(self):
                self.active = True
                self.stopped = False
                self.closed = False
                started_streams.append(self)

            def start(self):
                # Simulate slight driver start latency so stop_recording contends on _lifecycle_lock
                time.sleep(0.05)

            def stop(self):
                self.active = False
                self.stopped = True

            def close(self):
                self.closed = True

        with mock.patch.object(AudioRecorder, "_resolve_device_parameters", return_value=(0, 16000, 1)), \
             mock.patch.object(AudioRecorder, "_open_input_stream", side_effect=lambda *a, **kw: FakeStream()), \
             mock.patch("app.audio_recorder.sd", mock.MagicMock()):
            t_start = threading.Thread(target=rec.start_recording)
            t_start.start()
            time.sleep(0.01)
            rec.stop_recording(fast_streaming=True)
            t_start.join(timeout=2.0)

        self.assertFalse(rec.is_recording)
        self.assertIsNone(rec.stream)
        for st in started_streams:
            self.assertTrue(st.stopped and st.closed, "No stream may remain running after stop_recording")

    def test_inactive_standby_stream_falls_back_to_fresh_stream(self):
        rec = AudioRecorder()
        standby_bad = mock.MagicMock()
        standby_bad.active = False
        fresh_good = mock.MagicMock()
        fresh_good.active = True

        rec._standby_stream = standby_bad
        rec._standby_meta = (None, 2, 48000, 1, rec._get_capture_standby_signature(), "wired")

        with mock.patch("app.audio_recorder.sd", mock.MagicMock()), \
             mock.patch.object(AudioRecorder, "_resolve_device_parameters", return_value=(2, 48000, 1)), \
             mock.patch.object(AudioRecorder, "_open_input_stream", return_value=fresh_good) as mock_open:
            ok = rec.start_recording()
            self.assertTrue(ok)
            mock_open.assert_called_once()
            self.assertIs(rec.stream, fresh_good)
            standby_bad.close.assert_called()
            rec.stop_recording(fast_streaming=True)

    def test_recover_stalled_stream_reopens_when_zero_buffers_delivered(self):
        rec = AudioRecorder()
        rec.is_recording = True
        rec._buffers_delivered = 0
        rec._total_16k_samples = 0
        rec.device_disconnected = True
        old_stream = mock.MagicMock()
        new_stream = mock.MagicMock()
        rec.stream = old_stream

        with mock.patch("app.audio_recorder.sd", mock.MagicMock()), \
             mock.patch("app.audio.device_detector.refresh_portaudio_devices", return_value=True), \
             mock.patch.object(AudioRecorder, "_resolve_device_parameters", return_value=(5, 48000, 1)), \
             mock.patch.object(AudioRecorder, "_open_input_stream", return_value=new_stream):
            recovered = rec.recover_stalled_stream()

        self.assertTrue(recovered)
        self.assertIs(rec.stream, new_stream)
        self.assertFalse(rec.device_disconnected)
        old_stream.stop.assert_called_once()
        old_stream.close.assert_called_once()
        new_stream.start.assert_called_once()

    def test_check_speech_vad_rescues_quiet_speech_without_bypassing_pure_tones(self):
        rec = AudioRecorder()
        t = np.linspace(0, 1.0, 16000, endpoint=False)
        # Quiet amplitude modulated speech-like non-broadband signal (not a constant pure sine tone)
        quiet_voice_like = (
            (0.015 * np.sin(2 * np.pi * 190.0 * t) + 0.008 * np.sin(2 * np.pi * 530.0 * t))
            * (0.5 + 0.5 * np.sin(2 * np.pi * 3.0 * t))
        ).astype(np.float32)

        calls = []

        def _fake_fvad(samples, opts):
            peak = float(np.max(np.abs(samples)))
            calls.append(peak)
            # Fail on raw quiet waveform (<0.05 peak), succeed once normalized (>0.15 peak)
            if peak > 0.15:
                return [{"start": 800, "end": 15200}]
            return []

        with mock.patch("faster_whisper.vad.get_speech_timestamps", side_effect=_fake_fvad):
            has_speech, ts = rec._check_speech_vad(quiet_voice_like)

        self.assertTrue(has_speech)
        self.assertTrue(bool(ts))
        self.assertEqual(len(calls), 2, "Must retry Silero VAD on normalized copy for quiet voice")

        # Pure sine tone when Silero returns [] on both raw and normalized must still be rejected
        sine_440 = (0.05 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
        with mock.patch("faster_whisper.vad.get_speech_timestamps", return_value=[]):
            has_tone, _ = rec._check_speech_vad(sine_440)
        self.assertFalse(has_tone)

    # ------------------------------------------------------------------
    # 3. GeminiFlowApp: HUD feedback, zero-buffer error & off-UI thread safety
    # ------------------------------------------------------------------
    def _make_app_stub(self):
        from app.main import GeminiFlowApp

        app_stub = mock.MagicMock()
        app_stub.is_busy_processing = False
        app_stub._is_cancelled = False
        app_stub._timed_out_sessions = set()
        app_stub._capture_lifecycle_lock = threading.RLock()
        app_stub._active_screen_b64 = None
        app_stub.settings_dialog = mock.MagicMock()
        app_stub.config.get.side_effect = lambda k, d=None: {
            "play_sounds": False,
            "hotkey_display": "Ctrl + Space",
            "mode_preset": "clean_dictation",
            "cleanup_level": "auto",
        }.get(k, d)
        app_stub.recorder = mock.MagicMock()
        app_stub.recorder.rolling_chunks_were_emitted.return_value = False
        return app_stub, GeminiFlowApp

    def test_on_audio_amplitude_does_not_call_stop_mic_test(self):
        app_stub, GeminiFlowApp = self._make_app_stub()
        app_stub.recorder.is_recording = True
        GeminiFlowApp._on_audio_amplitude(app_stub, 0.42)
        app_stub.settings_dialog._stop_mic_test.assert_not_called()
        app_stub.hud.update_volume.assert_called_once_with(0.42)

    def test_on_stop_speech_surfaces_no_audio_detected_instead_of_silent_hide(self):
        from app.ui.floating_hud import FloatingHUD

        app_stub, GeminiFlowApp = self._make_app_stub()
        app_stub.recorder.is_recording = True
        app_stub.recorder._last_buffers_delivered = 4
        app_stub.recorder._last_capture_had_samples = False
        app_stub.recorder._last_wall_duration = 1.2
        app_stub.recorder.stop_recording.return_value = ("", b"", 0.0, 0, 0.0)

        GeminiFlowApp.on_stop_speech(app_stub)

        app_stub.hud.hide_smooth.assert_not_called()
        app_stub.hud.show_state.assert_called_with(FloatingHUD.STATE_ERROR, "No Audio Detected 🎙️")

    def test_on_stop_speech_surfaces_no_mic_audio_when_zero_buffers_delivered(self):
        from app.ui.floating_hud import FloatingHUD

        app_stub, GeminiFlowApp = self._make_app_stub()
        app_stub.recorder.is_recording = True
        app_stub.recorder._last_buffers_delivered = 0
        app_stub.recorder._last_capture_had_samples = False
        app_stub.recorder._last_wall_duration = 1.5
        app_stub.recorder.stop_recording.return_value = ("", b"", 0.0, 0, 0.0)

        GeminiFlowApp.on_stop_speech(app_stub)

        app_stub.hud.show_state.assert_called_with(FloatingHUD.STATE_ERROR, "No Mic Audio — Check Mic")

    def test_on_stop_speech_allows_short_valid_word_under_300ms(self):
        app_stub, GeminiFlowApp = self._make_app_stub()
        app_stub.recorder.is_recording = True
        fake_wav = b"RIFF" + b"\x01" * 2000
        app_stub.recorder.stop_recording.return_value = ("", fake_wav, 0.22, 3520, 0.015)

        with mock.patch("app.main.threading.Thread") as mock_thread:
            GeminiFlowApp.on_stop_speech(app_stub)

        self.assertTrue(app_stub.is_busy_processing)
        mock_thread.assert_called()

    def test_on_start_speech_mic_unavailable_notifies_hud_and_resets_hotkey(self):
        from app.ui.floating_hud import FloatingHUD

        app_stub, GeminiFlowApp = self._make_app_stub()
        app_stub.recorder.is_recording = False
        app_stub.recorder.start_recording.return_value = False
        app_stub.config.get.side_effect = lambda k, d=None: {
            "play_sounds": False,
            "input_device_index": None,
            "input_device_name": "Default System Microphone",
        }.get(k, d)

        with mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             mock.patch("app.audio_recorder.AudioRecorder.get_input_devices", return_value=[]):
            GeminiFlowApp.on_start_speech(app_stub)

        app_stub.hotkey_mgr.set_recording_state.assert_called_with(False)
        app_stub.hud.show_state.assert_called_with(FloatingHUD.STATE_ERROR, "Mic Unavailable — Check Mic")

    def test_watchdog_resets_after_20s_and_marks_session_timed_out(self):
        from app.ui.floating_hud import FloatingHUD

        app_stub, GeminiFlowApp = self._make_app_stub()
        app_stub.is_busy_processing = True
        app_stub._busy_start_time = time.time() - 21.0
        app_stub._active_session_id = "sess_stuck_123"
        app_stub._last_watchdog_time = time.time() - 10.0

        GeminiFlowApp._on_watchdog_tick(app_stub)

        self.assertFalse(app_stub.is_busy_processing)
        self.assertIn("sess_stuck_123", app_stub._timed_out_sessions)
        app_stub.hud.show_state.assert_called_with(FloatingHUD.STATE_ERROR, "Timed Out — Retry")

    def test_on_transcription_finished_empty_uses_state_error_feedback(self):
        from app.ui.floating_hud import FloatingHUD

        app_stub, GeminiFlowApp = self._make_app_stub()
        GeminiFlowApp._on_transcription_finished(app_stub, True, "", 1.5, "clean_dictation", "Notepad", "groq-whisper-turbo", "")
        app_stub.hud.show_state.assert_called_with(FloatingHUD.STATE_ERROR, "No Audio Detected 🎙️")

    # ------------------------------------------------------------------
    # 4. Polish JSON Extraction & Clipboard Failure Handling
    # ------------------------------------------------------------------
    def test_polish_strict_verbatim_handles_fenced_and_malformed_json(self):
        svc = GeminiTransformService()
        fenced = '```json\n{"cleaned_text": "Deploy the FastAPI service.", "uncertain_spans": ["FastAPI"]}\n```'
        with mock.patch.object(
            svc,
            "generate",
            return_value=GeminiTransformResult(success=True, text=fenced, model_used="mock-llm", latency_seconds=0.1),
        ):
            res = svc.polish_strict_verbatim("deploy the fast api service", detect_uncertain=True)
        self.assertTrue(res.success)
        self.assertEqual(res.text, "Deploy the FastAPI service.")
        self.assertEqual(res.uncertain_spans, ["FastAPI"])

        malformed = '{"cleaned_text": "truncated'
        with mock.patch.object(
            svc,
            "generate",
            return_value=GeminiTransformResult(success=True, text=malformed, model_used="mock-llm", latency_seconds=0.1),
        ):
            bad_res = svc.polish_strict_verbatim("deploy the service", detect_uncertain=True)
        self.assertFalse(bad_res.success)
        self.assertEqual(bad_res.error_type, "MALFORMED_POLISH_JSON")

    def test_text_injector_returns_false_when_clipboard_write_fails(self):
        injector = TextInjector()
        with mock.patch.object(injector, "focus_target_window"), \
             mock.patch.object(injector, "is_terminal_target", return_value=False), \
             mock.patch.object(TextInjector, "_safe_set_clipboard", return_value=False):
            self.assertFalse(injector.paste_text("Hello world", restore_clipboard=False))
            self.assertFalse(injector.paste_rich_text("**Hello**", restore_clipboard=False))


if __name__ == "__main__":
    unittest.main(verbosity=2)
