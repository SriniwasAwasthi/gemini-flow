"""
Shared Opaque-Box E2E Test Infrastructure for Gemini Flow (Wisper).

Provides:
- IsolatedWorkspace / IsolatedE2ETestCase: Isolates app.config, app.main, recordings,
  metrics, profiles, vocabulary, logging, DEFAULT_CONFIG keys, and Windows Registry
  HKCU\\Environment access so runtime/, recordings/, reports/, and host Registry are
  never read or mutated.
- HeadlessGeminiFlowHarness: Instantiates GeminiFlowApp without Registry/Desktop/IPC/UI
  side effects and executes real _process_speech_worker / _on_transcription_finished /
  hotkey handlers.
- Synthetic 120s+ multi-pause & deterministic duration WAV generators (300s/600s/601s/615s)
  using real speech clips from tests/audio_synthetic/ without disk writes.
- MockCloudHTTPRouter: Protocol-faithful transport-layer mock intercepting ONLY
  requests.Session.post / requests.Session.get.
- LatencyTelemetryCollector: Structured latency/RTF metrics routed to system temp.
"""
import io
import os
import json
import time
import wave
import logging
import logging.handlers
import threading
import tempfile
import unittest
import unittest.mock
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SYNTHETIC_AUDIO_DIR = PROJECT_ROOT / "tests" / "audio_synthetic"
RUNTIME_CONFIG_PATH = PROJECT_ROOT / "runtime" / "config.json"
REPORTS_DIR = PROJECT_ROOT / "reports"
LATENCY_REPORT_PATH = Path(tempfile.gettempdir()) / "gf_e2e_latency_report.json"

_ENV_KEY_NAMES = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GROQ_API_KEY",
    "DEEPGRAM_API_KEY",
    "OPENAI_API_KEY",
    "HF_TOKEN",
    "MOONSHINE_MODEL_DIR",
)


def _detach_runtime_log_handlers(allowed_root: Optional[Path] = None) -> None:
    """Closes and detaches any root FileHandler writing to gemini_flow.log outside allowed_root."""
    root_logger = logging.getLogger()
    allowed_resolved = str(allowed_root.resolve()).lower() if allowed_root is not None else None
    for handler in list(root_logger.handlers):
        if isinstance(handler, logging.FileHandler):
            base = getattr(handler, "baseFilename", "") or ""
            base_low = os.path.abspath(base).lower()
            if "gemini_flow.log" in base_low:
                if allowed_resolved is None or not base_low.startswith(allowed_resolved):
                    try:
                        root_logger.removeHandler(handler)
                    except Exception:
                        pass
                    try:
                        handler.close()
                    except Exception:
                        pass


def _ensure_no_runtime_log_on_app_main_import() -> None:
    """Prevents app.main import-time logging setup from opening runtime/gemini_flow.log."""
    import sys

    _detach_runtime_log_handlers()
    if "app.main" not in sys.modules:
        orig_rfh = logging.handlers.RotatingFileHandler

        class _NoOpRotatingFileHandler(logging.NullHandler):
            def __init__(self, *args, **kwargs):
                super().__init__()

        logging.handlers.RotatingFileHandler = _NoOpRotatingFileHandler
        try:
            import app.main  # noqa: F401
        finally:
            logging.handlers.RotatingFileHandler = orig_rfh
    _detach_runtime_log_handlers()


# Guard immediately on helper import before test modules import app.main
_ensure_no_runtime_log_on_app_main_import()


def _reset_global_caches() -> None:
    """Resets singleton, vision, & auth/rate-limit caches across app modules."""
    try:
        from app.config import ConfigManager
        ConfigManager._instance = None
    except Exception:
        pass
    try:
        from app.vocabulary.vocab_engine import VocabularyEngine
        VocabularyEngine._cached_instance = None
    except Exception:
        pass
    try:
        from app.intelligence.vision_engine import VisionEngine
        VisionEngine._vision_mode_active = False
    except Exception:
        pass
    try:
        from app.transcription.engine import UnifiedTranscriptionEngine
        UnifiedTranscriptionEngine.invalidate_auth_cache()
    except Exception:
        pass
    try:
        from app.transformation.gemini_transform_service import GeminiTransformService
        GeminiTransformService.invalidate_auth_cache()
    except Exception:
        pass
    try:
        from app.reliability.fallback_handler import FallbackHandler
        FallbackHandler._rate_limited_models.clear()
    except Exception:
        pass


