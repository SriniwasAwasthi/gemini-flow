"""
Intelligent Audio Input Device Detector for Gemini Flow.

Automatically inspects Windows Core Audio (MMDeviceAPI), Windows Registry
MMDevices capture endpoints, Bluetooth Class-of-Device metadata, USB PnP
descriptors, and PortAudio host APIs to:
1. Eliminate duplicate driver entries (MME/DirectSound/WASAPI) and non-mic clutter
   (Stereo Mix, PC Speaker, Microsoft Sound Mapper, Internal AUX Jack, etc.).
2. Accurately identify Connection Type (Wireless, Wired, Built-in, None).
3. Accurately identify Device Category:
   - Wireless: Earbuds vs Headphones (vs Wireless Headset/Mic)
   - Wired: USB-C (C-Pin), 3.5mm Audio Jack (TRRS/Pin), USB-A Audio, 6.35mm / XLR Studio
4. Accurately report Connection Status (Wireless Connected, Wired Connected,
   No External Device Connected / Built-in Mic Active, or No Microphone Connected).
5. Dynamically select the optimal active microphone without manual user configuration.
"""
import logging
import re
import sys
import threading
import time
import weakref
from dataclasses import dataclass, asdict
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("GeminiFlow.DeviceDetector")

try:
    import sounddevice as sd
except ImportError:
    sd = None

_PA_REFRESH_LOCK = threading.RLock()
_LAST_PA_REFRESH_TS = time.monotonic()
_LAST_MMDEV_SIGNATURE: Optional[Tuple[Tuple[str, int], ...]] = None
_ACTIVE_STREAM_COUNT = 0
_STANDBY_RELEASERS: List[Any] = []
_WIN32_TYPES_CONFIGURED = False


class _PortAudioOpGuard:
    """Re-entrant guard serializing PortAudio C library calls with device resets."""

    def __enter__(self):
        _PA_REFRESH_LOCK.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        _PA_REFRESH_LOCK.release()
        return False


def portaudio_op_guard() -> _PortAudioOpGuard:
    """Returns a re-entrant context manager protecting sounddevice/PortAudio C calls."""
    return _PortAudioOpGuard()


def _configure_win32_ctypes_signatures() -> None:
    """Configures explicit 64-bit Win32 ctypes argtypes/restype to avoid handle truncation."""
    global _WIN32_TYPES_CONFIGURED
    if _WIN32_TYPES_CONFIGURED or sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.windll.advapi32
        advapi32.RegNotifyChangeKeyValue.argtypes = [
            wintypes.HKEY,
            wintypes.BOOL,
            wintypes.DWORD,
            wintypes.HANDLE,
            wintypes.BOOL,
        ]
        advapi32.RegNotifyChangeKeyValue.restype = wintypes.LONG

        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None

        _WIN32_TYPES_CONFIGURED = True
    except Exception:
        pass
_USB_DESC_CACHE: Dict[str, str] = {}
_USB_DESC_CACHE_TS = 0.0
_USB_DESC_CACHE_TTL_SEC = 60.0
_ENV_CACHE_LOCK = threading.Lock()
_ENV_CACHE_KEY: Optional[Tuple[Any, ...]] = None
_ENV_CACHE_VALUE: Optional[Dict[str, Any]] = None
_TOPOLOGY_LISTENERS: List[Any] = []
_TOPOLOGY_MONITOR_STARTED = False


def register_topology_change_callback(cb: Callable[[], None]) -> None:
    """Registers a weakref/callable listener invoked immediately when Windows audio capture hardware changes."""
    if cb is None:
        return
    try:
        ref = weakref.WeakMethod(cb) if hasattr(cb, "__self__") and cb.__self__ is not None else cb
    except Exception:
        ref = cb
    with _PA_REFRESH_LOCK:
        if ref not in _TOPOLOGY_LISTENERS:
            _TOPOLOGY_LISTENERS.append(ref)
    start_audio_topology_monitor()


def start_audio_topology_monitor() -> None:
    """Starts a zero-polling Win32 registry notification watcher for instant wired/wireless plug/unplug events."""
    global _TOPOLOGY_MONITOR_STARTED
    if sys.platform != "win32":
        return
    with _PA_REFRESH_LOCK:
        if _TOPOLOGY_MONITOR_STARTED:
            return
        _TOPOLOGY_MONITOR_STARTED = True

    def _watch_mmdevices():
        global _ENV_CACHE_KEY, _ENV_CACHE_VALUE
        import ctypes
        import winreg
        advapi32 = ctypes.windll.advapi32
        REG_NOTIFY_CHANGE_NAME = 0x00000001
        REG_NOTIFY_CHANGE_LAST_SET = 0x00000004
        base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
        last_sig = get_capture_topology_signature()
        while True:
            try:
                _configure_win32_ctypes_signatures()
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base, 0, winreg.KEY_NOTIFY) as key:
                    advapi32.RegNotifyChangeKeyValue(
                        ctypes.c_void_p(int(key.handle)),
                        True,
                        REG_NOTIFY_CHANGE_NAME | REG_NOTIFY_CHANGE_LAST_SET,
                        None,
                        False,
                    )
                time.sleep(0.15)  # Debounce rapid USB/Bluetooth multi-endpoint churn
                curr_sig = get_capture_topology_signature()
                if curr_sig != last_sig:
                    last_sig = curr_sig
                    with _ENV_CACHE_LOCK:
                        _ENV_CACHE_KEY = None
                        _ENV_CACHE_VALUE = None
                    with _PA_REFRESH_LOCK:
                        listeners = list(_TOPOLOGY_LISTENERS)
                    alive = []
                    for item in listeners:
                        target = item() if isinstance(item, weakref.ref) else item
                        if target is None:
                            continue
                        alive.append(item)
                        try:
                            target()
                        except Exception as cb_err:
                            logger.debug(f"Topology listener note: {cb_err}")
                    with _PA_REFRESH_LOCK:
                        _TOPOLOGY_LISTENERS[:] = alive
            except Exception as err:
                logger.debug(f"MMDevices topology monitor note: {err}")
                time.sleep(2.0)

    threading.Thread(target=_watch_mmdevices, daemon=True, name="WinAudioTopologyWatch").start()


