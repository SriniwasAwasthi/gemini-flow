"""
Pure-Win32 ctypes process resource sampler (RSS, Peak RSS, CPU%) and CUDA/VRAM probe.
Works identically in both runtime/python.exe and E:\\PYTHON\\python.exe without psutil or win32process.
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading
import time
from typing import Any, Dict, List, Optional


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wt.DWORD),
        ("dwHighDateTime", wt.DWORD),
    ]


_kernel32 = ctypes.windll.kernel32
_psapi = ctypes.windll.psapi

_kernel32.GetCurrentProcess.restype = wt.HANDLE
_kernel32.GetCurrentProcess.argtypes = []

_psapi.GetProcessMemoryInfo.restype = wt.BOOL
_psapi.GetProcessMemoryInfo.argtypes = [
    wt.HANDLE,
    ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
    wt.DWORD,
]

_kernel32.GetProcessTimes.restype = wt.BOOL
_kernel32.GetProcessTimes.argtypes = [
    wt.HANDLE,
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
]


def _filetime_to_sec(ft: _FILETIME) -> float:
    ticks = (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
    return ticks / 10_000_000.0


def get_process_snapshot() -> Dict[str, float]:
    """Reads current process RSS MB, Peak RSS MB, and cumulative user+kernel CPU seconds."""
    handle = _kernel32.GetCurrentProcess()
    pmc = _PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
    mem_ok = bool(_psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb))

    creation = _FILETIME()
    exit_t = _FILETIME()
    kernel = _FILETIME()
    user = _FILETIME()
    cpu_ok = bool(
        _kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel),
            ctypes.byref(user),
        )
    )

    rss_mb = (pmc.WorkingSetSize / (1024.0 * 1024.0)) if mem_ok else 0.0
    peak_rss_mb = (pmc.PeakWorkingSetSize / (1024.0 * 1024.0)) if mem_ok else 0.0
    cpu_sec = (_filetime_to_sec(kernel) + _filetime_to_sec(user)) if cpu_ok else 0.0
    return {
        "rss_mb": round(rss_mb, 3),
        "peak_rss_mb": round(peak_rss_mb, 3),
        "cpu_time_sec": round(cpu_sec, 6),
        "wall_time": time.perf_counter(),
    }


def probe_gpu_vram_status() -> Dict[str, Any]:
    """Probes ctranslate2 CUDA device count and cublas64_12.dll availability."""
    cuda_devices = 0
    ct2_err = ""
    try:
        import ctranslate2
        cuda_devices = int(ctranslate2.get_cuda_device_count())
    except Exception as ex:
        ct2_err = str(ex)

    cublas_loaded = False
    cublas_err = ""
    try:
        ctypes.CDLL("cublas64_12.dll")
        cublas_loaded = True
    except Exception as ex:
        cublas_err = str(ex)

    cudnn_loaded = False
    try:
        ctypes.CDLL("cudnn64_9.dll")
        cudnn_loaded = True
    except Exception:
        pass

    logical_cores = os.cpu_count() or 1
    if cuda_devices > 0 and cublas_loaded:
        vram_status = f"CUDA active ({cuda_devices} device(s), cublas64_12.dll loaded)"
        device_mode = "cuda"
    elif cuda_devices > 0 and not cublas_loaded:
        vram_status = (
            "N/A (cublas64_12.dll absent; RTX 2050 4096 MiB unused, ctranslate2 forced to CPU int8)"
        )
        device_mode = "cpu_int8_forced"
    else:
        vram_status = f"N/A (no CUDA device reported by ctranslate2: {ct2_err or 'count=0'})"
        device_mode = "cpu_only"

    return {
        "logical_cores": logical_cores,
        "cuda_device_count": cuda_devices,
        "cublas64_12_loaded": cublas_loaded,
        "cublas_error": cublas_err,
        "cudnn64_9_loaded": cudnn_loaded,
        "device_mode": device_mode,
        "vram_status": vram_status,
    }


class ResourceMonitor:
    """
    Background Win32 resource sampler measuring RSS, Peak RSS, and normalized CPU%.
    Can be used as a context manager around any benchmark call.
    """

    def __init__(self, sample_interval_sec: float = 0.05):
        self.sample_interval_sec = max(0.01, float(sample_interval_sec))
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._start_snap: Optional[Dict[str, float]] = None
        self._end_snap: Optional[Dict[str, float]] = None
        self._rss_samples: List[float] = []
        self._cpu_pct_samples: List[float] = []
        self._logical_cores = os.cpu_count() or 1
        self._lock = threading.Lock()
        self.summary: Dict[str, Any] = {}

    def _sampler_loop(self) -> None:
        prev = self._start_snap or get_process_snapshot()
        while not self._stop_evt.wait(self.sample_interval_sec):
            curr = get_process_snapshot()
            d_wall = max(1e-6, curr["wall_time"] - prev["wall_time"])
            d_cpu = max(0.0, curr["cpu_time_sec"] - prev["cpu_time_sec"])
            cpu_pct = min(100.0, (d_cpu / d_wall / self._logical_cores) * 100.0)
            with self._lock:
                self._rss_samples.append(curr["rss_mb"])
                self._cpu_pct_samples.append(cpu_pct)
            prev = curr

    def start(self) -> "ResourceMonitor":
        self._stop_evt.clear()
        self._rss_samples = []
        self._cpu_pct_samples = []
        self._start_snap = get_process_snapshot()
        self._rss_samples.append(self._start_snap["rss_mb"])
        self._thread = threading.Thread(target=self._sampler_loop, daemon=True, name="M1ResourceSampler")
        self._thread.start()
        return self

    def stop(self) -> Dict[str, Any]:
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._end_snap = get_process_snapshot()
        start = self._start_snap or self._end_snap
        end = self._end_snap

        d_wall = max(1e-6, end["wall_time"] - start["wall_time"])
        d_cpu = max(0.0, end["cpu_time_sec"] - start["cpu_time_sec"])
        avg_cpu_pct = min(100.0, (d_cpu / d_wall / self._logical_cores) * 100.0)

        with self._lock:
            rss_vals = list(self._rss_samples) + [end["rss_mb"]]
            cpu_vals = list(self._cpu_pct_samples)

        max_rss = max(rss_vals) if rss_vals else end["rss_mb"]
        avg_rss = (sum(rss_vals) / len(rss_vals)) if rss_vals else end["rss_mb"]
        peak_cpu = max(cpu_vals) if cpu_vals else avg_cpu_pct

        self.summary = {
            "start_rss_mb": round(start["rss_mb"], 2),
            "end_rss_mb": round(end["rss_mb"], 2),
            "rss_delta_mb": round(end["rss_mb"] - start["rss_mb"], 2),
            "avg_rss_mb": round(avg_rss, 2),
            "max_sample_rss_mb": round(max_rss, 2),
            "process_peak_rss_mb": round(end["peak_rss_mb"], 2),
            "cpu_time_sec": round(d_cpu, 4),
            "wall_time_sec": round(d_wall, 4),
            "avg_cpu_pct": round(avg_cpu_pct, 2),
            "peak_cpu_pct": round(peak_cpu, 2),
            "logical_cores": self._logical_cores,
            "gpu_vram": probe_gpu_vram_status()["vram_status"],
        }
        return dict(self.summary)

    def __enter__(self) -> "ResourceMonitor":
        return self.start()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()