class IsolatedWorkspace:
    """
    Context manager isolating all persistent app paths (APP_DIR, CONFIG_FILE,
    HISTORY_FILE, RECORDINGS_DIR, WORKSPACE_RECORDINGS_DIR, PID_FILE, METRICS_FILE,
    PROFILES_FILE, VOCAB_FILE), DEFAULT_CONFIG API keys, and HKCU\\Environment
    Registry access to a temporary directory, restoring all state on exit.
    """

    def __init__(self, clear_env_keys: bool = True, env_overrides: Optional[Dict[str, str]] = None):
        self.clear_env_keys = clear_env_keys
        self.env_overrides = dict(env_overrides or {})
        self._tmp_dir_obj: Optional[tempfile.TemporaryDirectory] = None
        self.tmp_path: Optional[Path] = None
        self._saved_attrs: Dict[Tuple[Any, str], Any] = {}
        self._saved_defaults: Dict[Any, Any] = {}
        self._saved_default_cfg_keys: Dict[str, Any] = {}
        self._saved_env: Dict[str, Optional[str]] = {}
        self._winreg_patches: List[Any] = []

    def __enter__(self) -> "IsolatedWorkspace":
        import app.config as app_config
        import app.audio_recorder as app_audio_recorder
        import app.main as app_main
        import app.benchmark.benchmark_engine as app_benchmark
        import app.profiles.profile_manager as app_profiles
        import app.vocabulary.vocab_engine as app_vocab

        self._tmp_dir_obj = tempfile.TemporaryDirectory(prefix="gf_e2e_")
        self.tmp_path = Path(self._tmp_dir_obj.name)
        (self.tmp_path / "recordings").mkdir(parents=True, exist_ok=True)

        # Detach any runtime/gemini_flow.log handler before test execution
        _detach_runtime_log_handlers(allowed_root=self.tmp_path)

        # Save & isolate environment API keys
        for k in _ENV_KEY_NAMES:
            self._saved_env[k] = os.environ.get(k)
            if self.clear_env_keys:
                os.environ.pop(k, None)
        for k, v in self.env_overrides.items():
            if k not in self._saved_env:
                self._saved_env[k] = os.environ.get(k)
            os.environ[k] = v

        # Save & zero import-time DEFAULT_CONFIG API key snapshots when clear_env_keys=True
        if self.clear_env_keys:
            for key_name in ("api_key", "groq_api_key", "deepgram_api_key"):
                self._saved_default_cfg_keys[key_name] = app_config.DEFAULT_CONFIG.get(key_name, "")
                app_config.DEFAULT_CONFIG[key_name] = ""

        # Save & patch module-level paths and helper functions
        rec_dir = self.tmp_path / "recordings"
        metrics_file = str(self.tmp_path / "metrics.json")
        profiles_file = str(self.tmp_path / "profiles.json")

        targets = [
            (app_config, "APP_DIR", self.tmp_path),
            (app_config, "CONFIG_FILE", self.tmp_path / "config.json"),
            (app_config, "HISTORY_FILE", self.tmp_path / "history.json"),
            (app_config, "RECORDINGS_DIR", rec_dir),
            (app_config, "WORKSPACE_RECORDINGS_DIR", rec_dir),
            (app_audio_recorder, "get_recordings_dir", lambda _d=rec_dir: _d),
            (app_main, "APP_DIR", self.tmp_path),
            (app_main, "PID_FILE", self.tmp_path / "gemini_flow.pid"),
            (app_benchmark, "APP_DIR", self.tmp_path),
            (app_benchmark, "METRICS_FILE", metrics_file),
            (app_profiles, "APP_DIR", self.tmp_path),
            (app_profiles, "PROFILES_FILE", profiles_file),
        ]
        if hasattr(app_vocab, "VOCAB_FILE"):
            targets.append((app_vocab, "VOCAB_FILE", self.tmp_path / "vocabulary.json"))

        for mod, attr, new_val in targets:
            self._saved_attrs[(mod, attr)] = getattr(mod, attr)
            setattr(mod, attr, new_val)

        # Patch __init__.__defaults__ for MetricsTracker & ProfileManager
        self._saved_defaults[app_benchmark.MetricsTracker.__init__] = app_benchmark.MetricsTracker.__init__.__defaults__
        app_benchmark.MetricsTracker.__init__.__defaults__ = (metrics_file,)

        self._saved_defaults[app_profiles.ProfileManager.__init__] = app_profiles.ProfileManager.__init__.__defaults__
        app_profiles.ProfileManager.__init__.__defaults__ = (profiles_file,)

        # Block live Windows Registry HKCU\Environment reads/writes via scoped winreg wrapper
        try:
            import winreg
            orig_open_key = winreg.OpenKey
            orig_open_key_ex = getattr(winreg, "OpenKeyEx", orig_open_key)

            def _isolated_open_key(key, sub_key, *args, **kwargs):
                if key == winreg.HKEY_CURRENT_USER and sub_key and str(sub_key).strip("\\").lower().startswith("environment"):
                    raise FileNotFoundError("Isolated HKCU\\Environment access blocked in E2E workspace")
                return orig_open_key(key, sub_key, *args, **kwargs)

            def _isolated_open_key_ex(key, sub_key, *args, **kwargs):
                if key == winreg.HKEY_CURRENT_USER and sub_key and str(sub_key).strip("\\").lower().startswith("environment"):
                    raise FileNotFoundError("Isolated HKCU\\Environment access blocked in E2E workspace")
                return orig_open_key_ex(key, sub_key, *args, **kwargs)

            p1 = unittest.mock.patch.object(winreg, "OpenKey", side_effect=_isolated_open_key)
            p2 = unittest.mock.patch.object(winreg, "OpenKeyEx", side_effect=_isolated_open_key_ex)
            p1.__enter__()
            p2.__enter__()
            self._winreg_patches.extend([p1, p2])
        except Exception:
            pass

        _reset_global_caches()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        import app.config as app_config

        _reset_global_caches()
        _detach_runtime_log_handlers(allowed_root=self.tmp_path)

        for p in reversed(self._winreg_patches):
            try:
                p.__exit__(exc_type, exc_val, exc_tb)
            except Exception:
                pass
        self._winreg_patches.clear()

        for fn_obj, orig_defaults in self._saved_defaults.items():
            fn_obj.__defaults__ = orig_defaults
        self._saved_defaults.clear()

        for key_name, orig_val in self._saved_default_cfg_keys.items():
            app_config.DEFAULT_CONFIG[key_name] = orig_val
        self._saved_default_cfg_keys.clear()

        for (mod, attr), orig_val in self._saved_attrs.items():
            setattr(mod, attr, orig_val)
        self._saved_attrs.clear()

        for k, orig_val in self._saved_env.items():
            if orig_val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig_val
        self._saved_env.clear()

        if self._tmp_dir_obj is not None:
            try:
                self._tmp_dir_obj.cleanup()
            except Exception:
                pass
            self._tmp_dir_obj = None

    def create_config(
        self,
        overrides: Optional[Dict[str, Any]] = None,
        copy_runtime_config: bool = False,
        vocab_entries: Optional[List[Dict[str, Any]]] = None,
    ):
        """Creates an isolated ConfigManager backed by tmp_path/config.json."""
        assert self.tmp_path is not None
        from app.config import ConfigManager

        cfg_data: Dict[str, Any] = {}
        if copy_runtime_config and RUNTIME_CONFIG_PATH.exists():
            cfg_data = json.loads(RUNTIME_CONFIG_PATH.read_text(encoding="utf-8"))
        if overrides:
            cfg_data.update(overrides)

        cfg_path = self.tmp_path / "config.json"
        if cfg_data:
            cfg_path.write_text(json.dumps(cfg_data, indent=2), encoding="utf-8")

        if vocab_entries is not None:
            vocab_path = self.tmp_path / "vocabulary.json"
            vocab_path.write_text(json.dumps(vocab_entries, indent=2), encoding="utf-8")

        ConfigManager._instance = None
        from app.vocabulary.vocab_engine import VocabularyEngine
        VocabularyEngine._cached_instance = None

        cfg = ConfigManager()
        ConfigManager._instance = cfg
        return cfg