def register_standby_releaser(cb: Callable[[], None]) -> None:
    """Registers a callback (via weakref when bound method) to release idle standby streams before sd._terminate()."""
    if cb is None:
        return
    try:
        ref = weakref.WeakMethod(cb) if hasattr(cb, "__self__") and cb.__self__ is not None else cb
    except Exception:
        ref = cb
    with _PA_REFRESH_LOCK:
        # Prune dead weakrefs and avoid duplicates
        alive = []
        already = False
        for item in _STANDBY_RELEASERS:
            target = item() if isinstance(item, weakref.ref) else item
            if target is None:
                continue
            if target == cb:
                already = True
            alive.append(item)
        if not already:
            alive.append(ref)
        _STANDBY_RELEASERS[:] = alive


def _release_idle_standby_streams_locked() -> None:
    """Closes any idle standby PortAudio streams before sd._terminate()."""
    alive = []
    for item in list(_STANDBY_RELEASERS):
        target = item() if isinstance(item, weakref.ref) else item
        if target is None:
            continue
        alive.append(item)
        try:
            target()
        except Exception as e:
            logger.debug(f"Standby stream release note: {e}")
    _STANDBY_RELEASERS[:] = alive


def get_capture_topology_signature() -> Tuple[Tuple[str, int], ...]:
    """
    Ultra-fast (<5ms) Windows MMDevices registry fingerprint of active/unplugged capture endpoints.
    Used to skip expensive PortAudio terminate/reinitialize cycles when no hardware was plugged/unplugged.
    """
    if sys.platform != "win32":
        return ()
    entries: List[Tuple[str, int]] = []
    try:
        import winreg
        base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            idx = 0
            while True:
                try:
                    guid = winreg.EnumKey(root, idx)
                    idx += 1
                    try:
                        with winreg.OpenKey(root, guid) as ep_key:
                            raw_state, _ = winreg.QueryValueEx(ep_key, "DeviceState")
                            state = int(raw_state) & 0xF
                            if state in (DEVICE_STATE_ACTIVE, DEVICE_STATE_UNPLUGGED):
                                entries.append((guid.lower(), state))
                    except OSError:
                        continue
                except OSError:
                    break
    except Exception as e:
        logger.debug(f"Capture topology signature note: {e}")
        return ()
    entries.sort()
    return tuple(entries)


def set_audio_stream_active(active: bool) -> None:
    """Tracks whether any AudioRecorder stream is currently open so PortAudio is never reset mid-capture."""
    global _ACTIVE_STREAM_COUNT
    with _PA_REFRESH_LOCK:
        if active:
            _ACTIVE_STREAM_COUNT += 1
        else:
            _ACTIVE_STREAM_COUNT = max(0, _ACTIVE_STREAM_COUNT - 1)


def refresh_portaudio_devices(force: bool = False, min_interval_sec: float = 2.0) -> bool:
    """
    Re-enumerates Windows Core Audio / PortAudio endpoints when idle so hot-plugged
    Bluetooth, USB-C, 3.5mm, or bridged phone microphones appear without restarting the app.
    Skips expensive sd._terminate()/sd._initialize() when force=False and Windows capture
    endpoint topology has not changed. Never interrupts an active capture stream.
    """
    global _LAST_PA_REFRESH_TS, _LAST_MMDEV_SIGNATURE
    if sd is None:
        return False
    # Only touch real PortAudio CFFI backend when idle
    if not (hasattr(sd, "_ffi") and hasattr(sd, "_terminate") and hasattr(sd, "_initialize")):
        return False
    now = time.monotonic()
    curr_sig = get_capture_topology_signature()
    with _PA_REFRESH_LOCK:
        if _ACTIVE_STREAM_COUNT > 0:
            return False
        if not force:
            if _LAST_MMDEV_SIGNATURE is not None and curr_sig == _LAST_MMDEV_SIGNATURE:
                return False
            if (now - _LAST_PA_REFRESH_TS) < min_interval_sec:
                return False
        try:
            _release_idle_standby_streams_locked()
            sd._terminate()
            sd._initialize()
            _LAST_PA_REFRESH_TS = time.monotonic()
            _LAST_MMDEV_SIGNATURE = curr_sig
            return True
        except Exception as e:
            logger.debug(f"PortAudio refresh note: {e}")
            return False

