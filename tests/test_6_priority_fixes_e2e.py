"""
End-to-End & Physical Human-Usage Verification Suite for the 6 Priority Fixes:
1. (#9 + #10) Fast non-blocking SettingsDialog startup, lazy heavy tabs, real paint/show,
   and 2-way IPC handshake (detects hung server vs live server).
2. (#3) Zero prompt bleeding (Personal/OS-username exclusion, caret path/signature strip,
   1-2 word name-echo purge, AutoLearner OS-name guard, trailing OS-name strip).
3. (#2) Default 85 Hz HPF ON, Wiener STFT OFF when neural denoiser absent, Built-in mic
   broadband speaker/fan bleed rejection.
4. (#4) Streaming CPU ASR uses base.en/small.en instead of forced tiny.en + beam_size=1,
   plus real audio WAV transcription check.
5. (#5 + #6) Always-on final-pass grammar polish during streaming + phrase-refinement
   collapser ('my main project my mini project' -> 'my mini project').
6. (#1 + #8) Topology-cached fast mic scan (<25ms cached) + dead flat-zero mic auto-failover.
"""
import io
import os
import sys
import time
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _make_wav(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class TestSixPriorityFixesE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    # ------------------------------------------------------------------
    # Fix #9 + #10: Non-blocking UI + 2-way IPC Handshake
    # ------------------------------------------------------------------
    def test_01_settings_dialog_fast_init_render_and_lazy_tabs(self):
        import shutil
        import tempfile
        import app.config as cfg_mod
        from app.config import ConfigManager
        from app.gemini_engine import GeminiEngine
        from app.ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as td:
            tmp_cfg = Path(td) / "config.json"
            if cfg_mod.CONFIG_FILE.exists():
                shutil.copy2(cfg_mod.CONFIG_FILE, tmp_cfg)
            with patch.object(cfg_mod, "CONFIG_FILE", tmp_cfg):
                cfg = ConfigManager()
                gem = GeminiEngine(api_key=cfg.get_api_key())

                t0 = time.perf_counter()
                dlg = SettingsDialog(cfg, gem)
                init_s = time.perf_counter() - t0
                self.assertLess(init_s, 4.5, f"SettingsDialog.__init__ too slow: {init_s:.2f}s")
                self.assertFalse(dlg.windowIcon().isNull())

                # Physically show & paint the dialog, then visit History (5) and Audio (6) tabs
                dlg.show()
                self.app.processEvents()
                self.assertTrue(dlg.isVisible())

                dlg.tabs.setCurrentIndex(5)  # History tab
                self.app.processEvents()
                self.assertTrue(getattr(dlg, "_deferred_history_loaded", False))

                dlg.tabs.setCurrentIndex(6)  # Audio Device tab
                self.app.processEvents()
                self.assertTrue(getattr(dlg, "_deferred_langs_loaded", False))
                self.assertGreater(dlg.lang_table.rowCount(), 10)

                t_save0 = time.perf_counter()
                dlg._save_settings()
                save_s = time.perf_counter() - t_save0
                self.assertLess(save_s, 1.0, f"_save_settings too slow: {save_s:.2f}s")
                dlg.close()

    def test_02_two_way_ipc_handshake_detects_hung_vs_healthy_server(self):
        from PyQt6.QtNetwork import QLocalServer
        from app import main as app_main

        pipe_name = f"GeminiFlow_TestIPC_{os.getpid()}"
        QLocalServer.removeServer(pipe_name)
        srv = QLocalServer()
        self.assertTrue(srv.listen(pipe_name))

        try:
            with patch.object(app_main, "IPC_PIPE_NAME", pipe_name):
                # 1. Hung server (accepts socket but never replies OK/ACK) -> MUST return False
                def _accept_without_reply():
                    _conn = srv.nextPendingConnection()
                    # Intentionally never write OK

                srv.newConnection.connect(_accept_without_reply)
                # Use short timeout via waitForReadyRead patch so test finishes fast
                orig_cls = app_main.QLocalSocket

                class _FastTimeoutSocket(orig_cls):
                    def waitForReadyRead(self, msecs=30000):
                        return super().waitForReadyRead(min(msecs, 250))

                with patch.object(app_main, "QLocalSocket", _FastTimeoutSocket):
                    self.assertFalse(app_main.notify_running_instance("SHOW"))

                srv.newConnection.disconnect(_accept_without_reply)

                # 2. Healthy server (replies b"OK\n") -> MUST return True
                def _accept_and_ack():
                    conn = srv.nextPendingConnection()
                    if conn:
                        conn.waitForReadyRead(200)
                        conn.readAll()
                        conn.write(b"OK\n")
                        conn.flush()
                        conn.disconnectFromServer()

                srv.newConnection.connect(_accept_and_ack)
                # Pump Qt server events on a helper thread? Same thread: processEvents via timer!
                from PyQt6.QtCore import QTimer
                pump_timer = QTimer()
                pump_timer.setInterval(10)
                pump_timer.timeout.connect(self.app.processEvents)
                pump_timer.start()
                try:
                    # Wait via QLocalSocket directly while pumping Qt events in timer is blocked by waitForReadyRead
                    # So run client call in a worker thread while GUI thread pumps srv!
                    res_holder = []
                    import threading
                    th = threading.Thread(
                        target=lambda: res_holder.append(app_main.notify_running_instance("SHOW"))
                    )
                    th.start()
                    deadline = time.time() + 3.0
                    while th.is_alive() and time.time() < deadline:
                        self.app.processEvents()
                        time.sleep(0.01)
                    th.join(timeout=1.0)
                    self.assertEqual(res_holder, [True])
                finally:
                    pump_timer.stop()
        finally:
            srv.close()
            QLocalServer.removeServer(pipe_name)

    # ------------------------------------------------------------------
    # Fix #3: Stop Prompt Bleeding + 1-2 Word Name-Echo Purge
    # ------------------------------------------------------------------
    def test_03_zero_prompt_bleeding_and_name_echo_purge(self):
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.vocabulary.auto_learner import AutoLearner
        from app.vocabulary.vocab_engine import VocabularyEngine
        from app.main import GeminiFlowApp

        # 1. Caret context sanitizer strips Windows user paths & email signatures
        fake_app = SimpleNamespace()
        fake_app._active_caret_context = SimpleNamespace(
            is_password=False,
            preceding_text=r"C:\Users\Sriniwas\Documents\project.py",
        )
        self.assertEqual(GeminiFlowApp._get_caret_preceding_snippet(fake_app), "")

        fake_app._active_caret_context.preceding_text = "Thanks,\nSriniwas Awasthi"
        self.assertEqual(GeminiFlowApp._get_caret_preceding_snippet(fake_app), "")

        # 2. _is_prompt_bias_echo catches 1-2 word name/bias echoes & OS username
        eng = UnifiedTranscriptionEngine()
        self.assertTrue(
            eng._is_prompt_bias_echo(
                "Srinivas",
                biasing_terms=["Srinivas", "FastAPI"],
                avg_logprob=-0.70,
                max_no_speech=0.35,
            )
        )
        self.assertTrue(
            eng._is_prompt_bias_echo(
                "Srinivas FastAPI",
                biasing_terms=["Srinivas", "FastAPI"],
                avg_logprob=-0.65,
                max_no_speech=0.10,
            )
        )
        # Real high-confidence multi-word sentence is preserved
        self.assertFalse(
            eng._is_prompt_bias_echo(
                "Srinivas built the FastAPI server today.",
                biasing_terms=["Srinivas", "FastAPI"],
                avg_logprob=-0.15,
                max_no_speech=0.05,
            )
        )

        # 3. AutoLearner rejects OS username learning
        os_user = os.environ.get("USERNAME", "")
        if len(os_user) >= 3:
            self.assertTrue(AutoLearner.is_sensitive_correction("uh", os_user))

        # 4. VocabEngine strips unsolicited trailing OS username after punctuation
        if len(os_user) >= 3 and os_user.isalpha():
            cleaned = VocabularyEngine.collapse_repetitions_and_stutters(
                f"Check the audio device settings. {os_user}."
            )
            self.assertEqual(cleaned, "Check the audio device settings.")

    # ------------------------------------------------------------------
    # Fix #2: HPF ON, Wiener STFT OFF by default, Speaker-Bleed Guard
    # ------------------------------------------------------------------
    def test_04_dsp_defaults_and_builtin_speaker_bleed_guard(self):
        from app.config import DEFAULT_CONFIG
        from app.audio_recorder import AudioRecorder

        self.assertTrue(DEFAULT_CONFIG["dsp_fan_filter_enabled"])
        self.assertFalse(DEFAULT_CONFIG["noise_suppression_enabled"])

        rec = AudioRecorder()
        rec._last_selected_conn_type = "Built-in"
        rec.whisper_mode = False

        # Simulate stationary broadband room/fan hiss at low RMS
        rng = np.random.default_rng(7)
        fan_hiss = rng.normal(0.0, 0.015, size=16000).astype(np.float32)
        with patch("faster_whisper.vad.get_speech_timestamps", return_value=[{"start": 0, "end": 16000}]):
            has_speech, _ = rec._check_speech_vad(fan_hiss)
        self.assertFalse(has_speech, "Built-in mic broadband room/fan hiss must be rejected")

    # ------------------------------------------------------------------
    # Fix #4: Streaming ASR uses base.en instead of forced tiny.en
    # ------------------------------------------------------------------
    def test_05_streaming_cpu_uses_accurate_base_en_when_configured(self):
        from app.transcription.engine import UnifiedTranscriptionEngine

        captured = []

        class FakeModel:
            def transcribe(self, audio_source, **kwargs):
                captured.append((audio_source, kwargs))
                return iter([SimpleNamespace(start=0.0, end=1.0, text="Say the correct word.")]), SimpleNamespace(language="en")

        cfg = SimpleNamespace(
            get=lambda k, d=None: {"whisper_model": "small.en", "offline_fast_cpu_profile": False}.get(k, d),
            get_selected_languages=lambda: ["English"],
            get_primary_language_code=lambda: "en",
        )
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        wav = _make_wav(0.2 * np.sin(2 * np.pi * 240.0 * np.linspace(0, 1.5, 24000, endpoint=False)))

        requested_sizes = []

        def fake_get_model(size):
            requested_sizes.append(size)
            return FakeModel()

        with patch("app.offline.offline_engine.OfflineSpeechEngine.is_cuda_available", return_value=False), \
             patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", side_effect=fake_get_model):
            res = eng.transcribe(wav, model_name="offline-whisper", decode_mode="streaming")

        self.assertTrue(res.success)
        if (PROJECT_ROOT / "models" / "base.en" / "model.bin").exists():
            self.assertEqual(requested_sizes[0], "base.en")
            self.assertEqual(captured[0][1]["beam_size"], 2)

    # ------------------------------------------------------------------
    # Fix #5 + #6: Phrase-Refinement Collapser & Streaming Grammar Polish
    # ------------------------------------------------------------------
    def test_06_phrase_refinement_collapser_and_grammar_polish(self):
        from app.transcription.universal_pipeline import UniversalPipeline

        pipe = UniversalPipeline()

        # Unpunctuated immediate restart
        out1 = pipe.process("my main project my mini project")
        self.assertEqual(out1.lower().rstrip("."), "my mini project")

        # Sentence-separated restart
        out2 = pipe.process("My main project. My mini project.")
        self.assertEqual(out2, "My mini project.")

        # Distinct temporal contrast must NEVER be collapsed
        out3 = pipe.process("Yesterday was Friday. Today is Saturday.")
        self.assertIn("Yesterday was Friday", out3)
        self.assertIn("Today is Saturday", out3)

    # ------------------------------------------------------------------
    # Fix #1 + #8: Fast Cached Device Detection & Dead-Mic Auto-Failover
    # ------------------------------------------------------------------
    def test_07_device_detector_cache_and_dead_mic_failover(self):
        from app.audio.device_detector import AudioDeviceDetector
        from app.audio_recorder import AudioRecorder

        # Real Windows hardware check + cache timing
        env1 = AudioDeviceDetector.analyze_environment(force_refresh=True)
        self.assertIn("connection_status", env1)
        t0 = time.perf_counter()
        env2 = AudioDeviceDetector.analyze_environment(force_refresh=False)
        cached_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(env1["connection_status"], env2["connection_status"])
        self.assertLess(cached_ms, 50.0, f"Cached device scan too slow: {cached_ms:.1f}ms")

        # Dead flat-zero external mic auto-failover
        rec = AudioRecorder()
        rec.is_recording = True
        rec._buffers_delivered = 5
        rec._total_16k_samples = 4800
        rec._accumulated_16k_samples = [np.zeros(4800, dtype=np.float32)]
        rec.device_index = 99
        rec._configured_device_index = 99

        opened_devs = []

        class _FakeStream:
            def __init__(self, dev):
                self.dev = dev
            def start(self): pass
            def stop(self): pass
            def close(self): pass

        with patch("app.audio.device_detector.refresh_portaudio_devices", return_value=True), \
             patch.object(rec, "_resolve_device_parameters", return_value=(1, 48000, 1)), \
             patch.object(rec, "_open_input_stream", side_effect=lambda d, r, c: (opened_devs.append(d), _FakeStream(d))[1]):
            ok = rec.recover_stalled_stream()

        self.assertTrue(ok)
        self.assertEqual(opened_devs, [1])
        self.assertEqual(rec.device_index, 1)

    # ------------------------------------------------------------------
    # Physical Audio End-to-End Check: Real Bundled WAV -> Faster-Whisper -> Pipeline
    # ------------------------------------------------------------------
    def test_08_real_audio_file_transcription_end_to_end(self):
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transcription.universal_pipeline import UniversalPipeline

        sample_wav = PROJECT_ROOT / "test_audio_sample.wav"
        if not sample_wav.exists():
            self.skipTest("test_audio_sample.wav not found")

        eng = UnifiedTranscriptionEngine()
        res = eng.transcribe(str(sample_wav), model_name="offline-whisper", decode_mode="final")
        self.assertTrue(res.success)
        pipe = UniversalPipeline()
        final_out = pipe.process(res.text)
        print(f"\n  [REAL WAV E2E] Raw='{res.text}' -> Final='{final_out}'")
        self.assertIsInstance(final_out, str)


if __name__ == "__main__":
    unittest.main(verbosity=2)