class IsolatedE2ETestCase(unittest.TestCase):
    """Base unittest.TestCase ensuring isolated temporary config/history/vocab/metrics/profiles state."""

    clear_env_keys: bool = True

    def setUp(self) -> None:
        super().setUp()
        self.workspace = IsolatedWorkspace(clear_env_keys=self.clear_env_keys)
        self.workspace.__enter__()
        self.tmp_path = self.workspace.tmp_path

    def tearDown(self) -> None:
        try:
            # Drain addCleanup callbacks (e.g. closing SettingsDialog -> _save_window_state)
            # while the isolated workspace paths are still active.
            self.doCleanups()
        finally:
            try:
                self.workspace.__exit__(None, None, None)
            finally:
                super().tearDown()


# -----------------------------------------------------------------------------
# Headless GeminiFlowApp Harness
# -----------------------------------------------------------------------------
class _StubHUD:
    STATE_PROCESSING = "processing"
    STATE_PASTED = "pasted"
    STATE_COPIED = "copied"
    STATE_CANCELLED = "cancelled"
    STATE_ERROR = "error"
    STATE_IDLE = "idle"
    STATE_READY = "ready"
    STATE_OFFLINE = "offline"
    STATE_PROMPT = "prompt"
    STATE_LISTENING = "listening"
    STATE_RECORDING = "recording"

    def __init__(self):
        self.events: List[Tuple[str, str]] = []
        self.audio_recorder = None

    def show_state(self, state: str, message: str = "") -> None:
        self.events.append((state, message))

    def hide_smooth(self) -> None:
        self.events.append(("hide", ""))


class _StubTray:
    def __init__(self):
        self.statuses: List[Tuple[str, str]] = []

    def update_status(self, text: str, state: str = "ready") -> None:
        self.statuses.append((text, state))