# Windows MMDevice / EndpointFormFactor constants
DEVICE_STATE_ACTIVE = 0x00000001
DEVICE_STATE_DISABLED = 0x00000002
DEVICE_STATE_NOTPRESENT = 0x00000004
DEVICE_STATE_UNPLUGGED = 0x00000008

FORM_FACTOR_HEADPHONES = 3
FORM_FACTOR_MICROPHONE = 4
FORM_FACTOR_HEADSET = 5
FORM_FACTOR_HANDSET = 6
FORM_FACTOR_LINE_LEVEL = 2

# KSNodeType GUID prefixes for real microphones vs non-mic endpoints
MIC_KSNODETYPE_PREFIXES = (
    "{dff21be1-",  # KSNODETYPE_MICROPHONE
    "{dff21be2-",  # KSNODETYPE_DESKTOP_MICROPHONE
    "{dff21be3-",  # KSNODETYPE_PERSONAL_MICROPHONE
    "{dff21be4-",  # KSNODETYPE_OMNI_DIRECTIONAL_MICROPHONE
    "{dff21be5-",  # KSNODETYPE_MICROPHONE_ARRAY
    "{dff21be6-",  # KSNODETYPE_PROCESSING_MICROPHONE_ARRAY
)

NON_MIC_KEYWORDS = (
    "microsoft sound mapper",
    "primary sound capture driver",
    "stereo mix",
    "pc speaker",
    "what u hear",
    "wave out mix",
    "loopback",
    "internal aux jack",
    "digital audio (s/pdif)",
    "s/pdif",
    "hdmi",
    "displayport",
)

EARBUD_KEYWORDS = (
    "airpods", "earbuds", "earbud", "galaxy buds", "pixel buds", "echo buds",
    "freebuds", "oneplus buds", "oppo enco", "realme buds", "redmi buds",
    "nothing ear", "beats studio buds", "beats fit", "powerbeats", "jabra elite",
    "wf-1000", "wf-c", "linkbuds", "airdopes", "soundpeats", "tozo", "raycon",
    "earfun", "inpods", "qcy", "haylou", "tws", "true wireless", "in-ear",
    "neckband", "rockerz", "liberty", "buds", "earphone", "earphones",
)

HEADPHONE_KEYWORDS = (
    "airpods max", "headphones", "headphone", "over-ear", "on-ear", "wh-1000",
    "wh-ch", "quietcomfort", "qc35", "qc45", "qc ultra", "nc 700", "momentum",
    "hd 450", "hd 350", "studio3", "studio pro", "solo3", "solo4", "space one",
    "space q45", "life q", "crusher", "hesh", "major iv", "arctis", "blackshark",
    "kraken", "barracuda", "g733", "g435", "hs80", "virtuoso", "pulse 3d",
    "inzone", "cloud ii", "cloud iii", "cloud alpha", "stealth",
)

USBC_KEYWORDS = (
    "usb-c", "type-c", "type c", "c-pin", "c pin", "usbc", "usb c",
    "ucm", "type-c audio", "usb-c to 3.5mm", "type-c to 3.5mm",
)

PRO_STUDIO_KEYWORDS = (
    "xlr", "6.35", "1/4", "focusrite", "scarlett", "behringer", "presonus",
    "steinberg", "motu", "audient", "rodecaster", "ua volt", "apollo", "komplete",
    "audio interface", "mixer", "line in", "line-in",
)

WIRELESS_ENUMERATORS = ("BTHHFENUM", "BTHENUM", "BTHLE", "BTHLEDEVICE", "BTH")

WIRELESS_NAME_KEYWORDS = (
    "hands-free", "ag audio", "bluetooth", "wireless", "bth", "hfp", "le audio",
    "airpods", "earbuds", "buds", "tws", "rf dongle", "lightspeed", "slipstream",
)

INTERNAL_ARRAY_KEYWORDS = (
    "microphone array", "internal mic", "built-in", "integrated mic",
    "digital microphones", "intcdmic", "sst", "array", "amd audio device",
)

JACK_35MM_KEYWORDS = (
    "headset microphone", "mic in", "rear mic", "front mic", "3.5mm", "jack",
    "aux", "trrs", "trs", "rtmicinwave", "realtek", "conexant", "cirrus", "idt",
)

PHONE_BRIDGE_KEYWORDS = (
    "iphone", "android", "phone link", "wo mic", "womic", "droidcam",
    "epoccam", "camo", "iriun", "continuity", "mobile mic",
)


@dataclass
class DetectedAudioDevice:
    index: int
    name: str
    friendly_name: str
    channels: int
    default_samplerate: float
    hostapi_name: str
    connection_type: str      # "Wireless" | "Wired" | "Built-in" | "None"
    device_category: str      # "Earbuds" | "Headphones" | "USB-C (C-Pin)" | "3.5mm Audio Jack (TRRS/Pin)" | ...
    connector_detail: str     # Human-readable connector description
    connection_status: str    # "wireless_connected" | "wired_connected" | "internal_only" | "no_device"
    is_external: bool
    is_connected: bool
    is_default: bool
    priority_score: int
    endpoint_guid: str = ""
    enumerator: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _is_non_mic_clutter(name: str, ks_nodetype: str = "") -> bool:
    low = (name or "").strip().lower()
    if not low:
        return True
    if any(k in low for k in NON_MIC_KEYWORDS):
        return True
    if ks_nodetype:
        ks_low = ks_nodetype.strip().lower()
        # Allow standard mic nodetypes; filter explicit Stereo Mix / legacy wave out
        if ks_low.startswith("{dff21fe1-"):
            return True
    return False


