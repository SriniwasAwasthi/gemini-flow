import ctypes
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_qapp = QApplication.instance() or QApplication([])


class TestPortAudioSerialization(unittest.TestCase):
    def test_refresh_portaudio_never_overlaps_recorder_stream_ops(self):
        """
        Ensures refresh_portaudio_devices(sd._terminate/_initialize) cannot run
        concurrently with AudioRecorder PortAudio queries or InputStream creation.
        """
        from app.audio import device_detector
        from app.audio_recorder import AudioRecorder

        active_ops = 0
        terminate_during_op = False
        state_lock = threading.Lock()

        fake_sd = MagicMock()
        fake_sd._ffi = object()

        def fake_query_devices(*args, **kwargs):
            nonlocal active_ops
            with state_lock:
                active_ops += 1
            try:
                time.sleep(0.015)
                if args:
                    return {
                        "index": 0,
                        "name": "USB Mic",
                        "max_input_channels": 1,
                        "default_samplerate": 16000.0,
                        "hostapi": 0,
                    }
                return [
                    {
                        "index": 0,
                        "name": "USB Mic",
                        "max_input_channels": 1,
                        "default_samplerate": 16000.0,
                        "hostapi": 0,
                    }
                ]
            finally:
                with state_lock:
                    active_ops -= 1

        def fake_terminate():
            nonlocal terminate_during_op
            with state_lock:
                if active_ops > 0:
                    terminate_during_op = True

        fake_sd.query_devices.side_effect = fake_query_devices
        fake_sd.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
        fake_sd.check_input_settings.return_value = None
        fake_sd._terminate.side_effect = fake_terminate
        fake_sd._initialize.return_value = None
        fake_sd.InputStream.side_effect = lambda **kw: MagicMock(active=True)

        rec = AudioRecorder(sample_rate=16000, channels=1)
        rec._standby_armed = True
        rec.device_index = 0

        errors = []
        with patch("app.audio_recorder.sd", fake_sd), patch("app.audio.device_detector.sd", fake_sd):
            def arm_loop():
                try:
                    for _ in range(12):
                        rec._arm_standby_stream(force_refresh=True)
                        rec.close_standby_stream()
                except Exception as exc:
                    errors.append(exc)

            def refresh_loop():
                try:
                    for _ in range(25):
                        device_detector.refresh_portaudio_devices(force=True, min_interval_sec=0.0)
                        time.sleep(0.002)
                except Exception as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=arm_loop)
            t2 = threading.Thread(target=refresh_loop)
            t1.start()
            t2.start()
            t1.join(timeout=10.0)
            t2.join(timeout=10.0)

        self.assertEqual(errors, [])
        self.assertFalse(terminate_during_op, "sd._terminate ran concurrently with active PortAudio query/open")

    def test_recover_stalled_stream_refreshes_portaudio(self):
        """
        recover_stalled_stream() must release its active stream count across
        refresh_portaudio_devices(force=True) so PortAudio reset is allowed.
        """
        from app.audio import device_detector
        from app.audio_recorder import AudioRecorder

        fake_sd = MagicMock()
        fake_sd._ffi = object()
        fake_sd.query_devices.return_value = {
            "index": 0,
            "name": "USB Mic",
            "max_input_channels": 1,
            "default_samplerate": 16000.0,
            "hostapi": 0,
        }
        fake_sd.check_input_settings.return_value = None
        new_stream = MagicMock()
        fake_sd.InputStream.return_value = new_stream

        rec = AudioRecorder()
        rec.is_recording = True
        rec.device_index = 0
        rec._configured_device_index = 0
        rec._buffers_delivered = 0
        rec._total_16k_samples = 0
        rec.stream = MagicMock()

        orig_active_count = device_detector._ACTIVE_STREAM_COUNT
        device_detector.set_audio_stream_active(True)
        rec._stream_active_registered = True

        try:
            with patch("app.audio_recorder.sd", fake_sd), \
                 patch("app.audio.device_detector.sd", fake_sd), \
                 patch("app.audio.device_detector.AudioDeviceDetector.select_best_microphone", return_value=None):
                ok = rec.recover_stalled_stream()
            self.assertTrue(ok)
            self.assertGreaterEqual(fake_sd._terminate.call_count, 1)
            self.assertTrue(rec._stream_active_registered)
        finally:
            if rec._stream_active_registered:
                device_detector.set_audio_stream_active(False)
                rec._stream_active_registered = False
            device_detector._ACTIVE_STREAM_COUNT = orig_active_count