class _StubHotkeyMgr:
    def __init__(self):
        self.recording = False
        self.processing = False

    def set_recording_state(self, val: bool) -> None:
        self.recording = val

    def set_processing_state(self, val: bool) -> None:
        self.processing = val

    def reset_keys(self) -> None:
        pass

    def check_health(self) -> None:
        pass

    def restart(self) -> None:
        pass


class _StubTextInjector:
    def __init__(
        self,
        app_name: str = "Notepad",
        window_title: str = "Untitled - Notepad",
        category: str = "general",
        selected_text: str = "",
        clipboard_text: str = "",
        clipboard_backup: Optional[str] = None,
    ):
        self.last_target_hwnd = 12345
        self._app_name = app_name
        self._window_title = window_title
        self._category = category
        self._selected_text = selected_text
        self._clipboard_text = clipboard_text
        self._clipboard_backup = clipboard_backup if clipboard_backup is not None else clipboard_text
        self.pasted_texts: List[Tuple[str, Dict[str, Any]]] = []
        self.typed_texts: List[str] = []
        self.keystrokes_sent: List[List[int]] = []
        self.restored_backups: List[Any] = []
        self.capture_calls: int = 0

    def capture_active_window(self) -> int:
        self.capture_calls += 1
        return self.last_target_hwnd or 12345

    def get_target_app_name(self) -> str:
        return self._app_name

    def get_target_window_title(self) -> str:
        return self._window_title

    def get_foreground_context(self) -> Dict[str, Any]:
        return {
            "app_name": self._app_name,
            "window_title": self._window_title,
            "category": self._category,
        }

    def get_selected_text(self, require_selection: bool = True) -> str:
        return self._selected_text

    def get_selected_text_with_backup(self, require_selection: bool = True) -> Tuple[str, str]:
        return self._selected_text, self._clipboard_backup

    def get_clipboard_text(self) -> str:
        return self._clipboard_text

    def send_keystroke_combination(self, keys: Sequence[int]) -> bool:
        self.keystrokes_sent.append(list(keys))
        return True

    def paste_text(self, text: str, **kwargs) -> bool:
        self.pasted_texts.append((text, kwargs))
        return True

    def paste_last_transcript(self) -> bool:
        if not self.pasted_texts:
            return False
        last_txt = self.pasted_texts[-1][0]
        self.pasted_texts.append((last_txt, {"recovered": True}))
        return True

    def restore_clipboard_backup(self, backup: Any) -> bool:
        self.restored_backups.append(backup)
        return True

    def type_text_manually(self, text: str) -> None:
        self.typed_texts.append(text)