def _normalize_device_key(name: str) -> str:
    """Produces a normalized key to deduplicate MME / DirectSound / WASAPI entries."""
    low = re.sub(r"\s+", " ", (name or "").strip().lower())
    # MME truncates names at 31 chars; compare by prefix when one is truncated
    return low


def _clean_friendly_name(raw_name: str, connection_type: str, device_category: str) -> str:
    """Formats a clean, non-technical device name for display in the UI."""
    name = re.sub(r"\s+", " ", (raw_name or "").strip())
    if not name:
        return device_category

    # Strip noisy driver suffixes for non-technical users
    if connection_type == "Built-in":
        if "intel" in name.lower() or "array" in name.lower():
            return "Built-in Laptop Microphone (Microphone Array)"
        return f"Built-in PC Microphone ({name})"

    # Strip Windows Bluetooth "Hands-Free AG Audio" clutter
    cleaned = re.sub(r"\s*Hands-Free\s*(?:AG\s*)?Audio\s*", "", name, flags=re.IGNORECASE).strip(" -()")
    if cleaned:
        return cleaned
    return name


def _get_default_windows_capture_guids() -> Tuple[str, str]:
    """Queries Windows Core Audio IMMDeviceEnumerator for default console & comm capture endpoint IDs."""
    console_id = ""
    comm_id = ""
    if sys.platform != "win32":
        return console_id, comm_id
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        _configure_win32_ctypes_signatures()
        ole32 = ctypes.windll.ole32
        # Use STA (0x2) so calling on Qt's GUI thread never conflicts with its COM apartment,
        # and balance CoInitializeEx with CoUninitialize when S_OK (0) or S_FALSE (1).
        hr_co = ole32.CoInitializeEx(None, 0x2)
        need_co_uninit = hr_co in (0, 1)

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", wintypes.BYTE * 8),
            ]

            def __init__(self, g: str):
                super().__init__()
                u = uuid.UUID(g)
                self.Data1 = u.time_low
                self.Data2 = u.time_mid
                self.Data3 = u.time_hi_version
                for idx, b in enumerate(u.bytes[8:]):
                    self.Data4[idx] = b

        def vtbl(ptr, idx, restype, *argtypes):
            vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vt[idx])
            return lambda *a: fn(ptr, *a)

        try:
            clsid_enum = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
            iid_enum = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
            p_enum = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(
                ctypes.byref(clsid_enum), None, 1, ctypes.byref(iid_enum), ctypes.byref(p_enum)
            )
            if hr != 0 or not p_enum:
                return console_id, comm_id

            try:
                # IMMDeviceEnumerator::GetDefaultAudioEndpoint is vtable index 4 (eCapture=1; role: eConsole=0, eCommunications=2)
                for role, target in ((0, "console"), (2, "comm")):
                    p_dev = ctypes.c_void_p()
                    hr_d = vtbl(
                        p_enum, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
                    )(1, role, ctypes.byref(p_dev))
                    if hr_d == 0 and p_dev:
                        try:
                            dev_id = wintypes.LPWSTR()
                            if vtbl(p_dev, 5, ctypes.c_long, ctypes.POINTER(wintypes.LPWSTR))(ctypes.byref(dev_id)) == 0:
                                val = str(dev_id.value or "")
                                if dev_id.value:
                                    ole32.CoTaskMemFree(dev_id)
                                if target == "console":
                                    console_id = val
                                else:
                                    comm_id = val
                        finally:
                            vtbl(p_dev, 2, wintypes.ULONG)()
            finally:
                vtbl(p_enum, 2, wintypes.ULONG)()
        finally:
            if need_co_uninit:
                ole32.CoUninitialize()
    except Exception as e:
        logger.debug(f"Default endpoint COM lookup note: {e}")
    return console_id, comm_id


def _query_bluetooth_cod_map() -> Dict[str, int]:
    """Reads Bluetooth device Class-of-Device (COD) records from Windows Registry."""
    cod_map: Dict[str, int] = {}
    if sys.platform != "win32":
        return cod_map
    try:
        import winreg
        base = r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            idx = 0
            while True:
                try:
                    mac = winreg.EnumKey(root, idx)
                    idx += 1
                    with winreg.OpenKey(root, mac) as dev_key:
                        try:
                            cod, _ = winreg.QueryValueEx(dev_key, "COD")
                            name_bytes = None
                            try:
                                name_bytes, _ = winreg.QueryValueEx(dev_key, "Name")
                            except OSError:
                                pass
                            cod_int = int.from_bytes(cod, "little") if isinstance(cod, bytes) else int(cod)
                            cod_map[mac.lower()] = cod_int
                            if isinstance(name_bytes, bytes):
                                decoded = name_bytes.rstrip(b"\x00").decode("utf-8", errors="ignore").strip().lower()
                                if decoded:
                                    cod_map[decoded] = cod_int
                        except OSError:
                            continue
                except OSError:
                    break
    except Exception as e:
        logger.debug(f"Bluetooth COD lookup note: {e}")
    return cod_map


