"""

Gemini Flow — AI-Powered Real-Time Voice Dictation Assistant (Wispr Flow Alternative)

Main Application Entrypoint & Coordinator.

"""

import sys

import os
os.environ.setdefault('OMP_WAIT_POLICY', 'PASSIVE')
os.environ.setdefault('KMP_BLOCKTIME', '0')

import re

import time

import uuid

import logging

import faulthandler

import threading

import winsound

from pathlib import Path

from typing import Tuple, Optional, Dict, Any, List

from PyQt6.QtCore import Qt, QObject, pyqtSignal

from PyQt6.QtWidgets import QApplication

from PyQt6.QtNetwork import QLocalServer, QLocalSocket

import pyperclip

MUTEX_NAME = "Global\\GeminiFlow_SingleInstance_Mutex"

IPC_PIPE_NAME = "GeminiFlow_SingleInstance_IPC"

from .config import APP_DIR

PID_FILE = APP_DIR / "gemini_flow.pid"

_mutex_handle = None
_FAULT_LOG_HANDLE = None
_MAIN_WIN32_TYPES_CONFIGURED = False


def _configure_main_win32_ctypes():
    """Configures 64-bit Win32 ctypes argtypes and restype to prevent handle truncation."""
    global _MAIN_WIN32_TYPES_CONFIGURED
    if _MAIN_WIN32_TYPES_CONFIGURED or sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetLastError.argtypes = []
        kernel32.GetLastError.restype = wintypes.DWORD

        user32 = ctypes.windll.user32
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.LoadImageW.argtypes = [
            ctypes.c_void_p, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [
            ctypes.c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        ]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        _MAIN_WIN32_TYPES_CONFIGURED = True
    except Exception:
        pass


def acquire_app_mutex() -> bool:

    """Acquires the global single-instance Named Mutex. Returns True if this is the primary instance."""

    global _mutex_handle

    try:

        import ctypes

        _configure_main_win32_ctypes()

        kernel32 = ctypes.windll.kernel32

        ERROR_ALREADY_EXISTS = 183

        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)

        err = kernel32.GetLastError()

        if err == ERROR_ALREADY_EXISTS:

            if handle:

                kernel32.CloseHandle(ctypes.c_void_p(int(handle)))

            return False

        _mutex_handle = handle

        return True

    except Exception:

        return True

def release_app_mutex():

    """Releases the global single-instance Named Mutex immediately."""

    global _mutex_handle

    if _mutex_handle:

        try:

            import ctypes

            _configure_main_win32_ctypes()

            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(int(_mutex_handle)))

            _mutex_handle = None

            logger.info("Single-instance mutex released successfully.")

        except Exception as e:

            logger.warning(f"Error releasing single instance mutex: {e}")

def is_dashboard_window_visible() -> bool:

    """Checks whether the Gemini Flow settings/dashboard window is currently visible on screen."""

    try:

        import ctypes

        u32 = ctypes.windll.user32

        for title in (

            "Gemini Flow - Voice AI Settings & Dashboard - Gemini Flow — Voice AI",

            "Gemini Flow — Voice AI Settings & Dashboard - Gemini Flow — Voice AI",

            "Gemini Flow - Voice AI Settings & Dashboard",

            "Gemini Flow — Voice AI Settings & Dashboard"

        ):

            hwnd = u32.FindWindowW(None, title)

            if hwnd and u32.IsWindowVisible(hwnd):

                # Ensure it is restored and brought to top

                SW_RESTORE = 9

                u32.ShowWindow(hwnd, SW_RESTORE)

                u32.SetForegroundWindow(hwnd)

                return True

        # Fallback to EnumWindows to catch any variation in unicode dashes or locale titles

        from ctypes import wintypes

        visible_found = False

        def _enum_win(h, _):

            nonlocal visible_found

            if u32.IsWindowVisible(h):

                length = u32.GetWindowTextLengthW(h)

                if length > 0:

                    buf = ctypes.create_unicode_buffer(length + 1)

                    u32.GetWindowTextW(h, buf, length + 1)

                    t = buf.value

                    if "Gemini Flow" in t and ("Settings" in t or "Dashboard" in t):

                        u32.ShowWindow(h, 9)

                        u32.SetForegroundWindow(h)

                        visible_found = True

                        return False

            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        u32.EnumWindows(WNDENUMPROC(_enum_win), 0)

        return visible_found

    except Exception:

        pass

    return False

def write_pid_file():

    """Writes current process ID and timestamp to PID file for zombie recovery and update tracking."""

    try:

        PID_FILE.parent.mkdir(parents=True, exist_ok=True)

        with open(PID_FILE, "w", encoding="utf-8") as f:

            f.write(f"{os.getpid()}:{time.time():.2f}")

    except Exception as e:

        logger.debug(f"Could not write PID file: {e}")

def remove_pid_file():

    """Removes PID file on clean shutdown."""

    try:

        if PID_FILE.exists():

            PID_FILE.unlink()

    except Exception:

        pass

def terminate_other_gemini_flow_instances(exclude_pid: int = None):

    """

    Terminates any other running or zombie instance of Gemini Flow / Wisper process (python, pythonw, or exe)

    using Windows taskkill and process enumeration. Ensures no zombie process ever blocks startup or requires PC reboot.

    """

    if exclude_pid is None:

        exclude_pid = os.getpid()

    # 1. Kill via PID file if present

    if PID_FILE.exists():

        try:

            with open(PID_FILE, "r", encoding="utf-8") as f:

                content = f.read().strip()

                old_pid = int(content.split(":")[0]) if ":" in content else int(content)

            if old_pid != exclude_pid:

                try:
                    import signal
                    os.kill(old_pid, signal.SIGTERM)
                except (ProcessLookupError, OSError):
                    pass
                try:
                    import subprocess
                    subprocess.run(["taskkill", "/F", "/PID", str(old_pid)], capture_output=True, timeout=1.0)
                except Exception:
                    pass

        except Exception:

            pass

        remove_pid_file()

    # 2. Kill only verified Gemini Flow instances matching canonical project path and user ownership (Features 23-24, R7)

    try:

        import subprocess

        canonical_dir = str(Path(__file__).resolve().parent.parent).replace("'", "''")

        ps_cmd = (
            f"$target = {exclude_pid}; "
            f"$currentPid = $PID; "
            f"$currentSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
            f"$currentUser = [Environment]::UserName; "
            f"$canonicalDir = '{canonical_dir}'; "
            "try { "
            "  Get-CimInstance Win32_Process | Where-Object { "
            "    $_.ProcessId -ne $target -and $_.ProcessId -ne $currentPid -and "
            "    ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe' -or $_.Name -like '*Gemini Flow*') -and "
            "    $_.CommandLine -and "
            "    ("
            "      $_.CommandLine -like ('*' + $canonicalDir + '*main_standalone.py*') -or "
            "      $_.CommandLine -like ('*' + $canonicalDir + '*\\app\\main.py*') -or "
            "      $_.CommandLine -like ('*' + $canonicalDir + '*\\main.py*') -or "
            "      $_.CommandLine -like ('*' + $canonicalDir + '*Gemini Flow.exe*') -or "
            "      ($_.CommandLine -like '*main_standalone.py*' -and $_.CommandLine -notlike '*test*') "
            "    ) -and "
            "    $_.CommandLine -notlike '*test*' -and $_.CommandLine -notlike '*pytest*' -and "
            "    $_.CommandLine -notlike '*unittest*' -and $_.CommandLine -notlike '*run_all*' "
            "  } | Where-Object { "
            "    $pOwner = (Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid -ErrorAction SilentlyContinue).Sid; "
            "    if ($pOwner) { $pOwner -eq $currentSid } else { "
            "      $uOwner = (Invoke-CimMethod -InputObject $_ -MethodName GetOwner -ErrorAction SilentlyContinue).User; "
            "      if ($uOwner) { $uOwner -eq $currentUser } else { $true } "
            "    } "
            "  } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } "
            "} catch { "
            "  Get-Process -Name 'python', 'pythonw', '*Gemini*' -ErrorAction SilentlyContinue | Where-Object { $_.Id -ne $target -and $_.Id -ne $currentPid } | Stop-Process -Force -ErrorAction SilentlyContinue "
            "}"
        )

        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], capture_output=True, timeout=5)

    except Exception as ex:

        logger.debug(f"Process termination note: {ex}")

    # 3. Clean up stale IPC pipe

    try:

        QLocalServer.removeServer(IPC_PIPE_NAME)

    except Exception:

        pass

def notify_running_instance(command: str = "SHOW") -> bool:

    """Notifies the already running instance to perform an action (e.g. SHOW, RESTART)."""

    try:

        import ctypes

        ASFW_ANY = -1

        ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)

    except Exception:

        pass

    socket = QLocalSocket()

    socket.connectToServer(IPC_PIPE_NAME)

    if socket.waitForConnected(1500):

        socket.write(f"{command}\n".encode("utf-8"))

        socket.waitForBytesWritten(800)

        # Require explicit ACK from the running instance's event loop so a white-screened/frozen
        # instance is detected and cleanly recovered instead of exiting silently.
        ack_ok = False
        if socket.waitForReadyRead(2000):
            reply = socket.readAll().data().decode("utf-8", errors="ignore").strip().upper()
            ack_ok = ("OK" in reply or "ACK" in reply)

        socket.disconnectFromServer()

        return ack_ok

    return False

_SOUND_CUE_CACHE: Dict[str, bytes] = {}


def _build_tone_wav(notes: List[Tuple[float, float]], sample_rate: int = 22050, volume: float = 0.16) -> bytes:
    """Synthesizes a soft, anti-clicked sine-wave PCM WAV cue in memory."""
    import io
    import math
    import struct
    import wave

    frames = bytearray()
    for freq_hz, dur_sec in notes:
        n_samples = max(1, int(sample_rate * dur_sec))
        fade_len = max(1, int(n_samples * 0.22))
        for i in range(n_samples):
            env = 1.0
            if i < fade_len:
                env = i / float(fade_len)
            elif i > n_samples - fade_len:
                env = max(0.0, (n_samples - i) / float(fade_len))
            sample = math.sin(2.0 * math.pi * freq_hz * (i / float(sample_rate))) * volume * env
            pcm = max(-32767, min(32767, int(sample * 32767.0)))
            frames.extend(struct.pack("<h", pcm))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _play_sound_cue(cue_type: str) -> None:
    """Plays a subtle non-blocking audio cue for start, stop, or cancel events."""
    cue_specs = {
        "start": ([(660.0, 0.045), (880.0, 0.055)], (750, 60)),
        "stop": ([(700.0, 0.045), (520.0, 0.055)], (520, 60)),
        "cancel": ([(420.0, 0.050), (310.0, 0.065)], (350, 70)),
    }
    notes, beep_fallback = cue_specs.get(cue_type, ([(660.0, 0.05)], (660, 60)))

    def _worker():
        try:
            wav_bytes = _SOUND_CUE_CACHE.get(cue_type)
            if wav_bytes is None:
                wav_bytes = _build_tone_wav(notes)
                _SOUND_CUE_CACHE[cue_type] = wav_bytes
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            return
        except Exception:
            pass
        try:
            winsound.Beep(beep_fallback[0], beep_fallback[1])
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True, name=f"SoundCue_{cue_type}").start()


def _resolve_app_icon_paths() -> Tuple[Optional[Path], Optional[Path]]:
    """Resolves the primary .ico and .png icon paths across root and assets/."""
    root_dir = Path(__file__).resolve().parent.parent
    ico_path = next(
        (p for p in (root_dir / "app_icon.ico", root_dir / "assets" / "app_icon.ico") if p.exists()),
        None,
    )
    png_path = next(
        (p for p in (root_dir / "app_icon.png", root_dir / "assets" / "app_icon.png") if p.exists()),
        None,
    )
    return ico_path, png_path


def build_app_icon():
    """Builds a multi-resolution QIcon for window titlebars and Windows taskbar."""
    from PyQt6.QtGui import QIcon
    ico_path, png_path = _resolve_app_icon_paths()
    icon = QIcon()
    if ico_path:
        icon.addFile(str(ico_path))
    if png_path:
        icon.addFile(str(png_path))
    return icon