class HeadlessGeminiFlowHarness:
    """
    Headless harness around the real GeminiFlowApp._process_speech_worker,
    _on_transcription_finished, on_prompt_hotkey, on_transform_hotkey,
    and _on_recover_last_transcript without touching Registry, desktop shortcuts,
    QLocalServer, system clipboard, or physical mic.
    """

    def __init__(
        self,
        config_manager,
        app_name: str = "Notepad",
        window_title: str = "Notes.txt - Notepad",
        app_category: str = "general",
        selected_text: str = "",
        clipboard_text: str = "",
        clipboard_backup: Optional[str] = None,
    ):
        from PyQt6.QtWidgets import QApplication
        from app.main import GeminiFlowApp, WorkerSignals
        from app.audio_recorder import AudioRecorder
        from app.transcription.engine import UnifiedTranscriptionEngine
        from app.transcription.context_reconciler import CumulativeContextReconciler
        from app.transformation.gemini_transform_service import GeminiTransformService
        from app.gemini_engine import GeminiEngine

        self.qapp = QApplication.instance() or QApplication([])
        self.app = GeminiFlowApp.__new__(GeminiFlowApp)
        self.app.app = self.qapp
        self.app.config = config_manager

        active_model = config_manager.get("model_name") or config_manager.get("model_mode", "offline-whisper")
        api_key = config_manager.get_api_key()

        self.app.gemini = GeminiEngine(api_key=api_key, model_name=active_model)
        self.app.transcription_engine = UnifiedTranscriptionEngine(api_key=api_key, config_manager=config_manager)
        self.app.gemini_transform_service = GeminiTransformService(config_manager=config_manager)
        self.app.text_injector = _StubTextInjector(
            app_name=app_name,
            window_title=window_title,
            category=app_category,
            selected_text=selected_text,
            clipboard_text=clipboard_text,
            clipboard_backup=clipboard_backup,
        )
        from PyQt6.QtCore import Qt
        self.app.signals = WorkerSignals()
        self.captured_finished: List[Tuple[Any, ...]] = []
        self.captured_prompt_finished: List[Tuple[Any, ...]] = []
        self.captured_transform_finished: List[Tuple[Any, ...]] = []
        self.app.signals.finished.connect(lambda *args: self.captured_finished.append(args), Qt.ConnectionType.DirectConnection)
        self.app.signals.prompt_finished.connect(lambda *args: self.captured_prompt_finished.append(args), Qt.ConnectionType.DirectConnection)
        self.app.signals.transform_finished.connect(lambda *args: self.captured_transform_finished.append(args), Qt.ConnectionType.DirectConnection)

        self.app.hud = _StubHUD()
        self.app.tray = _StubTray()
        self.app.hotkey_mgr = _StubHotkeyMgr()
        self.app.settings_dialog = None

        self.safety_cap_events: List[Any] = []

        def _on_cap(*args):
            self.safety_cap_events.append(args[0] if args else None)
            if hasattr(self.app, "hud") and self.app.hud:
                self.app.hud.show_state(_StubHUD.STATE_ERROR, "10-Minute Max Duration Reached")

        self.app.on_safety_cap = _on_cap
        self.app.recorder = AudioRecorder(
            sample_rate=16000,
            channels=1,
            on_safety_cap=_on_cap,
            config_manager=config_manager,
        )
        self.app.is_busy_processing = False
        self.app._busy_start_time = 0.0
        self.app._last_saved_audio_path = ""
        self.app._is_cancelled = False
        self.app._streaming_chunks = []
        self.app._streaming_lock = threading.Lock()
        self.app._chunk_transcribe_sem = threading.Semaphore(1)
        self.app._streaming_thread_active = False
        self.app._streaming_pending_futures = []
        self.app._reorder_buffer = {}
        self.app._next_expected_seq = 0
        self.app._context_reconciler = CumulativeContextReconciler()
        self.app._active_screen_b64 = None
        self.app._pre_recorded_selected_text = selected_text
        self.app._active_caret_context = None
        self.app._last_raw_transcript = None
        self.app._last_pasted_text = None
        self.app._streaming_chunk_queue = None
        self.app._last_timing_metrics = {}
        self.app._last_watchdog_time = time.time()

        self._app_name = app_name
        self._app_category = app_category

    def run_speech_worker(
        self,
        wav_bytes: bytes,
        duration: float,
        wav_target: str = "",
    ) -> Tuple[bool, str, float, str, str, str, str]:
        """Executes _process_speech_worker synchronously and returns the emitted signal tuple."""
        from app.intelligence.app_intelligence import AppContext, AppIntelligenceManager

        before_count = len(self.captured_finished)
        fake_ctx = AppContext(
            app_name=self._app_name,
            category=self._app_category,
            preferred_model=self.app.config.get("model_name", "offline-whisper"),
            tone_directive="Clear and accurate.",
            formatting_directive="Proper punctuation.",
        )

        # Stub foreground OS inspection & pyperclip reads only (OS boundary)
        with unittest.mock.patch.object(AppIntelligenceManager, "get_active_app_context", return_value=fake_ctx):
            with unittest.mock.patch("pyperclip.paste", return_value=self.app.text_injector._clipboard_text):
                with unittest.mock.patch("pyperclip.copy"):
                    self.app._process_speech_worker(wav_target, wav_bytes, duration)

        self.qapp.processEvents()
        if len(self.captured_finished) <= before_count:
            raise AssertionError("GeminiFlowApp._process_speech_worker did not emit signals.finished")
        return self.captured_finished[-1]

    def run_full_dictation(
        self,
        wav_bytes: bytes,
        duration: float,
        wav_target: str = "",
    ) -> Tuple[bool, str, float, str, str, str, str]:
        """Executes _process_speech_worker AND _on_transcription_finished headlessly."""
        sig = self.run_speech_worker(wav_bytes, duration, wav_target=wav_target)
        with unittest.mock.patch("pyperclip.copy"), unittest.mock.patch("pyperclip.paste", return_value=""):
            self.app._on_transcription_finished(*sig)
        return sig


# -----------------------------------------------------------------------------
# Audio & Multi-Pause 120s+ / Long-Duration WAV Helpers
# -----------------------------------------------------------------------------
def load_wav_float32(wav_path: Union[str, Path]) -> Tuple[np.ndarray, int]:
    """Reads a mono/stereo PCM WAV file into float32 [-1.0, 1.0] and sample rate."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nc = wf.getnchannels()
        sw = wf.getsampwidth()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    if nc > 1:
        arr = arr.reshape(-1, nc).mean(axis=1)
    return arr.astype(np.float32), sr


def float32_to_wav_bytes(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encodes a 1D float32 array in [-1.0, 1.0] into 16-bit mono PCM WAV bytes."""
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        pcm16 = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
        wf.writeframes(pcm16.tobytes())
    return bio.getvalue()