def _query_usb_c_descriptors(force_refresh: bool = False) -> Dict[str, str]:
    """Inspects USB PnP registry descriptors to identify Type-C / C-Pin audio devices."""
    global _USB_DESC_CACHE, _USB_DESC_CACHE_TS
    if sys.platform != "win32":
        return {}
    now = time.monotonic()
    if not force_refresh and _USB_DESC_CACHE and (now - _USB_DESC_CACHE_TS) < _USB_DESC_CACHE_TTL_SEC:
        return dict(_USB_DESC_CACHE)
    usb_info: Dict[str, str] = {}
    try:
        import winreg
        base = r"SYSTEM\CurrentControlSet\Enum\USB"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as usb_root:
            i = 0
            while True:
                try:
                    vid_pid = winreg.EnumKey(usb_root, i)
                    i += 1
                    with winreg.OpenKey(usb_root, vid_pid) as vp_key:
                        j = 0
                        while True:
                            try:
                                inst = winreg.EnumKey(vp_key, j)
                                j += 1
                                with winreg.OpenKey(vp_key, inst) as inst_key:
                                    parts = []
                                    for val_name in ("FriendlyName", "DeviceDesc", "LocationInformation"):
                                        try:
                                            v, _ = winreg.QueryValueEx(inst_key, val_name)
                                            if v:
                                                parts.append(str(v))
                                        except OSError:
                                            pass
                                    if parts:
                                        usb_info[f"{vid_pid}\\{inst}".lower()] = " ".join(parts)
                            except OSError:
                                break
                except OSError:
                    break
        _USB_DESC_CACHE = dict(usb_info)
        _USB_DESC_CACHE_TS = time.monotonic()
    except Exception as e:
        logger.debug(f"USB descriptor lookup note: {e}")
    return usb_info


def _query_mmdevices_capture_endpoints() -> List[Dict[str, Any]]:
    """Reads active/unplugged Windows capture audio endpoints from MMDevices registry."""
    endpoints: List[Dict[str, Any]] = []
    if sys.platform != "win32":
        return endpoints
    try:
        import winreg
        base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            idx = 0
            while True:
                try:
                    guid = winreg.EnumKey(root, idx)
                    idx += 1
                    with winreg.OpenKey(root, guid) as ep_key:
                        try:
                            raw_state, _ = winreg.QueryValueEx(ep_key, "DeviceState")
                        except OSError:
                            continue
                        state = int(raw_state) & 0xF
                        if state not in (DEVICE_STATE_ACTIVE, DEVICE_STATE_UNPLUGGED):
                            continue
                        props: Dict[str, Any] = {}
                        try:
                            with winreg.OpenKey(ep_key, "Properties") as pk:
                                j = 0
                                while True:
                                    try:
                                        k_name, k_val, _ = winreg.EnumValue(pk, j)
                                        j += 1
                                        props[k_name] = k_val
                                    except OSError:
                                        break
                        except OSError:
                            pass

                        desc = str(props.get("{a45c254e-df1c-4efd-8020-67d146a850e0},2") or "")
                        adapter = str(props.get("{b3f8fa53-0004-438e-9003-51a46e139bfc},6") or "")
                        iface_id = str(props.get("{b3f8fa53-0004-438e-9003-51a46e139bfc},2") or "")
                        enumerator = str(props.get("{a45c254e-df1c-4efd-8020-67d146a850e0},24") or "")
                        form_factor = int(props.get("{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},0") or 0)
                        ks_nodetype = str(props.get("{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},8") or "")
                        wave_path = str(props.get("{233164c8-1b2c-4c7d-bc68-b671687a2567},1") or "")
                        full_name = f"{desc} ({adapter})" if (desc and adapter) else (desc or adapter)
                        if _is_non_mic_clutter(full_name, ks_nodetype=ks_nodetype):
                            continue
                        endpoints.append({
                            "guid": guid,
                            "state": state,
                            "is_connected": (state == DEVICE_STATE_ACTIVE),
                            "desc": desc,
                            "adapter": adapter,
                            "full_name": full_name,
                            "iface_id": iface_id,
                            "enumerator": enumerator.upper(),
                            "form_factor": form_factor,
                            "ks_nodetype": ks_nodetype,
                            "wave_path": wave_path.lower(),
                        })
                except OSError:
                    break
    except Exception as e:
        logger.debug(f"MMDevices capture query note: {e}")
    return endpoints