class TestGuiThreadNonBlocking(unittest.TestCase):
    def test_settings_poll_live_updates_does_not_force_portaudio_refresh(self):
        """Audio tab background polling must use force_refresh=False and skip while saving."""
        from app.ui.settings_dialog import SettingsDialog

        stub = MagicMock(spec=SettingsDialog)
        stub.isVisible.return_value = True
        stub._is_saving = False
        stub._mic_test_active = False
        stub._mic_test_starting = False
        stub._mic_scan_in_flight = False
        stub.tabs = MagicMock()
        stub.tabs.currentIndex.return_value = 1
        stub.tabs.tabText.return_value = "Audio & Mic"
        stub.mic_combo = MagicMock()
        stub.mic_combo.view.return_value = None
        stub._last_history_mtime = 0
        stub._last_history_len = 0
        stub._last_top_id = ""

        SettingsDialog._poll_live_updates(stub)
        stub._start_async_mic_scan.assert_called_once_with(force_refresh=False, user_triggered=False)

        stub._start_async_mic_scan.reset_mock()
        stub._is_saving = True
        SettingsDialog._poll_live_updates(stub)
        stub._start_async_mic_scan.assert_not_called()

    def test_update_mic_specs_display_never_calls_sync_scan_on_gui_thread(self):
        """_update_mic_specs_display(None) must trigger async scan instead of blocking GUI."""
        from app.ui.settings_dialog import SettingsDialog

        stub = MagicMock(spec=SettingsDialog)
        stub._last_audio_env = None
        stub._initial_load_done = True
        stub.theme_mode = "dark"
        stub.mic_status_badge = MagicMock()
        stub.lbl_spec_category = MagicMock()
        stub.lbl_spec_device = MagicMock()
        stub.mic_desc = MagicMock()
        stub.lbl_spec_status = MagicMock()
        stub.lbl_spec_conn_type = MagicMock()
        stub.mic_combo = MagicMock()
        stub.mic_combo.currentData.return_value = None

        with patch("app.ui.settings_dialog.AudioRecorder.get_audio_environment_status") as sync_scan:
            SettingsDialog._update_mic_specs_display(stub, env=None)
            sync_scan.assert_not_called()
        stub._start_async_mic_scan.assert_called_once_with(force_refresh=False, user_triggered=False)
        badge_arg = stub.mic_status_badge.setText.call_args[0][0]
        self.assertIn("Scanning", badge_arg)

    def test_hotkey_capture_release_marshals_to_gui_thread_via_signal(self):
        """_on_pynput_release must emit stop_delay_requested instead of calling QTimer from worker thread."""
        from app.ui.settings_dialog import HotkeyCaptureButton

        btn = HotkeyCaptureButton()
        btn.is_recording = True
        btn._pressed_keys = {"fake_key"}

        main_tid = threading.current_thread().ident
        timer_threads = []

        def fake_single_shot(*args, **kwargs):
            timer_threads.append(threading.current_thread().ident)

        emitted = []
        btn.signals.stop_delay_requested.connect(lambda: emitted.append(True))

        with patch("app.ui.settings_dialog.QTimer.singleShot", side_effect=fake_single_shot):
            t = threading.Thread(target=lambda: btn._on_pynput_release("fake_key"))
            t.start()
            t.join(timeout=2.0)
            self.assertEqual(timer_threads, [], "Worker thread must never call QTimer.singleShot directly")
            QCoreApplication.processEvents()
        self.assertTrue(emitted, "stop_delay_requested signal should have been emitted and queued cleanly")
        self.assertEqual(timer_threads, [main_tid], "QTimer.singleShot must run on the Qt GUI thread")

    def test_hotkey_manager_reset_keys_and_check_health_are_non_blocking(self):
        """reset_keys() and check_health() must never stall the GUI thread."""
        from app.hotkey_manager import HotkeyManager

        hm = HotkeyManager()
        hm.is_active = True
        hm._listener = MagicMock()
        hm._listener.is_alive.return_value = False
        hm._win32_thread = MagicMock()
        hm._win32_thread.is_alive.return_value = True

        # Acquire lock on another thread and confirm reset_keys returns immediately
        gate = threading.Event()
        release = threading.Event()

        def hold_lock():
            with hm._lock:
                gate.set()
                release.wait(timeout=2.0)

        t = threading.Thread(target=hold_lock, daemon=True)
        t.start()
        self.assertTrue(gate.wait(timeout=1.0))

        t0 = time.perf_counter()
        hm.reset_keys()
        dt = time.perf_counter() - t0
        release.set()
        t.join(timeout=1.0)
        self.assertLess(dt, 0.25, "reset_keys() blocked while pynput lock was held")

        restart_started = threading.Event()
        block_restart = threading.Event()

        def slow_restart():
            restart_started.set()
            block_restart.wait(timeout=1.0)

        with patch.object(hm, "restart", side_effect=slow_restart):
            t0 = time.perf_counter()
            healthy = hm.check_health()
            dt = time.perf_counter() - t0
            self.assertFalse(healthy)
            self.assertLess(dt, 0.25, "check_health() blocked waiting on restart")
            self.assertTrue(restart_started.wait(timeout=1.0))
            block_restart.set()