def build_duration_wav_bytes(target_sec: float, sample_rate: int = 16000) -> bytes:
    """
    Deterministic in-memory 16kHz PCM16 mono WAV builder for arbitrary durations
    (e.g. 300.0s, 600.0s, 601.0s, 615.0s) without writing anything to disk.
    Embeds real speech from clip_5s.wav at the beginning and end with low-amplitude
    silence in between so WAV duration metadata and frame counts match `target_sec`.
    """
    total_samples = max(0, int(round(float(target_sec) * sample_rate)))
    if total_samples == 0:
        return float32_to_wav_bytes(np.zeros(0, dtype=np.float32), sample_rate=sample_rate)

    samples = np.zeros(total_samples, dtype=np.float32)
    clip_path = SYNTHETIC_AUDIO_DIR / "clip_5s.wav"
    if clip_path.exists():
        from app.audio_recorder import resample_to_16k_mono

        s5, sr5 = load_wav_float32(clip_path)
        if sr5 != sample_rate:
            res = resample_to_16k_mono(s5, orig_sr=sr5)
            s5 = res[0] if isinstance(res, tuple) else res
        s5 = s5.astype(np.float32)
        head_len = min(len(s5), total_samples)
        samples[:head_len] = s5[:head_len]
        if total_samples > len(s5) * 2:
            samples[-len(s5):] = s5
    else:
        t = np.linspace(0, min(1.0, target_sec), min(sample_rate, total_samples), endpoint=False)
        samples[:len(t)] = (0.25 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)

    return float32_to_wav_bytes(samples, sample_rate=sample_rate)


@contextmanager
def mock_fast_whisper_for_long_audio(transcript_text: str = "Long duration dictation verified."):
    """
    Mocks OfflineSpeechEngine.get_whisper_model ONLY for 300s/600s/601s/615s duration-cap
    tests so 10-minute fixtures execute deterministically in milliseconds while preserving
    real faster-whisper execution on all short-clip tests.
    """
    from app.offline.offline_engine import OfflineSpeechEngine

    class _FakeSeg:
        def __init__(self, text: str, end: float = 1.0):
            self.text = text
            self.start = 0.0
            self.end = end

    class _FakeInfo:
        language = "en"
        duration = 1.0

    class _FakeModel:
        def __init__(self):
            self.calls: List[Dict[str, Any]] = []

        def transcribe(self, audio_source, **kwargs):
            self.calls.append(dict(kwargs))
            return iter([_FakeSeg(transcript_text)]), _FakeInfo()

    fake_model = _FakeModel()
    with unittest.mock.patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=fake_model):
        yield fake_model


def build_speech_pause_wav(
    clip_names: Sequence[str],
    pause_sec: float = 1.0,
    sample_rate: int = 16000,
) -> Tuple[bytes, float]:
    """
    Concatenates synthetic speech clips from tests/audio_synthetic/ with realistic
    silence pauses between them, resampled cleanly to `sample_rate`.
    """
    from app.audio_recorder import resample_to_16k_mono

    segments: List[np.ndarray] = []
    pause_arr = np.zeros(int(round(pause_sec * sample_rate)), dtype=np.float32)

    for idx, name in enumerate(clip_names):
        path = SYNTHETIC_AUDIO_DIR / name
        samples, orig_sr = load_wav_float32(path)
        if orig_sr != sample_rate:
            res = resample_to_16k_mono(samples, orig_sr=orig_sr)
            samples = res[0] if isinstance(res, tuple) else res
        if idx > 0 and pause_sec > 0:
            segments.append(pause_arr)
        segments.append(samples.astype(np.float32))

    combined = np.concatenate(segments, axis=0) if segments else np.zeros(0, dtype=np.float32)
    duration = len(combined) / float(sample_rate)
    return float32_to_wav_bytes(combined, sample_rate=sample_rate), duration


def build_multipause_120s_wav(
    min_duration_sec: float = 122.0,
    sample_rate: int = 16000,
) -> Tuple[bytes, float, List[str]]:
    """
    Builds a >=120s multi-pause spoken English WAV by combining real synthetic clips
    with realistic 0.9s-1.2s natural pauses. Returns (wav_bytes, duration_sec, expected_keywords).
    """
    clips_and_pauses = [
        ("clip_60s.wav", 1.0),          # ~57.94s
        ("clip_30s.wav", 1.2),          # ~30.31s
        ("clip_numbers_code.wav", 0.9), # ~20.42s
        ("clip_5s.wav", 1.0),           # ~6.21s
        ("clip_5s.wav", 1.1),           # ~6.21s -> ~125.3s total
    ]
    from app.audio_recorder import resample_to_16k_mono

    parts: List[np.ndarray] = []
    for idx, (clip_name, pause_s) in enumerate(clips_and_pauses):
        if idx > 0:
            parts.append(np.zeros(int(round(pause_s * sample_rate)), dtype=np.float32))
        samples, orig_sr = load_wav_float32(SYNTHETIC_AUDIO_DIR / clip_name)
        if orig_sr != sample_rate:
            res = resample_to_16k_mono(samples, orig_sr=orig_sr)
            samples = res[0] if isinstance(res, tuple) else res
        parts.append(samples.astype(np.float32))

    # Top up if needed to guarantee >= min_duration_sec
    total_samples = sum(len(p) for p in parts)
    while (total_samples / float(sample_rate)) < min_duration_sec:
        parts.append(np.zeros(int(0.8 * sample_rate), dtype=np.float32))
        samples, orig_sr = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        if orig_sr != sample_rate:
            res = resample_to_16k_mono(samples, orig_sr=orig_sr)
            samples = res[0] if isinstance(res, tuple) else res
        parts.append(samples.astype(np.float32))
        total_samples = sum(len(p) for p in parts)

    combined = np.concatenate(parts, axis=0)
    duration = len(combined) / float(sample_rate)
    expected_keywords = ["benchmark", "windows", "speech", "2026", "gemini"]
    return float32_to_wav_bytes(combined, sample_rate=sample_rate), duration, expected_keywords