def classify_audio_endpoint(
    name: str,
    enumerator: str = "",
    iface_id: str = "",
    wave_path: str = "",
    form_factor: int = 0,
    ks_nodetype: str = "",
    bt_cod: Optional[int] = None,
    usb_desc: str = "",
) -> Tuple[str, str, str, bool]:
    """
    Classifies an audio input endpoint into:
        (connection_type, device_category, connector_detail, is_external)

    connection_type: "Wireless" | "Wired" | "Built-in"
    device_category:
      - Wireless: "Earbuds" | "Headphones" | "Wireless Headset"
      - Wired: "USB-C (C-Pin)" | "3.5mm Audio Jack (TRRS/Pin)" | "USB Audio (USB-A)" | "6.35mm / XLR Studio" | "Wired Headset"
      - Built-in: "Built-in PC Microphone"
    """
    low_name = (name or "").lower()
    low_iface = (iface_id or "").lower()
    low_wave = (wave_path or "").lower()
    low_usb = (usb_desc or "").lower()
    enum_up = (enumerator or "").upper()
    combined = f"{low_name} {low_iface} {low_usb}"

    # 1. Wireless detection (Bluetooth / Wireless RF)
    is_wireless = (
        enum_up in WIRELESS_ENUMERATORS
        or any(tok in low_iface for tok in ("bthenum", "bthhfenum", "bthle"))
        or any(kw in low_name for kw in WIRELESS_NAME_KEYWORDS)
    )
    if is_wireless:
        # Distinguish Earbuds vs Headphones
        if any(kw in low_name for kw in EARBUD_KEYWORDS):
            return ("Wireless", "Earbuds", "Bluetooth Wireless Earbuds", True)
        if any(kw in low_name for kw in HEADPHONE_KEYWORDS):
            return ("Wireless", "Headphones", "Bluetooth Wireless Headphones", True)
        if bt_cod is not None:
            major = (bt_cod >> 8) & 0x1F
            minor = (bt_cod >> 2) & 0x3F
            if major == 0x04:
                if minor == 0x06:
                    return ("Wireless", "Headphones", "Bluetooth Wireless Headphones", True)
                if minor in (0x01, 0x02):
                    # Wearable headset / hands-free: check headset keyword
                    if "headphone" in low_name:
                        return ("Wireless", "Headphones", "Bluetooth Wireless Headphones", True)
                    if "ear" in low_name or "bud" in low_name or "pod" in low_name:
                        return ("Wireless", "Earbuds", "Bluetooth Wireless Earbuds", True)
                    return ("Wireless", "Headphones", "Bluetooth Wireless Headset / Headphones", True)
        if "headset" in low_name:
            return ("Wireless", "Headphones", "Wireless Headset / Headphones", True)
        return ("Wireless", "Earbuds", "Bluetooth Wireless Audio", True)

    # 2. Internal / Built-in PC Microphone detection
    is_internal = (
        "intcdmic" in low_wave
        or ks_nodetype.lower().startswith("{dff21be5-")
        or (
            enum_up in ("INTELAUDIO", "HDAUDIO", "ACP", "AMDAFD")
            and any(kw in low_name for kw in INTERNAL_ARRAY_KEYWORDS)
            and "headset" not in low_name
            and "usb" not in low_name
        )
    )
    if is_internal:
        return ("Built-in", "Built-in PC Microphone", "Internal Laptop / PC Array", False)

    # 2b. Connected Phone / Mobile Bridge Microphone (USB / Wi-Fi / Continuity)
    if any(kw in combined for kw in PHONE_BRIDGE_KEYWORDS):
        is_usb_phone = enum_up == "USB" or "usb\\" in low_iface or "usb#" in low_iface or "usb" in low_name
        if is_usb_phone:
            return ("Wired", "Phone / Mobile Mic (USB)", "Connected Phone Microphone (USB)", True)
        return ("Wireless", "Phone / Mobile Mic", "Connected Phone Microphone Bridge", True)

    # 3. Wired External Devices (USB-C / C-Pin, USB-A, 3.5mm Jack, 6.35mm/XLR)
    if any(kw in combined for kw in PRO_STUDIO_KEYWORDS):
        return ("Wired", "6.35mm / XLR Studio", "Wired Studio Interface (XLR / 6.35mm Pin)", True)

    if any(kw in combined for kw in USBC_KEYWORDS):
        return ("Wired", "USB-C (C-Pin)", "Wired USB Type-C (C-Pin Connector)", True)

    is_usb = (
        enum_up == "USB"
        or "usb\\" in low_iface
        or "usb#" in low_iface
        or "usb" in low_name
    )
    if is_usb:
        return ("Wired", "USB Audio (USB-A)", "Wired USB Audio Connector", True)

    is_35mm = (
        form_factor == FORM_FACTOR_HEADSET
        or "rtmicinwave" in low_wave
        or any(kw in low_name for kw in JACK_35MM_KEYWORDS)
        or enum_up in ("INTELAUDIO", "HDAUDIO")
    )
    if is_35mm:
        return ("Wired", "3.5mm Audio Jack (TRRS/Pin)", "Wired 3.5mm Audio Jack (Pin Connector)", True)

    # Generic fallback
    if any(kw in low_name for kw in INTERNAL_ARRAY_KEYWORDS):
        return ("Built-in", "Built-in PC Microphone", "Internal Laptop / PC Array", False)

    return ("Wired", "Wired Headset", "Wired External Audio Connector", True)