class TestWin32AndTextInjectorSafety(unittest.TestCase):
    def test_focus_target_window_does_not_use_attach_thread_input(self):
        """focus_target_window must never call AttachThreadInput on the Qt GUI thread."""
        from app import text_injector

        inj = text_injector.TextInjector()
        inj.last_target_hwnd = 0x12345

        fake_user32 = MagicMock()
        fake_user32.GetForegroundWindow.return_value = 0x99999

        with patch.object(text_injector, "user32", fake_user32):
            inj.focus_target_window()

        fake_user32.AttachThreadInput.assert_not_called()
        fake_user32.BringWindowToTop.assert_called_once_with(0x12345)
        fake_user32.SetForegroundWindow.assert_called_once_with(0x12345)

    def test_64bit_ctypes_pointer_signatures_configured(self):
        """All critical Win32 handle/pointer functions must declare 64-bit pointer restype."""
        from app import text_injector
        from app.audio import device_detector
        from app import main as app_main

        device_detector._WIN32_TYPES_CONFIGURED = False
        device_detector._configure_win32_ctypes_signatures()

        app_main._MAIN_WIN32_TYPES_CONFIGURED = False
        app_main._configure_main_win32_ctypes()

        self.assertIs(text_injector.kernel32.GlobalAlloc.restype, ctypes.c_void_p)
        self.assertIs(text_injector.kernel32.GlobalLock.restype, ctypes.c_void_p)
        self.assertIs(text_injector.kernel32.OpenProcess.restype, ctypes.c_void_p)
        self.assertIs(text_injector.user32.GetForegroundWindow.restype, ctypes.c_void_p)
        self.assertIs(text_injector.user32.SetClipboardData.restype, ctypes.c_void_p)

        self.assertIs(ctypes.windll.kernel32.CreateMutexW.restype, ctypes.c_void_p)
        self.assertIs(ctypes.windll.kernel32.OpenProcess.restype, ctypes.c_void_p)
        self.assertIs(ctypes.windll.user32.LoadImageW.restype, ctypes.c_void_p)


class TestMainAppWatchdogAndHudDispatch(unittest.TestCase):
    def test_hud_dispatch_and_standby_watchdog_dedup(self):
        """HUD click handlers run on daemon threads and standby watchdog prevents overlapping threads."""
        from app.main import GeminiFlowApp

        stub = MagicMock(spec=GeminiFlowApp)
        stub._standby_watchdog_lock = threading.Lock()
        stub._standby_watchdog_in_flight = False

        called_threads = []
        done = threading.Event()

        def fake_start():
            called_threads.append(threading.current_thread().ident)
            done.set()

        stub.on_start_speech = fake_start
        GeminiFlowApp._on_hud_mic_clicked(stub)
        self.assertTrue(done.wait(timeout=1.0))
        self.assertNotEqual(called_threads[0], threading.current_thread().ident)

        entered = threading.Event()
        release = threading.Event()
        call_count = 0

        def slow_refresh():
            nonlocal call_count
            call_count += 1
            entered.set()
            release.wait(timeout=1.5)

        stub.recorder = MagicMock()
        stub.recorder.is_recording = False
        stub.recorder.refresh_standby_if_needed.side_effect = slow_refresh

        GeminiFlowApp._trigger_standby_watchdog_async(stub)
        self.assertTrue(entered.wait(timeout=1.0))
        GeminiFlowApp._trigger_standby_watchdog_async(stub)
        time.sleep(0.05)
        self.assertEqual(call_count, 1, "Overlapping AudioStandbyWatchdog threads should be deduplicated")
        release.set()


if __name__ == "__main__":
    unittest.main()