def feed_wav_via_recorder_callback(
    recorder,
    wav_bytes: bytes,
    block_ms: int = 200,
) -> float:
    """
    Feeds WAV audio into AudioRecorder._audio_callback + _writer_worker without
    requiring a physical microphone. Returns total duration in seconds.
    """
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        nc = wf.getnchannels()
        nf = wf.getnframes()
        raw = wf.readframes(nf)
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if nc > 1:
        samples = samples.reshape(-1, nc)
    else:
        samples = samples.reshape(-1, 1)

    recorder.device_sample_rate = sr
    recorder.device_channels = nc
    recorder.is_recording = True
    recorder.start_time = time.time()
    recorder._stop_event.clear()
    recorder._last_chunk_sample_offset = 0
    recorder._rolling_chunks_emitted = False
    with recorder._buffer_lock:
        recorder._accumulated_16k_samples = []

    worker = threading.Thread(target=recorder._writer_worker, daemon=True)
    recorder._writer_thread = worker
    worker.start()

    block_frames = max(160, int(sr * (block_ms / 1000.0)))
    for start in range(0, len(samples), block_frames):
        blk = samples[start:start + block_frames]
        recorder._audio_callback(blk, len(blk), None, None)

    # Wait briefly for writer worker to drain _raw_queue
    deadline = time.time() + 5.0
    while not recorder._raw_queue.empty() and time.time() < deadline:
        time.sleep(0.01)
    time.sleep(0.05)

    return nf / float(sr)


# -----------------------------------------------------------------------------
# Protocol-Faithful Cloud HTTP Transport Router
# -----------------------------------------------------------------------------
@dataclass
class CapturedHTTPRequest:
    method: str
    url: str
    headers: Dict[str, str]
    params: Dict[str, Any]
    json_body: Optional[Dict[str, Any]]
    data: Any
    files: Any
    timeout: Any


