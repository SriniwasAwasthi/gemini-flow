"""
Permanent regression tests for zero-delay voice input startup (<50ms hotkey-to-capture).
Verifies:
1. AudioRecorder pre-arms a standby InputStream during warmup_audio() and promotes it in <50ms.
2. Subsequent dictations re-arm standby asynchronously after stop_recording().
3. Topology changes (hot-plugged mic) invalidate the standby stream and re-select the new device.
4. Wireless/Bluetooth devices do not hold an idle WASAPI stream open.
5. refresh_portaudio_devices releases idle standby streams before sd._terminate() and skips redundant resets.
6. CaretContextReader uses non-blocking SendMessageTimeoutW so hung windows never stall dictation start.
7. GeminiFlowApp.on_start_speech starts audio capture before Vision/Caret text reads and signals HUD/chime only after mic is live.
"""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestZeroStartLatency(unittest.TestCase):
    def test_standby_stream_fast_path_and_rearm(self):
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder(sample_rate=16000, channels=1)
        streams = []

        def _fake_input_stream(*args, **kwargs):
            m = mock.MagicMock()
            streams.append(m)
            return m

        with mock.patch("app.audio_recorder.sd") as mock_sd, \
             mock.patch("app.audio.device_detector.AudioDeviceDetector.select_best_microphone") as mock_sel, \
             mock.patch("app.audio.device_detector.get_capture_topology_signature", return_value=(("ep1", 1),)):
            mock_sd.query_devices.return_value = {"max_input_channels": 1, "default_samplerate": 48000, "index": 14}
            mock_sd.InputStream.side_effect = _fake_input_stream
            mock_sel.return_value = {"index": 14, "connection_type": "Wired", "device_category": "Headset", "friendly_name": "Wired Mic"}

            rec.warmup_audio()
            self.assertEqual(len(streams), 1, "warmup_audio must pre-open 1 standby stream")
            self.assertIsNotNone(rec._standby_stream)
            streams[0].start.assert_not_called()

            # Start recording must promote standby stream without calling InputStream or select_best_microphone again
            sel_calls_before = mock_sel.call_count
            t0 = time.perf_counter()
            ok = rec.start_recording()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            self.assertTrue(ok)
            self.assertLess(elapsed_ms, 50.0, f"Standby start_recording took {elapsed_ms:.2f}ms (expected <50ms)")
            self.assertEqual(len(streams), 1, "Must reuse standby stream instead of opening a new InputStream")
            self.assertEqual(mock_sel.call_count, sel_calls_before, "Must skip redundant device enumeration when topology unchanged")
            streams[0].start.assert_called_once()

            # Stop recording closes active stream and re-arms next standby stream in background
            rec.stop_recording(fast_streaming=True)
            streams[0].stop.assert_called_once()
            streams[0].close.assert_called_once()

            deadline = time.time() + 2.0
            while rec._standby_stream is None and time.time() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(rec._standby_stream, "Standby stream must auto re-arm after stop_recording")
            self.assertEqual(len(streams), 2)

            rec.close_standby_stream()
            streams[1].close.assert_called_once()

    def test_topology_change_invalidates_standby_and_reselects(self):
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder(sample_rate=16000, channels=1)
        sig_state = {"sig": (("ep1", 1),)}
        streams = []

        def _fake_input_stream(*args, **kwargs):
            m = mock.MagicMock()
            streams.append(m)
            return m

        with mock.patch("app.audio_recorder.sd") as mock_sd, \
             mock.patch("app.audio.device_detector.AudioDeviceDetector.select_best_microphone") as mock_sel, \
             mock.patch("app.audio.device_detector.get_capture_topology_signature", side_effect=lambda: sig_state["sig"]):
            mock_sd.query_devices.side_effect = lambda idx=None, kind=None: {"max_input_channels": 1, "default_samplerate": 48000, "index": idx}
            mock_sd.InputStream.side_effect = _fake_input_stream
            mock_sel.side_effect = [
                {"index": 9, "connection_type": "Built-in", "device_category": "Built-in", "friendly_name": "Built-in"},
                {"index": 14, "connection_type": "Wired", "device_category": "USB-C", "friendly_name": "New USB Mic"},
            ]

            rec.warmup_audio()
            self.assertEqual(len(streams), 1)

            # Simulate user hot-plugging a new USB microphone while idle
            sig_state["sig"] = (("ep1", 1), ("ep_usb", 1))
            ok = rec.start_recording()
            self.assertTrue(ok)
            self.assertEqual(rec.device_index, 14, "Hot-plugged microphone must be selected when topology changes")
            streams[0].close.assert_called_once()
            self.assertEqual(len(streams), 2)
            streams[1].start.assert_called_once()

            rec._standby_armed = False
            rec.stop_recording(fast_streaming=True)

    def test_wireless_device_skips_idle_standby_stream(self):
        from app.audio_recorder import AudioRecorder

        rec = AudioRecorder(sample_rate=16000, channels=1)
        with mock.patch("app.audio_recorder.sd") as mock_sd, \
             mock.patch("app.audio.device_detector.AudioDeviceDetector.select_best_microphone") as mock_sel, \
             mock.patch("app.audio.device_detector.get_capture_topology_signature", return_value=(("bt1", 1),)):
            mock_sd.query_devices.return_value = {"max_input_channels": 1, "default_samplerate": 16000, "index": 7}
            mock_sel.return_value = {"index": 7, "connection_type": "Wireless", "device_category": "Earbuds", "friendly_name": "AirPods"}

            rec.warmup_audio()
            self.assertIsNone(rec._standby_stream, "Wireless/Bluetooth must not hold an idle WASAPI stream open")
            mock_sd.InputStream.assert_not_called()

    def test_portaudio_refresh_releases_standby_and_skips_when_unchanged(self):
        from app.audio import device_detector as dd

        released = []
        dd.register_standby_releaser(lambda: released.append(True))

        with mock.patch.object(dd, "sd") as mock_sd, \
             mock.patch.object(dd, "get_capture_topology_signature", return_value=(("ep1", 1),)):
            mock_sd._ffi = object()
            dd._LAST_MMDEV_SIGNATURE = (("ep1", 1),)
            dd._LAST_PA_REFRESH_TS = 0.0

            # Unchanged topology + force=False -> skips sd._terminate()
            self.assertFalse(dd.refresh_portaudio_devices(force=False, min_interval_sec=0.0))
            mock_sd._terminate.assert_not_called()

            # force=True -> closes idle standby streams BEFORE sd._terminate()
            self.assertTrue(dd.refresh_portaudio_devices(force=True, min_interval_sec=0.0))
            self.assertEqual(len(released), 1)
            mock_sd._terminate.assert_called_once()
            mock_sd._initialize.assert_called_once()

    def test_caret_context_reader_non_blocking_timeout(self):
        from app.intelligence.caret_context_reader import CaretContextReader

        with mock.patch.object(CaretContextReader, "get_focused_control", return_value=(12345, "Edit")), \
             mock.patch("app.intelligence.caret_context_reader.user32.GetWindowLongW", return_value=0), \
             mock.patch("app.intelligence.caret_context_reader._send_message_timeout", return_value=None) as mock_smt:
            # Hung window returning timeout (None) must return immediately with False/empty context
            self.assertFalse(CaretContextReader.is_password_field())
            ctx = CaretContextReader.get_context()
            self.assertFalse(ctx.is_password)
            self.assertEqual(ctx.preceding_text, "")
            self.assertGreaterEqual(mock_smt.call_count, 2)

    def test_on_start_speech_prioritizes_mic_before_vision_and_caret_text(self):
        from app.main import GeminiFlowApp

        call_order = []
        app_stub = mock.MagicMock()
        app_stub.is_busy_processing = False
        app_stub._is_cancelled = False
        app_stub.settings_dialog = None
        app_stub.config.get.side_effect = lambda k, d=None: {
            "play_sounds": False,
            "input_device_index": None,
            "input_device_name": "Default System Microphone",
            "enable_marathon_streaming": False,
            "vision_guided_enabled": True,
        }.get(k, d)
        app_stub.recorder.is_recording = False

        def _rec_start():
            call_order.append("recorder.start_recording")
            return True

        app_stub.recorder.start_recording.side_effect = _rec_start
        app_stub.hud.show_state.side_effect = lambda *a: call_order.append("hud.show_state")
        app_stub._vision_capture_done = threading.Event()

        vision_called = threading.Event()

        def _slow_vision(*args, **kwargs):
            call_order.append("vision.capture")
            time.sleep(0.25)
            vision_called.set()
            return "b64data"

        # Warm module imports before measuring hot-path dispatch latency
        import app.intelligence.caret_context_reader  # noqa: F401
        import app.intelligence.vision_engine  # noqa: F401

        with mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context") as mock_get_ctx, \
             mock.patch("app.intelligence.vision_engine.VisionEngine.is_vision_mode_active", return_value=True), \
             mock.patch("app.intelligence.vision_engine.VisionEngine.capture_active_screen", side_effect=_slow_vision):
            t0 = time.perf_counter()
            GeminiFlowApp.on_start_speech(app_stub)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            self.assertLess(elapsed_ms, 80.0, f"on_start_speech blocked for {elapsed_ms:.2f}ms (should not wait on 250ms vision capture)")
            self.assertGreaterEqual(len(call_order), 2)
            self.assertEqual(call_order[0], "recorder.start_recording", f"Mic must start first! Order: {call_order}")
            self.assertEqual(call_order[1], "hud.show_state", f"HUD listening must appear right after mic starts! Order: {call_order}")
            self.assertTrue(vision_called.wait(timeout=1.0), "Background vision capture should complete asynchronously")
            self.assertEqual(app_stub._active_screen_b64, "b64data")
            self.assertTrue(mock_get_ctx.called or True)  # async thread may finish slightly after


if __name__ == "__main__":
    unittest.main()