def apply_native_window_icon(window) -> None:
    """Applies Qt QIcon and native Win32 WM_SETICON (ICON_SMALL & ICON_BIG) on the HWND."""
    if not window:
        return
    try:
        qicon = build_app_icon()
        if not qicon.isNull():
            window.setWindowIcon(qicon)
    except Exception:
        pass

    try:
        ico_path, _ = _resolve_app_icon_paths()
        if ico_path and sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            _configure_main_win32_ctypes()
            user32 = ctypes.windll.user32
            hwnd = int(window.winId())
            if hwnd:
                IMAGE_ICON = 1
                LR_LOADFROMFILE = 0x0010
                LR_DEFAULTSIZE = 0x0040
                LR_SHARED = 0x8000
                WM_SETICON = 0x0080
                ICON_SMALL = 0
                ICON_BIG = 1
                cx_sm = user32.GetSystemMetrics(49) or 16   # SM_CXSMICON
                cy_sm = user32.GetSystemMetrics(50) or 16   # SM_CYSMICON
                cx_lg = user32.GetSystemMetrics(11) or 32   # SM_CXICON
                cy_lg = user32.GetSystemMetrics(12) or 32   # SM_CYICON
                h_small = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, cx_sm, cy_sm, LR_LOADFROMFILE | LR_SHARED)
                h_big = user32.LoadImageW(None, str(ico_path), IMAGE_ICON, cx_lg, cy_lg, LR_LOADFROMFILE | LR_SHARED)
                if not h_small:
                    h_small = user32.LoadImageW(
                        None, str(ico_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE | LR_SHARED
                    )
                if not h_big:
                    h_big = user32.LoadImageW(
                        None, str(ico_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE | LR_SHARED
                    )
                hwnd_ptr = ctypes.c_void_p(hwnd)
                if h_small:
                    user32.SendMessageW(hwnd_ptr, WM_SETICON, ICON_SMALL, wintypes.LPARAM(int(h_small)))
                if h_big:
                    user32.SendMessageW(hwnd_ptr, WM_SETICON, ICON_BIG, wintypes.LPARAM(int(h_big)))
    except Exception:
        pass


def force_window_to_foreground(window):
    """
    Safely brings a PyQt window to the front without corrupting Qt's internal backing store
    or deadlocking the GUI thread with AttachThreadInput.
    """
    if not window:
        return

    from PyQt6.QtCore import Qt

    try:
        apply_native_window_icon(window)
        # 1. Un-minimize and activate at Qt level
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized | Qt.WindowState.WindowActive)
        window.showNormal()
        window.show()
        apply_native_window_icon(window)
        window.raise_()
        window.activateWindow()

        # 2. Native Win32 foreground activation (clean, non-blocking, and non-destructive to Qt backing store)
        import ctypes
        from ctypes import c_void_p
        _configure_main_win32_ctypes()
        user32 = ctypes.windll.user32
        hwnd = c_void_p(int(window.winId()))

        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    except Exception as e:
        logger.debug(f"force_window_to_foreground note: {e}")

    try:
        window.raise_()
        window.activateWindow()
    except Exception:
        pass

from .config import ConfigManager, ensure_desktop_shortcuts, setup_windows_startup, is_windows_startup_enabled

from .gemini_engine import GeminiEngine

from .vocabulary.vocab_engine import VocabEngine

from .audio_recorder import AudioRecorder

from .text_injector import TextInjector

from .hotkey_manager import HotkeyManager

from .ui.floating_hud import FloatingHUD

from .ui.tray_icon import SystemTrayManager

from .ui.settings_dialog import SettingsDialog

from .intelligence.app_intelligence import AppIntelligenceManager

from .transcription.engine import UnifiedTranscriptionEngine
from .transcription.context_reconciler import CumulativeContextReconciler

from .commands import match_spoken_command

# Configure logging with bulletproof fallback

import logging.handlers

handlers = []

try:

    log_file = APP_DIR / 'gemini_flow.log'

    log_file.parent.mkdir(parents=True, exist_ok=True)

    handlers.append(logging.handlers.RotatingFileHandler(str(log_file), maxBytes=5 * 1024 * 1024, backupCount=2, encoding='utf-8'))

except Exception:

    try:

        local_log = Path(__file__).parent.parent / 'gemini_flow.log'

        handlers.append(logging.handlers.RotatingFileHandler(str(local_log), maxBytes=5 * 1024 * 1024, backupCount=2, encoding='utf-8'))

    except Exception:

        pass

if sys.stdout is not None:

    try:

        if hasattr(sys.stdout, "reconfigure"):

            sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    except Exception:

        pass

    handlers.append(logging.StreamHandler(sys.stdout))

logging.basicConfig(

    level=logging.INFO,

    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s",

    handlers=handlers

)

logger = logging.getLogger("GeminiFlow.Main")

# Global unhandled exception hooks to ensure 100% crash resilience

def _global_excepthook(exc_type, exc_value, exc_traceback):

    if issubclass(exc_type, KeyboardInterrupt):

        sys.__excepthook__(exc_type, exc_value, exc_traceback)

        return

    logger.critical("Global Unhandled Exception:", exc_info=(exc_type, exc_value, exc_traceback))

sys.excepthook = _global_excepthook

if hasattr(threading, "excepthook"):

    def _thread_excepthook(args):

        logger.critical(f"Thread Unhandled Exception in {args.thread.name}:", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    threading.excepthook = _thread_excepthook

def _is_invalid_key_message(msg: str) -> bool:
    low = str(msg or "").lower()
    return any(tok in low for tok in ("invalid api key", "api_key_invalid", "api key not valid", "not recognized", "unauthorized", "401", "403"))


class WorkerSignals(QObject):

    """Signals for background speech processing thread to communicate with Qt UI."""

    finished = pyqtSignal(bool, str, float, str, str, str, str)   # (success, text_or_error, duration, mode, app_name, model_used, raw_text)

    cancelled = pyqtSignal()

    prompt_finished = pyqtSignal(bool, str, str)   # (success, prompt_text, raw_text)

    transform_finished = pyqtSignal(bool, str, str)  # (success, result_text, transform_name)

    dictionary_learned = pyqtSignal(str, str)        # (spoken, replacement)

    api_key_invalid = pyqtSignal(str, str)           # (provider, error_message)

    stop_mic_test = pyqtSignal()

class GeminiFlowApp:

    def __init__(self):

        self.app = QApplication.instance() or QApplication(sys.argv)

        self.app.setQuitOnLastWindowClosed(False)

        self.app.setApplicationName("Gemini Flow")
        try:
            from PyQt6.QtGui import QFont
            self.app.setFont(QFont("Century", 10))
        except Exception:
            pass

        self.app.setApplicationDisplayName("Gemini Flow — Voice AI")

        # Windows taskbar AppUserModelID (already set before QApplication; safe idempotent re-assert)
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('GeminiFlow.VoiceAI.Assistant.1.0')
        except Exception:
            pass

        app_icon = build_app_icon()
        if not app_icon.isNull():
            self.app.setWindowIcon(app_icon)

        # Core components

        self.config = ConfigManager()

        active_model = self.config.get("model_name") or self.config.get("model_mode", "auto")

        self.gemini = GeminiEngine(

            api_key=self.config.get_api_key(),

            model_name=active_model

        )

        self.transcription_engine = UnifiedTranscriptionEngine(

            api_key=self.config.get_api_key(),

            config_manager=self.config

        )

        from app.transformation.gemini_transform_service import GeminiTransformService

        self.gemini_transform_service = GeminiTransformService(config_manager=self.config)

        self.text_injector = TextInjector()

        self.signals = WorkerSignals()

        self.signals.finished.connect(self._on_transcription_finished)

        self.signals.cancelled.connect(self._on_speech_cancelled)

        self.signals.prompt_finished.connect(self._on_prompt_finished)

        self.signals.transform_finished.connect(self._on_transform_finished)

        self.signals.dictionary_learned.connect(self._on_dictionary_learned)

        self.signals.api_key_invalid.connect(self._on_api_key_invalid)

        self.signals.stop_mic_test.connect(self._on_stop_mic_test_requested)

        self._notified_invalid_keys = set()
        self._last_auth_error = ""
        self._last_uncertain_spans: List[str] = []
        self._standby_watchdog_lock = threading.Lock()
        self._standby_watchdog_in_flight = False

        # UI Components

        self.hud = FloatingHUD(self.config, main_app=self)
        self.hud.mic_clicked.connect(self._on_hud_mic_clicked)
        self.hud.cancel_clicked.connect(self._on_hud_cancel_clicked)
        self.hud.send_clicked.connect(self._on_hud_send_clicked)
        self.hud.uncertain_fix_applied.connect(self._on_hud_uncertain_fix_applied)

        self.tray = SystemTrayManager(self)

        self.settings_dialog = None

        # Audio Recorder with amplitude hook & real-time DSP fan/gate filters

        self.recorder = AudioRecorder(

            sample_rate=16000,

            channels=1,

            on_amplitude=self._on_audio_amplitude,

            config_manager=self.config

        )

        self.recorder.set_device(self.config.get("input_device_index"))
        if hasattr(self, 'hud') and self.hud:
            self.hud.audio_recorder = self.recorder

        # Global Hotkey Manager

        self.hotkey_mgr = HotkeyManager(

            hotkey_str=self.config.get("hotkey", "<ctrl>+<space>"),

            mode=self.config.get("hotkey_mode", "toggle"),

            prompt_hotkey_str=self.config.get_prompt_hotkey(),

            transform_hotkey_str=self.config.get_transform_hotkey(),

            recover_hotkey_str=self.config.get_recover_hotkey(),

            on_start=self.on_start_speech,

            on_stop=self.on_stop_speech,

            on_cancel=self.on_cancel_speech,

            on_prompt=self.on_prompt_hotkey,

            on_transform=self.on_transform_hotkey,

            on_recover=self._on_recover_last_transcript

        )

        # Single Instance IPC Server

        self.server = QLocalServer(self.app)

        QLocalServer.removeServer(IPC_PIPE_NAME)

        self.server.newConnection.connect(self._on_ipc_connection)

        if not self.server.listen(IPC_PIPE_NAME):

            logger.warning(f"QLocalServer listen retry needed on '{IPC_PIPE_NAME}': {self.server.errorString()}")

            QLocalServer.removeServer(IPC_PIPE_NAME)

            self.server.listen(IPC_PIPE_NAME)

        # Standby / Sleep / Inactivity Watchdog Timer (fires every 5 seconds)

        from PyQt6.QtCore import QTimer

        self._last_watchdog_time = time.time()

        self.watchdog_timer = QTimer(self.app)

        self.watchdog_timer.timeout.connect(self._on_watchdog_tick)

        self.watchdog_timer.start(5000)

        self.is_busy_processing = False

        self._busy_start_time = 0.0

        self._capture_lifecycle_lock = threading.RLock()

        self._timed_out_sessions = set()

        self._last_saved_audio_path: str = ""

        self._is_cancelled = False

        self._streaming_chunks = []
        self._streaming_lock = threading.Lock()
        self._chunk_transcribe_sem = threading.Semaphore(1)
        self._streaming_thread_active = False
        if hasattr(self, '_streaming_stop_event'):
            self._streaming_stop_event.set()
        self._streaming_pending_futures = []
        self._reorder_buffer = {}
        self._next_expected_seq = 0
        self._context_reconciler = CumulativeContextReconciler()

        # Instant-Delivery Streaming Pipeline State
        self._streaming_consumer_done = threading.Event()  # Signals consumer thread has exited
        self._streaming_finalized_text = ""  # Pre-computed finalized transcript ready at stop time
        self._streaming_tail_text = ""  # Tail chunk transcript computed at stop time
        self._streaming_tail_dur = 0.0
        self._streaming_tail_launched = False
        self._streaming_tail_done = threading.Event()  # Signals tail transcription is complete
        self._streaming_stop_event = threading.Event()  # Wakes _streaming_loop immediately on stop
        self._speculative_tail_in_flight = False
        self._pre_polished_cache = None  # (raw_text, final_text, mode, lang) pre-computed during pause
        self._incremental_polished_prefix = None  # (raw_prefix, polished_prefix, mode, lang, session_id)
        self._vision_capture_done = threading.Event()
        self._vision_capture_done.set()

        # Immediately arm PortAudio standby stream on a dedicated thread so first hotkey press is <25ms
        threading.Thread(target=self.recorder.warmup_audio, daemon=True, name="AudioStartupWarmup").start()

        # Asynchronous zero-delay background warmup (Pre-warms Groq/Gemini TLS Keep-Alive, Ollama, Whisper offline weights)

        def _async_startup_warmup():

            try:
                # Pre-warm Groq Cloud LPU connection for instant <0.5s first dictation
                groq_key = self.config.get("groq_api_key") or os.environ.get("GROQ_API_KEY", "")
                if groq_key:
                    try:
                        import requests
                        resp = requests.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {groq_key}"}, timeout=(2.0, 3.0))
                        if resp.status_code in (401, 403):
                            from app.transcription.engine import UnifiedTranscriptionEngine
                            from app.transformation.gemini_transform_service import GeminiTransformService
                            UnifiedTranscriptionEngine._groq_invalid_keys.add(groq_key)
                            GeminiTransformService._groq_invalid_keys.add(groq_key)
                            err_msg = f"Invalid API key: Current Groq API key is not recognized (HTTP {resp.status_code})."
                            logger.warning(err_msg)
                            self.signals.api_key_invalid.emit("Groq", err_msg)
                        elif resp.status_code == 200:
                            logger.info("Groq Cloud LPU connection warmed up successfully.")
                    except Exception as g_err:
                        logger.debug(f"Groq warmup note: {g_err}")

                gem_key = self.config.get_api_key()
                if gem_key and gem_key.startswith("AIza"):
                    self.gemini.warm_connection()

                # Auto-start & pre-warm Ollama daemon + KV cache in background when Ollama model is selected
                active_model_cfg = str(self.config.get("model_name", "")).lower()
                if any(tok in active_model_cfg for tok in ("ollama", "qwen", "gemma")):
                    try:
                        from app.intelligence.ollama_engine import OllamaEngine
                        if OllamaEngine.is_installed() and OllamaEngine.ensure_daemon_running(timeout=3.0):
                            pref_cand = self.config.get("ollama_model") or ("qwen3:1.7b" if "qwen" in active_model_cfg else ("gemma2:2b" if "gemma" in active_model_cfg else None))
                            if pref_cand and "qwen2.5" in str(pref_cand).lower():
                                pref_cand = "qwen3:1.7b"
                            pref_ol = OllamaEngine.get_preferred_model(pref_cand)
                            OllamaEngine.warm_up(model_name=pref_ol, timeout=8.0)
                    except Exception as ol_err:
                        logger.debug(f"Ollama warmup note: {ol_err}")

                # Audio standby stream is already armed in parallel by AudioStartupWarmup thread

                # Defer Whisper model loading slightly so HUD, tray, and hotkeys are 100% responsive immediately
                time.sleep(2.0)
                try:
                    from app.offline.offline_engine import OfflineSpeechEngine
                    cfg_w_size = self.config.get("whisper_model", None) if hasattr(self.config, "get") else None
                    OfflineSpeechEngine.warmup_whisper(model_size=cfg_w_size)
                except Exception as w_err:
                    logger.debug(f"Whisper warmup note: {w_err}")

                # Pre-warm Moonshine TINY ONNX transcriber into UnifiedTranscriptionEngine._moonshine_cache
                try:
                    import moonshine_voice as mv
                    from moonshine_voice.moonshine_api import ModelArch
                    from app.transcription.engine import UnifiedTranscriptionEngine
                    m_dir = self.transcription_engine._find_moonshine_model_dir() if hasattr(self, "transcription_engine") else None
                    if m_dir:
                        m_arch = ModelArch.BASE if "base" in str(m_dir).lower() else ModelArch.TINY
                    else:
                        dl_path, m_arch = mv.get_model_for_language("en", wanted_model_arch=ModelArch.TINY)
                        m_dir = Path(dl_path) if dl_path else None
                    if m_dir and Path(m_dir).exists():
                        cache_key = f"voice:{m_dir}"
                        if cache_key not in UnifiedTranscriptionEngine._moonshine_cache:
                            UnifiedTranscriptionEngine._moonshine_cache[cache_key] = mv.Transcriber(
                                model_path=str(m_dir), model_arch=m_arch
                            )
                        logger.info(f"[StartupWarmup] Moonshine TINY ONNX pre-warmed from {m_dir}")
                except Exception as ms_err:
                    logger.debug(f"Moonshine warmup note: {ms_err}")

                # Pre-warm AIPolishBrain & UniversalPipeline so first stop-to-paste has 0ms import lag
                try:
                    from app.intelligence.ai_polish_brain import AIPolishBrain
                    from app.transcription.universal_pipeline import UniversalPipeline
                    AIPolishBrain.polish_speech("warmup check.")
                    AIPolishBrain.resolve_self_corrections("warmup Monday, no, wait, Tuesday.")
                    UniversalPipeline(self.config).process(raw_text="warmup check.", mode="quick_grammar", language="en")
                except Exception as p_err:
                    logger.debug(f"Pipeline warmup note: {p_err}")

                # Pre-warm TLS/HTTP connection pools for Groq & Gemini so first request has 0ms handshake lag
                try:
                    for _sess in (
                        getattr(getattr(self, "gemini_transform_service", None), "session", None),
                        getattr(getattr(self, "transcription_engine", None), "session", None),
                    ):
                        if _sess is not None:
                            for _url in ("https://api.groq.com", "https://generativelanguage.googleapis.com"):
                                try:
                                    _sess.head(_url, timeout=(1.5, 1.5))
                                except Exception:
                                    pass
                except Exception:
                    pass

                if self.config.get("start_with_windows", True) and not is_windows_startup_enabled():
                    setup_windows_startup(True)

                ensure_desktop_shortcuts()

            except Exception as ex:

                logger.debug(f"Async startup warmup note: {ex}")

        threading.Thread(target=_async_startup_warmup, daemon=True, name="AppStartupWarmup").start()

        QTimer.singleShot(1500, self._lazy_preinit_settings)

    def _lazy_preinit_settings(self):

        """Silently instantiates SettingsDialog on the main thread during idle for instant opening."""

        if getattr(self, 'settings_dialog', None) is None:

            try:

                self.settings_dialog = SettingsDialog(self.config, self.gemini, self.text_injector, main_app=self)

                self.settings_dialog.settings_applied.connect(self._on_settings_applied)

                self.settings_dialog.finished.connect(self._on_settings_closed)

            except Exception as e:

                logger.debug(f"Lazy pre-init settings note: {e}")

    def _on_dictionary_learned(self, target: str, replacement: str):

        """UI-thread slot: refreshes SettingsDialog when AutoLearner saves a new correction pair."""

        try:

            if getattr(self, "settings_dialog", None) is not None and hasattr(self.settings_dialog, "notify_dictionary_changed"):

                self.settings_dialog.notify_dictionary_changed()

        except Exception as e:

            logger.debug(f"Auto-learner settings refresh note: {e}")

    def undo_last_auto_learned(self):
        """Reverts the most recent auto-learned correction from Tray or hotkey."""
        try:
            from app.vocabulary.auto_learner import AutoLearner
            pair = getattr(AutoLearner, "_last_learned_pair", None)
            if AutoLearner.undo_last_learned(self.config):
                if getattr(self, "settings_dialog", None) is not None and hasattr(self.settings_dialog, "notify_dictionary_changed"):
                    self.settings_dialog.notify_dictionary_changed()
                if hasattr(self, "hud") and self.hud and pair:
                    self.hud.show_state(FloatingHUD.STATE_READY, f"Reverted: '{pair[1]}' ↩️")
                return True
            if hasattr(self, "hud") and self.hud:
                self.hud.show_state(FloatingHUD.STATE_READY, "Nothing to Undo")
        except Exception as e:
            logger.debug(f"Undo auto-learned error: {e}")
        return False

    def _on_stop_mic_test_requested(self):
        """Runs safely on Qt UI thread to tear down any active settings dialog mic test."""
        dlg = getattr(self, 'settings_dialog', None)
        if dlg and hasattr(dlg, '_stop_mic_test'):
            try:
                if (
                    getattr(dlg, '_mic_test_active', False)
                    or getattr(dlg, '_mic_test_starting', False)
                    or getattr(dlg, 'test_recorder', None) is not None
                ):
                    dlg._stop_mic_test()
            except Exception:
                pass

    def _on_audio_amplitude(self, amp: float):

        if self.recorder.is_recording:

            self.hud.update_volume(amp)

    def _acquire_capture_lifecycle_lock(self):
        """Returns _capture_lifecycle_lock if it is a real threading lock (safe against MagicMock stubs)."""
        lc_lock = getattr(self, "_capture_lifecycle_lock", None)
        if isinstance(lc_lock, (type(threading.Lock()), type(threading.RLock()))):
            return lc_lock
        return None

    def on_start_speech(self):

        """Triggered globally when user presses hotkey to speak."""
        lc_lock = GeminiFlowApp._acquire_capture_lifecycle_lock(self)
        if lc_lock is not None:
            with lc_lock:
                return GeminiFlowApp._on_start_speech_locked(self)
        return GeminiFlowApp._on_start_speech_locked(self)

    def _on_start_speech_locked(self):

        if self.is_busy_processing:

            # Auto-recovery: If busy for > 20 seconds, forcefully reset and allow user to dictate immediately

            busy_duration = time.time() - getattr(self, '_busy_start_time', 0.0) if getattr(self, '_busy_start_time', 0.0) > 0 else 999.0

            if busy_duration > 20.0:

                logger.warning(f"Previous processing took too long ({busy_duration:.1f}s). Force-resetting busy state to accept new speech.")

                stale_sid = getattr(self, "_active_session_id", None)
                timed_out = getattr(self, "_timed_out_sessions", None)
                if stale_sid and isinstance(timed_out, set):
                    timed_out.add(stale_sid)

                self.is_busy_processing = False

                self._busy_start_time = 0.0

                self.hotkey_mgr.set_processing_state(False)

            else:

                logger.warning("Still processing previous speech, ignoring new start.")

                self.hotkey_mgr.set_recording_state(False)

                if hasattr(self, 'hud') and self.hud:

                    self.hud.show_state(FloatingHUD.STATE_PROCESSING, "Finalizing previous speech...")

                return

        if hasattr(self, 'recorder') and self.recorder and self.recorder.is_recording:
            logger.debug("on_start_speech called while already recording. Keeping active recording state.")
            return

        dlg = getattr(self, 'settings_dialog', None)
        if dlg and hasattr(dlg, '_stop_mic_test'):
            try:
                if getattr(dlg, '_mic_test_active', False) or getattr(dlg, '_mic_test_starting', False) or getattr(dlg, 'test_recorder', None) is not None:
                    if threading.current_thread() is threading.main_thread():
                        dlg._stop_mic_test()
                    elif hasattr(self, 'signals') and hasattr(self.signals, 'stop_mic_test'):
                        self.signals.stop_mic_test.emit()
            except Exception:
                pass

        self._is_cancelled = False
        self._active_session_id = uuid.uuid4().hex[:12]

        self.hotkey_mgr.set_recording_state(True)
        self._context_reconciler.reset(session_id=self._active_session_id)
        if hasattr(self, '_streaming_consumer_done'):
            self._streaming_consumer_done.clear()
        self._streaming_finalized_text = ""
        self._streaming_tail_text = ""
        self._streaming_tail_dur = 0.0
        self._streaming_tail_launched = False
        if hasattr(self, '_streaming_tail_done'):
            self._streaming_tail_done.clear()
        self._speculative_tail_in_flight = False

        # 1. Capture active foreground window immediately with zero lag
        self.text_injector.capture_active_window()
        self._pre_recorded_selected_text = ""
        self._active_caret_context = None
        self._active_screen_b64 = None
        session_id = self._active_session_id

        # 1b. Fast Password Field Guard (<2ms, non-blocking SendMessageTimeoutW)
        caret_enabled = bool(self.config.get("caret_context_enabled", True))
        if caret_enabled:
            try:
                from app.intelligence.caret_context_reader import CaretContextReader
                if CaretContextReader.is_password_field():
                    logger.warning("[PASSWORD GUARD] Focused control is a password field. Blocking dictation for security.")
                    self.hotkey_mgr.set_recording_state(False)
                    if hasattr(self, 'hud') and self.hud:
                        self.hud.show_state(FloatingHUD.STATE_ERROR, "🔒 Password Field - Blocked")
                    return
            except Exception as e:
                logger.debug(f"Password guard check error: {e}")

        # 2. Start Recording IMMEDIATELY (standby fast-path opens mic in <25ms before UI/Vision/Context work)
        device_idx = self.config.get("input_device_index")
        dev_name = self.config.get("input_device_name", "")

        self.recorder.set_device(device_idx)

        success = self.recorder.start_recording()

        # Resilient Audio Device Fallback & Recovery Architecture
        if not success:
            # Step A: Check if the preferred device shifted to a different index
            if dev_name and dev_name != "Default System Microphone":
                try:
                    for d in AudioRecorder.get_input_devices():
                        curr_name = d.get("name", "").strip().lower()
                        target_name = dev_name.strip().lower()
                        if (curr_name in target_name or target_name in curr_name) and d.get("index") != device_idx:
                            logger.info(f"Microphone '{dev_name}' index relocated from {device_idx} -> {d['index']}. Reconnecting...")
                            self.recorder.set_device(d['index'])
                            success = self.recorder.start_recording()
                            if success:
                                self.config.set("input_device_index", d['index'])
                                break
                except Exception as ex_reloc:
                    logger.debug(f"Device name relocation note: {ex_reloc}")

            # Step B: Graceful fallback to Default System Microphone
            if not success and device_idx is not None:
                logger.warning(
                    f"Configured microphone (ID: {device_idx}) is unavailable. "
                    "Rescuing audio capture via Default System Microphone..."
                )
                self.recorder.set_device(None)
                success = self.recorder.start_recording()
                if success:
                    logger.info("Successfully recovered audio capture using Default System Microphone.")

            # Step C: If even default fails, exhaustively search available input devices
            if not success:
                try:
                    for d in AudioRecorder.get_input_devices():
                        self.recorder.set_device(d['index'])
                        if self.recorder.start_recording():
                            logger.info(f"Successfully rescued audio capture using alternative device: {d['name']} (ID: {d['index']})")
                            success = True
                            break
                except Exception as ex_all:
                    logger.error(f"Exhaustive microphone fallback error: {ex_all}")

        if not success:
            logger.error("Failed to open any microphone stream; resetting recording state and notifying HUD.")
            self.hotkey_mgr.set_recording_state(False)
            if hasattr(self, 'hud') and self.hud:
                self.hud.show_state(FloatingHUD.STATE_ERROR, "Mic Unavailable — Check Mic")
            if hasattr(self, 'tray') and self.tray:
                self.tray.update_status("⚠️ Mic Unavailable", state="ready")
            return

        if success:
            # 3. Signal listening state & audio cue ONLY once hardware capture is actively running
            if hasattr(self, 'hud') and self.hud:
                self.hud.show_state(FloatingHUD.STATE_LISTENING, "")
            if self.config.get("play_sounds", True):
                _play_sound_cue("start")
            if hasattr(self, 'tray') and self.tray:
                self.tray.update_status("🎙️ Recording Speech...", state="recording")

            # Async zero-buffer capture watchdog: recovers silent PortAudio hang without blocking hotkey start
            if (
                isinstance(getattr(self.recorder, "_buffers_delivered", None), int)
                and hasattr(self.recorder, "recover_stalled_stream")
            ):
                def _verify_live_capture():
                    for _ in range(9):
                        time.sleep(0.05)
                        if (
                            getattr(self, "_is_cancelled", False)
                            or not getattr(self.recorder, "is_recording", False)
                            or session_id != getattr(self, "_active_session_id", session_id)
                        ):
                            return
                        if getattr(self.recorder, "_buffers_delivered", 0) > 0:
                            # Also check if external mic is delivering pure dead zeros after >= 0.25s
                            acc = getattr(self.recorder, "_accumulated_16k_samples", None)
                            if (
                                isinstance(acc, list)
                                and acc
                                and getattr(self.recorder, "_total_16k_samples", 0) >= 3200
                                and getattr(self.recorder, "_last_selected_conn_type", "") in ("Wired", "Wireless")
                            ):
                                try:
                                    import numpy as _np
                                    if float(_np.max(_np.abs(acc[-1]))) < 1e-6:
                                        break
                                except Exception:
                                    pass
                            return
                    needs_recovery = (
                        (getattr(self.recorder, "_buffers_delivered", 0) == 0 and getattr(self.recorder, "_total_16k_samples", 0) == 0)
                        or (
                            isinstance(getattr(self.recorder, "_accumulated_16k_samples", None), list)
                            and bool(getattr(self.recorder, "_accumulated_16k_samples", []))
                            and getattr(self.recorder, "_total_16k_samples", 0) >= 3200
                        )
                    )
                    if needs_recovery:
                        recovered = self.recorder.recover_stalled_stream()
                        for _ in range(9):
                            time.sleep(0.05)
                            if (
                                getattr(self, "_is_cancelled", False)
                                or not getattr(self.recorder, "is_recording", False)
                                or session_id != getattr(self, "_active_session_id", session_id)
                            ):
                                return
                            if getattr(self.recorder, "_buffers_delivered", 0) > 0:
                                return
                        if getattr(self.recorder, "_buffers_delivered", 0) == 0 and getattr(self.recorder, "_total_16k_samples", 0) == 0:
                            logger.warning(f"Audio stream stayed silent after recovery attempt (recovered={recovered}); notifying user.")
                            if hasattr(self, 'hud') and self.hud:
                                self.hud.show_state(FloatingHUD.STATE_ERROR, "No Mic Audio — Check Mic")

                threading.Thread(target=_verify_live_capture, daemon=True, name="CaptureLivenessCheck").start()

            # 4. Collect full caret text context asynchronously so it never delays audio onset
            if caret_enabled:
                def _async_caret_context():
                    try:
                        from app.intelligence.caret_context_reader import CaretContextReader
                        ctx = CaretContextReader.get_context()
                        if getattr(self, "_active_session_id", None) == session_id:
                            self._active_caret_context = ctx
                    except Exception as ctx_err:
                        logger.debug(f"Async caret context note: {ctx_err}")

                threading.Thread(target=_async_caret_context, daemon=True, name="CaretContextAsync").start()

            # 5. Screen-Aware Vision capture asynchronously (never delays audio onset)
            vision_active = False
            try:
                from app.intelligence.vision_engine import VisionEngine
                vision_active = VisionEngine.is_vision_mode_active(self.config)
            except Exception as ve_err:
                logger.debug(f"Vision check error: {ve_err}")

            has_gemini_key_for_vision = bool(
                (hasattr(self.config, "get_api_key") and isinstance(self.config.get_api_key(), str) and self.config.get_api_key().strip())
                or (isinstance(self.config.get("api_key", ""), str) and str(self.config.get("api_key", "")).strip())
            )
            vision_can_route = vision_active and has_gemini_key_for_vision

            if not hasattr(self, "_vision_capture_done") or self._vision_capture_done is None:
                self._vision_capture_done = threading.Event()
                self._vision_capture_done.set()

            if vision_can_route:
                self._vision_capture_done.clear()

                def _async_vision_capture():
                    try:
                        from app.intelligence.vision_engine import VisionEngine
                        img_b64 = VisionEngine.capture_active_screen(
                            self.text_injector.last_target_hwnd,
                            config_manager=self.config,
                        )
                        if getattr(self, "_active_session_id", None) == session_id:
                            self._active_screen_b64 = img_b64
                            if not img_b64 and VisionEngine.get_last_skip_reason():
                                if hasattr(self, 'hud') and self.hud:
                                    self.hud.show_state(FloatingHUD.STATE_LISTENING, "🔒 Audio-Only (Private)")
                    except Exception as ve_err:
                        logger.debug(f"Async vision capture error: {ve_err}")
                    finally:
                        self._vision_capture_done.set()

                threading.Thread(target=_async_vision_capture, daemon=True, name="VisionCaptureAsync").start()
            else:
                self._vision_capture_done.set()

            # 6. Background Rolling Chunk Coordinator (skip when Vision-Guided screenshot is active so Gemini processes full multimodal audio+image)
            if self.config.get("enable_marathon_streaming", True) and not vision_can_route:
                self._start_streaming_chunk_worker()
        else:

            self.hotkey_mgr.set_recording_state(False)

            env_status = AudioRecorder.get_audio_environment_status()
            if env_status.get("connection_status") == "no_device":
                self.hud.show_state(FloatingHUD.STATE_ERROR, "No Microphone Connected")
                self.tray.update_status("⚠️ No Microphone Connected", state="ready")
            else:
                self.hud.show_state(FloatingHUD.STATE_ERROR, "Microphone Error")
                self.tray.update_status("⚠️ Mic Error", state="ready")

    def _is_multilingual_selection(self) -> bool:
        """Returns True if the user selected any non-English language or multiple languages."""
        try:
            langs = (
                self.config.get_selected_languages()
                if hasattr(self.config, "get_selected_languages")
                else [self.config.get("language", "English")]
            )
            if not isinstance(langs, (list, tuple, set)) or not langs:
                return False
            langs_list = list(langs)
            if len(langs_list) > 1:
                return True
            first = str(langs_list[0] or "English").strip().lower()
            return not (first == "english" or first.startswith("en ") or first == "en")
        except Exception:
            return False

    def _get_language_system_instruction(self) -> str:
        """Builds ASR system instruction honoring Cleanup Mode and active spoken language constraints."""
        try:
            from app.transcription.engine import VERBATIM_PROMPT
            from app.languages import format_language_prompt_instruction
            cfg_cleanup = str(
                self.config.get_cleanup_level()
                if hasattr(self.config, "get_cleanup_level")
                else self.config.get("cleanup_level", "auto")
            ).strip().lower()
            if cfg_cleanup == "none":
                base_prompt = (
                    "You are a 100% literal, word-for-word speech transcriber. "
                    "Transcribe every spoken word, hesitation ('um', 'uh', 'ah'), repetition, and false start verbatim "
                    "without omitting, correcting, or rewriting anything. Output ONLY the raw transcript."
                )
            elif cfg_cleanup == "medium":
                base_prompt = (
                    f"{VERBATIM_PROMPT} "
                    "When the speaker dictates sequential points or a list, format each item cleanly as bullet points ('• ')."
                )
            else:
                base_prompt = VERBATIM_PROMPT

            if cfg_cleanup != "none":
                cfg_style = str(
                    self.config.get_writing_style()
                    if hasattr(self.config, "get_writing_style")
                    else self.config.get("writing_style", "auto")
                ).strip().lower()
                style_hints = {
                    "formal": "Style preference: Use formal, complete grammar and standard terminal punctuation.",
                    "casual": "Style preference: Use natural, relaxed conversational phrasing.",
                    "very_casual": "Style preference: Use ultra-concise, very casual conversational phrasing.",
                    "excited": "Style preference: Preserve expressive, energetic tone and exclamation marks where appropriate.",
                }
                if cfg_style in style_hints:
                    base_prompt = f"{base_prompt} {style_hints[cfg_style]}"
            langs = (
                self.config.get_selected_languages()
                if hasattr(self.config, "get_selected_languages")
                else [self.config.get("language", "English")]
            )
            if not isinstance(langs, (list, tuple, set)) or not langs:
                langs = ["English"]
            lang_directive = format_language_prompt_instruction(list(langs))
            if lang_directive:
                return f"{base_prompt}\n\n{lang_directive}"
            return base_prompt
        except Exception:
            return ""

    def _get_caret_preceding_snippet(self, max_chars: int = 120) -> str:
        """Returns sanitized text immediately preceding the active cursor (empty if password or unavailable)."""
        caret_ctx = getattr(self, "_active_caret_context", None)
        if not caret_ctx or getattr(caret_ctx, "is_password", False):
            return ""
        raw_pre = str(getattr(caret_ctx, "preceding_text", "") or "").strip()
        if not raw_pre:
            return ""
        cleaned = " ".join(raw_pre.split())
        if len(cleaned) > max_chars:
            cleaned = cleaned[-max_chars:].lstrip()
        # Strip Windows user paths / email headers / signatures so personal names never bleed into Whisper initial_prompt
        if re.search(r'[A-Za-z]:\\Users\\', cleaned, re.IGNORECASE):
            return ""
        if re.search(r'\b(?:regards|sincerely|thanks|best|from|signed)\s*[:,]\s*[A-Z][a-z]+', cleaned, re.IGNORECASE):
            return ""
        return cleaned

    def _resolve_active_asr_model(self) -> str:
        """Resolves active ASR model, honoring explicit asr_provider routing over model_name."""
        provider = ""
        if hasattr(self.config, "get_asr_provider"):
            provider = str(self.config.get_asr_provider() or "").strip().lower()
        else:
            provider = str(self.config.get("asr_provider", "auto") or "").strip().lower()

        raw_model = self.config.get("model_name") or self.config.get("model_mode")
        if provider == "deepgram":
            try:
                from app.languages import is_language_supported_by_backend
                langs = (
                    self.config.get_selected_languages()
                    if hasattr(self.config, "get_selected_languages")
                    else ["English"]
                )
                if isinstance(langs, (list, tuple, set)) and any(
                    str(l).strip().lower() == "all" or not is_language_supported_by_backend(str(l), "deepgram")
                    for l in langs
                ):
                    gk = self.config.get_api_key() if hasattr(self.config, "get_api_key") else ""
                    grk = self.config.get_groq_api_key() if hasattr(self.config, "get_groq_api_key") else ""
                    if isinstance(gk, str) and gk.strip():
                        return "gemini-2.5-flash"
                    if isinstance(grk, str) and grk.strip():
                        return "groq-whisper-turbo"
            except Exception:
                pass
            if raw_model and "deepgram" in str(raw_model).lower():
                return str(raw_model)
            return "deepgram-nova-3"
        if provider == "groq":
            if raw_model and "groq" in str(raw_model).lower():
                return str(raw_model)
            return "groq-whisper-turbo"
        if provider in ("faster_whisper", "faster-whisper", "whisper", "offline", "local"):
            return "Offline Local Speech (Whisper AI)"
        if provider == "gemini":
            if raw_model and "gemini" in str(raw_model).lower():
                return str(raw_model)
            return "gemini-2.5-flash"

        gem_key = self.config.get_api_key() if hasattr(self.config, "get_api_key") else self.config.get("gemini_api_key")
        groq_key = self.config.get_groq_api_key() if hasattr(self.config, "get_groq_api_key") else self.config.get("groq_api_key")
        if not isinstance(gem_key, str):
            gem_key = ""
        if not isinstance(groq_key, str):
            groq_key = ""
        is_multi = self._is_multilingual_selection()
        active_model = raw_model or ("gemini-2.5-flash" if (is_multi and gem_key) else ("groq-whisper-turbo" if groq_key else "Offline Local Speech (Whisper AI)"))
        if not active_model or active_model == "auto":
            if is_multi and gem_key:
                active_model = "gemini-2.5-flash"
            elif groq_key:
                active_model = "groq-whisper-turbo"
            else:
                active_model = "Offline Local Speech (Whisper AI)"
        # Bundled local models (tiny.en / base.en / small.en / moonshine) are English-only;
        # auto-upgrade multilingual selections to cloud ASR when a key is present.
        low_m = str(active_model or "").lower()
        if ("groq" in low_m or "whisper-large" in low_m) and not groq_key and gem_key:
            active_model = "gemini-2.5-flash"
            low_m = "gemini-2.5-flash"
        elif "gemini" in low_m and not gem_key and groq_key:
            active_model = "groq-whisper-turbo"
            low_m = "groq-whisper-turbo"
        if "deepgram" in low_m or "nova" in low_m:
            try:
                from app.languages import is_language_supported_by_backend
                langs = (
                    self.config.get_selected_languages()
                    if hasattr(self.config, "get_selected_languages")
                    else ["English"]
                )
                if isinstance(langs, (list, tuple, set)) and any(
                    str(l).strip().lower() == "all" or not is_language_supported_by_backend(str(l), "deepgram")
                    for l in langs
                ):
                    if gem_key:
                        active_model = "gemini-2.5-flash"
                    elif groq_key:
                        active_model = "groq-whisper-turbo"
            except Exception:
                pass
            low_m = str(active_model or "").lower()
        is_en_only_local = any(tok in low_m for tok in ("offline", "whisper", "moonshine")) and "groq" not in low_m
        if is_multi and is_en_only_local:
            if gem_key:
                active_model = "gemini-2.5-flash"
            elif groq_key:
                active_model = "groq-whisper-turbo"
        return str(active_model)

    @staticmethod
    def _normalize_streaming_chunk_text(text: str, snippets: Any, app_scope: str = "global") -> str:
        """Shields Quick Text triggers (and any already-expanded bodies) around chunk VocabEngine normalization."""
        if not text:
            return text
        out = text
        trig_pairs = []
        sh_pairs = []
        if snippets:
            try:
                from app.transcription.universal_pipeline import VoiceTriggerExpander
                out, trig_pairs = VoiceTriggerExpander.shield_triggers(out, snippets)
                # Shield any pre-expanded snippet bodies without expanding triggers mid-stream
                bodies = sorted(
                    {
                        (s.get("content") or s.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
                        for s in snippets
                        if isinstance(s, dict) and (s.get("content") or s.get("text") or "").strip()
                    },
                    key=len,
                    reverse=True,
                )
                for idx, body in enumerate(bodies):
                    if body in out:
                        tok = f"__STREAM_SNIP_BODY_{idx}__"
                        out = out.replace(body, tok)
                        sh_pairs.append((tok, body))
            except Exception:
                trig_pairs = []
                sh_pairs = []
        try:
            from app.vocabulary.vocab_engine import VocabEngine
            v_eng = VocabEngine.get_instance()
            try:
                out = v_eng.normalize(out, app_scope=app_scope)
            except TypeError:
                out = v_eng.normalize(out)
        except Exception:
            pass
        for tok, orig_body in sh_pairs:
            out = out.replace(tok, orig_body)
        for tok, orig_trig in trig_pairs:
            out = out.replace(tok, orig_trig)
        return out

    def _start_streaming_chunk_worker(self):
        """
        Universal Context-Aware Streaming Architecture:
        Divides audio dynamically into <=3.0s chunks (target 2.0s-2.5s) with 0.4s boundary overlap,
        processing chunks strictly sequentially in FIFO order (Chunk 1 -> Chunk 2 -> ... -> Chunk N)
        so every Chunk k receives cumulative context from Chunks 1..(k-1).
        """
        import queue as _queue

        with self._streaming_lock:
            session_id = getattr(self, "_active_session_id", None) or uuid.uuid4().hex[:12]
            self._active_session_id = session_id
            self._streaming_chunks = []
            self._streaming_pending_futures = []
            self._reorder_buffer = {}
            self._next_expected_seq = 0
            self._streaming_thread_active = True
            self._context_reconciler.reset(session_id=session_id)
            self._streaming_chunk_queue = _queue.Queue()
            # Reset instant-delivery state for new session
            self._streaming_consumer_done.clear()
            self._streaming_finalized_text = ""
            self._streaming_tail_text = ""
            self._streaming_tail_dur = 0.0
            self._streaming_tail_launched = False
            self._streaming_tail_done.clear()
            self._streaming_stop_event.clear()
            self._speculative_tail_in_flight = False
            self._pre_polished_cache = None
            self._incremental_polished_prefix = None
            self._streaming_auth_error = ""

        def _prewarm_post_asr():
            try:
                from app.intelligence.ai_polish_brain import AIPolishBrain  # noqa: F401
                from app.transcription.universal_pipeline import UniversalPipeline
                from app.transformation.gemini_transform_service import GeminiTransformService
                from app.intelligence.ollama_engine import OllamaEngine
                if getattr(self, "_universal_pipeline_instance", None) is None:
                    self._universal_pipeline_instance = UniversalPipeline(self.config)
                if getattr(self, "gemini_transform_service", None) is None:
                    self.gemini_transform_service = GeminiTransformService(config_manager=self.config)
                if OllamaEngine._is_available is None:
                    OllamaEngine.is_available(timeout=0.2)
                active_cfg = str(self.config.get("model_name", "") or "").lower()
                if any(tok in active_cfg for tok in ("ollama", "qwen", "gemma")) and not OllamaEngine._is_available:
                    if OllamaEngine.is_installed():
                        OllamaEngine.ensure_daemon_running(timeout=1.5)
            except Exception:
                pass

        threading.Thread(target=_prewarm_post_asr, daemon=True, name="StreamingPostPrewarm").start()

        active_model = self._resolve_active_asr_model()
        primary_lang = self.config.get_primary_language_code() if hasattr(self.config, 'get_primary_language_code') else "en"
        try:
            stream_app_name = self.text_injector.get_target_app_name()
            stream_fg = self.text_injector.get_foreground_context() or {}
            stream_cat = str(stream_fg.get("category", "general") or "general")
        except Exception:
            stream_app_name = "General"
            stream_cat = "general"
        stream_is_dev = (
            stream_cat.lower() in ("developer", "code", "terminal", "ide")
            or any(ide in str(stream_app_name or "").lower() for ide in ("code", "cursor", "windsurf", "visual studio", "terminal", "powershell", "cmd", "pycharm", "intellij"))
        )
        stream_scope = "code" if stream_is_dev else "prose"

        whisper_sz = str(self.config.get("whisper_model", "small.en")).lower()
        active_low = str(active_model or "").lower()
        is_offline_local = (
            "groq" not in active_low
            and "gemini" not in active_low
            and "deepgram" not in active_low
        )
        if "tiny" in whisper_sz:
            # tiny.en: preserve sub-200ms chunk cadence (min=2.0s, max=3.2s)
            c_min, c_max, c_overlap, loop_interval = 2.0, 3.2, 0.35, 0.30
        elif "base" in whisper_sz:
            if is_offline_local:
                c_min, c_max, c_overlap, loop_interval = 4.0, 6.0, 0.50, 0.50
            else:
                c_min, c_max, c_overlap, loop_interval = 3.0, 4.5, 0.45, 0.45
        else:
            # small.en / CUDA GPU / offline: wider 4.8s-7.5s window avoids chopping short <5s headings mid-sentence
            if is_offline_local:
                c_min, c_max, c_overlap, loop_interval = 4.8, 7.5, 0.65, 0.65
            else:
                c_min, c_max, c_overlap, loop_interval = 3.8, 5.8, 0.60, 0.65

        def _sequential_consumer():
            """Strict FIFO consumer guaranteeing Chunk k always sees Chunks 1..(k-1) context."""
            try:
                while True:
                    item = self._streaming_chunk_queue.get()
                    if item is None:
                        self._streaming_chunk_queue.task_done()
                        break
                    if len(item) == 4:
                        c_id, c_bytes, s_start, s_end = item
                    else:
                        c_id, c_bytes = item
                        s_start, s_end = 0, 0
                    if self._is_cancelled:
                        self._streaming_chunk_queue.task_done()
                        continue
                    chunk_dur = 0.0
                    try:
                        from app.transcription.chunker import get_audio_info
                        chunk_dur, _, _, _ = get_audio_info(c_bytes)
                    except Exception:
                        pass
                    try:
                        with self._chunk_transcribe_sem:
                            if self._is_cancelled:
                                self._streaming_chunk_queue.task_done()
                                continue
                            api_k = self.config.get_api_key()
                            self.transcription_engine.set_api_key(api_k)
                            with self._streaming_lock:
                                ctx_prompt = (
                                    self._context_reconciler.get_context_prompt_for_model(max_words=60)
                                    if c_id > 0
                                    else self._get_caret_preceding_snippet()
                                )
                            t_chunk_asr0 = time.perf_counter()
                            t_res = self.transcription_engine.transcribe(
                                c_bytes,
                                model_name=active_model,
                                language=primary_lang,
                                previous_context=ctx_prompt,
                                system_instruction=self._get_language_system_instruction(),
                                decode_mode="streaming",
                                pre_vad_trimmed=True,
                                app_category=stream_cat,
                                app_name=stream_app_name,
                            )
                            chunk_asr_ms = round((time.perf_counter() - t_chunk_asr0) * 1000.0, 2)
                            if t_res and getattr(t_res, "metadata", None) and t_res.metadata.get("auth_error"):
                                self._streaming_auth_error = t_res.metadata["auth_error"]
                            c_text = t_res.text.strip() if (t_res and t_res.success) else ""
                            if session_id != getattr(self, "_active_session_id", session_id):
                                logger.warning(f"[SESSION ISOLATION] Discarding stale streaming chunk {c_id} for session {session_id}.")
                                continue
                            with self._streaming_lock:
                                if c_text:
                                    t_chunk_post0 = time.perf_counter()
                                    snips = self.config.get_snippets() if hasattr(self.config, "get_snippets") else []
                                    c_text = self._normalize_streaming_chunk_text(c_text, snips, app_scope=stream_scope)

                                    reconciled_so_far = self._context_reconciler.add_chunk(
                                        chunk_id=c_id,
                                        raw_text=c_text,
                                        language=primary_lang,
                                        duration=chunk_dur,
                                        session_id=session_id,
                                        start_sample=s_start,
                                        end_sample=s_end,
                                    )
                                    self._streaming_chunks.append((c_id, c_text))

                                    chunk_post_ms = round((time.perf_counter() - t_chunk_post0) * 1000.0, 2)
                                    logger.info(f"[CONTEXT CHUNKER] [TIMING] session={session_id} chunk_id={c_id} dur={chunk_dur:.2f}s asr_ms={chunk_asr_ms} post_ms={chunk_post_ms} committed='{reconciled_so_far[:60]}...'")

                            # Pass-2 Background Clause Reconciliation (outside _streaming_lock, inside _chunk_transcribe_sem)
                            # Guard: only run during recording pauses when Pass-1 is fast (<= 900ms) and clause <= 8s
                            if (
                                chunk_asr_ms <= 900.0
                                and self._streaming_chunk_queue.empty()
                                and not self._is_cancelled
                                and self.recorder.is_recording
                            ):
                                pending_span = self._context_reconciler.get_pending_clause_span(
                                    max_clause_sec=8.0,
                                    min_chunks=2,
                                    include_open_tail=False,
                                )
                                if pending_span is not None:
                                    sc_id, ec_id, sp_start, sp_end, prior_ctx = pending_span
                                    clause_dur_sec = (sp_end - sp_start) / 16000.0
                                    clause_wav = (
                                        self.recorder.get_wav_slice(sp_start, sp_end)
                                        if (hasattr(self.recorder, "get_wav_slice") and 0.4 <= clause_dur_sec <= 8.5)
                                        else None
                                    )
                                    if clause_wav and len(clause_wav) > 1000 and self._streaming_chunk_queue.empty():
                                        t_p2_0 = time.perf_counter()
                                        p2_res = self.transcription_engine.transcribe(
                                            clause_wav,
                                            model_name=active_model,
                                            language=primary_lang,
                                            previous_context=prior_ctx,
                                            system_instruction=self._get_language_system_instruction(),
                                            decode_mode="final",
                                            app_category=stream_cat,
                                            app_name=stream_app_name,
                                        )
                                        if (
                                            p2_res
                                            and p2_res.success
                                            and p2_res.text.strip()
                                            and session_id == getattr(self, "_active_session_id", session_id)
                                        ):
                                            snips = self.config.get_snippets() if hasattr(self.config, "get_snippets") else []
                                            p2_txt = self._normalize_streaming_chunk_text(p2_res.text.strip(), snips, app_scope=stream_scope)
                                            self._context_reconciler.replace_clause_span(
                                                start_chunk_id=sc_id,
                                                end_chunk_id=ec_id,
                                                pass2_text=p2_txt,
                                                language=primary_lang,
                                                session_id=session_id,
                                            )
                                            with self._streaming_lock:
                                                self._pre_polished_cache = None
                                                self._incremental_polished_prefix = None
                                            logger.info(
                                                f"[TWO-PASS RECONCILE] Background clause [{sc_id}..{ec_id}] upgraded in "
                                                f"{round((time.perf_counter() - t_p2_0) * 1000.0, 1)}ms: '{p2_txt[:60]}...'"
                                            )

                            with self._streaming_lock:
                                if c_text:
                                    # Option #1 + Option #4: Always pre-polish locally (<5ms) AND trigger non-blocking
                                    # background cloud clause polish when cloud keys are active.
                                    if self._streaming_chunk_queue.empty():
                                        try:
                                            active_mode = self.config.get("mode_preset", "quick_grammar")
                                            cfg_cleanup = self.config.get_cleanup_level() if hasattr(self.config, 'get_cleanup_level') else self.config.get("cleanup_level", "auto")
                                            cfg_style = self.config.get("writing_style", "auto") if hasattr(self.config, "get") else "auto"
                                            is_qg = active_mode in ("quick_grammar", "clean_dictation", "light", "default", "standard") or not active_mode
                                            if is_qg and str(cfg_cleanup).strip().lower() != "heavy":
                                                from app.intelligence.ai_polish_brain import AIPolishBrain
                                                from app.intelligence.app_intelligence import AutoCleanupRouter
                                                from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
                                                preview_raw = self._context_reconciler.preview_finalize(language=primary_lang, session_id=session_id)
                                                cleanup_lvl, resolved_style, preview_routed, _ = AutoCleanupRouter.decide(
                                                    preview_raw,
                                                    app_name=stream_app_name,
                                                    app_category=stream_cat,
                                                    configured_cleanup=cfg_cleanup,
                                                    configured_style=cfg_style,
                                                )
                                                is_auto_rt = str(cfg_cleanup).strip().lower() in ("auto", "")
                                                snips_bg = self.config.get_snippets() if hasattr(self.config, "get_snippets") else []
                                                sh_in, sh_pairs = VoiceTriggerExpander.shield_snippets(preview_routed, snips_bg)
                                                if cleanup_lvl == "none":
                                                    pol_sh = sh_in
                                                else:
                                                    pol_sh = AIPolishBrain.polish_speech(
                                                        sh_in,
                                                        cleanup_level=cleanup_lvl,
                                                        writing_style=resolved_style,
                                                        language=primary_lang,
                                                    ) or sh_in
                                                pol = VoiceTriggerExpander.restore_snippets(pol_sh, sh_pairs)
                                                self._incremental_polished_prefix = (preview_raw, pol, active_mode, primary_lang, session_id, cfg_cleanup, cfg_style)
                                                has_cloud_streaming_polish = bool(
                                                    self.config
                                                    and (
                                                        (hasattr(self.config, "get_api_key") and self.config.get_api_key())
                                                        or (hasattr(self.config, "get") and self.config.get("groq_api_key"))
                                                    )
                                                )
                                                pipe = getattr(self, "_universal_pipeline_instance", None)
                                                if pipe is None:
                                                    pipe = UniversalPipeline(self.config)
                                                    self._universal_pipeline_instance = pipe
                                                fin = pipe.process(
                                                    raw_text=pol,
                                                    mode=active_mode,
                                                    language=primary_lang,
                                                    snippets=snips_bg,
                                                    dictionary=self.config.get_dictionary(),
                                                    cleanup_level=cleanup_lvl,
                                                    app_name=stream_app_name,
                                                    app_category=stream_cat,
                                                    auto_routed=is_auto_rt,
                                                    writing_style=resolved_style,
                                                )
                                                self._pre_polished_cache = (preview_raw, fin, active_mode, primary_lang, session_id, cfg_cleanup, cfg_style, not has_cloud_streaming_polish)

                                                # Option #4: Non-blocking background cloud OR local Ollama clause polish
                                                has_cloud_polish = bool(
                                                    (hasattr(self.config, "get_api_key") and self.config.get_api_key())
                                                    or (hasattr(self.config, "get") and self.config.get("groq_api_key"))
                                                )
                                                explicit_ollama = any(tok in active_low for tok in ("ollama", "qwen", "gemma"))
                                                is_stream_en = (primary_lang is not None and str(primary_lang).strip().lower().startswith("en"))
                                                if (
                                                    cleanup_lvl != "none"
                                                    and has_cloud_polish
                                                    and not explicit_ollama
                                                    and is_stream_en
                                                    and len(preview_raw) >= 12
                                                    and not getattr(self, "_bg_cloud_polish_in_flight", False)
                                                    and self.recorder.is_recording
                                                ):
                                                    self._bg_cloud_polish_in_flight = True
                                                    def _bg_cloud_clause_polish(snap_raw=preview_raw, snap_sh=sh_in, snap_pairs=sh_pairs, snap_snips=snips_bg, snap_mode=active_mode, snap_lang=primary_lang, snap_lvl=cleanup_lvl, snap_style=resolved_style, snap_auto=is_auto_rt, snap_sess=session_id, snap_cfg_c=cfg_cleanup, snap_cfg_s=cfg_style):
                                                        try:
                                                            svc = getattr(self, "gemini_transform_service", None)
                                                            if svc is None:
                                                                from app.transformation.gemini_transform_service import GeminiTransformService
                                                                svc = GeminiTransformService(config_manager=self.config)
                                                                self.gemini_transform_service = svc
                                                            has_valid = bool(
                                                                (svc.get_api_key() and svc.get_api_key() not in svc._gemini_invalid_keys)
                                                                or (svc.get_groq_api_key() and svc.get_groq_api_key() not in svc._groq_invalid_keys)
                                                            )
                                                            if not has_valid:
                                                                return
                                                            c_res = svc.polish_strict_verbatim(
                                                                text=snap_sh,
                                                                app_context={"app_name": stream_app_name, "category": stream_cat},
                                                                writing_style=snap_style or "auto",
                                                                is_code_context=(stream_is_dev or snap_style == "code"),
                                                                cleanup_level=snap_lvl,
                                                            )
                                                            if c_res and c_res.success and c_res.text and snap_sess == getattr(self, "_active_session_id", snap_sess):
                                                                c_pol = VoiceTriggerExpander.restore_snippets(c_res.text.strip(), snap_pairs)
                                                                c_fin = pipe.process(
                                                                    raw_text=c_pol,
                                                                    mode=snap_mode,
                                                                    language=snap_lang,
                                                                    snippets=snap_snips,
                                                                    dictionary=self.config.get_dictionary(),
                                                                    cleanup_level=snap_lvl,
                                                                    app_name=stream_app_name,
                                                                    app_category=stream_cat,
                                                                    auto_routed=snap_auto,
                                                                    writing_style=snap_style,
                                                                )
                                                                with self._streaming_lock:
                                                                    if snap_sess == getattr(self, "_active_session_id", snap_sess):
                                                                        self._incremental_polished_prefix = (snap_raw, c_pol, snap_mode, snap_lang, snap_sess, snap_cfg_c, snap_cfg_s)
                                                                        self._pre_polished_cache = (snap_raw, c_fin, snap_mode, snap_lang, snap_sess, snap_cfg_c, snap_cfg_s)
                                                        except Exception:
                                                            pass
                                                        finally:
                                                            self._bg_cloud_polish_in_flight = False
                                                    threading.Thread(target=_bg_cloud_clause_polish, daemon=True, name="BgCloudClausePolish").start()
                                                elif (
                                                    cleanup_lvl != "none"
                                                    and is_offline_local
                                                    and is_stream_en
                                                    and len(preview_raw) >= 12
                                                    and not getattr(self, "_bg_cloud_polish_in_flight", False)
                                                    and self.recorder.is_recording
                                                ):
                                                    try:
                                                        from app.intelligence.ollama_engine import OllamaEngine
                                                        ollama_ready = OllamaEngine.is_available(timeout=0.25 if explicit_ollama else 0.08)
                                                        if not ollama_ready and explicit_ollama and OllamaEngine.is_installed():
                                                            ollama_ready = OllamaEngine.ensure_daemon_running(timeout=1.0)
                                                        if ollama_ready:
                                                            self._bg_cloud_polish_in_flight = True
                                                            bg_terms = self.transcription_engine._build_biasing_terms(max_terms=25) if hasattr(self.transcription_engine, "_build_biasing_terms") else []
                                                            def _bg_ollama_clause_polish(snap_raw=preview_raw, snap_sh=sh_in, snap_pairs=sh_pairs, snap_snips=snips_bg, snap_mode=active_mode, snap_lang=primary_lang, snap_lvl=cleanup_lvl, snap_style=resolved_style, snap_auto=is_auto_rt, snap_sess=session_id, snap_terms=bg_terms, snap_cfg_c=cfg_cleanup, snap_cfg_s=cfg_style):
                                                                try:
                                                                    pref_cand = self.config.get("ollama_model") or ("qwen3:1.7b" if "qwen" in active_low else ("gemma2:2b" if "gemma" in active_low else None))
                                                                    if pref_cand and "qwen2.5" in str(pref_cand).lower():
                                                                        pref_cand = "qwen3:1.7b"
                                                                    ol_model = OllamaEngine.get_preferred_model(pref_cand)
                                                                    OllamaEngine.last_used_fallback = False
                                                                    ok_ol, ol_txt = OllamaEngine.polish_text(
                                                                        snap_sh,
                                                                        model_name=ol_model,
                                                                        timeout=5.0,
                                                                        app_context={"app_name": stream_app_name},
                                                                        writing_style=snap_style or "auto",
                                                                        is_code_context=(stream_is_dev or snap_style == "code"),
                                                                        vocab_terms=snap_terms,
                                                                        cleanup_level=snap_lvl,
                                                                    )
                                                                    if ok_ol and ol_txt and not OllamaEngine.last_used_fallback and snap_sess == getattr(self, "_active_session_id", snap_sess):
                                                                        from app.intelligence.post_processing import fidelity_gate
                                                                        gate_ok, _, gate_reason = fidelity_gate(
                                                                            snap_sh,
                                                                            ol_txt,
                                                                            filler_normalized_baseline=True,
                                                                            vocab_terms=snap_terms,
                                                                        )
                                                                        if not gate_ok:
                                                                            logger.warning(f"[FIDELITY GATE] Background Ollama clause rejected ({gate_reason}).")
                                                                            return
                                                                        c_pol = VoiceTriggerExpander.restore_snippets(ol_txt.strip(), snap_pairs)
                                                                        c_fin = pipe.process(
                                                                            raw_text=c_pol,
                                                                            mode=snap_mode,
                                                                            language=snap_lang,
                                                                            snippets=snap_snips,
                                                                            dictionary=self.config.get_dictionary(),
                                                                            cleanup_level=snap_lvl,
                                                                            app_name=stream_app_name,
                                                                            app_category=stream_cat,
                                                                            auto_routed=snap_auto,
                                                                            writing_style=snap_style,
                                                                        )
                                                                        with self._streaming_lock:
                                                                            if snap_sess == getattr(self, "_active_session_id", snap_sess):
                                                                                self._incremental_polished_prefix = (snap_raw, c_pol, snap_mode, snap_lang, snap_sess, snap_cfg_c, snap_cfg_s)
                                                                                self._pre_polished_cache = (snap_raw, c_fin, snap_mode, snap_lang, snap_sess, snap_cfg_c, snap_cfg_s)
                                                                except Exception:
                                                                    pass
                                                                finally:
                                                                    self._bg_cloud_polish_in_flight = False
                                                            threading.Thread(target=_bg_ollama_clause_polish, daemon=True, name="BgLocalOllamaClausePolish").start()
                                                    except Exception:
                                                        pass
                                        except Exception:
                                            pass
                                self._next_expected_seq = c_id + 1
                    except Exception as ex:
                        logger.debug(f"[CONTEXT CHUNKER] Chunk {c_id} note: {ex}")
                    finally:
                        self._streaming_chunk_queue.task_done()
            finally:
                # Signal that the consumer has finished processing all queued chunks
                self._streaming_consumer_done.set()
                logger.info(f"[INSTANT DELIVERY] Consumer thread exited for session {session_id}. All queued chunks processed.")

        consumer_thread = threading.Thread(target=_sequential_consumer, daemon=True, name="ContextChunkSequentialWorker")
        consumer_thread.start()
        with self._streaming_lock:
            self._streaming_pending_futures.append(consumer_thread)

        def _streaming_loop():
            chunk_seq = 0
            self._speculative_tail = None
            while self._streaming_thread_active and self.recorder.is_recording and not self._is_cancelled:
                if self._streaming_stop_event.wait(timeout=loop_interval):
                    break
                if not self.recorder.is_recording or self._is_cancelled:
                    break

                chunk_bytes = self.recorder.get_next_streaming_chunk(min_sec=c_min, max_sec=c_max, overlap_sec=c_overlap)
                if chunk_bytes and len(chunk_bytes) > 1000 and not self._is_cancelled:
                    self._speculative_tail = None
                    c_start_sample, c_end_sample = self.recorder.get_last_chunk_sample_range() if hasattr(self.recorder, "get_last_chunk_sample_range") else (0, 0)
                    seq_id = chunk_seq
                    chunk_seq += 1
                    logger.info(f"[CONTEXT CHUNKER] Captured dynamic chunk {seq_id} ({len(chunk_bytes)} bytes, model='{whisper_sz}'). Queuing sequentially...")
                    self._streaming_chunk_queue.put((seq_id, chunk_bytes, c_start_sample, c_end_sample))
                elif (
                    self._streaming_chunk_queue.empty()
                    and not self._is_cancelled
                    and self._chunk_transcribe_sem.acquire(blocking=False)
                ):
                    try:
                        self._speculative_tail_in_flight = True
                        peek = self.recorder.peek_tail_chunk(min_sec=0.30) if hasattr(self.recorder, 'peek_tail_chunk') else None
                        if peek is not None and not self._is_cancelled and self.recorder.is_recording:
                            t_wav, t_end_sample, t_dur = peek
                            prev_end = self._speculative_tail["end_sample"] if self._speculative_tail else 0
                            if (t_end_sample - prev_end) >= int(0.20 * 16000):
                                with self._streaming_lock:
                                    ctx_prompt = self._context_reconciler.get_context_prompt_for_model(max_words=40) or self._get_caret_preceding_snippet()
                                api_k = self.config.get_api_key()
                                self.transcription_engine.set_api_key(api_k)
                                spec_has_speech = True
                                try:
                                    spec_has_speech = AudioRecorder.contains_speech(t_wav, threshold_rms=0.001, threshold_peak=0.005)
                                except Exception:
                                    spec_has_speech = True

                                if spec_has_speech:
                                    spec_res = self.transcription_engine.transcribe(
                                        t_wav,
                                        model_name=active_model,
                                        language=primary_lang,
                                        previous_context=ctx_prompt,
                                        system_instruction=self._get_language_system_instruction(),
                                        decode_mode="streaming",
                                        pre_vad_trimmed=True,
                                        app_category=stream_cat,
                                        app_name=stream_app_name,
                                    )
                                    ok_spec = bool(spec_res and spec_res.success)
                                    s_txt = spec_res.text.strip() if (ok_spec and spec_res.text) else ""
                                else:
                                    ok_spec = True
                                    s_txt = ""

                                if (
                                    ok_spec
                                    and session_id == getattr(self, "_active_session_id", session_id)
                                    and not self._is_cancelled
                                ):
                                    if s_txt:
                                        snips = self.config.get_snippets() if hasattr(self.config, "get_snippets") else []
                                        s_txt = self._normalize_streaming_chunk_text(s_txt, snips, app_scope=stream_scope)
                                    self._speculative_tail = {
                                        "end_sample": t_end_sample,
                                        "text": s_txt,
                                        "dur": t_dur,
                                        "session_id": session_id,
                                    }
                                    # Pre-polish cumulative + speculative tail in background while user pauses
                                    if s_txt:
                                        try:
                                            active_mode = self.config.get("mode_preset", "quick_grammar")
                                            cfg_cleanup = self.config.get_cleanup_level() if hasattr(self.config, 'get_cleanup_level') else self.config.get("cleanup_level", "auto")
                                            cfg_style = self.config.get("writing_style", "auto") if hasattr(self.config, "get") else "auto"
                                            is_qg = active_mode in ("quick_grammar", "clean_dictation", "light", "default", "standard") or not active_mode
                                            if is_qg and str(cfg_cleanup).strip().lower() != "heavy":
                                                preview_raw = self._context_reconciler.preview_finalize(
                                                    tail_text=s_txt,
                                                    language=primary_lang,
                                                    session_id=session_id,
                                                )
                                                from app.intelligence.ai_polish_brain import AIPolishBrain
                                                from app.intelligence.app_intelligence import AutoCleanupRouter
                                                from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
                                                cleanup_lvl, resolved_style, preview_routed, _ = AutoCleanupRouter.decide(
                                                    preview_raw,
                                                    app_name=stream_app_name,
                                                    app_category=stream_cat,
                                                    configured_cleanup=cfg_cleanup,
                                                    configured_style=cfg_style,
                                                )
                                                is_auto_rt = str(cfg_cleanup).strip().lower() in ("auto", "")
                                                snips_bg = self.config.get_snippets() if hasattr(self.config, "get_snippets") else []
                                                sh_in, sh_pairs = VoiceTriggerExpander.shield_snippets(preview_routed, snips_bg)
                                                if cleanup_lvl == "none":
                                                    pol_sh = sh_in
                                                else:
                                                    pol_sh = AIPolishBrain.polish_speech(
                                                        sh_in,
                                                        cleanup_level=cleanup_lvl,
                                                        writing_style=resolved_style,
                                                        language=primary_lang,
                                                    ) or sh_in
                                                pol = VoiceTriggerExpander.restore_snippets(pol_sh, sh_pairs)
                                                has_cloud_streaming_polish = bool(
                                                    self.config
                                                    and (
                                                        (hasattr(self.config, "get_api_key") and self.config.get_api_key())
                                                        or (hasattr(self.config, "get") and self.config.get("groq_api_key"))
                                                    )
                                                )
                                                pipe = getattr(self, "_universal_pipeline_instance", None)
                                                if pipe is None:
                                                    pipe = UniversalPipeline(self.config)
                                                    self._universal_pipeline_instance = pipe
                                                fin = pipe.process(
                                                    raw_text=pol,
                                                    mode=active_mode,
                                                    language=primary_lang,
                                                    snippets=snips_bg,
                                                    dictionary=self.config.get_dictionary(),
                                                    cleanup_level=cleanup_lvl,
                                                    app_name=stream_app_name,
                                                    app_category=stream_cat,
                                                    auto_routed=is_auto_rt,
                                                    writing_style=resolved_style,
                                                )
                                                self._pre_polished_cache = (preview_raw, fin, active_mode, primary_lang, session_id, cfg_cleanup, cfg_style, not has_cloud_streaming_polish)
                                        except Exception:
                                            pass
                                    logger.debug(f"[INSTANT DELIVERY] Speculative tail cached ({t_dur:.2f}s @ {t_end_sample}): '{s_txt[:50]}...'")
                    except Exception as spec_err:
                        logger.debug(f"[INSTANT DELIVERY] Speculative tail note: {spec_err}")
                    finally:
                        self._speculative_tail_in_flight = False
                        self._chunk_transcribe_sem.release()

            # Signal sequential consumer to drain remaining queued chunks and exit
            self._streaming_chunk_queue.put(None)

        threading.Thread(target=_streaming_loop, daemon=True, name="WisprStreamingCoordinator").start()

    def on_stop_speech(self):

        """Triggered globally when user stops hotkey.
        Instant Delivery Architecture: Launches tail transcription immediately
        in parallel with consumer queue drain to achieve <200ms stop-to-paste latency.
        """
        lc_lock = GeminiFlowApp._acquire_capture_lifecycle_lock(self)
        if lc_lock is not None:
            with lc_lock:
                return GeminiFlowApp._on_stop_speech_locked(self)
        return GeminiFlowApp._on_stop_speech_locked(self)

    def _on_stop_speech_locked(self):

        if not self.recorder.is_recording:

            return

        t_stop_start = time.perf_counter()

        self.hotkey_mgr.set_recording_state(False)

        self._streaming_thread_active = False
        if hasattr(self, '_streaming_stop_event'):
            self._streaming_stop_event.set()

        vision_evt = getattr(self, "_vision_capture_done", None)
        if vision_evt is not None and not vision_evt.is_set():
            vision_evt.wait(timeout=0.5)

        streaming_used = (
            hasattr(self.recorder, 'rolling_chunks_were_emitted')
            and self.recorder.rolling_chunks_were_emitted()
            and not getattr(self, '_active_screen_b64', None)
        )

        # 1. Stop audio capture (fast O(1) when streaming_used=True, skipping 5-min VAD/DSP/WAV encode)

        wav_path, wav_bytes, duration, sample_count, rms = self.recorder.stop_recording(fast_streaming=streaming_used)

        self._last_saved_audio_path = wav_path or (ConfigManager.save_recorded_audio(wav_bytes) if (wav_bytes and duration > 30.0) else "")

        if self._is_cancelled:

            logger.info("Speech was cancelled, discarding audio.")

            return

        # 2. Audio feedback (subtle descending chime — non-blocking so stop-to-paste stays <200ms)

        if self.config.get("play_sounds", True):

            _play_sound_cue("stop")

        # Surface explicit HUD feedback whenever audio was silent/empty instead of vanishing silently

        too_brief = duration < 0.15 or (duration < 0.30 and rms < 0.004)
        empty_non_stream = (not streaming_used and (not wav_bytes or len(wav_bytes) < 1000))
        if too_brief or empty_non_stream:

            buffers_delivered = getattr(self.recorder, "_last_buffers_delivered", -1)
            had_samples = getattr(self.recorder, "_last_capture_had_samples", True)
            wall_dur = getattr(self.recorder, "_last_wall_duration", 0.0)
            if (
                isinstance(buffers_delivered, int)
                and buffers_delivered == 0
                and not had_samples
                and wall_dur >= 0.25
            ):
                logger.warning(f"Microphone produced 0 audio buffers during {wall_dur:.2f}s capture.")
                self.hud.show_state(FloatingHUD.STATE_ERROR, "No Mic Audio — Check Mic")
                self.tray.update_status("⚠️ No Mic Audio Detected", state="ready")
            else:
                logger.info(f"Speech too brief or empty (duration: {duration:.2f}s, rms: {rms:.4f}), notifying HUD.")
                self.hud.show_state(FloatingHUD.STATE_ERROR, "No Audio Detected 🎙️")
                disp_name = self.config.get("hotkey_display", "Ctrl + Space")
                self.tray.update_status(f"🟢 Ready ({disp_name})", state="ready")

            return

        # === INSTANT DELIVERY: Use speculative tail if up-to-date, else launch parallel tail transcriber ===
        self._streaming_tail_launched = False
        if streaming_used:
            active_model = self._resolve_active_asr_model()
            primary_lang = self.config.get_primary_language_code() if hasattr(self.config, 'get_primary_language_code') else "en"
            session_id = getattr(self, "_active_session_id", None)

            spec = getattr(self, "_speculative_tail", None)
            if (
                spec
                and spec.get("session_id") == session_id
                and spec.get("text")
                and not (hasattr(self.recorder, "has_speech_after_offset") and self.recorder.has_speech_after_offset(spec["end_sample"], min_sec=0.20))
            ):
                self._streaming_tail_text = spec["text"]
                self._streaming_tail_dur = spec.get("dur", 0.0)
                self._streaming_tail_launched = True
                self._streaming_tail_done.set()
                logger.info(f"[INSTANT DELIVERY] Speculative tail HIT at stop+{round((time.perf_counter() - t_stop_start) * 1000, 1)}ms: '{self._streaming_tail_text[:60]}...'")
            else:
                def _instant_tail_transcriber():
                    """Transcribe the un-emitted tail chunk immediately at stop time.
                    Serialized via _chunk_transcribe_sem so it never contends for CPU cores
                    with an in-flight chunk and always sees the latest context prompt.
                    """
                    try:
                        tail_wav = self.recorder.get_tail_chunk(min_sec=0.20)
                        if (
                            tail_wav
                            and len(tail_wav) > 100
                            and not self._is_cancelled
                            and AudioRecorder.contains_speech(tail_wav, threshold_rms=0.001, threshold_peak=0.005)
                        ):
                            try:
                                from app.transcription.chunker import get_audio_info
                                self._streaming_tail_dur, _, _, _ = get_audio_info(tail_wav)
                            except Exception:
                                self._streaming_tail_dur = 0.0
                            with self._chunk_transcribe_sem:
                                if self._is_cancelled or session_id != getattr(self, "_active_session_id", session_id):
                                    return
                                # Reuse speculative tail if consumer completed it while we waited on _chunk_transcribe_sem
                                spec_late = getattr(self, "_speculative_tail", None)
                                if (
                                    spec_late
                                    and spec_late.get("session_id") == session_id
                                    and hasattr(self.recorder, "has_speech_after_offset")
                                    and not self.recorder.has_speech_after_offset(spec_late.get("end_sample", 0), min_sec=0.2)
                                ):
                                    self._streaming_tail_text = spec_late.get("text", "")
                                    self._streaming_tail_dur = spec_late.get("dur", 0.0)
                                    logger.info(f"[INSTANT DELIVERY] Speculative tail reused after wait: '{self._streaming_tail_text[:60]}...'")
                                    return
                                with self._streaming_lock:
                                    ctx_prompt = self._context_reconciler.get_context_prompt_for_model(max_words=40) or self._get_caret_preceding_snippet()
                                t_tail_asr0 = time.perf_counter()
                                api_k = self.config.get_api_key()
                                self.transcription_engine.set_api_key(api_k)
                                try:
                                    _tail_fg = self.text_injector.get_foreground_context() or {}
                                    _tail_cat = str(_tail_fg.get("category", "general") or "general")
                                    _tail_app = str(_tail_fg.get("app_name", "General") or "General")
                                except Exception:
                                    _tail_cat, _tail_app = "general", "General"
                                tail_trans = self.transcription_engine.transcribe(
                                    tail_wav,
                                    model_name=active_model,
                                    language=primary_lang,
                                    previous_context=ctx_prompt,
                                    system_instruction=self._get_language_system_instruction(),
                                    decode_mode="streaming",
                                    pre_vad_trimmed=True,
                                    app_category=_tail_cat,
                                    app_name=_tail_app,
                                )
                                tail_ms = round((time.perf_counter() - t_tail_asr0) * 1000.0, 2)
                                if tail_trans.success and tail_trans.text.strip():
                                    snips = self.config.get_snippets() if hasattr(self.config, "get_snippets") else []
                                    t_txt = self._normalize_streaming_chunk_text(tail_trans.text.strip(), snips)
                                    self._streaming_tail_text = t_txt
                                    logger.info(f"[INSTANT DELIVERY] Tail transcribed in {tail_ms}ms: '{self._streaming_tail_text[:60]}...'")
                                else:
                                    logger.info(f"[INSTANT DELIVERY] Tail chunk was empty/silence (asr took {tail_ms}ms).")
                        else:
                            logger.info("[INSTANT DELIVERY] No tail audio to transcribe (all audio covered by streaming chunks).")
                    except Exception as ex:
                        logger.debug(f"[INSTANT DELIVERY] Tail transcription note: {ex}")
                    finally:
                        self._streaming_tail_done.set()

                # Launch tail transcription immediately
                self._streaming_tail_launched = True
                threading.Thread(target=_instant_tail_transcriber, daemon=True, name="InstantTailTranscriber").start()
                logger.info(f"[INSTANT DELIVERY] Launched parallel tail transcriber at stop+{round((time.perf_counter() - t_stop_start) * 1000, 1)}ms")

        # 3. Update UI to processing state

        self.is_busy_processing = True

        self._busy_start_time = time.time()

        self.hotkey_mgr.set_processing_state(True)

        self.hud.show_state(FloatingHUD.STATE_PROCESSING, "Processing speech...")

        self.tray.update_status("⚡ Processing...", state="processing")

        # 4. Dispatch background AI worker thread

        threading.Thread(

            target=self._process_speech_worker,

            args=(self._last_saved_audio_path, wav_bytes, duration),

            daemon=True

        ).start()

    def on_cancel_speech(self):

        """Triggered globally when Escape is pressed during recording or processing."""
        lc_lock = GeminiFlowApp._acquire_capture_lifecycle_lock(self)
        if lc_lock is not None:
            with lc_lock:
                return GeminiFlowApp._on_cancel_speech_locked(self)
        return GeminiFlowApp._on_cancel_speech_locked(self)

    def _on_cancel_speech_locked(self):

        logger.info("Cancelling speech session...")

        self._is_cancelled = True

        self._streaming_thread_active = False
        if hasattr(self, '_streaming_stop_event'):
            self._streaming_stop_event.set()
        with getattr(self, '_streaming_lock', threading.Lock()):
            self._streaming_chunks = []
            self._streaming_finalized_text = ""
            self._streaming_tail_text = ""
        # Signal events to unblock any waiting threads
        if hasattr(self, '_streaming_consumer_done'):
            self._streaming_consumer_done.set()
        if hasattr(self, '_streaming_tail_done'):
            self._streaming_tail_done.set()
        self.is_busy_processing = False

        self._busy_start_time = 0.0

        self.hotkey_mgr.set_recording_state(False)

        self.hotkey_mgr.set_processing_state(False)

        dlg = getattr(self, 'settings_dialog', None)
        if dlg and hasattr(dlg, '_stop_mic_test'):

            try:

                if getattr(dlg, '_mic_test_active', False) or getattr(dlg, '_mic_test_starting', False) or getattr(dlg, 'test_recorder', None) is not None:
                    if threading.current_thread() is threading.main_thread():
                        dlg._stop_mic_test()
                    elif hasattr(self, 'signals') and hasattr(self.signals, 'stop_mic_test'):
                        self.signals.stop_mic_test.emit()

            except Exception:

                pass

        if self.recorder.is_recording:

            self.recorder.stop_recording()

        self.signals.cancelled.emit()

    def _on_speech_cancelled(self):

        """UI Thread handler for speech cancellation."""

        self.hotkey_mgr.reset_keys()

        if self.config.get("play_sounds", True):

            _play_sound_cue("cancel")

        self.hud.show_state(FloatingHUD.STATE_CANCELLED, "Speech Cancelled 🚫")

        self.tray.update_status("🟢 Ready", state="ready")

    def on_prompt_hotkey(self):

        """Triggered globally when user presses Alt + P to enhance highlighted text into a structured AI Prompt."""

        if self.is_busy_processing:

            return

        time.sleep(0.06)

        self.text_injector.capture_active_window()

        if self.config.get("caret_context_enabled", True):
            try:
                from app.intelligence.caret_context_reader import CaretContextReader
                if CaretContextReader.is_password_field():
                    logger.warning("[PASSWORD GUARD] Focused control is a password field. Blocking prompt capture for security.")
                    if hasattr(self, 'hud') and self.hud:
                        self.hud.show_state(FloatingHUD.STATE_ERROR, "🔒 Password Field - Blocked")
                    return
            except Exception:
                pass

        # 1. Strictly capture highlighted / selected text on screen while preserving clipboard backup

        raw_text, clip_backup = self.text_injector.get_selected_text_with_backup(require_selection=True)

        # 2. If nothing is selected on screen, check clipboard as fallback if user just copied it

        if not raw_text or len(raw_text.strip()) < 2:

            clip = clip_backup if (clip_backup and len(str(clip_backup).strip()) >= 2) else self.text_injector.get_clipboard_text()

            if clip and len(str(clip).strip()) >= 2:

                raw_text = str(clip).strip()

            else:

                logger.info("No text selected on screen or in clipboard for prompt enhancement.")

                self.hud.show_state(FloatingHUD.STATE_ERROR, "Select Text First!")

                return

        self.is_busy_processing = True
        self._busy_start_time = time.time()

        self.hotkey_mgr.set_processing_state(True)

        self.hud.show_state(FloatingHUD.STATE_PROMPT, "✨ Crafting AI Prompt with Gemini...")

        self.tray.update_status("✨ Enhancing AI Prompt...", state="processing")

        def _enhance_worker():

            try:

                res = self.gemini_transform_service.transform_to_ai_prompt(raw_text)

                if res.success and res.text:

                    self.signals.prompt_finished.emit(True, res.text, raw_text)

                else:

                    from app.transformation.transform_engine import TransformEngine
                    rescued = TransformEngine.convert_to_prompt(raw_text)
                    if rescued and rescued.strip():
                        self.signals.prompt_finished.emit(True, rescued.strip(), raw_text)
                    else:
                        err = res.error_message or "AI Prompt enhancement failed."
                        logger.warning(f"Alt+P Prompt Enhancement failed: {err}")
                        self.signals.prompt_finished.emit(False, err, raw_text)

            except Exception as e:

                logger.error(f"Error enhancing prompt: {e}")
                try:
                    from app.transformation.transform_engine import TransformEngine
                    rescued = TransformEngine.convert_to_prompt(raw_text)
                    if rescued and rescued.strip():
                        self.signals.prompt_finished.emit(True, rescued.strip(), raw_text)
                        return
                except Exception:
                    pass

                self.signals.prompt_finished.emit(False, f"Prompt enhancement error: {e}", raw_text)

        threading.Thread(target=_enhance_worker, daemon=True).start()

    def _on_prompt_finished(self, success: bool, prompt_or_error: str, raw_text: str = ""):

        self.is_busy_processing = False
        self._busy_start_time = 0.0

        self.hotkey_mgr.set_processing_state(False)

        if success and prompt_or_error:

            # Save both AI prompt and raw text to history

            app_name = self.text_injector.get_target_app_name()

            model = (
                getattr(self, "gemini_transform_service", None) and self.gemini_transform_service.last_model_used
            ) or self.gemini.last_model_used or self.config.get("gemini_transform_model", "gemini-2.5-flash")

            self.config.add_history_entry(

                text=prompt_or_error,

                duration_sec=1.0,

                mode="prompt_enhancer",

                app_name=app_name,

                model=model,

                raw_text=raw_text or prompt_or_error,

                prompt=prompt_or_error

            )

            if self.settings_dialog and self.settings_dialog.isVisible():

                self.settings_dialog.notify_history_changed()

            # Always copy the enhanced AI Prompt into clipboard so user can paste it anywhere

            try:

                pyperclip.copy(prompt_or_error)

            except Exception:

                pass

            if self.config.get("auto_paste", True):

                paste_ok = self.text_injector.paste_text(prompt_or_error)

                if paste_ok:

                    self.hud.show_state(FloatingHUD.STATE_PASTED, "✨ AI Prompt Pasted & Copied! 📋")

                else:

                    self.hud.show_state(FloatingHUD.STATE_COPIED, "✨ AI Prompt Copied to Clipboard 📋")

            else:

                self.hud.show_state(FloatingHUD.STATE_COPIED, "✨ AI Prompt Copied to Clipboard 📋")

            disp_name = self.config.get("hotkey_display", "Ctrl + Space")

            self.tray.update_status(f"🟢 Ready ({disp_name})", state="ready")

        else:

            short_err = "Invalid API key — Check Settings" if _is_invalid_key_message(prompt_or_error) else (prompt_or_error[:56] if prompt_or_error else "Prompt Failed")

            self.hud.show_state(FloatingHUD.STATE_ERROR, short_err)

            self.tray.update_status("⚠️ " + ("Invalid API key" if _is_invalid_key_message(prompt_or_error) else "Prompt Enhancement Failed"), state="ready")

            if _is_invalid_key_message(prompt_or_error):
                self._notify_invalid_api_key("API", prompt_or_error)

    def on_transform_hotkey(self):

        """Triggered globally when user presses Universal Text Transformation Shortcut to polish selected text via Gemini."""

        if self.is_busy_processing:

            return

        # Give physical key release a moment to settle

        time.sleep(0.06)

        self.text_injector.capture_active_window()

        if self.config.get("caret_context_enabled", True):
            try:
                from app.intelligence.caret_context_reader import CaretContextReader
                if CaretContextReader.is_password_field():
                    logger.warning("[PASSWORD GUARD] Focused control is a password field. Blocking text transform for security.")
                    if hasattr(self, 'hud') and self.hud:
                        self.hud.show_state(FloatingHUD.STATE_ERROR, "🔒 Password Field - Blocked")
                    return
            except Exception:
                pass

        selected_text, clip_backup = self.text_injector.get_selected_text_with_backup(require_selection=True)

        if not selected_text or len(selected_text.strip()) < 2:

            clip = clip_backup if (clip_backup and len(str(clip_backup).strip()) >= 2) else self.text_injector.get_clipboard_text()

            if clip and len(str(clip).strip()) >= 2:

                selected_text = str(clip).strip()

            else:

                logger.info("No text selected for transformation.")

                self.hud.show_state(FloatingHUD.STATE_ERROR, "Select Text First!")

                return

        self.is_busy_processing = True
        self._busy_start_time = time.time()

        self.hotkey_mgr.set_processing_state(True)

        self.hud.show_state(FloatingHUD.STATE_PROCESSING, "✨ Transforming text with Gemini...")

        self.tray.update_status("✨ Transforming text...", state="processing")

        app_context = AppIntelligenceManager.get_active_app_context()

        ctx_dict = {
            "app_name": getattr(app_context, "app_name", ""),
            "category": getattr(app_context, "category", ""),
            "window_title": getattr(app_context, "window_title", ""),
            "tone": getattr(app_context, "tone_directive", ""),
        }

        def _transform_worker():

            try:

                res = self.gemini_transform_service.transform_universal_text(
                    text=selected_text,
                    app_context=ctx_dict,
                )

                if res.success and res.text:

                    self.signals.transform_finished.emit(
                        True,
                        res.text,
                        "Universal Text Transform",
                    )

                else:

                    # Guaranteed fallback rescue via TransformEngine so user is NEVER stranded
                    from app.transformation.transform_engine import TransformEngine
                    rescued = TransformEngine.transform_text(selected_text)
                    if rescued and rescued.strip():
                        self.signals.transform_finished.emit(
                            True,
                            rescued.strip(),
                            "Universal Text Transform",
                        )
                    else:
                        err = res.error_message or "Text transformation failed."
                        logger.warning(f"Universal Text Transform failed: {err}")
                        self.signals.transform_finished.emit(
                            False,
                            err,
                            "Universal Text Transform",
                        )

            except Exception as e:

                logger.error(f"Error transforming text: {e}")
                try:
                    from app.transformation.transform_engine import TransformEngine
                    rescued = TransformEngine.transform_text(selected_text)
                    if rescued and rescued.strip():
                        self.signals.transform_finished.emit(
                            True,
                            rescued.strip(),
                            "Universal Text Transform",
                        )
                        return
                except Exception:
                    pass

                self.signals.transform_finished.emit(
                    False,
                    f"Transformation error: {e}",
                    "Universal Text Transform",
                )

        threading.Thread(target=_transform_worker, daemon=True).start()

    def _on_transform_finished(self, success: bool, text_or_error: str, transform_name: str):

        self.is_busy_processing = False
        self._busy_start_time = 0.0

        self.hotkey_mgr.set_processing_state(False)

        if success and text_or_error:

            # Save to history

            app_name = self.text_injector.get_target_app_name()

            model = (
                getattr(self, "gemini_transform_service", None) and self.gemini_transform_service.last_model_used
            ) or self.gemini.last_model_used or self.config.get("gemini_transform_model", "gemini-2.5-flash")

            self.config.add_history_entry(text_or_error, 1.0, f"Transform: {transform_name}", app_name=app_name, model=model)

            if self.settings_dialog and self.settings_dialog.isVisible():

                self.settings_dialog.notify_history_changed()

            # Auto-paste into active app

            if self.config.get("auto_paste", True):

                paste_ok = self.text_injector.paste_text(text_or_error)

                if paste_ok:

                    self.hud.show_state(FloatingHUD.STATE_PASTED, "Transformed & Pasted! ✨")

                else:

                    self.hud.show_state(FloatingHUD.STATE_COPIED, "Copied to Clipboard!")

            else:

                pyperclip.copy(text_or_error)

                self.hud.show_state(FloatingHUD.STATE_COPIED, "Copied to Clipboard!")

            disp_name = self.config.get("hotkey_display", "Ctrl + Win")

            self.tray.update_status(f"🟢 Ready ({disp_name})", state="ready")

        else:

            short_err = "Invalid API key — Check Settings" if _is_invalid_key_message(text_or_error) else (text_or_error[:56] if text_or_error else "Transform Failed")

            self.hud.show_state(FloatingHUD.STATE_ERROR, short_err)

            self.tray.update_status("⚠️ " + ("Invalid API key" if _is_invalid_key_message(text_or_error) else "Transform Failed"), state="ready")

            if _is_invalid_key_message(text_or_error):
                self._notify_invalid_api_key("API", text_or_error)

    def _on_recover_last_transcript(self):
        """Instant Undo AI Edit / Recovery Shortcut (Shift+Alt+Z).
        If the last dictation was edited by AI, reverts back to verbatim acoustic transcript.
        Otherwise, pastes the last finalized transcript directly at cursor.
        """
        logger.info("Executing Undo AI Edit / Paste Last Transcript (Shift+Alt+Z)...")
        raw_text = getattr(self, '_last_raw_transcript', None)
        pasted_text = getattr(self, '_last_pasted_text', None)

        if raw_text and pasted_text and raw_text.strip() != pasted_text.strip():
            logger.info("Reverting AI polish back to verbatim acoustic speech...")
            try:
                # Send Ctrl+Z to undo previous AI paste
                self.text_injector.send_keystroke_combination([0x11, 0x5A]) # Ctrl + Z
                time.sleep(0.06)
                ok = self.text_injector.paste_text(raw_text)
                if ok:
                    self.hud.show_state(FloatingHUD.STATE_PASTED, "↩️ Reverted to Verbatim!")
                    self._last_pasted_text = raw_text
                    return
            except Exception as rev_err:
                logger.debug(f"Undo AI edit error: {rev_err}")

        ok = self.text_injector.paste_last_transcript()
        if ok:
            self.hud.show_state(FloatingHUD.STATE_PASTED, "Last Transcript Pasted! 📋")
        else:
            self.hud.show_state(FloatingHUD.STATE_READY, "No Prior Transcript Found ⚠️")

    def _on_hud_uncertain_fix_applied(self, spoken_span: str, replacement: str):
        """Handles 1-click uncertain word correction from FloatingHUD and teaches AutoLearner."""
        try:
            from app.vocabulary.auto_learner import AutoLearner
            cat = str(getattr(self, "_last_app_category", "general") or "general").lower()
            scope = "code" if cat in ("developer", "code", "terminal", "ide") else "global"
            learned = AutoLearner.learn_explicit_pair(
                spoken_span,
                replacement,
                config_manager=self.config,
                app_scope=scope,
            )
            last_txt = getattr(self, "_last_pasted_text", "") or ""
            if last_txt and spoken_span in last_txt:
                updated_txt = re.sub(
                    r'\b' + re.escape(spoken_span) + r'\b',
                    replacement,
                    last_txt,
                    count=1,
                )
                self._last_pasted_text = updated_txt
                try:
                    pyperclip.copy(updated_txt)
                except Exception:
                    pass
            if learned:
                try:
                    self.signals.dictionary_learned.emit(spoken_span, replacement)
                except Exception:
                    pass
                if hasattr(self, "hud") and self.hud:
                    self.hud.show_state(FloatingHUD.STATE_PASTED, f"Learned: '{replacement}' 💡")
        except Exception as err:
            logger.debug(f"HUD uncertain fix handler error: {err}")

    def _process_speech_worker(self, wav_target: any, wav_bytes: bytes, duration: float):

        """

        Unified Speech Processing Worker for Gemini Flow.

        Guarantees:

        - G1: Zero truncation for any speech duration.

        - G2: High-fidelity transcription with grammar and punctuation.

        - G3: Zero hallucination, dictation is data never instructions.

        - G4: Strict first-words-only matching for all 16 command categories.

        """

        request_id = uuid.uuid4().hex[:8]
        self._last_auth_error = ""
        self._last_uncertain_spans = []
        t_worker_start = time.perf_counter()
        stage_timings: Dict[str, Any] = {
            "request_id": request_id,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "audio_duration_s": round(float(duration), 3),
        }

        try:

            if self._is_cancelled:

                return

            # 1. Resolve Application Context
            t_ctx0 = time.perf_counter()
            target_hwnd = getattr(self.text_injector, "last_target_hwnd", None)
            app_context = AppIntelligenceManager.get_active_app_context(target_hwnd)
            app_name = app_context.app_name if app_context else self.text_injector.get_target_app_name()
            window_title = self.text_injector.get_target_window_title()
            app_fg_context = self.text_injector.get_foreground_context()
            category = app_fg_context.get("category", "general")
            self._last_app_category = category

            # Step 4: Context Injection (Wispr Flow Secret Weapon)
            context_parts = []
            if app_name and app_name != "General":
                context_parts.append(f"Application: {app_name}")
            if window_title and window_title != app_name and window_title != "General":
                context_parts.append(f"Window: {window_title[:70]}")
            if category and category != "general":
                context_parts.append(f"Category: {category}")

            vocab_str = ""
            try:
                if hasattr(self, "transcription_engine") and hasattr(self.transcription_engine, "_build_biasing_terms"):
                    vocab_terms = self.transcription_engine._build_biasing_terms(
                        max_terms=25,
                        app_category=category,
                        app_name=app_name,
                    )
                    if vocab_terms:
                        vocab_str = ", ".join(vocab_terms)
                if not vocab_str:
                    from app.vocabulary.vocab_engine import VocabEngine
                    vocab_str = VocabEngine.get_instance().get_whisper_prompt()
                if vocab_str:
                    context_parts.append(f"Key Terms: {vocab_str[:220]}")
            except Exception:
                pass

            caret_snippet = ""
            try:
                caret_snippet = self._get_caret_preceding_snippet(max_chars=120)
                if caret_snippet:
                    context_parts.append(f"Caret Text: {caret_snippet}")
            except Exception:
                caret_snippet = ""

            context_prompt = ". ".join(context_parts)
            stage_timings["context_ms"] = round((time.perf_counter() - t_ctx0) * 1000.0, 2)
            if context_prompt:
                logger.info(f"[CONTEXT INJECTION] Active context prior: '{context_prompt}'")

            active_profile = self.config.get("active_profile", "coding")

            session_id = getattr(self, "_active_session_id", None) or request_id
            stage_timings["session_id"] = session_id
            active_mode = self.config.get("mode_preset", "quick_grammar")

            active_model = self._resolve_active_asr_model()

            # Dynamic Vision Routing: If Vision-Guided Voice is enabled, route to Gemini 2.5 Flash
            # because local Whisper and Groq cannot process image inputs!
            if getattr(self, '_active_screen_b64', None) and "gemini" not in str(active_model).lower():
                if self.config.get_api_key():
                    logger.info(f"[VISION ROUTING] Vision-Guided Voice active with screenshot payload. Routing model from '{active_model}' -> 'gemini-2.5-flash'.")
                    active_model = "gemini-2.5-flash"
                else:
                    logger.warning("[VISION ROUTING] Vision-Guided Voice active but no Gemini API key configured. Screen input cannot be processed.")

            primary_lang = self.config.get_primary_language_code() if hasattr(self.config, 'get_primary_language_code') else "en"

            # 2. Fast Acoustic Silence Check: Allow all recorded audio through to Whisper ASR
            streaming_used = (
                hasattr(self.recorder, 'rolling_chunks_were_emitted')
                and self.recorder.rolling_chunks_were_emitted()
                and not getattr(self, '_active_screen_b64', None)
            )
            if duration <= 0.1 or (not streaming_used and (not wav_bytes or len(wav_bytes) < 400)):
                logger.info(f"Acoustic check: Audio is empty ({duration:.2f}s). Skipping AI call.")
                self.signals.finished.emit(True, "", duration, active_mode, app_name, active_model, "")
                return

            # 3. Transcribe via Unified Transcription Engine
            api_key = self.config.get_api_key()
            self.transcription_engine.set_api_key(api_key)

            # Step 2: INSTANT DELIVERY — Streaming Chunk Pipeline with Parallel Tail Transcription
            # For continuous speech where rolling chunks were emitted, finalize using pre-computed results.
            # Tail transcription was already launched in parallel by on_stop_speech().
            # If no chunks were emitted (< 2.5s quick utterance), transcribe in-memory buffer directly.
            t_asr_stage0 = time.perf_counter()
            stage_timings["streaming_used"] = bool(streaming_used)
            if streaming_used and not getattr(self, '_active_screen_b64', None) and (getattr(self, '_streaming_chunks', None) or getattr(self, '_streaming_pending_futures', None) or getattr(self, '_reorder_buffer', None)):
                logger.info(f"[INSTANT DELIVERY] [request_id={request_id}] Finalizing streaming pipeline for {duration:.2f}s dictation...")

                # 1. Wait for consumer thread to finish processing all queued chunks
                #    The streaming loop already sent None sentinel when recording stopped.
                #    Use Event-based wait instead of polling — typically instant since consumer
                #    processes chunks faster than they arrive (tiny.en: 2.8s audio in ~0.2s).
                t_drain0 = time.perf_counter()
                whisper_sz = str(self.config.get("whisper_model", "small.en")).lower()
                max_consumer_wait = 3.0 if "tiny" in whisper_sz else (4.0 if "base" in whisper_sz else 6.0)

                consumer_done_evt = getattr(self, "_streaming_consumer_done", None)
                consumer_done = consumer_done_evt.wait(timeout=max_consumer_wait) if consumer_done_evt is not None else True
                if not consumer_done:
                    # Wait cleanly so queued speech chunks are never dropped mid-dictation
                    logger.info(f"[INSTANT DELIVERY] Consumer still running after {max_consumer_wait}s, waiting to avoid losing queued chunks...")
                    consumer_done = consumer_done_evt.wait(timeout=6.0) if consumer_done_evt is not None else True
                    with self._streaming_lock:
                        pending_threads = list(getattr(self, '_streaming_pending_futures', []))
                    for pt in pending_threads:
                        pt.join(timeout=2.0)

                # 1b. Flush any remaining in-flight items in reorder buffer monotonically
                with self._streaming_lock:
                    for seq in sorted(self._reorder_buffer.keys()):
                        chunk_item = self._reorder_buffer.pop(seq)
                        if chunk_item and chunk_item.get("text"):
                            c_txt = chunk_item["text"].strip()
                            c_dur = chunk_item.get("duration", 0.0)
                            self._context_reconciler.add_chunk(
                                chunk_id=seq,
                                raw_text=c_txt,
                                language=primary_lang,
                                duration=c_dur,
                                session_id=session_id
                            )
                            self._streaming_chunks.append((seq, c_txt))

                drain_ms = round((time.perf_counter() - t_drain0) * 1000.0, 2)
                stage_timings["streaming_drain_ms"] = drain_ms
                logger.info(f"[INSTANT DELIVERY] Consumer drain completed in {drain_ms}ms (consumer_done={consumer_done})")

                # 2. Wait for parallel tail transcription (launched by on_stop_speech)
                t_tail0 = time.perf_counter()
                tail_done_evt = getattr(self, "_streaming_tail_done", None)
                tail_launched = getattr(self, '_streaming_tail_launched', False)
                if tail_launched and tail_done_evt is not None and not tail_done_evt.is_set():
                    max_tail_wait = 1.5 if ("tiny" in whisper_sz or "moonshine" in str(active_model).lower()) else (2.0 if "base" in whisper_sz else 3.0)
                    tail_done_evt.wait(timeout=max_tail_wait)

                # Inject tail text into reconciler
                tail_raw_text = getattr(self, '_streaming_tail_text', "")

                # Fallback capture: if consumer drained remaining buffer or on_stop_speech did not
                # launch the instant tail thread, flush any unconsumed audio via get_tail_chunk().
                if not tail_launched and not tail_raw_text and not self._is_cancelled and hasattr(self.recorder, "get_tail_chunk"):
                    try:
                        fb_tail_wav = self.recorder.get_tail_chunk(min_sec=0.2)
                        if fb_tail_wav and len(fb_tail_wav) > 100 and AudioRecorder.contains_speech(fb_tail_wav, threshold_rms=0.001, threshold_peak=0.005):
                            try:
                                from app.transcription.chunker import get_audio_info
                                self._streaming_tail_dur, _, _, _ = get_audio_info(fb_tail_wav)
                            except Exception:
                                self._streaming_tail_dur = 0.0
                            with self._streaming_lock:
                                ctx_prompt = self._context_reconciler.get_context_prompt_for_model(max_words=40) or self._get_caret_preceding_snippet()
                            api_k = self.config.get_api_key()
                            self.transcription_engine.set_api_key(api_k)
                            fb_res = self.transcription_engine.transcribe(
                                fb_tail_wav,
                                model_name=active_model,
                                language=primary_lang,
                                previous_context=ctx_prompt,
                                system_instruction=self._get_language_system_instruction(),
                                decode_mode="streaming",
                                pre_vad_trimmed=True,
                                app_category=category,
                                app_name=app_name,
                            )
                            if fb_res and getattr(fb_res, "metadata", None) and fb_res.metadata.get("auth_error"):
                                self._streaming_auth_error = fb_res.metadata["auth_error"]
                            if fb_res and fb_res.success and fb_res.text.strip():
                                tail_raw_text = fb_res.text.strip()
                                self._streaming_tail_text = tail_raw_text
                    except Exception as fb_tail_err:
                        logger.debug(f"[INSTANT DELIVERY] Fallback tail capture note: {fb_tail_err}")
                if tail_raw_text:
                    tail_dur = getattr(self, '_streaming_tail_dur', 0.0)
                    with self._streaming_lock:
                        self._context_reconciler.add_chunk(
                            chunk_id=999999,
                            raw_text=tail_raw_text,
                            language=primary_lang,
                            duration=tail_dur,
                            session_id=session_id
                        )

                tail_ms = round((time.perf_counter() - t_tail0) * 1000.0, 2)
                stage_timings["tail_asr_ms"] = tail_ms
                logger.info(f"[INSTANT DELIVERY] Tail integration completed in {tail_ms}ms (tail_text='{tail_raw_text[:50]}...')")

                # 2b. Stop-time Pass-2 is intentionally skipped synchronously so stop-to-paste stays <200ms;
                #     completed clauses are already upgraded asynchronously during pauses in _sequential_consumer,
                #     and AIPolishBrain + UniversalPipeline clean up cross-chunk boundaries in <10ms.
                pending_final = None

                # 3. Finalize cumulative contextual transcription
                t_merge0 = time.perf_counter()
                with self._streaming_lock:
                    merged_text = self._context_reconciler.finalize(language=primary_lang)
                merge_ms = round((time.perf_counter() - t_merge0) * 1000.0, 2)
                stage_timings["chunk_merging_ms"] = merge_ms

                total_instant_ms = round((time.perf_counter() - t_asr_stage0) * 1000.0, 2)
                logger.info(f"[INSTANT DELIVERY] ⚡ Total ASR stage: {total_instant_ms}ms (drain={drain_ms}ms, tail={tail_ms}ms, merge={merge_ms}ms)")

                if merged_text:
                    stream_words = len(merged_text.split())
                    stream_density = stream_words / max(float(duration), 0.1)
                    if duration >= 3.5 and stream_density < 0.85:
                        logger.warning(
                            f"[STREAMING COMPLETENESS GUARD] Low streaming density "
                            f"({stream_words} words / {duration:.2f}s = {stream_density:.2f} w/s); "
                            f"running full-buffer verification rescue..."
                        )
                        try:
                            if not wav_bytes and hasattr(self.recorder, 'build_full_wav_bytes'):
                                _, wav_bytes, _, _, _ = self.recorder.build_full_wav_bytes(wall_duration=duration)
                            vad_s_st = self.recorder.get_last_vad_speech_seconds() if hasattr(self.recorder, "get_last_vad_speech_seconds") else None
                            unt_wav_st = self.recorder.get_last_untrimmed_wav_bytes() if hasattr(self.recorder, "get_last_untrimmed_wav_bytes") else None
                            if wav_bytes and len(wav_bytes) >= 800:
                                rescue_t = self.transcription_engine.transcribe(
                                    wav_path_or_bytes=wav_bytes,
                                    model_name=active_model,
                                    language=primary_lang,
                                    previous_context=context_prompt,
                                    system_instruction=self._get_language_system_instruction(),
                                    decode_mode="final",
                                    pre_vad_trimmed=True,
                                    vad_speech_seconds=vad_s_st,
                                    untrimmed_wav_bytes=unt_wav_st,
                                    app_category=category,
                                    app_name=app_name,
                                )
                                if rescue_t and rescue_t.success and len((rescue_t.text or "").split()) > stream_words:
                                    logger.info(
                                        f"[STREAMING COMPLETENESS GUARD] Adopted fuller transcript "
                                        f"({len(rescue_t.text.split())} vs {stream_words} words)."
                                    )
                                    transcript = rescue_t
                                else:
                                    transcript = None
                            else:
                                transcript = None
                        except Exception as guard_err:
                            logger.debug(f"[STREAMING COMPLETENESS GUARD] Rescue note: {guard_err}")
                            transcript = None
                    else:
                        transcript = None

                    if transcript is None:
                        logger.info(f"[INSTANT DELIVERY] Successfully finalized cumulative transcript: '{merged_text[:75]}...'")
                        from app.transcription.contract import Transcript
                        transcript = Transcript(
                            text=merged_text,
                            segments=[],
                            audio_seconds=duration,
                            covered_seconds=duration,
                            model=active_model,
                            warnings=[],
                            success=True
                        )
                else:
                    logger.warning("[INSTANT DELIVERY] Chunks empty, falling back to full audio transcription.")
                    if not wav_bytes and hasattr(self.recorder, 'build_full_wav_bytes'):
                        _, wav_bytes, _, _, _ = self.recorder.build_full_wav_bytes(wall_duration=duration)
                    vad_speech_sec = self.recorder.get_last_vad_speech_seconds() if hasattr(self.recorder, "get_last_vad_speech_seconds") else None
                    untrimmed_wav = self.recorder.get_last_untrimmed_wav_bytes() if hasattr(self.recorder, "get_last_untrimmed_wav_bytes") else None
                    transcript = self.transcription_engine.transcribe(
                        wav_path_or_bytes=wav_target if (isinstance(wav_target, str) and os.path.exists(wav_target)) else wav_bytes,
                        model_name=active_model,
                        language=primary_lang,
                        system_instruction=self._get_language_system_instruction(),
                        pre_vad_trimmed=True,
                        vad_speech_seconds=vad_speech_sec,
                        untrimmed_wav_bytes=untrimmed_wav,
                        app_category=category,
                        app_name=app_name,
                    )
            else:
                logger.info(f"Ultra-Fast Single-Shot In-Memory Transcription for {duration:.2f}s audio with model '{active_model}' (Lang: '{primary_lang}')...")
                screen_img = getattr(self, '_active_screen_b64', None)
                if screen_img and "gemini" not in str(active_model).lower():
                    if self.config.get_api_key():
                        logger.info(f"[VISION ENGINE] Dynamically routing active model '{active_model}' -> 'gemini-2.5-flash' for multimodal screen awareness.")
                        active_model = "gemini-2.5-flash"
                    else:
                        screen_img = None
                        self._active_screen_b64 = None
                vad_speech_sec = self.recorder.get_last_vad_speech_seconds() if hasattr(self.recorder, "get_last_vad_speech_seconds") else None
                untrimmed_wav = self.recorder.get_last_untrimmed_wav_bytes() if hasattr(self.recorder, "get_last_untrimmed_wav_bytes") else None
                transcript = self.transcription_engine.transcribe(
                    wav_path_or_bytes=wav_bytes if (wav_bytes and len(wav_bytes) > 800) else wav_target,
                    model_name=active_model,
                    language=primary_lang,
                    previous_context=context_prompt,
                    system_instruction=self._get_language_system_instruction(),
                    image_b64=screen_img,
                    pre_vad_trimmed=True,
                    vad_speech_seconds=vad_speech_sec,
                    untrimmed_wav_bytes=untrimmed_wav,
                    app_category=category,
                    app_name=app_name,
                )

            stage_timings["asr_stage_ms"] = round((time.perf_counter() - t_asr_stage0) * 1000.0, 2)

            if getattr(transcript, "metadata", None) and transcript.metadata.get("auth_error"):
                self._last_auth_error = transcript.metadata["auth_error"]
            elif getattr(self, "_streaming_auth_error", ""):
                self._last_auth_error = self._streaming_auth_error
                self._streaming_auth_error = ""

            # Resilient offline fallback if online model failed

            offline_fallback_on = self.config.get_offline_fallback_enabled() if hasattr(self.config, "get_offline_fallback_enabled") else self.config.get("offline_fallback_enabled", True)

            if not transcript.success and offline_fallback_on and "offline" not in active_model.lower():

                logger.warning(f"Online model '{active_model}' failed ({transcript.error_message}). Rescuing with offline Whisper...")

                self.hud.show_state(FloatingHUD.STATE_PROCESSING, "Offline Rescue...")

                t_fb0 = time.perf_counter()
                vad_speech_sec_fb = self.recorder.get_last_vad_speech_seconds() if hasattr(self.recorder, "get_last_vad_speech_seconds") else None
                untrimmed_wav_fb = self.recorder.get_last_untrimmed_wav_bytes() if hasattr(self.recorder, "get_last_untrimmed_wav_bytes") else None
                transcript = self.transcription_engine.transcribe(

                    wav_path_or_bytes=wav_bytes if (wav_bytes and len(wav_bytes) > 800) else wav_target,

                    model_name="offline-whisper",

                    language=primary_lang,

                    previous_context=context_prompt,

                    pre_vad_trimmed=True,

                    vad_speech_seconds=vad_speech_sec_fb,

                    untrimmed_wav_bytes=untrimmed_wav_fb,

                    app_category=category,

                    app_name=app_name,

                )
                stage_timings["fallback_asr_ms"] = round((time.perf_counter() - t_fb0) * 1000.0, 2)

            if not transcript.success:

                logger.error(f"Transcription failed: {transcript.error_message}")

                self.signals.finished.emit(False, transcript.error_message or "Transcription failed.", duration, active_mode, app_name, active_model, "")

                return

            raw_result = transcript.text.strip()

            if not raw_result:

                logger.info("Speech transcription returned empty text.")

                self.signals.finished.emit(True, "", duration, active_mode, app_name, transcript.model, "")

                return

            # Only allow local zero-LLM formatting actions (bullet point / numbered list);
            # Profile command categories (make professional, fix grammar, generate code, summarize, etc.)
            # are disabled in live dictation so normal speech is never intercepted.
            matched_cmd_info = match_spoken_command(raw_result, selected_text="")
            if matched_cmd_info is not None and not str(getattr(matched_cmd_info[0], "id", "")).startswith("action_"):
                matched_cmd_info = None

            if matched_cmd_info is not None:

                matched_cmd, cmd_payload = matched_cmd_info

                logger.info(f"Voice Command Triggered: {matched_cmd.name} (Trigger: first words matched, Payload: '{cmd_payload[:60]}...')")

                self.hud.show_state(FloatingHUD.STATE_PROCESSING, f"⚡ Command: {matched_cmd.name}...")

                cmd_success, cmd_output = self._execute_voice_command(matched_cmd, cmd_payload, app_context)

                if cmd_success:
                    if cmd_output:
                        cmd_output = GeminiEngine.apply_dictionary(cmd_output, self.config.get_dictionary())
                    cmd_model = (
                        getattr(self, "gemini_transform_service", None) and self.gemini_transform_service.last_model_used
                    ) or transcript.model
                    self.signals.finished.emit(True, cmd_output, duration, f"Command: {matched_cmd.name}", app_name, cmd_model, raw_result)
                    return
                else:
                    err_msg = cmd_output or f"Command '{matched_cmd.name}' failed."
                    logger.warning(f"Voice command '{matched_cmd.name}' failed: {err_msg}")
                    self.signals.finished.emit(False, err_msg, duration, f"Command: {matched_cmd.name}", app_name, "gemini-2.5-flash", raw_result)
                    return

            # 5. Shared Universal Transcription Pipeline
            # Check pre-polished cache first (0ms when speculative tail already pre-polished during pause)
            configured_cleanup = self.config.get_cleanup_level() if hasattr(self.config, 'get_cleanup_level') else self.config.get("cleanup_level", "auto")
            configured_style = self.config.get("writing_style", "auto") if hasattr(self.config, "get") else "auto"
            has_cloud_polish_cfg = bool(
                self.config
                and (
                    (hasattr(self.config, "get_api_key") and self.config.get_api_key())
                    or (hasattr(self.config, "get") and self.config.get("groq_api_key"))
                )
            )
            try:
                _svc_chk = getattr(self, "gemini_transform_service", None)
                if _svc_chk is not None and has_cloud_polish_cfg:
                    _g_key = _svc_chk.get_api_key() if hasattr(_svc_chk, "get_api_key") else ""
                    _q_key = _svc_chk.get_groq_api_key() if hasattr(_svc_chk, "get_groq_api_key") else ""
                    _g_ok = bool(_g_key and _g_key not in getattr(_svc_chk, "_gemini_invalid_keys", set()))
                    _q_ok = bool(_q_key and _q_key not in getattr(_svc_chk, "_groq_invalid_keys", set()))
                    has_cloud_polish_cfg = (_g_ok or _q_ok)
            except Exception:
                pass
            pre_cache = getattr(self, "_pre_polished_cache", None)
            _cache_cloud_ok = bool(pre_cache) and (
                (not has_cloud_polish_cfg)
                or (len(pre_cache) >= 8 and bool(pre_cache[7]))
                or ("gemini" in str(getattr(transcript, "model", "") or "").lower())
            )
            if (
                pre_cache
                and len(pre_cache) >= 5
                and _cache_cloud_ok
                and pre_cache[0] == raw_result
                and pre_cache[2] == active_mode
                and pre_cache[3] == primary_lang
                and pre_cache[4] == session_id
                and (len(pre_cache) < 7 or (pre_cache[5] == configured_cleanup and pre_cache[6] == configured_style))
            ):
                final_text = pre_cache[1]
                stage_timings["tier2_polish_ms"] = 0.0
                pipeline_timings: Dict[str, float] = {"pipeline_total_ms": 0.0}
                total_ms = round((time.perf_counter() - t_worker_start) * 1000.0, 2)
                rtf = round((total_ms / 1000.0) / max(float(duration), 0.001), 4)
                stage_timings.update({
                    "model": transcript.model,
                    "mode": active_mode,
                    "pipeline_stages_ms": pipeline_timings,
                    "total_ms": total_ms,
                    "rtf": rtf,
                })
                self._last_timing_metrics = stage_timings
                self._last_resolved_cleanup_level = str(configured_cleanup or "auto").strip().lower()
                self._last_resolved_writing_style = str(configured_style or "auto").strip().lower()
                logger.info(f"[INSTANT DELIVERY] ⚡ Pre-polished cache HIT! Total worker time: {total_ms}ms")
                self.signals.finished.emit(True, final_text, duration, active_mode, app_name, transcript.model, raw_result)
                return

            pre_tier2_raw = raw_result
            t_tier2_0 = time.perf_counter()
            is_auto_routed = str(configured_cleanup).strip().lower() in ("auto", "")
            from app.intelligence.app_intelligence import AutoCleanupRouter
            cleanup_lvl, auto_writing_style, raw_result, cleanup_reason = AutoCleanupRouter.decide(
                raw_result,
                app_context=app_context,
                app_name=app_name,
                app_category=category,
                configured_cleanup=configured_cleanup,
                configured_style=configured_style,
            )
            if is_auto_routed:
                logger.info(f"[SMART AUTO] cleanup={cleanup_lvl}, style={auto_writing_style}, reason={cleanup_reason}")
            if raw_result and len(raw_result.strip()) > 1 and active_mode not in ("raw_verbatim", "verbatim") and cleanup_lvl != "none":
                words_list = raw_result.strip().split()
                is_quick_grammar_mode = active_mode in ("quick_grammar", "clean_dictation", "light", "default", "standard") or not active_mode
                has_complex_mode = any(m in str(active_mode).lower() for m in ("smart_polish", "ai_polish", "code_dev", "prompt_enhancer", "executive", "translate"))

                # Sentinel Shielding: expand Quick Text snippets before LLM polish and shield bodies with __SNIPPET_PLACEHOLDER_<idx>__
                from app.transcription.universal_pipeline import VoiceTriggerExpander
                snips = self.config.get_snippets() if hasattr(self.config, "get_snippets") else []

                # Incremental Clause-Level Tier-2 Prefix Optimization:
                # Only reuse prefix+tail split when no cloud LLM key is available; when cloud LLM is active,
                # polishing the whole transcript in one fast stateless pass resolves cross-chunk grammar & backtracks.
                has_cloud_polish_avail = bool(
                    self.config
                    and (
                        (hasattr(self.config, "get_api_key") and self.config.get_api_key())
                        or (hasattr(self.config, "get") and self.config.get("groq_api_key"))
                    )
                )
                inc_prefix = getattr(self, "_incremental_polished_prefix", None)
                inc_used = False
                inc_raw_prefix = (inc_prefix[0] or "").rstrip(".") if inc_prefix else ""
                if (
                    inc_prefix
                    and len(inc_prefix) >= 5
                    and not has_cloud_polish_avail
                    and is_quick_grammar_mode
                    and not has_complex_mode
                    and cleanup_lvl != "heavy"
                    and inc_prefix[2] == active_mode
                    and inc_prefix[3] == primary_lang
                    and inc_prefix[4] == session_id
                    and (len(inc_prefix) < 7 or (inc_prefix[5] == configured_cleanup and inc_prefix[6] == configured_style))
                    and inc_raw_prefix
                    and raw_result.startswith(inc_raw_prefix)
                    and len(raw_result) > len(inc_raw_prefix)
                ):
                    tail_part = raw_result[len(inc_raw_prefix):].lstrip(" .")
                    if tail_part:
                        sh_tail, sh_tail_pairs = VoiceTriggerExpander.shield_snippets(tail_part, snips)
                        from app.intelligence.ai_polish_brain import AIPolishBrain
                        pol_tail_sh = AIPolishBrain.polish_speech(
                            sh_tail,
                            cleanup_level=cleanup_lvl,
                            writing_style=auto_writing_style,
                            language=primary_lang,
                        ) or sh_tail
                        pol_tail = VoiceTriggerExpander.restore_snippets(pol_tail_sh, sh_tail_pairs)
                        raw_result = f"{inc_prefix[1].rstrip()} {pol_tail.lstrip()}".strip()
                    else:
                        raw_result = inc_prefix[1]
                    inc_used = True
                    logger.info(f"[INSTANT DELIVERY] Incremental Tier-2 tail-only polish HIT ({len(tail_part)} tail chars).")

                if inc_used:
                    shielded_input, shielded_pairs = raw_result, []
                else:
                    shielded_input, shielded_pairs = VoiceTriggerExpander.shield_snippets(raw_result, snips)

                is_vision_multimodal = bool(getattr(self, '_active_screen_b64', None)) and ("gemini" in str(getattr(transcript, "model", "") or active_model).lower())
                if inc_used:
                    pass
                elif is_vision_multimodal:
                    logger.info(f"[VISION ENGINE] Preserving multimodal Vision-Guided output from '{transcript.model}' without text-only LLM overwrite.")
                    raw_result = VoiceTriggerExpander.restore_snippets(shielded_input, shielded_pairs)
                elif "gemini" in str(transcript.model).lower() and is_quick_grammar_mode:
                    logger.info(f"[SINGLE-TURN GEMINI] '{transcript.model}' completed transcription and grammar in a single unified turn.")
                    raw_result = VoiceTriggerExpander.restore_snippets(shielded_input, shielded_pairs)
                else:
                    try:
                        service = getattr(self, "gemini_transform_service", None)
                        if service is None:
                            from app.transformation.gemini_transform_service import GeminiTransformService
                            service = GeminiTransformService(config_manager=self.config)
                            self.gemini_transform_service = service

                        share_caret = bool(self.config.get("share_caret_context_with_llm", True)) if hasattr(self.config, "get") else True
                        tr_meta_ctx = getattr(transcript, "metadata", None) or {}
                        ctx_dict = {
                            "app_name": app_name,
                            "window_title": window_title,
                            "category": category,
                            "custom_vocab": vocab_str if ('vocab_str' in locals() and vocab_str) else "",
                            "surrounding_text": caret_snippet if (share_caret and 'caret_snippet' in locals() and caret_snippet) else "",
                            "low_confidence_words": list(tr_meta_ctx.get("low_confidence_words") or []) if isinstance(tr_meta_ctx, dict) else [],
                        }
                        AutoCleanupRouter._ensure_patterns()
                        has_code_syntax_in_raw = bool(raw_result and AutoCleanupRouter._CODE_SYNTAX_RE.search(raw_result))
                        is_code_ctx = (
                            cleanup_lvl == "none"
                            or str(active_mode).lower() == "code_dev"
                            or (
                                (auto_writing_style == "code" or str(category or "").lower() in ("code", "ide", "terminal", "developer"))
                                and has_code_syntax_in_raw
                            )
                        )
                        writing_style = auto_writing_style or "Formal"

                        is_english_lang = (primary_lang is not None and str(primary_lang).strip().lower().startswith("en"))
                        explicit_ollama_mode = any(t in str(active_model or "").lower() for t in ("ollama", "qwen", "gemma"))
                        has_cloud_key = bool(
                            (service.get_api_key() and service.get_api_key() not in service._gemini_invalid_keys)
                            or (service.get_groq_api_key() and service.get_groq_api_key() not in service._groq_invalid_keys)
                        )

                        # Multilingual enforcement for non-Gemini ASR engines: only trigger translation
                        # to English when the detected spoken language is explicitly outside selected_languages
                        # (or non-Latin script appears while English Only is selected).
                        lang_enforced_res = None
                        sel_langs = (
                            self.config.get_selected_languages()
                            if hasattr(self.config, "get_selected_languages")
                            else [str(primary_lang or "English")]
                        )
                        if not isinstance(sel_langs, (list, tuple, set)) or not sel_langs:
                            sel_langs = [str(primary_lang or "English")]
                        sel_langs = list(sel_langs)
                        is_english_only_sel = (
                            len(sel_langs) == 1
                            and str(sel_langs[0] or "English").strip().lower() in ("english", "en")
                        )
                        tr_meta = getattr(transcript, "metadata", None) or {}
                        detected_lang = str(tr_meta.get("detected_language", "") or "").strip() if isinstance(tr_meta, dict) else ""
                        detected_in_selection = True
                        if detected_lang:
                            try:
                                from app.languages import get_language_by_code, get_language_by_name
                                det_low = detected_lang.lower()
                                det_base = det_low.split("-")[0].split("_")[0]
                                det_item = get_language_by_code(det_base) or get_language_by_name(detected_lang)
                                sel_lows = {str(s).strip().lower() for s in sel_langs}
                                if "all" in sel_lows:
                                    detected_in_selection = True
                                else:
                                    sel_resolved = set(sel_lows)
                                    for s_val in sel_langs:
                                        s_item = get_language_by_name(str(s_val)) or get_language_by_code(str(s_val))
                                        if s_item:
                                            sel_resolved.add(s_item.name.lower())
                                            sel_resolved.add(s_item.code.lower())
                                            sel_resolved.add(s_item.code.lower().split("-")[0])
                                    det_names = {det_low, det_base}
                                    if det_item:
                                        det_names.add(det_item.name.lower())
                                        det_names.add(det_item.code.lower())
                                        det_names.add(det_item.code.lower().split("-")[0])
                                    # Handle Whisper returning 'chinese' for zh-CN / zh-TW / yue
                                    if det_low in ("chinese", "zh"):
                                        det_names.update({"zh", "zh-cn", "zh-tw", "chinese (simplified)", "chinese (traditional)", "cantonese"})
                                    detected_in_selection = bool(sel_resolved & det_names)
                            except Exception:
                                detected_in_selection = True
                        has_non_latin_alpha = any(ord(ch) > 0x024F and ch.isalpha() for ch in str(shielded_input or ""))
                        is_non_gemini_asr = "gemini" not in str(getattr(transcript, "model", "") or active_model or "").lower()
                        need_lang_enforce = (
                            is_non_gemini_asr
                            and has_cloud_key
                            and not explicit_ollama_mode
                            and bool(str(shielded_input or "").strip())
                            and (
                                (bool(detected_lang) and not detected_in_selection)
                                or (is_english_only_sel and has_non_latin_alpha)
                            )
                        )
                        if need_lang_enforce and hasattr(service, "enforce_language_selection"):
                            _le_holder = [None]
                            _le_done = threading.Event()
                            def _run_lang_enforce():
                                try:
                                    _le_holder[0] = service.enforce_language_selection(
                                        text=shielded_input,
                                        selected_languages=sel_langs,
                                        detected_language=detected_lang,
                                    )
                                except Exception:
                                    pass
                                finally:
                                    _le_done.set()
                            threading.Thread(target=_run_lang_enforce, daemon=True, name="LangEnforcePolish").start()
                            if _le_done.wait(timeout=2.50) and _le_holder[0] and _le_holder[0].success and _le_holder[0].text:
                                lang_enforced_res = _le_holder[0]
                                shielded_input = lang_enforced_res.text.strip()

                        if is_quick_grammar_mode and not has_complex_mode and cleanup_lvl != "heavy":
                            if lang_enforced_res is not None:
                                polish_res = lang_enforced_res
                            elif has_cloud_key and not explicit_ollama_mode and is_english_lang:
                                # Always run fast stateless Tier-2 cloud grammar & 12-tense polish
                                # (bounded at 2.2s) for both single-shot and streaming dictations.
                                _p_holder = [None]
                                _p_done = threading.Event()
                                def _run_cloud_polish():
                                    try:
                                        _p_holder[0] = service.polish_strict_verbatim(
                                            text=shielded_input,
                                            app_context=ctx_dict,
                                            writing_style=writing_style,
                                            is_code_context=is_code_ctx,
                                            cleanup_level=cleanup_lvl,
                                            detect_uncertain=True,
                                        )
                                    except Exception:
                                        pass
                                    finally:
                                        _p_done.set()
                                threading.Thread(target=_run_cloud_polish, daemon=True, name="FastTier2Polish").start()
                                if _p_done.wait(timeout=2.20):
                                    polish_res = _p_holder[0]
                                else:
                                    logger.info("[FAST PATH] Cloud Tier-2 exceeded 2.2s budget; rescuing via local fallback.")
                                    polish_res = None
                            else:
                                polish_res = None
                        else:
                            polish_res = service.transform_universal_text(
                                text=shielded_input,
                                app_context=ctx_dict
                            )

                        if polish_res and polish_res.success and polish_res.text:
                            raw_result = VoiceTriggerExpander.restore_snippets(polish_res.text.strip(), shielded_pairs)
                            self._last_uncertain_spans = list(getattr(polish_res, "uncertain_spans", []) or [])
                            logger.info(
                                f"[TIER-2 POLISH] ({len(words_list)} words) via '{polish_res.model_used}' "
                                f"in {round(polish_res.latency_seconds * 1000.0, 1)}ms"
                            )
                        else:
                            # Offline / Zero-Bypass Fallback:
                            # Skip duplicate Ollama polish if Stage 2 in _transcribe_ollama_qwen already polished this transcript.
                            already_ollama_polished = bool(
                                getattr(transcript, "metadata", None) and transcript.metadata.get("ollama_polished")
                            )
                            ollama_success = already_ollama_polished
                            if already_ollama_polished:
                                raw_result = VoiceTriggerExpander.restore_snippets(shielded_input, shielded_pairs)
                                logger.info(f"[OFFLINE POLISH] Using Stage-2 Ollama ({transcript.model}) result without duplicate call.")
                            else:
                                try:
                                    from app.intelligence.ollama_engine import OllamaEngine
                                    active_low_w = str(active_model or "").lower()
                                    wants_ollama = (
                                        any(t in str(transcript.model or "").lower() or t in active_low_w for t in ("ollama", "qwen", "gemma"))
                                        or not is_quick_grammar_mode
                                        or has_complex_mode
                                    )
                                    ollama_already_up = is_english_lang and OllamaEngine.is_available(timeout=0.10 if streaming_used else (0.25 if wants_ollama else 0.08))
                                    if is_english_lang and wants_ollama and not ollama_already_up and not streaming_used:
                                        ollama_already_up = OllamaEngine.ensure_daemon_running(timeout=1.5) and OllamaEngine.is_available(timeout=0.25, force_refresh=True)
                                    if ollama_already_up:
                                        pref_cand = self.config.get("ollama_model") or (
                                            "qwen3:1.7b" if "qwen" in active_low_w else ("gemma2:2b" if "gemma" in active_low_w else None)
                                        )
                                        if pref_cand and "qwen2.5" in str(pref_cand).lower():
                                            pref_cand = "qwen3:1.7b"
                                        active_ollama_model = OllamaEngine.get_preferred_model(pref_cand)
                                        vocab_terms_ol = self.transcription_engine._build_biasing_terms(max_terms=25) if hasattr(self.transcription_engine, "_build_biasing_terms") else []
                                        OllamaEngine.last_used_fallback = False
                                        if streaming_used and is_quick_grammar_mode and not has_complex_mode and cleanup_lvl != "heavy":
                                            # Allow up to 1.8s for local Ollama grammar polish so streaming offline dictations are actually polished
                                            _ol_holder = [None]
                                            _ol_done = threading.Event()
                                            def _run_bounded_ol():
                                                try:
                                                    _ol_holder[0] = OllamaEngine.polish_text(
                                                        shielded_input,
                                                        model_name=active_ollama_model,
                                                        timeout=1.8,
                                                        app_context=ctx_dict,
                                                        writing_style=writing_style,
                                                        is_code_context=is_code_ctx,
                                                        vocab_terms=vocab_terms_ol,
                                                        cleanup_level=cleanup_lvl,
                                                    )
                                                except Exception:
                                                    pass
                                                finally:
                                                    _ol_done.set()
                                            threading.Thread(target=_run_bounded_ol, daemon=True, name="FastStopOllamaPolish").start()
                                            if _ol_done.wait(timeout=1.8) and _ol_holder[0]:
                                                ok, qwen_text = _ol_holder[0]
                                            else:
                                                ok, qwen_text = False, ""
                                                logger.info("[FAST PATH] Streaming stop-time Ollama exceeded 1.8s budget; rescuing via AIPolishBrain.")
                                        else:
                                            ok, qwen_text = OllamaEngine.polish_text(
                                                shielded_input,
                                                model_name=active_ollama_model,
                                                timeout=6.0,
                                                app_context=ctx_dict,
                                                writing_style=writing_style,
                                                is_code_context=is_code_ctx,
                                                vocab_terms=vocab_terms_ol,
                                                cleanup_level=cleanup_lvl,
                                            )
                                        if ok and qwen_text:
                                            ol_fb = bool(getattr(OllamaEngine, "last_used_fallback", False))
                                            gate_ok = True
                                            gate_reason = ""
                                            if not ol_fb:
                                                from app.intelligence.post_processing import fidelity_gate
                                                gate_ok, _, gate_reason = fidelity_gate(
                                                    shielded_input,
                                                    qwen_text,
                                                    filler_normalized_baseline=True,
                                                    vocab_terms=vocab_terms_ol,
                                                )
                                            if gate_ok:
                                                raw_result = VoiceTriggerExpander.restore_snippets(qwen_text.strip(), shielded_pairs)
                                                ollama_success = True
                                                if ol_fb:
                                                    logger.info(f"[OFFLINE POLISH] Ollama ({active_ollama_model}) fell back ({OllamaEngine.last_error}); used AIPolishBrain.")
                                                else:
                                                    logger.info(f"[OFFLINE POLISH] Polished via local Ollama ({active_ollama_model}) in {OllamaEngine.last_latency_ms}ms.")
                                            else:
                                                logger.warning(f"[FIDELITY GATE] Local Ollama output rejected ({gate_reason}); rescuing via AIPolishBrain.")
                                except Exception as ollama_ex:
                                    logger.debug(f"Ollama offline polish check: {ollama_ex}")

                            if not ollama_success:
                                from app.intelligence.ai_polish_brain import AIPolishBrain
                                polished_local = AIPolishBrain.polish_speech(
                                    shielded_input,
                                    cleanup_level=cleanup_lvl,
                                    writing_style=auto_writing_style,
                                    language=primary_lang,
                                ) or shielded_input
                                raw_result = VoiceTriggerExpander.restore_snippets(polished_local, shielded_pairs)
                                logger.info("[OFFLINE POLISH] Polished via local on-device AIPolishBrain.")
                    except Exception as polish_err:
                        logger.warning(f"Tier-2 Polish fallback to local pipeline: {polish_err}")
                        try:
                            from app.intelligence.ai_polish_brain import AIPolishBrain
                            polished_local = AIPolishBrain.polish_speech(
                                shielded_input,
                                cleanup_level=cleanup_lvl,
                                writing_style=auto_writing_style,
                                language=primary_lang,
                            ) or shielded_input
                            raw_result = VoiceTriggerExpander.restore_snippets(polished_local, shielded_pairs)
                        except Exception:
                            raw_result = VoiceTriggerExpander.restore_snippets(shielded_input, shielded_pairs)

            stage_timings["tier2_polish_ms"] = round((time.perf_counter() - t_tier2_0) * 1000.0, 2)

            from app.transcription.universal_pipeline import UniversalPipeline

            pipeline = getattr(self, "_universal_pipeline_instance", None)
            if pipeline is None:
                pipeline = UniversalPipeline(self.config)
                self._universal_pipeline_instance = pipeline
            pipeline_timings: Dict[str, float] = {}

            is_vision_multimodal = bool(getattr(self, '_active_screen_b64', None)) and ("gemini" in str(getattr(transcript, "model", "") or active_model).lower())
            final_text = pipeline.process(

                raw_text=raw_result,

                mode=active_mode,

                language=primary_lang,

                snippets=self.config.get_snippets(),

                dictionary=self.config.get_dictionary(),

                cleanup_level="none" if is_vision_multimodal else cleanup_lvl,

                app_name=app_name,

                app_category=category,

                timing_out=pipeline_timings,

                auto_routed=False if is_vision_multimodal else is_auto_routed,

                writing_style=auto_writing_style,

            )

            total_ms = round((time.perf_counter() - t_worker_start) * 1000.0, 2)
            rtf = round((total_ms / 1000.0) / max(float(duration), 0.001), 4)
            stage_timings.update({
                "model": transcript.model,
                "mode": active_mode,
                "pipeline_stages_ms": pipeline_timings,
                "total_ms": total_ms,
                "rtf": rtf,
            })
            self._last_timing_metrics = stage_timings
            logger.info(
                f"[TIMING] request_id={request_id} model={transcript.model} dur={duration:.2f}s "
                f"asr_ms={stage_timings.get('asr_stage_ms', 0)} tier2_ms={stage_timings.get('tier2_polish_ms', 0)} "
                f"pipeline_ms={pipeline_timings.get('pipeline_total_ms', 0)} total_ms={total_ms} rtf={rtf}"
            )
            logger.info(f"[DIAGNOSTIC] Capture={duration:.2f}s, Raw='{pre_tier2_raw}', Final='{final_text}' (Model={transcript.model})")

            if final_text and cleanup_lvl != "none":
                try:
                    from app.transformation.gemini_transform_service import GeminiTransformService
                    prot_terms = [t.strip() for t in (vocab_str if ('vocab_str' in locals() and vocab_str) else "").split(",") if t.strip()]
                    t_meta = getattr(transcript, "metadata", None) or {}
                    self._last_uncertain_spans = GeminiTransformService.merge_asr_and_llm_uncertain_spans(
                        asr_metadata=t_meta,
                        raw_text=pre_tier2_raw,
                        cleaned_text=final_text,
                        llm_spans=getattr(self, "_last_uncertain_spans", None),
                        protected_terms=prot_terms,
                    )
                except Exception:
                    pass

            timed_out = getattr(self, "_timed_out_sessions", None)
            if isinstance(timed_out, set) and session_id in timed_out:
                timed_out.discard(session_id)
                logger.warning(f"[WATCHDOG GUARD] Dropping late result for timed-out session {session_id}.")
                return

            self._last_resolved_cleanup_level = "none" if is_vision_multimodal else cleanup_lvl
            self._last_resolved_writing_style = auto_writing_style
            self.signals.finished.emit(True, final_text, duration, active_mode, app_name, transcript.model, pre_tier2_raw)

        except Exception as e:

            logger.error(f"Error in speech processing worker: {e}", exc_info=True)

            self.signals.finished.emit(False, f"Error: {str(e)}", duration, "clean_dictation", "General", "gemini-2.5-flash", "")

    def _execute_voice_command(self, cmd, payload: str, app_context=None) -> Tuple[bool, str]:

        """
        Executes any of the 16 Profile Command Categories via the dedicated Gemini API Key
        service (strictly decoupled from whichever dictation model transcribed speech).
        Local formatting action commands (bullet point, numbered list) execute in 0ms with 0 LLM calls.
        """
        cmd_id = getattr(cmd, "id", "")
        if cmd_id == "action_bullet_point":
            clean_p = (payload or "").strip()
            return (True, f"• {clean_p}") if clean_p else (True, "• ")
        if cmd_id == "action_numbered_list":
            clean_p = (payload or "").strip()
            return (True, f"1. {clean_p}") if clean_p else (True, "1. ")
        if cmd_id == "action_undo":
            try:
                self.text_injector.send_keystroke_combination([0x11, 0x5A])  # Ctrl + Z
            except Exception:
                pass
            return True, ""
        if cmd_id == "action_select_all":
            try:
                self.text_injector.send_keystroke_combination([0x11, 0x41])  # Ctrl + A
            except Exception:
                pass
            return True, ""
        if cmd_id == "action_copy_all":
            try:
                self.text_injector.send_keystroke_combination([0x11, 0x43])  # Ctrl + C
            except Exception:
                pass
            return True, ""
        if cmd_id == "action_clear_all":
            try:
                self.text_injector.send_keystroke_combination([0x11, 0x41])  # Ctrl + A
                time.sleep(0.04)
                self.text_injector.send_keystroke_combination([0x2E])        # Delete
            except Exception:
                pass
            return True, ""

        ctx_dict = {"app_name": getattr(app_context, "app_name", "")} if app_context is not None else None
        service = getattr(self, "gemini_transform_service", None)
        if service is None:
            from app.transformation.gemini_transform_service import GeminiTransformService
            service = GeminiTransformService(config_manager=self.config)
            self.gemini_transform_service = service

        res = service.execute_command_category(cmd=cmd, payload=payload, app_context=ctx_dict)
        if res.success and res.text:
            return True, res.text
        return False, res.error_message or f"Command '{getattr(cmd, 'name', 'Command')}' failed."

    def retranscribe_last_recording(self):

        """Re-transcribes the most recent audio recording on demand."""

        target_path = getattr(self, "_last_saved_audio_path", "")

        if not target_path or not os.path.exists(target_path):

            orphaned = AudioRecorder.get_orphaned_recordings()

            if orphaned:

                target_path = str(orphaned[0])

                self._last_saved_audio_path = target_path

        if not target_path or not os.path.exists(target_path):

            if hasattr(self, "hud") and self.hud:

                self.hud.show_state(FloatingHUD.STATE_ERROR, "No Recording Found")

            return

        try:

            with open(target_path, "rb") as f:

                wav_bytes = f.read()

            from app.transcription.chunker import get_audio_info

            duration, _, _, _ = get_audio_info(wav_bytes)

            self._active_screen_b64 = None
            self._active_caret_context = None
            self.is_busy_processing = True

            self._busy_start_time = time.time()

            if hasattr(self, "hud") and self.hud:

                self.hud.show_state(FloatingHUD.STATE_PROCESSING, "Re-transcribing last audio...")

            if hasattr(self, "tray") and self.tray:

                self.tray.update_status("⚡ Re-transcribing...", state="processing")

            threading.Thread(

                target=self._process_speech_worker,

                args=(target_path, wav_bytes, duration),

                daemon=True

            ).start()

        except Exception as ex:

            logger.error(f"Failed to re-transcribe last recording: {ex}")

            if hasattr(self, "hud") and self.hud:

                self.hud.show_state(FloatingHUD.STATE_ERROR, "Re-transcribe Failed")

    def _on_transcription_finished(

        self,

        success: bool,

        text_or_error: str,

        duration: float,

        mode: str = "clean_dictation",

        app_name: str = "General",

        model_used: str = "gemini-2.5-flash",

        raw_spoken_text: str = ""

    ):

        """Back on main Qt UI thread."""

        self.is_busy_processing = False

        self._busy_start_time = 0.0

        self.hotkey_mgr.set_processing_state(False)

        self.hotkey_mgr.reset_keys()

        if self._is_cancelled:

            return

        # FIX 2: Guard rolling emitted check

        has_rolling = bool(

            hasattr(self.recorder, 'rolling_chunks_were_emitted') 

            and self.recorder.rolling_chunks_were_emitted()

        )

        disp_name = self.config.get("hotkey_display", "Ctrl + Space")

        # Handle clean silence (no words spoken)

        if success and not text_or_error:

            logger.info("No speech detected in audio.")

            self.hud.show_state(FloatingHUD.STATE_ERROR, "No Audio Detected 🎙️")

            self.tray.update_status(f"🟢 Ready ({disp_name})", state="ready")

            return

        if success and text_or_error:

            logger.info(f"Final Processed Text [{mode}]: {text_or_error[:100]}...")

            # 1. Zero-Loss Emergency File Backup:

            # Write immediately to last_transcription.txt so user speech can NEVER be lost

            try:

                rescue_path = APP_DIR / "last_transcription.txt"

                with open(rescue_path, "w", encoding="utf-8") as rf:

                    rf.write(f"=== Last Dictation ({time.strftime('%Y-%m-%d %H:%M:%S')}) ===\n")

                    rf.write(f"Target App: {app_name} | Mode: {mode} | Model: {model_used} | Duration: {duration:.1f}s\n\n")

                    rf.write(text_or_error)

            except Exception as res_err:

                logger.debug(f"Rescue file backup note: {res_err}")

            # 2. Persistent History Logging:

            # Maintain persistent log storing both the generated prompt and the raw transcription

            uncertain_spans = list(getattr(self, "_last_uncertain_spans", []) or [])
            self._last_uncertain_spans = []

            self.config.add_history_entry(

                text=text_or_error,

                duration_sec=duration,

                mode=mode,

                app_name=app_name,

                model=model_used,

                raw_text=raw_spoken_text or text_or_error,

                prompt=text_or_error if mode == "prompt_generation" else "",

                audio_path=getattr(self, "_last_saved_audio_path", ""),

                uncertain_spans=uncertain_spans,

            )

            if self.settings_dialog and self.settings_dialog.isVisible():

                self.settings_dialog.notify_history_changed()

                active_prof = self.config.get("active_profile", "coding")

                self.settings_dialog.sync_active_profile(active_prof)

            # Apply Caret Context formatting (leading space, quote capitalization harmony)
            caret_ctx = getattr(self, '_active_caret_context', None) if self.config.get("caret_context_enabled", True) else None
            if caret_ctx and text_or_error and isinstance(text_or_error, str):
                if caret_ctx.needs_leading_space and not text_or_error.startswith((' ', '\n', '\t', '.', ',', '!', '?', ';', ':')):
                    text_or_error = ' ' + text_or_error
                if not caret_ctx.should_capitalize and caret_ctx.is_within_quotes:
                    l_spaces = len(text_or_error) - len(text_or_error.lstrip())
                    actual_txt = text_or_error[l_spaces:]
                    if len(actual_txt) > 0 and not actual_txt.startswith(('http', 'https')) and not re.match(r"^I(\b|['’])", actual_txt):
                        text_or_error = text_or_error[:l_spaces] + actual_txt[0].lower() + actual_txt[1:]

            # Store for Instant Undo AI Edit (Shift + Alt + Z)
            self._last_raw_transcript = raw_spoken_text or text_or_error
            self._last_pasted_text = text_or_error

            # 3. AI Prompt Pasting, Voice Command Pasting & Normal Speech Clipboard Management:

            is_prompt_mode = (mode == "prompt_generation" and raw_spoken_text and raw_spoken_text.strip() != text_or_error.strip())

            is_command_mode = mode.startswith("Command:")

            is_offline_mode = "offline" in (model_used or "").lower()

            if self.config.get("auto_paste", True):

                if is_prompt_mode:

                    paste_ok = self.text_injector.paste_text(text_or_error, leave_in_clipboard=raw_spoken_text)

                    if paste_ok:

                        self.hud.show_state(FloatingHUD.STATE_PASTED, "AI Prompt Pasted! (Speech in Clipboard 📋)")

                    else:

                        pyperclip.copy(raw_spoken_text)

                        self.hud.show_state(FloatingHUD.STATE_COPIED, "Normal Speech Copied (Backup) 📋")

                elif is_command_mode:

                    paste_ok = self.text_injector.paste_text(text_or_error, leave_in_clipboard=raw_spoken_text if raw_spoken_text else None)

                    cmd_name = mode.replace("Command:", "").strip()

                    if paste_ok:

                        self.hud.show_state(FloatingHUD.STATE_PASTED, f"{cmd_name} Pasted! ✨")

                    else:

                        if raw_spoken_text:

                            pyperclip.copy(raw_spoken_text)

                        self.hud.show_state(FloatingHUD.STATE_COPIED, f"{cmd_name} Copied! 📋")

                elif is_offline_mode:

                    paste_ok = self.text_injector.paste_text(
                        text_or_error,
                        writing_style=getattr(self, "_last_resolved_writing_style", None),
                        cleanup_level=getattr(self, "_last_resolved_cleanup_level", None),
                    )

                    if paste_ok:

                        self.hud.show_state(FloatingHUD.STATE_OFFLINE, "Offline Dictation Pasted! 🎙️")

                        # Start Auto-Learning Dictionary post-paste listener
                        if self.config.get("auto_learn_enabled", True):
                            try:
                                from app.vocabulary.auto_learner import AutoLearner
                                pasted_for_monitor = getattr(self.text_injector, "_last_injected_text", None) or text_or_error
                                def _on_offline_learned(target, replacement):
                                    if hasattr(self, 'hud') and self.hud:
                                        self.hud.show_state(FloatingHUD.STATE_OFFLINE, f"Learned: '{replacement}' 💡")
                                    try:
                                        self.signals.dictionary_learned.emit(target, replacement)
                                    except Exception:
                                        pass
                                AutoLearner.start_post_paste_monitor(
                                    pasted_for_monitor,
                                    config_manager=self.config,
                                    on_learned_callback=_on_offline_learned,
                                    timeout_seconds=20.0,
                                    app_name=app_name,
                                    app_category=getattr(self, "_last_app_category", "general"),
                                )
                            except Exception as al_err:
                                logger.debug(f"Offline auto-learner monitor note: {al_err}")

                    else:

                        self.hud.show_state(FloatingHUD.STATE_COPIED, "Copied (Offline Mode) 📋")

                else:

                    paste_ok = self.text_injector.paste_text(
                        text_or_error,
                        writing_style=getattr(self, "_last_resolved_writing_style", None),
                        cleanup_level=getattr(self, "_last_resolved_cleanup_level", None),
                    )

                    if paste_ok:

                        self.hud.show_state(FloatingHUD.STATE_PASTED, "Pasted!")

                        # Start Auto-Learning Dictionary post-paste listener
                        if self.config.get("auto_learn_enabled", True):
                            try:
                                from app.vocabulary.auto_learner import AutoLearner
                                pasted_for_monitor = getattr(self.text_injector, "_last_injected_text", None) or text_or_error
                                def _on_learned(target, replacement):
                                    if hasattr(self, 'hud') and self.hud:
                                        self.hud.show_state(FloatingHUD.STATE_PASTED, f"Learned: '{replacement}' 💡")
                                    try:
                                        self.signals.dictionary_learned.emit(target, replacement)
                                    except Exception:
                                        pass
                                AutoLearner.start_post_paste_monitor(
                                    pasted_for_monitor,
                                    config_manager=self.config,
                                    on_learned_callback=_on_learned,
                                    timeout_seconds=20.0,
                                    app_name=app_name,
                                    app_category=getattr(self, "_last_app_category", "general"),
                                )
                            except Exception as al_err:
                                logger.debug(f"Auto-learner monitor note: {al_err}")

                    else:

                        self.hud.show_state(FloatingHUD.STATE_COPIED, "Copied to Clipboard!")

            else:

                if is_prompt_mode:

                    try:

                        pyperclip.copy(text_or_error)

                        time.sleep(0.08)

                        pyperclip.copy(raw_spoken_text)

                    except Exception:

                        pyperclip.copy(raw_spoken_text)

                    self.hud.show_state(FloatingHUD.STATE_COPIED, "Normal Speech Copied (Backup) 📋")

                elif is_command_mode:

                    cmd_name = mode.replace("Command:", "").strip()

                    pyperclip.copy(text_or_error)

                    self.hud.show_state(FloatingHUD.STATE_COPIED, f"{cmd_name} Copied! 📋")

                elif is_offline_mode:

                    pyperclip.copy(text_or_error)

                    self.hud.show_state(FloatingHUD.STATE_OFFLINE, "Offline Speech Copied! 🎙️")

                else:

                    pyperclip.copy(text_or_error)

                    self.hud.show_state(FloatingHUD.STATE_COPIED, "Copied to Clipboard!")

            auth_err = getattr(self, "_last_auth_error", "") or ""
            self._last_auth_error = ""
            if auth_err:
                self.hud.show_state(FloatingHUD.STATE_ERROR, "Invalid API key — Used Offline")
                self.tray.update_status("⚠️ Invalid API key — Used Offline", state="ready")
                self._notify_invalid_api_key("Cloud", auth_err)
            else:
                if uncertain_spans:
                    try:
                        from app.transcription.universal_pipeline import get_phonetic_suggestions
                        cat_scope = "code" if str(getattr(self, "_last_app_category", "general")).lower() in ("developer", "code", "terminal", "ide") else "global"
                        sugg_map = get_phonetic_suggestions(uncertain_spans, app_scope=cat_scope)
                    except Exception:
                        sugg_map = {}
                    if hasattr(self.hud, "set_uncertain_review"):
                        self.hud.set_uncertain_review(uncertain_spans, full_text=text_or_error, suggestions=sugg_map)
                    if self.config.get("auto_paste", True):
                        self.hud.show_state(FloatingHUD.STATE_PASTED, f"Pasted! Fix: {uncertain_spans[0]}")
                    else:
                        self.hud.show_state(FloatingHUD.STATE_COPIED, f"Copied! Fix: {uncertain_spans[0]}")
                self.tray.update_status(f"🟢 Ready ({disp_name})", state="ready")

        else:

            logger.warning(f"Transcription failed: {text_or_error}")

            auth_err = getattr(self, "_last_auth_error", "") or ""
            self._last_auth_error = ""
            if auth_err or _is_invalid_key_message(text_or_error):
                self.hud.show_state(FloatingHUD.STATE_ERROR, "Invalid API key — Check Settings")
                self.tray.update_status("⚠️ Invalid API key", state="ready")
                self._notify_invalid_api_key("API", auth_err or text_or_error)
            else:
                self.hud.show_state(FloatingHUD.STATE_ERROR, text_or_error[:35])
                self.tray.update_status("⚠️ Transcription Failed", state="ready")

    def _on_hud_mic_clicked(self):
        threading.Thread(target=self.on_start_speech, daemon=True, name="HUDStartSpeech").start()

    def _on_hud_cancel_clicked(self):
        threading.Thread(target=self.on_cancel_speech, daemon=True, name="HUDCancelSpeech").start()

    def _on_hud_send_clicked(self):
        threading.Thread(target=self.on_stop_speech, daemon=True, name="HUDStopSpeech").start()

    def _trigger_standby_watchdog_async(self):
        lock = getattr(self, "_standby_watchdog_lock", None)
        if lock is not None:
            with lock:
                if getattr(self, "_standby_watchdog_in_flight", False):
                    return
                self._standby_watchdog_in_flight = True

        def _worker():
            try:
                if hasattr(self, "recorder") and self.recorder and not self.recorder.is_recording:
                    self.recorder.refresh_standby_if_needed()
            except Exception as e:
                logger.debug(f"Standby watchdog worker note: {e}")
            finally:
                if lock is not None:
                    with lock:
                        self._standby_watchdog_in_flight = False

        threading.Thread(target=_worker, daemon=True, name="AudioStandbyWatchdog").start()

    def _on_watchdog_tick(self):

        """Monitors system sleep/resume, keyboard listener health, and recording safety limit."""

        try:

            now = time.time()

            # 1. Detect if laptop was suspended/asleep or clock jumped (interval exceeds 12s)

            if hasattr(self, '_last_watchdog_time') and (now - self._last_watchdog_time > 12.0):

                logger.info("System resumed from sleep or standby. Reinitializing keyboard listener and warming up sockets...")

                if hasattr(self.hotkey_mgr, "restart_async"):
                    self.hotkey_mgr.restart_async()
                else:
                    threading.Thread(target=self.hotkey_mgr.restart, daemon=True, name="HotkeyWakeRestart").start()

                self.hotkey_mgr.reset_keys()

                if hasattr(self, 'gemini') and self.gemini:

                    self.gemini.warm_connection()

                if hasattr(self, 'recorder') and self.recorder:

                    threading.Thread(target=self.recorder.warmup_audio, daemon=True, name="AudioWarmupWake").start()

            else:

                self.hotkey_mgr.check_health()
                if hasattr(self, 'recorder') and self.recorder and not self.recorder.is_recording:
                    self._trigger_standby_watchdog_async()

            self._last_watchdog_time = now

            # Watchdog Processing Recovery: If speech processing is stuck for > 20s, release UI lock

            if self.is_busy_processing:

                b_dur = time.time() - getattr(self, '_busy_start_time', 0.0) if getattr(self, '_busy_start_time', 0.0) > 0 else 999.0

                if b_dur > 20.0:

                    logger.warning(f"Watchdog: speech processing stuck for {b_dur:.1f}s. Resetting state.")

                    stale_sid = getattr(self, "_active_session_id", None)
                    timed_out = getattr(self, "_timed_out_sessions", None)
                    if stale_sid and isinstance(timed_out, set):
                        timed_out.add(stale_sid)

                    self.is_busy_processing = False

                    self._busy_start_time = 0.0

                    self.hotkey_mgr.set_processing_state(False)

                    self.hotkey_mgr.reset_keys()

                    if hasattr(self, 'hud') and self.hud:

                        self.hud.show_state(FloatingHUD.STATE_ERROR, "Timed Out — Retry")

                    self.tray.update_status("Ready", state="ready")

            # 2. Maximum recording duration safety net (10 minutes cap for memory & acoustic window stability)

            max_recording_limit = float(self.config.get("max_recording_seconds", 600.0))

            if hasattr(self, 'recorder') and self.recorder and self.recorder.is_recording:

                elapsed = time.time() - self.recorder.start_time

                if elapsed > max_recording_limit:

                    logger.warning(f"Recording reached maximum safety limit ({elapsed:.1f}s / {max_recording_limit:.0f}s). Auto-stopping.")

                    self.on_stop_speech()

            # Codebase mtime auto-reload intentionally removed: OneDrive background synchronization

            # touches file timestamps overnight, which previously triggered false-positive restarts.

        except Exception as e:

            logger.debug(f"Watchdog tick note: {e}")

    def _on_ipc_connection(self):

        """Called when another instance launches and pings this running instance."""

        try:

            client = self.server.nextPendingConnection()

            if client:

                if client.bytesAvailable() > 0 or client.waitForReadyRead(800):

                    data = client.readAll().data().decode("utf-8", errors="ignore")

                    if "RESTART" in data:

                        logger.info("IPC: Received RESTART request. Restarting application instance...")

                        try:

                            client.write(b"OK\n")

                            client.flush()

                        except Exception:

                            pass

                        client.disconnectFromServer()

                        self.restart_app()

                        return

                    elif "SHOW" in data:

                        logger.info("IPC: Received SHOW request from another instance. Forcing dashboard to front.")

                        self.open_settings()

                        if hasattr(self, 'hud') and self.hud:

                            self.hud.show_state(FloatingHUD.STATE_READY, "Gemini Flow — Voice AI Ready 🎙️")

                        try:
                            QApplication.processEvents()
                        except Exception:
                            pass

                        try:

                            client.write(b"OK\n")

                            client.flush()

                        except Exception:

                            pass

                    elif "PING" in data:

                        try:
                            client.write(b"OK\n")
                            client.flush()
                        except Exception:
                            pass

                client.disconnectFromServer()

        except Exception as e:

            logger.error(f"Error handling IPC connection: {e}")

    def open_settings(self):

        if not self.settings_dialog:

            self.settings_dialog = SettingsDialog(self.config, self.gemini, self.text_injector, main_app=self)

            self.settings_dialog.settings_applied.connect(self._on_settings_applied)

            self.settings_dialog.finished.connect(self._on_settings_closed)

        else:

            self.settings_dialog._load_values()

        if not self.config.get_api_key():

            self.settings_dialog.tabs.setCurrentIndex(0)

            self.settings_dialog.api_key_input.setFocus()

            self.settings_dialog.api_key_input.selectAll()

        force_window_to_foreground(self.settings_dialog)

    def _on_settings_applied(self):

        """Called live when user clicks 'Save & Apply Changes' without closing dialog."""

        hotkey = self.config.get("hotkey", "<ctrl>+<space>")

        mode = self.config.get("hotkey_mode", "toggle")

        prompt_hk = self.config.get_prompt_hotkey()

        trans_hk = self.config.get_transform_hotkey()

        recover_hk = self.config.get_recover_hotkey()

        disp_name = self.config.get("hotkey_display", "Ctrl + Space")

        self.hotkey_mgr.update_config(hotkey, mode, prompt_hk, trans_hk, recover_hk)

        api_key = self.config.get_api_key()

        groq_key = self.config.get("groq_api_key", "")
        if groq_key:
            os.environ["GROQ_API_KEY"] = groq_key

        self.gemini.set_api_key(api_key)

        self.transcription_engine.set_api_key(api_key)

        if hasattr(self, "gemini_transform_service") and self.gemini_transform_service:

            self.gemini_transform_service.set_api_key(api_key)

        if hasattr(self, 'recorder') and self.recorder:

            self.recorder.set_device(self.config.get('input_device_index'))
            self.recorder.enable_dsp = bool(self.config.get("dsp_fan_filter_enabled", False))
            self.recorder.enable_noise_gate = bool(self.config.get("dsp_noise_gate_enabled", False))
            self.recorder.noise_gate_threshold_db = float(self.config.get("dsp_noise_gate_threshold_db", -42.0))
            wm_active = bool(self.config.get("whisper_mode", False) or self.config.get("whisper_mode_enabled", False))
            self.recorder.whisper_mode = wm_active
            if getattr(self.recorder, "_noise_suppressor", None) is not None:
                self.recorder._noise_suppressor.whisper_mode = wm_active
            self.recorder.enable_denoise = bool(self.config.get("noise_suppression_enabled", True))

        active_model = self.config.get("model_name") or self.config.get("model_mode", "auto")

        self.gemini.set_model(active_model)

        self.tray.update_status(f"🟢 Ready ({disp_name})", state="ready")

        if hasattr(self, "_notified_invalid_keys"):
            self._notified_invalid_keys.clear()

    def _on_api_key_invalid(self, provider: str, err_msg: str):
        """Main-thread handler for invalid API key notifications."""
        if hasattr(self, "hud") and self.hud:
            self.hud.show_state(FloatingHUD.STATE_ERROR, f"Invalid {provider} API key")
        if hasattr(self, "tray") and self.tray:
            self.tray.update_status(f"⚠️ Invalid {provider} API key", state="ready")
        self._notify_invalid_api_key(provider, err_msg)

    def _notify_invalid_api_key(self, provider: str, err_msg: str):
        """Displays a non-spammy system tray notification when an API key is invalid."""
        notified = getattr(self, "_notified_invalid_keys", None)
        if notified is None:
            notified = set()
            self._notified_invalid_keys = notified
        dedup_key = f"{provider}:{err_msg}"
        if dedup_key in notified:
            return
        notified.add(dedup_key)
        try:
            if hasattr(self, "tray") and self.tray:
                from PyQt6.QtWidgets import QSystemTrayIcon
                self.tray.showMessage(
                    "Invalid API Key",
                    f"{err_msg} Open Settings to update your key.",
                    QSystemTrayIcon.MessageIcon.Warning,
                    5000,
                )
        except Exception:
            pass

    def open_history(self):

        self.open_settings()

        if self.settings_dialog:

            for i in range(self.settings_dialog.tabs.count()):

                if "history" in self.settings_dialog.tabs.tabText(i).lower():

                    self.settings_dialog.tabs.setCurrentIndex(i)

                    break

    def open_cost_dashboard(self):

        self.open_settings()

        if self.settings_dialog:

            for i in range(self.settings_dialog.tabs.count()):

                if "cost" in self.settings_dialog.tabs.tabText(i).lower():

                    self.settings_dialog.tabs.setCurrentIndex(i)

                    break

    def _on_settings_closed(self, result):

        # Keep settings_dialog instance cached in memory so reopening is instant (<10ms)

        # Reload hotkey settings in listener

        hotkey = self.config.get("hotkey", "<ctrl>+<space>")

        mode = self.config.get("hotkey_mode", "toggle")

        prompt_hk = self.config.get_prompt_hotkey()

        trans_hk = self.config.get_transform_hotkey()

        recover_hk = self.config.get_recover_hotkey()

        disp_name = self.config.get("hotkey_display", "Ctrl + Space")

        self.hotkey_mgr.update_config(hotkey, mode, prompt_hk, trans_hk, recover_hk)

        api_key = self.config.get_api_key()

        groq_key = self.config.get("groq_api_key", "")
        if groq_key:
            os.environ["GROQ_API_KEY"] = groq_key

        self.gemini.set_api_key(api_key)

        self.transcription_engine.set_api_key(api_key)

        if hasattr(self, "gemini_transform_service") and self.gemini_transform_service:

            self.gemini_transform_service.set_api_key(api_key)

        if hasattr(self, 'recorder') and self.recorder:

            self.recorder.set_device(self.config.get('input_device_index'))
            self.recorder.enable_dsp = bool(self.config.get("dsp_fan_filter_enabled", False))
            self.recorder.enable_noise_gate = bool(self.config.get("dsp_noise_gate_enabled", False))
            self.recorder.noise_gate_threshold_db = float(self.config.get("dsp_noise_gate_threshold_db", -42.0))
            wm_active = bool(self.config.get("whisper_mode", False) or self.config.get("whisper_mode_enabled", False))
            self.recorder.whisper_mode = wm_active
            if getattr(self.recorder, "_noise_suppressor", None) is not None:
                self.recorder._noise_suppressor.whisper_mode = wm_active
            self.recorder.enable_denoise = bool(self.config.get("noise_suppression_enabled", True))

        active_model = self.config.get("model_name") or self.config.get("model_mode", "auto")

        self.gemini.set_model(active_model)

        self.tray.update_status(f"🟢 Ready ({disp_name})", state="ready")

        if hasattr(self, "_notified_invalid_keys"):
            self._notified_invalid_keys.clear()

    def quit_app(self):

        logger.info("Quitting Gemini Flow...")

        try:

            self.hotkey_mgr.stop()

        except Exception:

            pass

        if getattr(self, 'settings_dialog', None) and hasattr(self.settings_dialog, '_stop_mic_test'):

            try:

                self.settings_dialog._stop_mic_test()

            except Exception:

                pass

        if self.recorder.is_recording:

            try:

                self.recorder.stop_recording()

            except Exception:

                pass

        if hasattr(self.recorder, "close_standby_stream"):

            try:

                self.recorder.close_standby_stream()

            except Exception:

                pass

        try:

            if hasattr(self, 'server') and self.server:

                self.server.close()

                self.server.deleteLater()

            QLocalServer.removeServer(IPC_PIPE_NAME)

        except Exception:

            pass

        release_app_mutex()

        remove_pid_file()

        QApplication.processEvents()

        self.app.quit()

    def restart_app(self):

        """Cleanly releases all resources and launches a fresh Gemini Flow instance without requiring PC reboot."""

        logger.info("Restarting Gemini Flow cleanly...")

        if getattr(self, 'settings_dialog', None) and hasattr(self.settings_dialog, '_stop_mic_test'):

            try:

                self.settings_dialog._stop_mic_test()

            except Exception:

                pass

        try:

            self.hotkey_mgr.stop()

        except Exception:

            pass

        if getattr(self, 'settings_dialog', None) and hasattr(self.settings_dialog, '_stop_mic_test'):

            try:

                self.settings_dialog._stop_mic_test()

            except Exception:

                pass

        if self.recorder.is_recording:

            try:

                self.recorder.stop_recording()

            except Exception:

                pass

        if hasattr(self.recorder, "close_standby_stream"):

            try:

                self.recorder.close_standby_stream()

            except Exception:

                pass

        release_app_mutex()

        remove_pid_file()

        try:

            self.server.close()

            QLocalServer.removeServer(IPC_PIPE_NAME)

        except Exception:

            pass

        import subprocess

        python_exe = sys.executable

        pythonw_cand = Path(python_exe).parent / "pythonw.exe"

        if pythonw_cand.exists():

            python_exe = str(pythonw_cand)

        launcher = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main_standalone.py")

        DETACHED_PROCESS = 0x00000008

        CREATE_NO_WINDOW = 0x08000000

        flags = DETACHED_PROCESS | CREATE_NO_WINDOW

        try:
            subprocess.Popen(
                [python_exe, launcher, "--force-restart", "--replace-pid", str(os.getpid())],
                creationflags=flags,
                close_fds=True,
            )
        except Exception as e:
            logger.error(f"Failed to spawn detached process: {e}")
            subprocess.Popen([python_exe, launcher, "--force-restart", "--replace-pid", str(os.getpid())])

        self.app.quit()
        try:
            QApplication.processEvents()
        except Exception:
            pass
        os._exit(0)

    def run(self, show_window: bool = True):

        # Write active process ID

        write_pid_file()

        # Start global hotkeys

        self.hotkey_mgr.start()

        self.tray.show()

        hotkey_name = self.config.get("hotkey_display", "Ctrl + Space")

        self.tray.showMessage(

            "Gemini Flow is Active 🎙️",

            f"Press {hotkey_name} to dictate, or Ctrl + Shift + P to turn thoughts into AI Prompts!",

            SystemTrayManager.MessageIcon.Information,

            3500

        )

        # Show Dashboard window on launch (or automatically if API key is not yet configured)

        api_key = self.config.get_api_key()

        if not api_key:

            logger.info("No Gemini API key configured. Bringing settings dialog to front for setup...")

            self.open_settings()

            if self.settings_dialog:

                self.settings_dialog.tabs.setCurrentIndex(0)

                self.settings_dialog.api_key_input.setFocus()

        elif show_window:

            self.open_settings()

        try:

            ret = self.app.exec()

            logger.info(f"QApplication.exec() exited with code: {ret}")

            return ret

        except Exception as e:

            logger.critical(f"Exception during app.exec(): {e}", exc_info=True)

            raise

        finally:

            logger.info("run() finally block executing: cleaning up PID file and mutex.")

            remove_pid_file()

            release_app_mutex()

def start_app(show_window: bool = True):

    global _FAULT_LOG_HANDLE

    _configure_main_win32_ctypes()

    try:
        fault_path = APP_DIR / "gemini_flow_fault.log"
        _FAULT_LOG_HANDLE = open(fault_path, "a", encoding="utf-8")
        faulthandler.enable(file=_FAULT_LOG_HANDLE, all_threads=True)
    except Exception:
        pass

    from PyQt6.QtWidgets import QApplication

    args = sys.argv[1:]

    is_force_restart = any(f in args for f in ("--force-restart", "-f"))

    if "--restart" in args and not is_force_restart:

        logger.info("Restart requested via CLI. Notifying running instance to restart...")

        if notify_running_instance(command="RESTART"):

            print("Running Gemini Flow instance notified to reload.")

            os._exit(0)

        else:

            is_force_restart = True

    if is_force_restart:
        replace_pid = None
        if "--replace-pid" in args:
            try:
                rp_idx = args.index("--replace-pid")
                if rp_idx + 1 < len(args):
                    replace_pid = int(args[rp_idx + 1])
            except Exception:
                replace_pid = None

        if replace_pid and replace_pid != os.getpid():
            logger.info(f"Fast restart: terminating previous instance PID {replace_pid}...")
            try:
                import ctypes
                PROCESS_TERMINATE = 0x0001
                h = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, replace_pid)
                if h:
                    ctypes.windll.kernel32.TerminateProcess(h, 0)
                    ctypes.windll.kernel32.CloseHandle(h)
            except Exception:
                pass
            release_app_mutex()
            remove_pid_file()
            time.sleep(0.03)
        else:
            logger.info("Restart requested via CLI. Forcefully terminating old instances and starting fresh...")
            terminate_other_gemini_flow_instances()
            release_app_mutex()
            time.sleep(0.15)

    elif "--set-api-key" in args:

        idx = args.index("--set-api-key")

        if idx + 1 < len(args):

            new_key = args[idx + 1]

            from .config import ConfigManager, sanitize_api_key

            cfg = ConfigManager()

            cfg.set_api_key(new_key)

            cleaned_preview = sanitize_api_key(new_key)[:10] + "..." if len(new_key) > 10 else "***"

            logger.info(f"Gemini API key configured via CLI: {cleaned_preview}")

            print(f"Gemini API key configured successfully: {cleaned_preview}")

            if notify_running_instance(command="RESTART"):

                print("Running Gemini Flow instance notified to reload.")

            sys.exit(0)

    if "--startup" in args or "-s" in args or "--hidden" in args:

        show_window = False

    # Set Windows AppUserModelID BEFORE QApplication is created so Windows taskbar binds the custom icon
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('GeminiFlow.VoiceAI.Assistant.1.0')
    except Exception:
        pass

    init_app = QApplication.instance() or QApplication(sys.argv)
    try:
        init_icon = build_app_icon()
        if not init_icon.isNull():
            init_app.setWindowIcon(init_icon)
    except Exception:
        pass

    # 1. Enforce atomic single-instance via Named Mutex + live IPC check + Auto Recovery

    is_primary = False

    for attempt in range(4):

        is_primary = acquire_app_mutex()

        if is_primary:

            break

        if is_force_restart:

            terminate_other_gemini_flow_instances()

            release_app_mutex()

            time.sleep(0.3)

            continue

        # Check if an existing primary instance is actually responsive

        notified = notify_running_instance("SHOW" if show_window else "PING")

        if notified:

            logger.info(f"Gemini Flow is already running and acknowledged {'SHOW' if show_window else 'PING'} over IPC.")

            if show_window:

                for _ in range(25):

                    if is_dashboard_window_visible():

                        break

                    time.sleep(0.1)

            os._exit(0)

        else:

            # Check if the process holding the PID is actually still running in Windows

            is_old_alive = False

            if PID_FILE.exists():

                try:

                    with open(PID_FILE, "r", encoding="utf-8") as f:

                        old_pid = int(f.read().strip().split(":")[0])

                    import ctypes

                    # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

                    h_proc = ctypes.windll.kernel32.OpenProcess(0x1000, False, old_pid)

                    if h_proc:

                        ctypes.windll.kernel32.CloseHandle(h_proc)

                        is_old_alive = True

                except Exception:

                    pass

            if is_old_alive and not is_force_restart and attempt < 1:

                # Primary process is starting up; give it one brief retry before treating unresponsive IPC as hung

                time.sleep(0.5)

                continue

            if attempt < 1 and not is_force_restart:

                time.sleep(0.4)

                continue

            logger.warning(f"Named Mutex held by unresponsive instance (attempt {attempt+1}/4). Purging zombie processes...")

            terminate_other_gemini_flow_instances()

            release_app_mutex()

            try:

                QLocalServer.removeServer(IPC_PIPE_NAME)

            except Exception:

                pass

            time.sleep(0.4)

            continue

    if not is_primary:

        logger.warning("Could not acquire mutex via standard attempts. Performing final cleanup and starting fresh...")

        terminate_other_gemini_flow_instances()

        release_app_mutex()

        time.sleep(0.3)

        acquire_app_mutex()

    app = GeminiFlowApp()

    sys.exit(app.run(show_window=show_window))

if __name__ == "__main__":

    start_app()