class _FakeHTTPResponse:
    def __init__(self, status_code: int, payload: Any = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        if text:
            self.text = text
        elif payload is not None:
            self.text = json.dumps(payload)
        else:
            self.text = ""
        self.headers = {"Content-Type": "application/json"}

    def json(self) -> Any:
        if self._payload is not None:
            return self._payload
        return json.loads(self.text)


class MockCloudHTTPRouter:
    """
    Transport-boundary HTTP interceptor for requests.Session.post and requests.Session.get.
    Routes Groq ASR, Groq Chat, Gemini ASR/Transform, Gemini ListModels, Deepgram ASR,
    and Ollama HTTP endpoints without patching any internal app/ business logic.
    """

    def __init__(
        self,
        routes: Optional[Dict[str, Any]] = None,
        strict_unmocked: bool = True,
    ):
        self.routes: Dict[str, Any] = dict(routes or {})
        self.strict_unmocked = strict_unmocked
        self.requests: List[CapturedHTTPRequest] = []
        self._route_counters: Dict[str, int] = {}
        self._patch_post = None
        self._patch_get = None

    @staticmethod
    def _classify_route(method: str, url: str, json_body: Any, files: Any) -> str:
        low = url.lower()
        if "api.groq.com/openai/v1/audio/transcriptions" in low:
            return "groq_asr"
        if "api.groq.com/openai/v1/chat/completions" in low:
            return "groq_chat"
        if "api.deepgram.com/v1/listen" in low:
            return "deepgram_asr"
        if "127.0.0.1:11434" in low or "localhost:11434" in low:
            return "ollama_http"
        if "generativelanguage.googleapis.com" in low:
            if method == "GET" and low.rstrip("/").endswith("/models"):
                return "gemini_list_models"
            if "/upload/v1beta/files" in low:
                return "gemini_files_upload"
            if ":generatecontent" in low:
                # Distinguish ASR (has inline_data audio or file_data audio) vs Transform (text only)
                has_audio = False
                if isinstance(json_body, dict):
                    for c in json_body.get("contents", []):
                        for p in c.get("parts", []):
                            if isinstance(p, dict):
                                if p.get("inline_data", {}).get("mime_type", "").startswith("audio/"):
                                    has_audio = True
                                if p.get("file_data", {}).get("mime_type", "").startswith("audio/"):
                                    has_audio = True
                return "gemini_asr" if has_audio else "gemini_transform"
        return "unknown"

    def _resolve_spec(self, route_key: str, req: CapturedHTTPRequest) -> _FakeHTTPResponse:
        spec = self.routes.get(route_key)
        if spec is None and route_key in ("gemini_asr", "gemini_transform"):
            spec = self.routes.get("gemini")
        if spec is None:
            if self.strict_unmocked:
                raise requests.exceptions.ConnectionError(f"Unmocked HTTP route '{route_key}' for {req.url}")
            return _FakeHTTPResponse(404, {"error": {"message": f"No mock route for {route_key}"}})

        if isinstance(spec, list):
            idx = self._route_counters.get(route_key, 0)
            self._route_counters[route_key] = idx + 1
            spec = spec[min(idx, len(spec) - 1)]

        if callable(spec):
            spec = spec(req)

        if isinstance(spec, Exception):
            raise spec
        if isinstance(spec, type) and issubclass(spec, Exception):
            raise spec("Simulated transport error")
        if isinstance(spec, _FakeHTTPResponse):
            return spec
        if isinstance(spec, tuple) and len(spec) == 2:
            code, body = spec
            if isinstance(body, str):
                return _FakeHTTPResponse(code, text=body)
            return _FakeHTTPResponse(code, payload=body)
        if isinstance(spec, int):
            return _FakeHTTPResponse(spec, payload={"error": {"message": f"Simulated HTTP {spec}"}})
        if isinstance(spec, dict):
            return _FakeHTTPResponse(200, payload=spec)
        raise ValueError(f"Unsupported mock route spec for {route_key}: {type(spec)}")

    def _handle(self, method: str, session_self, url: str, **kwargs) -> _FakeHTTPResponse:
        req = CapturedHTTPRequest(
            method=method,
            url=url,
            headers=dict(kwargs.get("headers") or {}),
            params=dict(kwargs.get("params") or {}),
            json_body=kwargs.get("json"),
            data=kwargs.get("data"),
            files=kwargs.get("files"),
            timeout=kwargs.get("timeout"),
        )
        self.requests.append(req)
        route_key = self._classify_route(method, url, req.json_body, req.files)
        return self._resolve_spec(route_key, req)

    def requests_for(self, route_key: str) -> List[CapturedHTTPRequest]:
        return [
            r for r in self.requests
            if self._classify_route(r.method, r.url, r.json_body, r.files) == route_key
        ]

    def __enter__(self) -> "MockCloudHTTPRouter":
        router = self

        def _fake_post(session_self, url, *args, **kwargs):
            return router._handle("POST", session_self, url, **kwargs)

        def _fake_get(session_self, url, *args, **kwargs):
            return router._handle("GET", session_self, url, **kwargs)

        self._patch_post = unittest.mock.patch("requests.Session.post", autospec=True, side_effect=_fake_post)
        self._patch_get = unittest.mock.patch("requests.Session.get", autospec=True, side_effect=_fake_get)
        self._patch_post.__enter__()
        self._patch_get.__enter__()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._patch_get is not None:
            self._patch_get.__exit__(exc_type, exc_val, exc_tb)
        if self._patch_post is not None:
            self._patch_post.__exit__(exc_type, exc_val, exc_tb)


# -----------------------------------------------------------------------------
# Latency Telemetry Collector
# -----------------------------------------------------------------------------
class LatencyTelemetryCollector:
    """Thread-safe collector for E2E execution latencies and RTF metrics."""

    def __init__(self):
        self._lock = threading.Lock()
        self._records: List[Dict[str, Any]] = []

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

    def record(
        self,
        suite: str,
        test_name: str,
        mode: str,
        model_requested: str,
        model_used: str,
        audio_seconds: float,
        elapsed_seconds: float,
        fallback_occurred: bool = False,
        status: str = "pass",
        notes: str = "",
    ) -> None:
        rtf = round(elapsed_seconds / audio_seconds, 4) if audio_seconds and audio_seconds > 0 else 0.0
        entry = {
            "suite": suite,
            "test_name": test_name,
            "mode": mode,
            "model_requested": model_requested,
            "model_used": model_used,
            "fallback_occurred": bool(fallback_occurred),
            "audio_seconds": round(float(audio_seconds), 3),
            "elapsed_seconds": round(float(elapsed_seconds), 3),
            "rtf": rtf,
            "status": status,
            "notes": notes,
        }
        with self._lock:
            self._records.append(entry)

    def get_records(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._records)

    def write_report(self, output_path: Optional[Path] = None) -> Optional[Path]:
        target_path = output_path or (Path(tempfile.gettempdir()) / "gf_e2e_latency_report.json")
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "total_entries": len(self._records),
                "measurements": self.get_records(),
            }
            target_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return target_path
        except Exception:
            return None


TELEMETRY = LatencyTelemetryCollector()