def _match_mmdevice_to_portaudio(
    pa_name: str,
    mm_endpoints: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Matches a PortAudio device name to its corresponding Windows MMDevice registry record."""
    pa_low = (pa_name or "").strip().lower()
    if not pa_low:
        return None
    best = None
    best_score = -1
    for ep in mm_endpoints:
        full_low = ep["full_name"].lower()
        desc_low = ep["desc"].lower()
        score = 0
        if full_low == pa_low:
            score = 100
        elif pa_low in full_low or full_low.startswith(pa_low):
            # Handles MME 31-character truncation cleanly
            score = 80 + min(len(pa_low), 19)
        elif desc_low and desc_low in pa_low:
            score = 50 + min(len(desc_low), 20)
        if ep.get("is_connected"):
            score += 5
        if score > best_score and score >= 50:
            best_score = score
            best = ep
    return best


class AudioDeviceDetector:
    """
    Intelligent Windows audio input analyzer and automatic microphone selector.
    """

    @staticmethod
    def analyze_environment(portaudio_devices: Optional[List[Dict[str, Any]]] = None,
                            hostapis: Optional[List[Dict[str, Any]]] = None,
                            force_refresh: bool = False) -> Dict[str, Any]:
        """
        Scans connected audio hardware and returns:
        {
            "connection_status": "wireless_connected" | "wired_connected" | "internal_only" | "no_device",
            "status_label": str,
            "status_detail": str,
            "recommended_device": Optional[Dict],
            "devices": List[Dict],   # Clean, deduplicated microphones
        }
        """
        global _ENV_CACHE_KEY, _ENV_CACHE_VALUE
        if portaudio_devices is None or hostapis is None:
            if sd is None:
                return {
                    "connection_status": "no_device",
                    "status_label": "No Audio Driver Detected",
                    "status_detail": "Audio capture backend is unavailable on this device.",
                    "recommended_device": None,
                    "devices": [],
                }
            curr_topo = get_capture_topology_signature()
            def_con, def_com = _get_default_windows_capture_guids()
            cache_key = (curr_topo, def_con, def_com)
            if not force_refresh:
                with _ENV_CACHE_LOCK:
                    if _ENV_CACHE_KEY == cache_key and _ENV_CACHE_VALUE is not None:
                        return dict(_ENV_CACHE_VALUE)
            refresh_portaudio_devices(force=force_refresh, min_interval_sec=0.8)
            try:
                with _PA_REFRESH_LOCK:
                    raw_devs = list(sd.query_devices())
                    raw_apis = list(sd.query_hostapis())
            except Exception as e:
                logger.warning(f"Audio query error: {e}")
                raw_devs, raw_apis = [], []
        else:
            raw_devs, raw_apis = portaudio_devices, hostapis
            cache_key = None

        api_names: Dict[int, str] = {}
        api_priority: Dict[int, int] = {}
        for idx, api in enumerate(raw_apis):
            name = str(api.get("name", ""))
            api_names[idx] = name
            low_api = name.lower()
            if "wasapi" in low_api:
                api_priority[idx] = 4
            elif "directsound" in low_api:
                api_priority[idx] = 3
            elif "mme" in low_api:
                api_priority[idx] = 2
            elif "wdm-ks" in low_api:
                api_priority[idx] = 1
            else:
                api_priority[idx] = 2

        mm_endpoints = _query_mmdevices_capture_endpoints()
        has_wireless = any(ep.get("enumerator") in WIRELESS_ENUMERATORS for ep in mm_endpoints)
        has_usb = any(
            ep.get("enumerator") == "USB" or "usb" in ep.get("iface_id", "").lower()
            for ep in mm_endpoints
        )
        bt_cod_map = _query_bluetooth_cod_map() if has_wireless else {}
        usb_desc_map = _query_usb_c_descriptors(force_refresh=force_refresh) if has_usb else {}
        default_console_id, default_comm_id = _get_default_windows_capture_guids()

        # Deduplicate PortAudio devices across host APIs (WASAPI > DirectSound > MME)
        candidates_by_norm: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
        for idx, dev in enumerate(raw_devs):
            if int(dev.get("max_input_channels", 0)) <= 0:
                continue
            dev_name = str(dev.get("name", f"Device {idx}")).strip()
            if _is_non_mic_clutter(dev_name):
                continue

            ha_idx = int(dev.get("hostapi", 0))
            ha_prio = api_priority.get(ha_idx, 2)
            # Skip WDM-KS raw kernel streaming endpoints when higher-level APIs exist
            if ha_prio <= 1:
                continue

            norm_key = _normalize_device_key(dev_name)
            # Check if this MME name is a 31-char truncated prefix of an existing WASAPI/DirectSound name
            matched_existing = None
            for existing_key in list(candidates_by_norm.keys()):
                if existing_key == norm_key or (len(norm_key) >= 20 and existing_key.startswith(norm_key[:28])):
                    matched_existing = existing_key
                    break
                if len(existing_key) >= 20 and norm_key.startswith(existing_key[:28]):
                    matched_existing = existing_key
                    break

            if matched_existing is not None:
                prev_prio, prev_len, _ = candidates_by_norm[matched_existing]
                curr_len = len(dev_name)
                if (ha_prio, curr_len) > (prev_prio, prev_len):
                    del candidates_by_norm[matched_existing]
                    candidates_by_norm[norm_key] = (ha_prio, curr_len, {"pa_index": idx, **dev})
            else:
                candidates_by_norm[norm_key] = (ha_prio, len(dev_name), {"pa_index": idx, **dev})

        detected_list: List[DetectedAudioDevice] = []
        for _, _, dev in candidates_by_norm.values():
            pa_idx = int(dev["pa_index"])
            dev_name = str(dev.get("name", "")).strip()
            ha_idx = int(dev.get("hostapi", 0))
            ha_name = api_names.get(ha_idx, "Windows Audio")

            mm = _match_mmdevice_to_portaudio(dev_name, mm_endpoints)
            if mm and not mm.get("is_connected", True):
                # Explicitly unplugged jack (DEVICE_STATE_UNPLUGGED) - do not treat as active mic
                continue

            ep_guid = mm.get("guid", "") if mm else ""
            enumerator = mm.get("enumerator", "") if mm else ""
            iface_id = mm.get("iface_id", "") if mm else ""
            wave_path = mm.get("wave_path", "") if mm else ""
            form_factor = int(mm.get("form_factor", 0)) if mm else 0
            ks_nodetype = mm.get("ks_nodetype", "") if mm else ""

            # Lookup Bluetooth COD if wireless
            bt_cod = None
            for bt_key, cod_val in bt_cod_map.items():
                if bt_key in dev_name.lower() or (iface_id and bt_key in iface_id.lower()):
                    bt_cod = cod_val
                    break

            # Lookup USB PnP descriptor if USB
            usb_desc = ""
            if iface_id:
                low_iface = iface_id.lower()
                for uk, uv in usb_desc_map.items():
                    if uk in low_iface:
                        usb_desc = uv
                        break

            conn_type, dev_cat, conn_detail, is_external = classify_audio_endpoint(
                name=dev_name,
                enumerator=enumerator,
                iface_id=iface_id,
                wave_path=wave_path,
                form_factor=form_factor,
                ks_nodetype=ks_nodetype,
                bt_cod=bt_cod,
                usb_desc=usb_desc,
            )

            is_default = False
            if ep_guid:
                if ep_guid.lower() in default_console_id.lower() or ep_guid.lower() in default_comm_id.lower():
                    is_default = True
            else:
                def_in = raw_apis[ha_idx].get("default_input_device", -1) if ha_idx < len(raw_apis) else -1
                is_default = (pa_idx == def_in)

            # Priority scoring for auto-selection:
            # External connected devices (Wireless or Wired) beat Built-in laptop array;
            # Windows default external device wins ties.
            score = 0
            if conn_type == "Wireless":
                score = 300
                conn_status = "wireless_connected"
            elif conn_type == "Wired":
                score = 280
                conn_status = "wired_connected"
            else:
                score = 100
                conn_status = "internal_only"

            if is_default:
                score += 40
            if "wasapi" in ha_name.lower():
                score += 10

            friendly = _clean_friendly_name(dev_name, conn_type, dev_cat)
            detected_list.append(
                DetectedAudioDevice(
                    index=pa_idx,
                    name=dev_name,
                    friendly_name=friendly,
                    channels=int(dev.get("max_input_channels", 1)),
                    default_samplerate=float(dev.get("default_samplerate", 16000)),
                    hostapi_name=ha_name,
                    connection_type=conn_type,
                    device_category=dev_cat,
                    connector_detail=conn_detail,
                    connection_status=conn_status,
                    is_external=is_external,
                    is_connected=True,
                    is_default=is_default,
                    priority_score=score,
                    endpoint_guid=ep_guid,
                    enumerator=enumerator,
                )
            )

        detected_list.sort(key=lambda d: (-d.priority_score, d.index))

        if not detected_list:
            return {
                "connection_status": "no_device",
                "status_label": "No Microphone Connected",
                "status_detail": "Please connect a wired headset, wireless earbuds/headphones, or enable your PC microphone.",
                "recommended_device": None,
                "devices": [],
            }

        best = detected_list[0]
        if best.connection_type == "Wireless":
            status_label = f"Wireless Connected • {best.device_category}"
            status_detail = f"Auto-selected your connected wireless {best.device_category.lower()} ({best.friendly_name})."
        elif best.connection_type == "Wired":
            status_label = f"Wired Connected • {best.device_category}"
            status_detail = f"Auto-selected your wired {best.device_category} ({best.friendly_name})."
        else:
            status_label = "No External Device Connected • Built-in Mic Active"
            status_detail = f"No wired or wireless headset detected. Automatically using your {best.friendly_name}."

        result_payload = {
            "connection_status": best.connection_status,
            "status_label": status_label,
            "status_detail": status_detail,
            "recommended_device": best.to_dict(),
            "devices": [d.to_dict() for d in detected_list],
        }
        if cache_key is not None:
            with _ENV_CACHE_LOCK:
                _ENV_CACHE_KEY = cache_key
                _ENV_CACHE_VALUE = dict(result_payload)
        return result_payload

    @staticmethod
    def select_best_microphone(force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """Returns the best currently connected microphone dict, or None if no mic is connected."""
        env = AudioDeviceDetector.analyze_environment(force_refresh=force_refresh)
        return env.get("recommended_device")
