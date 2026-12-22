"""
Regression test suite for permanent prevention of UI freezes / white screens ("Not Responding")
when using Test Microphone and the Audio Device tab in SettingsDialog.
"""
import sys
import time
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


class TestMicTestAndAudioDeviceNoFreeze(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        import shutil
        import tempfile
        import app.config as cfg_mod
        self._tmp_dir = tempfile.TemporaryDirectory()
        tmp_cfg = Path(self._tmp_dir.name) / "config.json"
        if cfg_mod.CONFIG_FILE.exists():
            shutil.copy2(cfg_mod.CONFIG_FILE, tmp_cfg)
        self._cfg_patch = mock.patch.object(cfg_mod, "CONFIG_FILE", tmp_cfg)
        self._cfg_patch.start()

    def tearDown(self):
        self._cfg_patch.stop()
        self._tmp_dir.cleanup()

    def _make_dialog(self):
        from app.config import ConfigManager
        from app.gemini_engine import GeminiEngine
        from app.ui.settings_dialog import SettingsDialog

        cfg = ConfigManager()
        gem = GeminiEngine(api_key=cfg.get_api_key())
        with mock.patch("app.audio_recorder.AudioRecorder.get_audio_environment_status", return_value={
            "connection_status": "wired_connected",
            "status_label": "Wired Connected • 3.5mm Audio Jack (TRRS/Pin)",
            "status_detail": "Auto-selected wired headset mic.",
            "recommended_device": {
                "index": 14,
                "name": "Headset Microphone (Realtek(R) Audio)",
                "friendly_name": "Headset Microphone (Realtek(R) Audio)",
                "connection_type": "Wired",
                "device_category": "3.5mm Audio Jack (TRRS/Pin)",
                "connector_detail": "Wired 3.5mm Audio Jack (Pin Connector)",
            },
            "devices": [
                {
                    "index": 14,
                    "name": "Headset Microphone (Realtek(R) Audio)",
                    "friendly_name": "Headset Microphone (Realtek(R) Audio)",
                    "connection_type": "Wired",
                    "device_category": "3.5mm Audio Jack (TRRS/Pin)",
                    "connector_detail": "Wired 3.5mm Audio Jack (Pin Connector)",
                }
            ],
        }):
            dlg = SettingsDialog(cfg, gem)
        return dlg

    def test_monitor_only_audio_recorder_skips_heavy_pipeline_and_double_close(self):
        from app.audio_recorder import AudioRecorder

        amps = []
        rec = AudioRecorder(on_amplitude=lambda a: amps.append(a), monitor_only=True)
        self.assertIsNone(rec._noise_suppressor)

        mock_stream = mock.MagicMock()
        with mock.patch("app.audio_recorder.sd") as mock_sd:
            mock_sd.query_devices.return_value = {"max_input_channels": 1, "default_samplerate": 48000, "index": 14}
            mock_sd.InputStream.return_value = mock_stream
            self.assertTrue(rec.start_recording())
            self.assertIsNone(rec._writer_thread)

            # Simulate real-time audio callbacks
            samples = np.full((1024, 1), 0.05, dtype=np.float32)
            for _ in range(10):
                rec._audio_callback(samples, 1024, None, None)

            self.assertEqual(len(amps), 10)
            self.assertTrue(rec._raw_queue.empty())

            # Concurrent stop_recording calls must close stream exactly once and never call build_full_wav_bytes
            with mock.patch.object(rec, "build_full_wav_bytes", side_effect=AssertionError("Must not run VAD/WAV on monitor_only")):
                t1 = threading.Thread(target=rec.stop_recording)
                t2 = threading.Thread(target=rec.stop_recording)
                t1.start()
                t2.start()
                t1.join(timeout=2.0)
                t2.join(timeout=2.0)

        self.assertEqual(mock_stream.stop.call_count, 1)
        self.assertEqual(mock_stream.close.call_count, 1)

    def test_mic_test_non_blocking_start_stop_and_cross_thread_vu_updates(self):
        dlg = self._make_dialog()
        try:
            # Switch to Audio Device tab
            dlg.tabs.setCurrentIndex(6)

            created_recorders = []

            class FakeSlowRecorder:
                def __init__(self, on_amplitude=None, monitor_only=False):
                    self.on_amplitude = on_amplitude
                    self.monitor_only = monitor_only
                    self.is_recording = False
                    self.device_disconnected = False
                    self.device_index = None
                    created_recorders.append(self)

                def set_device(self, idx):
                    self.device_index = idx

                def start_recording(self):
                    # Simulate a slow Windows WASAPI/Bluetooth driver startup
                    time.sleep(0.25)
                    self.is_recording = True
                    return True

                def stop_recording(self, fast_streaming=False):
                    # Simulate a slow driver teardown
                    time.sleep(0.25)
                    self.is_recording = False
                    return "", b"", 0.5, 0, 0.0

            with mock.patch("app.ui.settings_dialog.AudioRecorder", FakeSlowRecorder):
                # 1. Start mic test must return immediately without blocking GUI thread
                t0 = time.perf_counter()
                dlg._toggle_mic_test()
                start_call_elapsed = time.perf_counter() - t0
                self.assertLess(start_call_elapsed, 0.08, f"_toggle_mic_test blocked GUI thread: {start_call_elapsed:.3f}s")

                # Wait for background open worker to finish and deliver mic_test_started signal
                deadline = time.time() + 3.0
                while not dlg._mic_test_active and time.time() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)

                self.assertTrue(dlg._mic_test_active)
                self.assertEqual(dlg.btn_test_mic.text(), "Stop Test")
                self.assertEqual(len(created_recorders), 1)
                self.assertTrue(created_recorders[0].monitor_only)

                # 2. Fire 100 rapid callbacks from a non-GUI audio thread (must NOT touch Qt widgets directly!)
                callback_errors = []

                def _audio_thread_burst():
                    try:
                        for i in range(100):
                            created_recorders[0].on_amplitude(0.5 if i % 2 == 0 else 0.75)
                            time.sleep(0.002)
                    except Exception as ex:
                        callback_errors.append(ex)

                bg = threading.Thread(target=_audio_thread_burst)
                bg.start()
                while bg.is_alive():
                    self.app.processEvents()
                    time.sleep(0.01)
                bg.join()
                self.assertEqual(callback_errors, [])

                # Pump GUI timer ticks to verify VU meter updates cleanly on GUI thread
                time.sleep(0.05)
                self.app.processEvents()
                self.assertGreater(dlg.mic_level_bar.value(), 0)
                self.assertNotEqual(dlg.mic_level_label.text(), "0%")

                # 3. Stop mic test must return immediately without blocking GUI thread
                t1 = time.perf_counter()
                dlg._toggle_mic_test()
                stop_call_elapsed = time.perf_counter() - t1
                self.assertLess(stop_call_elapsed, 0.08, f"_stop_mic_test blocked GUI thread: {stop_call_elapsed:.3f}s")
                self.assertFalse(dlg._mic_test_active)
                self.assertIsNone(dlg.test_recorder)
                self.assertEqual(dlg.btn_test_mic.text(), "Test Microphone")
                self.assertEqual(dlg.mic_level_bar.value(), 0)
                self.assertEqual(dlg.mic_level_label.text(), "0%")

                # Wait for background close worker to finish cleanly
                deadline = time.time() + 2.0
                while created_recorders[0].is_recording and time.time() < deadline:
                    time.sleep(0.02)
                self.assertFalse(created_recorders[0].is_recording)
        finally:
            dlg.close()

    def test_tab_switch_and_reject_stop_active_mic_test(self):
        dlg = self._make_dialog()
        try:
            dlg.tabs.setCurrentIndex(6)
            fake_rec = mock.MagicMock()
            fake_rec.is_recording = True
            fake_rec.device_disconnected = False
            dlg.test_recorder = fake_rec
            dlg._mic_test_active = True

            # Switching away from Audio Device tab must stop mic test
            dlg.tabs.setCurrentIndex(0)
            self.assertFalse(dlg._mic_test_active)
            self.assertIsNone(dlg.test_recorder)

            # Pressing Escape / reject() while on Audio Device tab must also stop mic test
            dlg.tabs.setCurrentIndex(6)
            fake_rec2 = mock.MagicMock()
            fake_rec2.is_recording = True
            fake_rec2.device_disconnected = False
            dlg.test_recorder = fake_rec2
            dlg._mic_test_active = True
            dlg.reject()
            self.assertFalse(dlg._mic_test_active)
            self.assertIsNone(dlg.test_recorder)
        finally:
            dlg.close()

    def test_poll_live_updates_and_rescan_never_block_gui_thread(self):
        dlg = self._make_dialog()
        try:
            dlg.tabs.setCurrentIndex(6)
            dlg.show()
            self.app.processEvents()

            slow_env = {
                "connection_status": "wireless_connected",
                "status_label": "Wireless Connected • Earbuds",
                "status_detail": "Auto-selected wireless earbuds.",
                "recommended_device": {
                    "index": 21,
                    "name": "AirPods Pro Hands-Free AG Audio",
                    "friendly_name": "AirPods Pro",
                    "connection_type": "Wireless",
                    "device_category": "Earbuds",
                    "connector_detail": "Bluetooth Wireless Earbuds",
                },
                "devices": [
                    {
                        "index": 21,
                        "name": "AirPods Pro Hands-Free AG Audio",
                        "friendly_name": "AirPods Pro",
                        "connection_type": "Wireless",
                        "device_category": "Earbuds",
                        "connector_detail": "Bluetooth Wireless Earbuds",
                    }
                ],
            }

            def _slow_scan(force_refresh=False):
                time.sleep(0.30)
                return slow_env

            with mock.patch("app.audio_recorder.AudioRecorder.get_audio_environment_status", side_effect=_slow_scan):
                t0 = time.perf_counter()
                dlg._poll_live_updates()
                poll_elapsed = time.perf_counter() - t0
                self.assertLess(poll_elapsed, 0.08, f"_poll_live_updates blocked GUI thread: {poll_elapsed:.3f}s")

                # Wait for async scan signal to update mic_combo
                deadline = time.time() + 2.0
                while dlg._mic_scan_in_flight and time.time() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.app.processEvents()

                self.assertIn("AirPods Pro", dlg.mic_combo.itemText(1))
        finally:
            dlg.close()

    def test_device_detector_com_sta_safe(self):
        from app.audio.device_detector import _get_default_windows_capture_guids
        # Must run cleanly on Qt's STA GUI thread without exceptions or COM apartment errors
        console_id, comm_id = _get_default_windows_capture_guids()
        self.assertIsInstance(console_id, str)
        self.assertIsInstance(comm_id, str)


if __name__ == "__main__":
    unittest.main(verbosity=2)
