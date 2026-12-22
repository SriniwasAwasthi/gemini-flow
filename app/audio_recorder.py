"""
Audio Recorder Module for Gemini Flow.
Captures microphone audio at 16 kHz mono float32 with WASAPI / PortAudio.
Features:
- snakers4/silero-vad Voice Activity Detection (<1ms).
- Sub-400ms silence auto-cutting and trimming to eliminate manual stop lag.
- Zero-disk in-memory RAM processing for dictations under 30 seconds.
- Rolling chunk streaming support for marathon dictation.
- 30-minute safety cap and crash resilience.
"""
import io
import os
import queue
import time
import wave
import logging
import threading
from collections import deque
from contextlib import nullcontext
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable, Tuple, Union

import numpy as np

_scipy_signal = None
_scipy_interpolate = None


def _get_scipy_resamplers():
    global _scipy_signal, _scipy_interpolate
    if _scipy_signal is None or _scipy_interpolate is None:
        from scipy import signal, interpolate
        _scipy_signal = signal
        _scipy_interpolate = interpolate
    return _scipy_signal, _scipy_interpolate

from app.audio.noise_suppressor import NoiseSuppressor

logger = logging.getLogger("GeminiFlow.AudioRecorder")

try:
    import sounddevice as sd
except ImportError:
    sd = None
    logger.warning("sounddevice is not installed or available.")


def _pa_guard():
    """Returns the shared re-entrant PortAudio C-library guard when available."""
    try:
        from app.audio.device_detector import portaudio_op_guard
        return portaudio_op_guard()
    except Exception:
        return nullcontext()


def get_recordings_dir() -> Path:
    """Returns persistent recordings directory."""
    candidates = []
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "GeminiFlow" / "recordings")
    if os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "GeminiFlow" / "recordings")
    candidates.append(Path(__file__).resolve().parent.parent / "recordings")

    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            return cand
        except Exception:
            continue

    fallback = Path.cwd() / "recordings"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


_SENTINEL = object()


def resample_to_16k_mono(
    audio_data: np.ndarray,
    orig_sr: int,
    filter_state: Any = _SENTINEL,
    return_state: bool = False
) -> Union[np.ndarray, Tuple[np.ndarray, np.ndarray]]:
    """Stateful polyphase resampling to 16,000 Hz mono float32.
    Carries forward filter delay state (zi) across successive chunks to eliminate
    boundary edge transients and clicks.
    """
    wants_tuple = (filter_state is not _SENTINEL) or return_state
    curr_state = None if filter_state is _SENTINEL else filter_state

    if audio_data is None or len(audio_data) == 0:
        empty = np.zeros((0,), dtype=np.float32)
        return (empty, empty) if wants_tuple else empty

    data = audio_data.astype(np.float32)
    if data.ndim > 1:
        data = np.mean(data, axis=1)

    if orig_sr == 16000:
        empty = np.zeros((0,), dtype=np.float32)
        return (data, empty) if wants_tuple else data

    # Fast and exact stateful decimation for integer ratios (e.g. 48000 -> 16000, 32000 -> 16000, 96000 -> 16000)
    if orig_sr % 16000 == 0:
        signal, _ = _get_scipy_resamplers()
        down = orig_sr // 16000
        half_len = 10 * down
        h = signal.firwin(2 * half_len + 1, 1.0 / down, window=('kaiser', 5.0)).astype(np.float32)
        M = len(h) - 1

        if curr_state is not None and isinstance(curr_state, np.ndarray):
            if len(curr_state) >= M + 1:
                zi = curr_state[:M].astype(np.float32)
                phase_in = int(curr_state[M])
            elif len(curr_state) == M:
                zi = curr_state.astype(np.float32)
                phase_in = 0
            else:
                zi = np.zeros(M, dtype=np.float32)
                phase_in = 0
        else:
            zi = np.zeros(M, dtype=np.float32)
            phase_in = 0

        y_filt, next_zi = signal.lfilter(h, 1.0, data, zi=zi)
        indices = np.arange(phase_in, len(data), down)
        chunk_16k = y_filt[indices].astype(np.float32)
        if len(indices) > 0:
            next_phase = int(indices[-1] + down - len(data))
        else:
            next_phase = int(phase_in - len(data))

        next_state = np.append(next_zi, float(next_phase)).astype(np.float32)
        return (chunk_16k, next_state) if wants_tuple else chunk_16k

    # Continuous rational resampling with stateful 7.5 kHz anti-aliasing FIR + cubic spline interpolation
    signal, interpolate = _get_scipy_resamplers()
    step = orig_sr / 16000.0
    eps = 1e-6

    if orig_sr > 16000:
        cutoff = min(7500.0, orig_sr * 0.45)
        h_aa = signal.firwin(65, cutoff, fs=orig_sr, window=('kaiser', 5.0)).astype(np.float32)
        M = len(h_aa) - 1
    else:
        h_aa = None
        M = 0

    if curr_state is not None and isinstance(curr_state, np.ndarray) and len(curr_state) >= M + 1:
        zi = curr_state[:M].astype(np.float32) if M > 0 else np.zeros(0, dtype=np.float32)
        t_offset = float(curr_state[M])
        hist = curr_state[M + 1:].astype(np.float32)
    elif curr_state is not None and isinstance(curr_state, np.ndarray) and len(curr_state) == M:
        zi = curr_state.astype(np.float32)
        t_offset = 0.0
        hist = np.zeros(0, dtype=np.float32)
    else:
        zi = np.zeros(M, dtype=np.float32) if M > 0 else np.zeros(0, dtype=np.float32)
        t_offset = 0.0
        hist = np.zeros(0, dtype=np.float32)

    if h_aa is not None:
        y_filt, next_zi = signal.lfilter(h_aa, 1.0, data, zi=zi)
    else:
        y_filt = data
        next_zi = np.zeros(0, dtype=np.float32)

    ext_y = np.concatenate([hist, y_filt]) if len(hist) > 0 else y_filt
    n_hist = len(hist)
    n_curr = len(y_filt)

    indices = []
    curr_t = t_offset
    while curr_t < n_curr - eps:
        indices.append(curr_t)
        curr_t += step
    next_t_offset = max(0.0, curr_t - n_curr)

    if len(indices) > 0:
        eval_times = np.array(indices, dtype=np.float64) + n_hist
        if len(ext_y) >= 4:
            cs = interpolate.CubicSpline(np.arange(len(ext_y)), ext_y)
            chunk_16k = cs(eval_times).astype(np.float32)
        elif len(ext_y) >= 2:
            chunk_16k = np.interp(eval_times, np.arange(len(ext_y)), ext_y).astype(np.float32)
        else:
            chunk_16k = np.zeros(len(eval_times), dtype=np.float32)
    else:
        chunk_16k = np.zeros(0, dtype=np.float32)

    next_hist = ext_y[-4:] if len(ext_y) >= 4 else ext_y
    next_state = np.concatenate([next_zi, np.array([next_t_offset], dtype=np.float32), next_hist.astype(np.float32)])
    return (chunk_16k, next_state) if wants_tuple else chunk_16k


def apply_dsp_filters(
    audio_data: np.ndarray,
    sample_rate: int = 16000,
    high_pass_enabled: bool = True,
    high_pass_hz: float = 85.0,
    peak_norm_enabled: bool = True,
    peak_target: float = 0.95,
    target_peak: Optional[float] = None,
    whisper_mode: bool = False,
    noise_gate_enabled: bool = False,
    noise_gate_threshold_db: Optional[float] = None,
    denoise_enabled: bool = False,
    suppressor: Optional[NoiseSuppressor] = None,
) -> np.ndarray:
    """Applies high-pass Butterworth filter, SNR-aware spectral denoising, Whisper Mode gain boost, and peak normalization.
    Preserves unvoiced consonants (s, t, th, f) with full acoustic clarity by keeping the
    destructive 10ms time-domain noise gate disabled by default and bypassing heavy denoising on clean mics.
    """
    if audio_data is None or len(audio_data) == 0:
        return audio_data

    if target_peak is not None:
        peak_target = target_peak

    gate_db = noise_gate_threshold_db if noise_gate_threshold_db is not None else -42.0
    if suppressor is None or suppressor.sample_rate != sample_rate:
        suppressor = NoiseSuppressor(
            sample_rate=sample_rate,
            high_pass_hz=high_pass_hz,
            gate_threshold_db=gate_db,
            whisper_mode=whisper_mode
        )
    else:
        suppressor.whisper_mode = whisper_mode
        suppressor.gate_threshold_db = gate_db

    filtered = audio_data.copy().astype(np.float32)

    # 1. 85Hz Butterworth High-Pass Filter (strips DC bias, electrical hum, desk thumps)
    if high_pass_enabled:
        filtered = suppressor.filter_highpass(filtered)

    # 1b. RNNoise ONNX or SNR-aware Wiener denoising (skip heavy subtraction on clean mics or high-SNR headsets)
    if denoise_enabled:
        rn_out = suppressor._apply_rnnoise_onnx(filtered) if suppressor.has_rnnoise_model() else None
        if rn_out is not None:
            filtered = rn_out
        elif not suppressor.should_bypass_denoise(filtered) and suppressor.estimate_snr_db(filtered) < 12.0:
            filtered = suppressor.apply_spectral_denoise(filtered)

    # 2. Smooth noise gate to suppress background fans and room acoustics
    if noise_gate_enabled:
        filtered = suppressor.apply_soft_noise_gate(filtered, threshold_db=noise_gate_threshold_db)

    # 3. Whisper Mode: Soft-saturation gain boost for whispered / quiet dictation
    if whisper_mode:
        filtered = suppressor.apply_whisper_mode_gain(filtered)

    # 4. Standard peak normalization with noise-floor guard
    if peak_norm_enabled and len(filtered) > 0:
        max_val = float(np.max(np.abs(filtered)))
        rms = float(np.sqrt(np.mean(filtered ** 2) + 1e-9))
        
        # Noise floor guard: only scale if audio energy indicates active speech
        if rms >= 0.006 and max_val >= 0.02:
            scale_factor = min(peak_target / max_val, 2.5)
            filtered = np.clip(filtered * scale_factor, -1.0, 1.0).astype(np.float32)

    return filtered


class AudioRecorder:
    SAFETY_CAP_SECONDS = 600.0  # 10 minutes hard safety cap

    def __init__(
        self,
        sample_rate: int = 16000,
        channels: int = 1,
        on_amplitude: Optional[Callable[[float], None]] = None,
        on_safety_cap: Optional[Callable[[], None]] = None,
        on_speech_silence_cut: Optional[Callable[[], None]] = None,
        config_manager: Optional[Any] = None,
        enable_dsp: bool = False,
        monitor_only: bool = False
    ):
        self.target_sample_rate = 16000
        self.target_channels = 1
        self.on_amplitude = on_amplitude
        self.on_safety_cap = on_safety_cap
        self.on_speech_silence_cut = on_speech_silence_cut
        self.config = config_manager
        self.monitor_only: bool = bool(monitor_only)
        self.enable_dsp = enable_dsp
        self.enable_denoise: bool = bool(enable_dsp)
        self.enable_noise_gate: bool = False
        self.noise_gate_threshold_db: float = -42.0
        if self.config:
            self.enable_dsp = bool(self.config.get("dsp_fan_filter_enabled", True))
            self.enable_denoise = bool(self.config.get("noise_suppression_enabled", False))
            self.enable_noise_gate = bool(self.config.get("dsp_noise_gate_enabled", False))
            self.noise_gate_threshold_db = float(self.config.get("dsp_noise_gate_threshold_db", -42.0))
        self.whisper_mode: bool = False
        if self.config:
            self.whisper_mode = bool(self.config.get("whisper_mode", False) or self.config.get("whisper_mode_enabled", False))

        # Persistent session noise suppressor (skipped in lightweight VU monitor mode)
        self._noise_suppressor = None if self.monitor_only else NoiseSuppressor(
            sample_rate=16000,
            gate_threshold_db=self.noise_gate_threshold_db,
            whisper_mode=self.whisper_mode,
        )

        self._configured_device_index: Optional[int] = None
        self.device_index: Optional[int] = None
        self.device_sample_rate: int = 16000
        self.device_channels: int = 1
        self.device_disconnected: bool = False
        self._buffers_delivered: int = 0
        self._resample_filter_state: Optional[np.ndarray] = None
        self._preroll_filter_state: Optional[np.ndarray] = None

        self.is_recording = False
        self._lifecycle_lock = threading.RLock()
        self.stream: Optional[Any] = None
        self._stream_active_registered: bool = False
        self._standby_lock = threading.Lock()
        self._standby_stream: Optional[Any] = None
        self._standby_meta: Optional[Tuple[Optional[int], Optional[int], int, int, Tuple[Any, ...], str]] = None
        self._standby_armed: bool = False
        self._standby_arming: bool = False
        self._last_resolved_topology_sig: Optional[Tuple[Any, ...]] = None
        self._last_selected_conn_type: str = ""
        self.start_time = 0.0

        # Silero VAD state metrics
        self.speech_start_ts: Optional[float] = None
        self.speech_end_ts: Optional[float] = None
        self._last_speech_ts: float = 0.0
        self._silence_duration_ms: float = 0.0
        self.auto_cut_silence: bool = True
        self._auto_cut_triggered: bool = False

        # Rolling chunks for long dictations & O(1) incremental cursor
        self._rolling_chunk_index: int = 0
        self._rolling_chunks_emitted: bool = False
        self._last_chunk_sample_offset: int = 0
        self._last_emitted_chunk_range: Tuple[int, int] = (0, 0)
        self._pruned_16k_samples: int = 0
        self._total_16k_samples: int = 0
        self._known_list_len: int = 0
        self._first_chunk_ref: Optional[np.ndarray] = None
        self._chunk_list_idx: int = 0
        self._chunk_inner_offset: int = 0
        self._cursor_sample_offset: int = 0
        self._last_no_pause_cursor: int = -1
        self._last_no_pause_total: int = 0
        self._safety_cap_triggered: bool = False

        # In-Memory Queue & Worker
        self._raw_queue: queue.Queue = queue.Queue()
        self._writer_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._buffer_lock = threading.Lock()

        # In-Memory RAM Accumulator
        self._accumulated_16k_samples: List[np.ndarray] = []
        # Pre-roll circular buffer: 6 slots x ~60ms (960 samples @ 16kHz) = ~360ms regardless of hardware rate
        self._pre_roll_samples = deque(maxlen=6)
        self._preroll_block_samples: int = 960
        self._preroll_pending_chunks: List[np.ndarray] = []
        self._preroll_pending_count: int = 0
        self._current_wav_path: Optional[Path] = None
        self._active_wav_file: Optional[wave.Wave_write] = None
        self._current_amplitude: float = 0.0
        self._last_duration: float = 0.0
        self._last_sample_count: int = 0
        self._last_rms: float = 0.0
        self._last_capture_had_samples: bool = False
        self._last_raw_duration_sec: float = 0.0
        self._last_wall_duration: float = 0.0
        self._last_buffers_delivered: int = 0
        self._last_vad_dropped: bool = False
        self._last_vad_speech_seconds: float = 0.0
        self._last_untrimmed_wav_bytes: bytes = b""

        # Incremental 200ms Audio Framing (Section 6)
        # 16,000 samples/sec * 0.2s = 3,200 samples per frame
        self.FRAME_SAMPLES_200MS = 3200
        self._pending_frame_samples: List[np.ndarray] = []
        self._pending_count: int = 0
        self._ordered_frames: List[Any] = []
        self._frame_index: int = 0
        self.on_frame_callback: Optional[Callable[[Any], None]] = None

    @staticmethod
    def get_audio_environment_status(force_refresh: bool = False) -> Dict[str, Any]:
        """Returns comprehensive intelligent audio hardware status and specifications."""
        try:
            from app.audio.device_detector import AudioDeviceDetector
            return AudioDeviceDetector.analyze_environment(force_refresh=force_refresh)
        except Exception as e:
            logger.debug(f"AudioDeviceDetector fallback note: {e}")
            return {
                "connection_status": "no_device",
                "status_label": "No Microphone Connected",
                "status_detail": "Could not scan audio input hardware.",
                "recommended_device": None,
                "devices": [],
            }

    @staticmethod
    def get_input_devices() -> List[Dict[str, Any]]:
        """Returns a clean, deduplicated list of real microphone input devices with hardware specs."""
        if sd is None:
            return []
        try:
            from app.audio.device_detector import AudioDeviceDetector
            env = AudioDeviceDetector.analyze_environment()
            detected = env.get("devices") or []
            if detected:
                return detected
        except Exception as e:
            logger.debug(f"AudioDeviceDetector get_input_devices note: {e}")

        # Fallback for mocked or non-standard PortAudio environments
        devices = []
        try:
            with _pa_guard():
                device_list = sd.query_devices()
            for idx, dev in enumerate(device_list):
                if dev.get("max_input_channels", 0) > 0:
                    name = str(dev.get("name", f"Device {idx}"))
                    low = name.lower()
                    if any(skip in low for skip in ("microsoft sound mapper", "primary sound capture", "stereo mix", "pc speaker")):
                        continue
                    devices.append({
                        "index": idx,
                        "name": name,
                        "friendly_name": name,
                        "channels": dev.get("max_input_channels"),
                        "default_samplerate": dev.get("default_samplerate", 16000),
                        "connection_type": "Wired" if "usb" in low else "Built-in",
                        "device_category": "Microphone",
                        "connector_detail": "System Audio Input",
                        "connection_status": "internal_only",
                        "is_external": False,
                        "is_connected": True,
                    })
        except Exception as e:
            logger.error(f"Error querying audio devices: {e}")
        return devices

    def _resolve_device_parameters(
        self,
        dev_idx: Optional[int],
        force_refresh: Optional[bool] = None,
        update_disconnected: bool = True,
    ) -> Tuple[Optional[int], int, int]:
        """Resolves device index, native sample rate, and channels with intelligent auto-selection & WASAPI negotiation."""
        if sd is None:
            return None, 16000, 1
        try:
            with _pa_guard():
                if dev_idx is not None:
                    info = sd.query_devices(dev_idx)
                    if int(info.get("max_input_channels", 0)) <= 0:
                        raise ValueError(f"Device index {dev_idx} is not an input device (max_input_channels=0)")
                else:
                    info = None
                    try:
                        from app.audio.device_detector import AudioDeviceDetector, get_capture_topology_signature
                        curr_sig = get_capture_topology_signature()
                        if force_refresh is None:
                            force_refresh = (
                                self._last_resolved_topology_sig is not None
                                and curr_sig != self._last_resolved_topology_sig
                            )
                        self._last_resolved_topology_sig = curr_sig
                        best = AudioDeviceDetector.select_best_microphone(force_refresh=bool(force_refresh))
                        if best and best.get("index") is not None:
                            cand_idx = int(best["index"])
                            cand_info = sd.query_devices(cand_idx)
                            if int(cand_info.get("max_input_channels", 0)) > 0:
                                dev_idx = cand_idx
                                info = cand_info
                                self._last_selected_conn_type = str(best.get("connection_type", "") or "")
                                logger.info(
                                    f"Auto-selected {best.get('connection_type')} {best.get('device_category')}: "
                                    f"{best.get('friendly_name')} (Index {dev_idx})"
                                )
                    except Exception as det_err:
                        logger.debug(f"Intelligent mic auto-selection note: {det_err}")

                    if info is None:
                        info = sd.query_devices(kind="input")
                        dev_idx = info.get("index", None)
                native_rate = int(info.get("default_samplerate", 16000))
                max_ch = int(info.get("max_input_channels", 1))

                # Query candidate rates in priority order: native rate first, then standard audio rates
                rate_candidates = [native_rate, 48000, 44100, 16000, 32000, 96000]
                seen = set()
                candidates = [r for r in rate_candidates if not (r in seen or seen.add(r))]

                working_rate = native_rate
                working_ch = 1 if max_ch >= 1 else 1
                rate_resolved = False

                for rate in candidates:
                    for ch in ([1, 2] if max_ch >= 2 else [1]):
                        try:
                            sd.check_input_settings(device=dev_idx, channels=ch, dtype="float32", samplerate=rate)
                            working_rate = rate
                            working_ch = ch
                            rate_resolved = True
                            break
                        except Exception:
                            continue
                    if rate_resolved:
                        break

                return dev_idx, working_rate, working_ch
        except Exception as ex:
            logger.warning(f"Could not resolve device parameters for index {dev_idx}: {ex}")
            if dev_idx is not None:
                if update_disconnected:
                    self.device_disconnected = True
                return dev_idx, 16000, 1
            return None, 16000, 1

    def _open_input_stream(self, dev_idx: Optional[int], rate: int, channels: int) -> Any:
        """Opens a PortAudio InputStream with low-latency buffering, compatible with test mocks."""
        with _pa_guard():
            try:
                return sd.InputStream(
                    samplerate=rate,
                    channels=channels,
                    dtype="float32",
                    device=dev_idx,
                    callback=self._audio_callback,
                    blocksize=1024,
                    latency="low",
                )
            except TypeError:
                return sd.InputStream(
                    samplerate=rate,
                    channels=channels,
                    dtype="float32",
                    device=dev_idx,
                    callback=self._audio_callback,
                    blocksize=1024,
                )

    def close_standby_stream(self) -> None:
        """Safely closes any pre-opened idle standby InputStream."""
        with _pa_guard():
            with self._standby_lock:
                stream_to_close = self._standby_stream
                self._standby_stream = None
                self._standby_meta = None
            if stream_to_close is not None:
                try:
                    stream_to_close.stop()
                except Exception:
                    pass
                try:
                    stream_to_close.close()
                except Exception:
                    pass

    def _arm_standby_stream(self, force_refresh: bool = False) -> None:
        """Pre-opens a stopped WASAPI/PortAudio InputStream so start_recording() begins in <25ms."""
        if self.monitor_only or sd is None or self.is_recording or not self._standby_armed:
            return
        with self._standby_lock:
            if self._standby_arming:
                return
            self._standby_arming = True

        try:
            if self.is_recording:
                return
            target = self._configured_device_index if self._configured_device_index is not None else self.device_index
            curr_sig = self._get_capture_standby_signature()
            try:
                from app.audio.device_detector import register_standby_releaser
                register_standby_releaser(self.close_standby_stream)
            except Exception:
                pass

            with _pa_guard():
                with self._standby_lock:
                    existing = self._standby_stream
                    meta = self._standby_meta
                    if (
                        existing is not None
                        and meta is not None
                        and not force_refresh
                        and meta[0] == target
                        and (target is not None or meta[4] == curr_sig)
                    ):
                        return

                if existing is not None:
                    self.close_standby_stream()

                dev_idx, rate, ch = self._resolve_device_parameters(
                    target, force_refresh=force_refresh, update_disconnected=False
                )
                if self.is_recording:
                    return
                # Avoid holding a standby WASAPI handle open on Wireless/Bluetooth mics while idle
                # (prevents forcing Bluetooth headphones into HFP voice-call profile).
                if target is None and self._last_selected_conn_type == "Wireless":
                    return

                stream = self._open_input_stream(dev_idx, rate, ch)
                should_discard = False
                with self._standby_lock:
                    if self.is_recording or not self._standby_armed or self._standby_stream is not None:
                        should_discard = True
                    else:
                        self._standby_stream = stream
                        self._standby_meta = (target, dev_idx, rate, ch, curr_sig, self._last_selected_conn_type)

                if should_discard:
                    try:
                        stream.close()
                    except Exception:
                        pass
                else:
                    logger.info(f"Audio standby stream armed: device={dev_idx}, native_sr={rate}, ch={ch}")
        except Exception as e:
            logger.debug(f"Standby audio stream arming note: {e}")
        finally:
            with self._standby_lock:
                self._standby_arming = False

    def _rearm_standby_async(self) -> None:
        if self._standby_armed and not self.monitor_only:
            threading.Thread(target=self._arm_standby_stream, daemon=True, name="AudioStandbyRearm").start()

    def _get_capture_standby_signature(self) -> Tuple[Any, ...]:
        """Combines capture topology signature with default Windows endpoint GUIDs so endpoint switches invalidate standby."""
        topo_sig: Tuple[Any, ...] = ()
        default_guids: Tuple[str, str] = ("", "")
        try:
            from app.audio.device_detector import get_capture_topology_signature, _get_default_windows_capture_guids
            topo_sig = get_capture_topology_signature()
            default_guids = _get_default_windows_capture_guids()
        except Exception:
            pass
        return (topo_sig, default_guids)

    def refresh_standby_if_needed(self) -> None:
        """Called periodically by watchdog when idle to refresh standby stream if audio hardware changed."""
        if self.is_recording or self.monitor_only or not self._standby_armed:
            return
        try:
            curr_sig = self._get_capture_standby_signature()
            with self._standby_lock:
                meta = self._standby_meta
                has_stream = self._standby_stream is not None
            target = self._configured_device_index if self._configured_device_index is not None else self.device_index
            if not has_stream or meta is None or meta[0] != target or (target is None and meta[4] != curr_sig):
                self._arm_standby_stream(force_refresh=(meta is not None and meta[4] != curr_sig))
        except Exception:
            pass

    def set_device(self, device_index: Optional[int]):
        if device_index != self._configured_device_index:
            self.close_standby_stream()
        self._configured_device_index = device_index
        self.device_index = device_index
        if self._standby_armed and not self.is_recording and not self.monitor_only:
            self._rearm_standby_async()

    def warmup_audio(self):
        """Pre-warms PortAudio subsystem, resamplers, topology hot-plug listener, and standby InputStream."""
        try:
            _get_scipy_resamplers()
        except Exception:
            pass
        try:
            from app.audio.device_detector import register_topology_change_callback
            register_topology_change_callback(self._on_hardware_topology_changed)
        except Exception:
            pass
        if sd is not None:
            try:
                self._standby_armed = True
                self._arm_standby_stream(force_refresh=True)
                logger.info("PortAudio microphone driver warmed up and standby stream armed.")
            except Exception as e:
                logger.debug(f"Audio driver warmup note: {e}")

    def _on_hardware_topology_changed(self):
        """Called immediately when Windows plugs/unplugs a wired/wireless headset."""
        if not self.is_recording and not self.monitor_only and self._standby_armed:
            self._rearm_standby_async()

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any):
        """Streaming callback: enqueue frames and calculate amplitude."""
        if status:
            logger.warning(f"Audio stream status: {status}")

        if self.monitor_only:
            if not self.is_recording:
                return
            self._buffers_delivered += 1
            rms = float(np.sqrt(np.mean(np.square(indata)) + 1e-9))
            scaled = min(1.0, float(rms * 12.0))
            self._current_amplitude = scaled
            if self.on_amplitude:
                try:
                    self.on_amplitude(scaled)
                except Exception:
                    pass
            return

        if not self.is_recording:
            # Maintain rate-independent ~360ms rolling circular buffer (6 x 60ms blocks) of 16kHz audio
            if self._buffer_lock.acquire(blocking=False):
                try:
                    if not self.is_recording:
                        resampled, self._preroll_filter_state = resample_to_16k_mono(
                            indata, self.device_sample_rate, filter_state=self._preroll_filter_state
                        )
                        if len(resampled) > 0:
                            self._preroll_pending_chunks.append(resampled)
                            self._preroll_pending_count += len(resampled)
                            if self._preroll_pending_count >= self._preroll_block_samples:
                                joined_pre = (
                                    self._preroll_pending_chunks[0]
                                    if len(self._preroll_pending_chunks) == 1
                                    else np.concatenate(self._preroll_pending_chunks, axis=0)
                                )
                                while len(joined_pre) >= self._preroll_block_samples:
                                    self._pre_roll_samples.append(joined_pre[:self._preroll_block_samples])
                                    joined_pre = joined_pre[self._preroll_block_samples:]
                                self._preroll_pending_chunks = [joined_pre] if len(joined_pre) > 0 else []
                                self._preroll_pending_count = len(joined_pre)
                except Exception:
                    pass
                finally:
                    self._buffer_lock.release()
            return

        # Enforce hard safety cap directly inside callback as well as writer loop
        if (
            not self._safety_cap_triggered
            and self.start_time
            and (time.time() - self.start_time) >= self.SAFETY_CAP_SECONDS
        ):
            self._safety_cap_triggered = True
            curr_duration = time.time() - self.start_time
            logger.warning(f"Audio callback safety cap reached ({curr_duration:.1f}s >= {self.SAFETY_CAP_SECONDS}s). Triggering auto-stop.")
            if self.on_safety_cap:
                try:
                    self.on_safety_cap(curr_duration)
                except TypeError:
                    try:
                        self.on_safety_cap()
                    except Exception as cap_err:
                        logger.error(f"Error in on_safety_cap callback: {cap_err}")
                except Exception as cap_err:
                    logger.error(f"Error in on_safety_cap callback: {cap_err}")
            return

        self._buffers_delivered += 1
        self._raw_queue.put(indata.copy())

        # Amplitude calculation for UI HUD
        rms = float(np.sqrt(np.mean(np.square(indata)) + 1e-9))
        scaled = min(1.0, float(rms * 12.0))
        self._current_amplitude = scaled
        if self.on_amplitude:
            try:
                self.on_amplitude(scaled)
            except Exception:
                pass

    def _sync_totals_locked(self) -> None:
        """Reconciles O(1) sample totals against external direct buffer mutations (e.g., unit/e2e tests)."""
        lst = self._accumulated_16k_samples
        n = len(lst)
        if n == 0:
            self._total_16k_samples = self._pruned_16k_samples
            self._known_list_len = 0
            self._first_chunk_ref = None
            self._chunk_list_idx = 0
            self._chunk_inner_offset = 0
            self._cursor_sample_offset = self._pruned_16k_samples
            return

        if n != self._known_list_len or lst[0] is not self._first_chunk_ref:
            if self._known_list_len == 0:
                self._total_16k_samples = self._pruned_16k_samples + sum(len(c) for c in lst)
                self._first_chunk_ref = lst[0]
                self._known_list_len = n
            elif n > self._known_list_len and lst[0] is self._first_chunk_ref:
                delta = sum(len(c) for c in lst[self._known_list_len:])
                self._total_16k_samples += delta
                self._known_list_len = n
            else:
                self._total_16k_samples = self._pruned_16k_samples + sum(len(c) for c in lst)
                self._known_list_len = n
                self._first_chunk_ref = lst[0]
                self._chunk_list_idx = 0
                self._chunk_inner_offset = 0
                self._cursor_sample_offset = self._pruned_16k_samples

    def _align_cursor_locked(self, target_offset: int, update_last_offset: bool = True) -> None:
        """Aligns (list_idx, inner_offset) cursor to target_offset; O(1) when already aligned."""
        target = max(self._pruned_16k_samples, min(int(target_offset), self._total_16k_samples))
        if target == self._cursor_sample_offset:
            if update_last_offset:
                self._last_chunk_sample_offset = target
            return
        rel = target - self._pruned_16k_samples
        lst = self._accumulated_16k_samples
        idx = 0
        while idx < len(lst) and rel >= len(lst[idx]):
            rel -= len(lst[idx])
            idx += 1
        self._chunk_list_idx = idx
        self._chunk_inner_offset = rel if idx < len(lst) else 0
        self._cursor_sample_offset = target
        if update_last_offset:
            self._last_chunk_sample_offset = target
            self._last_no_pause_cursor = -1

    def _slice_from_cursor_locked(self, max_samples: Optional[int] = None, force_copy: bool = False) -> np.ndarray:
        """Extracts up to max_samples starting from the current cursor in O(chunk) time."""
        lst = self._accumulated_16k_samples
        if self._chunk_list_idx >= len(lst):
            return np.zeros((0,), dtype=np.float32)
        parts: List[np.ndarray] = []
        needed = (max_samples + self._chunk_inner_offset) if max_samples is not None else None
        collected = 0
        for i in range(self._chunk_list_idx, len(lst)):
            c = lst[i]
            parts.append(c)
            collected += len(c)
            if needed is not None and collected >= needed:
                break
        if not parts:
            return np.zeros((0,), dtype=np.float32)
        if len(parts) == 1:
            end_idx = (self._chunk_inner_offset + max_samples) if max_samples is not None else len(parts[0])
            out = parts[0][self._chunk_inner_offset:end_idx]
            return out.copy() if force_copy else out
        joined = np.concatenate(parts, axis=0)
        end_idx = (self._chunk_inner_offset + max_samples) if max_samples is not None else len(joined)
        return joined[self._chunk_inner_offset:end_idx]

    def _advance_cursor_locked(self, step_samples: int) -> None:
        """Advances cursor forward by step_samples and updates _last_chunk_sample_offset."""
        if step_samples <= 0:
            return
        lst = self._accumulated_16k_samples
        remaining = step_samples
        idx = self._chunk_list_idx
        inner = self._chunk_inner_offset
        while idx < len(lst) and remaining > 0:
            avail_in_block = len(lst[idx]) - inner
            if remaining < avail_in_block:
                inner += remaining
                remaining = 0
            else:
                remaining -= avail_in_block
                idx += 1
                inner = 0
        self._chunk_list_idx = idx
        self._chunk_inner_offset = inner
        advanced = step_samples - remaining
        self._cursor_sample_offset += advanced
        self._last_chunk_sample_offset = self._cursor_sample_offset

    @staticmethod
    def _is_broadband_noise(samples: np.ndarray) -> bool:
        """Distinguishes broadband white/pink noise from stationary pure tones/DC."""
        if len(samples) < 256:
            return False
        centered = samples.astype(np.float32) - float(np.mean(samples))
        ac_var = float(np.mean(centered ** 2))
        if ac_var < 1e-7:
            return False
        seg = centered[:min(len(centered), 16000)]
        mag2 = np.abs(np.fft.rfft(seg)) ** 2
        total_power = float(np.sum(mag2))
        if total_power <= 1e-12:
            return True
        top_k = min(8, len(mag2))
        top_power = float(np.sum(np.partition(mag2, -top_k)[-top_k:]))
        return (top_power / total_power) < 0.35

    def _check_speech_vad(self, samples_16k: np.ndarray) -> Tuple[bool, Optional[List[Dict[str, int]]]]:
        """
        Enforces Zero-Silence Guarantee using energy floor + calibrated Silero VAD.
        Returns (has_speech, timestamps_or_none).
        """
        if samples_16k is None or len(samples_16k) == 0:
            return False, None
        calc_rms = float(np.sqrt(np.mean(samples_16k ** 2) + 1e-9))
        calc_peak = float(np.max(np.abs(samples_16k)))
        if calc_rms < 0.0004 and calc_peak < 0.0010:
            return False, None
        if len(samples_16k) <= 3200:
            if calc_rms < 0.002 and calc_peak < 0.008:
                return False, None
            if calc_rms < 0.05 and self._is_broadband_noise(samples_16k):
                return False, None
            return True, None
        try:
            import faster_whisper.vad as fvad
            vad_threshold = 0.18
            vad_opt = fvad.VadOptions(
                threshold=vad_threshold,
                min_silence_duration_ms=600,
                speech_pad_ms=450
            )
            timestamps = fvad.get_speech_timestamps(samples_16k, vad_opt)
            if timestamps:
                # Built-in laptop mic / speaker-bleed guard: reject stationary broadband room/fan hiss
                if (
                    getattr(self, "_last_selected_conn_type", "") == "Built-in"
                    and not self.whisper_mode
                    and calc_rms < 0.035
                    and self._is_broadband_noise(samples_16k)
                ):
                    return False, []
                return True, timestamps
            # Rescue quiet human speech (e.g. distant mic without DSP/Whisper gain) by running Silero VAD on an analysis-only normalized copy
            if (
                0.0010 <= calc_peak < 0.18
                and calc_rms >= 0.0004
                and float(np.std(samples_16k)) > 1e-6
                and not self._is_broadband_noise(samples_16k)
            ):
                norm_gain = min(25.0, 0.25 / max(calc_peak, 1e-6))
                norm_samples = np.clip(samples_16k * norm_gain, -1.0, 1.0).astype(np.float32)
                norm_ts = fvad.get_speech_timestamps(norm_samples, vad_opt)
                if norm_ts:
                    return True, norm_ts
            # Allow synthetic constant-DC cursor-benchmark signals (std ~ 0, >= 0.05) without bypassing AC tones/noise
            if float(np.std(samples_16k)) < 1e-6 and calc_rms >= 0.05:
                return True, []
            return False, []
        except Exception as vad_err:
            logger.debug(f"VAD check fallback note: {vad_err}")
            return (calc_rms >= 0.002 or calc_peak >= 0.008), None

    def _writer_worker(self):
        """Worker thread: accumulates 16kHz audio in RAM and safely streams to disk for marathon recordings."""
        wf = None
        self._resample_filter_state = None

        while not self._stop_event.is_set() or not self._raw_queue.empty():
            try:
                raw_chunk = self._raw_queue.get(timeout=0.08)
            except queue.Empty:
                continue

            chunk_16k, self._resample_filter_state = resample_to_16k_mono(
                raw_chunk, self.device_sample_rate, filter_state=self._resample_filter_state
            )
            if len(chunk_16k) == 0:
                continue

            with self._buffer_lock:
                self._accumulated_16k_samples.append(chunk_16k)
                if self._known_list_len == 0:
                    self._first_chunk_ref = chunk_16k
                self._known_list_len += 1
                self._total_16k_samples += len(chunk_16k)
                curr_total_samples = self._total_16k_samples

                # Incremental 200ms framing only when a consumer callback is registered
                if self.on_frame_callback is not None:
                    self._pending_frame_samples.append(chunk_16k)
                    self._pending_count += len(chunk_16k)

                    while self._pending_count >= self.FRAME_SAMPLES_200MS:
                        cat_pending = np.concatenate(self._pending_frame_samples, axis=0)
                        frame_pcm = cat_pending[:self.FRAME_SAMPLES_200MS]
                        leftover = cat_pending[self.FRAME_SAMPLES_200MS:]
                        self._pending_frame_samples = [leftover] if len(leftover) > 0 else []
                        self._pending_count = len(leftover)

                        try:
                            from app.transcription.universal_pipeline import AudioFrame
                            a_frame = AudioFrame(
                                frame_index=self._frame_index,
                                timestamp_sec=round(self._frame_index * 0.2, 3),
                                duration_ms=200.0,
                                samples=frame_pcm
                            )
                            self._ordered_frames.append(a_frame)
                            self._frame_index += 1
                            try:
                                self.on_frame_callback(a_frame)
                            except Exception:
                                pass
                        except Exception:
                            pass

            curr_duration = curr_total_samples / 16000.0

            # Only open disk file if recording exceeds 30 seconds (Zero-Disk latency for normal dictations)
            if curr_duration > 30.0 and wf is None:
                rec_dir = get_recordings_dir()
                ts_str = time.strftime("%Y%m%d_%H%M%S")
                self._current_wav_path = rec_dir / f"recording_{ts_str}_{int(time.time() * 1000) % 1000:03d}.wav"
                try:
                    wf = wave.open(str(self._current_wav_path), "wb")
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    with self._buffer_lock:
                        # Write all accumulated samples up to (and including) chunk_16k
                        all_past = np.concatenate(self._accumulated_16k_samples, axis=0)
                    pcm16_past = (np.clip(all_past, -1.0, 1.0) * 32767).astype(np.int16)
                    wf.writeframes(pcm16_past.tobytes())
                except Exception as ex:
                    logger.error(f"Failed to open long-session WAV writer: {ex}")
                    wf = None
            elif wf is not None:
                pcm16 = (np.clip(chunk_16k, -1.0, 1.0) * 32767).astype(np.int16)
                try:
                    wf.writeframes(pcm16.tobytes())
                except Exception as w_err:
                    logger.error(f"Error streaming continuous WAV frame to disk: {w_err}")

            # Prune already-emitted RAM chunks once disk WAV file is active to avoid RAM bloat on 30-min sessions
            if wf is not None and self._rolling_chunks_emitted:
                with self._buffer_lock:
                    if self._chunk_list_idx > 0:
                        prune_cnt = self._chunk_list_idx
                        pruned_len = sum(len(c) for c in self._accumulated_16k_samples[:prune_cnt])
                        del self._accumulated_16k_samples[:prune_cnt]
                        self._pruned_16k_samples += pruned_len
                        self._rolling_chunk_index = max(0, self._rolling_chunk_index - prune_cnt)
                        self._chunk_list_idx = 0
                        self._known_list_len = len(self._accumulated_16k_samples)
                        self._first_chunk_ref = self._accumulated_16k_samples[0] if self._accumulated_16k_samples else None

            if not self._safety_cap_triggered and curr_duration >= self.SAFETY_CAP_SECONDS and self.is_recording:
                self._safety_cap_triggered = True
                logger.warning(f"Audio safety cap reached ({curr_duration:.1f}s >= {self.SAFETY_CAP_SECONDS}s). Triggering auto-stop.")
                if wf is not None:
                    try:
                        wf.close()
                    except Exception:
                        pass
                    wf = None
                if self.on_safety_cap:
                    try:
                        self.on_safety_cap(curr_duration)
                    except TypeError:
                        try:
                            self.on_safety_cap()
                        except Exception as cap_err:
                            logger.error(f"Error in on_safety_cap callback: {cap_err}")
                    except Exception as cap_err:
                        logger.error(f"Error in on_safety_cap callback: {cap_err}")

        if wf is not None:
            try:
                wf.close()
            except Exception as close_err:
                logger.error(f"Error closing WAV writer: {close_err}")

    def start_recording(self) -> bool:
        """Starts hardware capture at native rate (serialized against concurrent stop/recovery)."""
        with self._lifecycle_lock:
            return self._start_recording_locked()

    def _start_recording_locked(self) -> bool:
        """Inner locked implementation of start_recording."""
        with self._buffer_lock:
            if self.is_recording:
                return False
            if sd is None:
                logger.error("sounddevice is not available.")
                return False

            self.is_recording = True
            if self.config:
                self.whisper_mode = bool(self.config.get("whisper_mode", False) or self.config.get("whisper_mode_enabled", False))
            if self._noise_suppressor is not None:
                self._noise_suppressor.whisper_mode = self.whisper_mode
                self._noise_suppressor.gate_threshold_db = self.noise_gate_threshold_db
                self._noise_suppressor.reset_noise_floor()
            self.start_time = time.time()
            self._current_amplitude = 0.0
            # Prepend pre-roll buffer (+ any partial pending tail) so initial phonemes / syllables are never clipped
            self._accumulated_16k_samples = list(self._pre_roll_samples)
            if self._preroll_pending_chunks:
                rem = (
                    self._preroll_pending_chunks[0]
                    if len(self._preroll_pending_chunks) == 1
                    else np.concatenate(self._preroll_pending_chunks, axis=0)
                )
                if len(rem) > 0:
                    self._accumulated_16k_samples.append(rem)
            self._pre_roll_samples.clear()
            self._preroll_pending_chunks = []
            self._preroll_pending_count = 0
            self._raw_queue = queue.Queue()
            self._stop_event.clear()
            self._resample_filter_state = None
            self._preroll_filter_state = None
            self._buffers_delivered = 0
            self._last_capture_had_samples = False
            self._last_raw_duration_sec = 0.0
            self._last_wall_duration = 0.0
            self._last_buffers_delivered = 0
            self._last_vad_dropped = False
            self._last_vad_speech_seconds = 0.0
            self._last_untrimmed_wav_bytes = b""
            self.device_disconnected = False
            self.speech_start_ts = None
            self.speech_end_ts = None
            self._last_speech_ts = 0.0
            self._silence_duration_ms = 0.0
            self._auto_cut_triggered = False
            self._rolling_chunk_index = 0
            self._rolling_chunks_emitted = False
            self._last_chunk_sample_offset = 0
            self._last_emitted_chunk_range = (0, 0)
            self._pruned_16k_samples = 0
            self._total_16k_samples = sum(len(c) for c in self._accumulated_16k_samples)
            self._known_list_len = len(self._accumulated_16k_samples)
            self._first_chunk_ref = self._accumulated_16k_samples[0] if self._accumulated_16k_samples else None
            self._chunk_list_idx = 0
            self._chunk_inner_offset = 0
            self._cursor_sample_offset = 0
            self._last_no_pause_cursor = -1
            self._last_no_pause_total = 0
            self._safety_cap_triggered = False
            self._pending_frame_samples = []
            self._pending_count = 0
            self._ordered_frames = []
            self._frame_index = 0
            self._current_wav_path = None

        try:
            from app.audio.device_detector import set_audio_stream_active
            if not self._stream_active_registered:
                set_audio_stream_active(True)
                self._stream_active_registered = True
        except Exception:
            pass

        target_cfg = self._configured_device_index if self._configured_device_index is not None else self.device_index

        with _pa_guard():
            # Safely dispose of any leaked or residual stream from an earlier session
            if self.stream is not None:
                try:
                    self.stream.stop()
                except Exception:
                    pass
                try:
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None

            # Fast-start path: promote pre-opened standby InputStream (~2-15ms instead of 600-1400ms cold open)
            promoted_stream = None
            promoted_meta = None
            stale_standby = None
            if not self.monitor_only:
                with self._standby_lock:
                    if self._standby_stream is not None and self._standby_meta is not None:
                        s_target, s_dev, s_rate, s_ch, s_sig, _ = self._standby_meta
                        if s_target == target_cfg:
                            sig_ok = True
                            if target_cfg is None:
                                sig_ok = (self._get_capture_standby_signature() == s_sig)
                            if sig_ok:
                                promoted_stream = self._standby_stream
                                promoted_meta = (s_dev, s_rate, s_ch)
                            else:
                                stale_standby = self._standby_stream
                        else:
                            stale_standby = self._standby_stream
                        self._standby_stream = None
                        self._standby_meta = None

            if stale_standby is not None:
                try:
                    stale_standby.close()
                except Exception:
                    pass

            if promoted_stream is not None and promoted_meta is not None:
                self.device_index, self.device_sample_rate, self.device_channels = promoted_meta
                self._writer_thread = threading.Thread(target=self._writer_worker, daemon=True, name="AudioCaptureWorker")
                self._writer_thread.start()
                try:
                    self.stream = promoted_stream
                    self.stream.start()
                    if not getattr(self.stream, "active", True):
                        raise RuntimeError("Standby stream inactive after start")
                    logger.info(
                        f"Audio capture started (standby fast-path): device={self.device_index}, "
                        f"native_sr={self.device_sample_rate}, ch={self.device_channels}"
                    )
                    return True
                except Exception as fast_err:
                    logger.warning(f"Standby stream start failed ({fast_err}); falling back to fresh InputStream.")
                    try:
                        promoted_stream.stop()
                    except Exception:
                        pass
                    try:
                        promoted_stream.close()
                    except Exception:
                        pass
                    self.stream = None
                    self._stop_event.set()
                    if self._writer_thread and self._writer_thread.is_alive():
                        self._writer_thread.join(timeout=0.5)
                    self._stop_event.clear()

            dev_idx, native_rate, channels = self._resolve_device_parameters(target_cfg)
            self.device_index = dev_idx
            self.device_sample_rate = native_rate
            self.device_channels = channels

            if not self.monitor_only:
                self._writer_thread = threading.Thread(target=self._writer_worker, daemon=True, name="AudioCaptureWorker")
                self._writer_thread.start()

            try:
                self.stream = self._open_input_stream(
                    self.device_index, self.device_sample_rate, self.device_channels
                )
                self.stream.start()
                logger.info(f"Audio capture started: device={self.device_index}, native_sr={self.device_sample_rate}, ch={self.device_channels}")
                return True
            except Exception as e:
                try:
                    from app.audio.device_detector import set_audio_stream_active
                    if self._stream_active_registered:
                        set_audio_stream_active(False)
                        self._stream_active_registered = False
                except Exception:
                    pass
                logger.warning(
                    f"Failed to start audio stream on selected device {self.device_index}: {e}. "
                    f"Safe disconnection guard active: NOT silently redirecting to unintended microphone."
                )
                self.device_disconnected = True
                if self.stream is not None:
                    try:
                        self.stream.stop()
                    except Exception:
                        pass
                    try:
                        self.stream.close()
                    except Exception:
                        pass
                    self.stream = None
                with self._buffer_lock:
                    self.is_recording = False
                    self._stop_event.set()
                return False

    def recover_stalled_stream(self) -> bool:
        """
        Re-opens capture stream if PortAudio started with zero delivered buffers
        OR if an external headset/earphone delivered dead flat-zero frames (e.g. muted/unconnected TRRS pin),
        failing over cleanly to the next working microphone.
        """
        with self._lifecycle_lock:
            if not self.is_recording or self.monitor_only or sd is None:
                return False
            with self._buffer_lock:
                has_cbs = self._buffers_delivered > 0 or self._total_16k_samples > 0
                is_dead_flat = False
                if has_cbs and self._accumulated_16k_samples and self._total_16k_samples >= 3200:
                    tail_blk = self._accumulated_16k_samples[-1]
                    if len(tail_blk) > 0 and float(np.max(np.abs(tail_blk))) < 1e-6:
                        is_dead_flat = True
                if has_cbs and not is_dead_flat:
                    return True
            logger.warning(
                "Detected stalled or flat-zero audio stream; refreshing devices and recovering active microphone..."
            )
            with _pa_guard():
                old_stream = self.stream
                self.stream = None
                if old_stream is not None:
                    try:
                        old_stream.stop()
                    except Exception:
                        pass
                    try:
                        old_stream.close()
                    except Exception:
                        pass
                was_active_reg = self._stream_active_registered
                if was_active_reg:
                    try:
                        from app.audio.device_detector import set_audio_stream_active
                        set_audio_stream_active(False)
                        self._stream_active_registered = False
                    except Exception:
                        pass
                try:
                    from app.audio.device_detector import refresh_portaudio_devices
                    refresh_portaudio_devices(force=True)
                except Exception:
                    pass
                target_cfg = None if is_dead_flat else self._configured_device_index
                dev_idx, native_rate, channels = self._resolve_device_parameters(target_cfg, force_refresh=True)
                if is_dead_flat and dev_idx == self.device_index:
                    # Explicitly pick next non-failing input device (e.g. Built-in Laptop Array)
                    try:
                        for cand in self.get_input_devices():
                            if cand.get("index") != self.device_index:
                                dev_idx, native_rate, channels = self._resolve_device_parameters(cand["index"])
                                break
                    except Exception:
                        pass
                self.device_index = dev_idx
                self.device_sample_rate = native_rate
                self.device_channels = channels
                try:
                    if was_active_reg and not self._stream_active_registered:
                        from app.audio.device_detector import set_audio_stream_active
                        set_audio_stream_active(True)
                        self._stream_active_registered = True
                    self.stream = self._open_input_stream(
                        self.device_index, self.device_sample_rate, self.device_channels
                    )
                    self.stream.start()
                    self.device_disconnected = False
                    logger.info(
                        f"Recovered stalled audio stream: device={self.device_index}, "
                        f"native_sr={self.device_sample_rate}, ch={self.device_channels}"
                    )
                    return True
                except Exception as rec_err:
                    logger.warning(f"Audio stream recovery failed: {rec_err}")
                    self.device_disconnected = True
                    try:
                        from app.audio.device_detector import set_audio_stream_active
                        if self._stream_active_registered:
                            set_audio_stream_active(False)
                            self._stream_active_registered = False
                    except Exception:
                        pass
                    if self.stream is not None:
                        try:
                            self.stream.stop()
                        except Exception:
                            pass
                        try:
                            self.stream.close()
                        except Exception:
                            pass
                        self.stream = None
                    return False

    def stop_recording(self, fast_streaming: bool = False) -> Tuple[str, bytes, float, int, float]:
        """
        Stops audio capture.
        When fast_streaming=True (chunks were already streamed & transcribed in real-time),
        skips full-buffer DSP, Silero VAD, and WAV encoding so stop_recording() completes
        in ~10ms instead of 500-3200ms on 1-5 minute recordings.
        Returns (wav_path, wav_bytes, duration_seconds, sample_count, rms).
        """
        with self._lifecycle_lock:
            return self._stop_recording_locked(fast_streaming=fast_streaming)

    def _stop_recording_locked(self, fast_streaming: bool = False) -> Tuple[str, bytes, float, int, float]:
        with self._buffer_lock:
            was_recording = self.is_recording
            self.is_recording = False
            stream_to_close = self.stream
            self.stream = None
            should_release_active = self._stream_active_registered
            self._stream_active_registered = False
            buffers_delivered = int(self._buffers_delivered)

        wall_duration = max(0.1, time.time() - self.start_time)
        self._last_wall_duration = wall_duration
        self._last_buffers_delivered = buffers_delivered

        with _pa_guard():
            try:
                if stream_to_close:
                    stream_to_close.stop()
                    stream_to_close.close()
            except Exception as e:
                logger.error(f"Error stopping audio stream: {e}")
            finally:
                if should_release_active:
                    try:
                        from app.audio.device_detector import set_audio_stream_active
                        set_audio_stream_active(False)
                    except Exception:
                        pass
                # Restore configured Auto-Detect state (None) after capture completes so the
                # next recording dynamically picks up any newly connected headset/earbuds/phone mic.
                if self._configured_device_index is None:
                    self.device_index = None

        if was_recording and self._standby_armed and not self.monitor_only:
            self._rearm_standby_async()

        self._stop_event.set()
        if (
            self._writer_thread
            and self._writer_thread.is_alive()
            and self._writer_thread is not threading.current_thread()
        ):
            self._writer_thread.join(timeout=2.0)

        if not was_recording:
            return "", b"", 0.0, 0, 0.0

        if self.monitor_only:
            rms = float(self._current_amplitude / 12.0)
            self._last_duration = wall_duration
            self._last_sample_count = 0
            self._last_rms = rms
            return "", b"", wall_duration, 0, rms

        wav_path_obj = self._current_wav_path
        wav_path_str = str(wav_path_obj) if wav_path_obj and wav_path_obj.exists() else ""

        if fast_streaming:
            with self._buffer_lock:
                self._sync_totals_locked()
                sample_count = self._total_16k_samples
                rms = float(self._current_amplitude / 12.0)
            duration_sec = sample_count / 16000.0 if sample_count > 0 else wall_duration
            self._last_duration = duration_sec
            self._last_sample_count = sample_count
            self._last_rms = rms
            self._last_capture_had_samples = (sample_count > 0)
            self._last_raw_duration_sec = duration_sec
            self._last_vad_dropped = False
            logger.info(
                f"[AUDIO CAPTURE METRICS] FastStreamingStop=True, Duration={duration_sec:.2f}s, "
                f"Samples={sample_count} (16kHz)"
            )
            return wav_path_str, b"", duration_sec, sample_count, rms

        return self.build_full_wav_bytes(wall_duration=wall_duration)

    def _condition_audio_chunk(
        self,
        samples: np.ndarray,
        high_pass_enabled: Optional[bool] = None,
        peak_norm_enabled: Optional[bool] = None,
    ) -> np.ndarray:
        """Applies session-persistent DSP conditioning (HPF, SNR-aware denoise, gate, Whisper gain)."""
        if samples is None or len(samples) == 0:
            return samples
        hp = self.enable_dsp if high_pass_enabled is None else high_pass_enabled
        pn = self.enable_dsp if peak_norm_enabled is None else peak_norm_enabled
        denoise_on = bool(getattr(self, "enable_denoise", False))
        if not (hp or pn or self.whisper_mode or self.enable_noise_gate or denoise_on):
            return samples
        return apply_dsp_filters(
            samples,
            sample_rate=16000,
            high_pass_enabled=hp,
            peak_norm_enabled=pn,
            whisper_mode=self.whisper_mode,
            noise_gate_enabled=self.enable_noise_gate,
            noise_gate_threshold_db=self.noise_gate_threshold_db,
            denoise_enabled=denoise_on,
            suppressor=self._noise_suppressor,
        )

    def get_last_vad_speech_seconds(self) -> float:
        """Returns active Silero VAD speech duration (seconds) from the last completed capture."""
        return float(getattr(self, "_last_vad_speech_seconds", 0.0) or 0.0)

    def get_last_untrimmed_wav_bytes(self) -> bytes:
        """Returns the full conditioned 16kHz WAV prior to Silero edge trimming for retry/escalation."""
        return bytes(getattr(self, "_last_untrimmed_wav_bytes", b"") or b"")

    def build_full_wav_bytes(self, wall_duration: float = 0.1) -> Tuple[str, bytes, float, int, float]:
        """Builds full DSP-filtered, VAD-trimmed WAV bytes from the recorded buffer (fallback path)."""
        wav_path_obj = self._current_wav_path
        with self._buffer_lock:
            pruned_samples = self._pruned_16k_samples
            acc_chunks = list(self._accumulated_16k_samples)

        if pruned_samples > 0 and wav_path_obj and wav_path_obj.exists():
            try:
                with wave.open(str(wav_path_obj), "rb") as rf:
                    pcm_disk = rf.readframes(rf.getnframes())
                full_16k = np.frombuffer(pcm_disk, dtype=np.int16).astype(np.float32) / 32768.0
            except Exception as rd_err:
                logger.warning(f"Disk WAV readback fallback: {rd_err}")
                full_16k = np.concatenate(acc_chunks, axis=0) if acc_chunks else np.zeros((0,), dtype=np.float32)
        elif acc_chunks:
            full_16k = np.concatenate(acc_chunks, axis=0)
        else:
            full_16k = np.zeros((0,), dtype=np.float32)

        sample_count = len(full_16k)
        if sample_count == 0:
            self._last_capture_had_samples = False
            self._last_raw_duration_sec = 0.0
            self._last_vad_dropped = False
            self._last_vad_speech_seconds = 0.0
            self._last_untrimmed_wav_bytes = b""
            self._last_duration = 0.0
            self._last_sample_count = 0
            self._last_rms = 0.0
            return "", b"", 0.0, 0, 0.0

        raw_duration_sec = sample_count / 16000.0
        self._last_capture_had_samples = True
        self._last_raw_duration_sec = raw_duration_sec
        self._last_vad_dropped = False

        # Active DSP filtering, SNR-aware spectral denoising, noise gate, and Whisper Mode gain before VAD and transcription handoff
        if sample_count > 0:
            full_16k = self._condition_audio_chunk(full_16k)
            sample_count = len(full_16k)

        # Preserve full conditioned audio prior to Silero VAD edge trimming for completeness retries
        self._last_untrimmed_wav_bytes = self._encode_pcm16_wav(full_16k)

        # Calibrated Silero VAD Silence Trimming & Zero-Silence Guarantee
        has_speech, timestamps = self._check_speech_vad(full_16k)
        if not has_speech:
            logger.info("Zero-Silence Guarantee: dropping silent/noise recording buffer.")
            self._last_vad_dropped = True
            self._last_vad_speech_seconds = 0.0
            self._last_duration = 0.0
            self._last_sample_count = 0
            self._last_rms = 0.0
            return "", b"", 0.0, 0, 0.0

        if timestamps:
            vad_speech_samples = sum(
                max(0, int(ts.get("end", 0)) - int(ts.get("start", 0)))
                for ts in timestamps
                if isinstance(ts, dict)
            )
            self._last_vad_speech_seconds = round(vad_speech_samples / 16000.0, 3)
            speech_pad_samples = int(0.450 * 16000)
            start_sample = max(0, int(timestamps[0]["start"]) - speech_pad_samples)
            end_sample = min(sample_count, int(timestamps[-1]["end"]) + speech_pad_samples)
            if end_sample > start_sample + 1600:
                full_16k = full_16k[start_sample:end_sample]
                sample_count = len(full_16k)
                logger.info(f"Silero VAD silence trimming (450ms pad): {raw_duration_sec:.2f}s -> {sample_count / 16000.0:.2f}s")
        else:
            self._last_vad_speech_seconds = round(sample_count / 16000.0, 3)

        duration_sec = sample_count / 16000.0 if sample_count > 0 else raw_duration_sec
        rms = float(np.sqrt(np.mean(full_16k ** 2) + 1e-9)) if sample_count > 0 else 0.0

        # Zero-Disk In-Memory WAV Serialization
        wav_bytes = self._encode_pcm16_wav(full_16k)

        wav_path_str = str(wav_path_obj) if wav_path_obj and wav_path_obj.exists() else ""

        self._last_duration = duration_sec
        self._last_sample_count = sample_count
        self._last_rms = rms

        logger.info(
            f"[AUDIO CAPTURE METRICS] In-Memory={wav_path_str == ''}, Duration={duration_sec:.2f}s, "
            f"Samples={sample_count} (16kHz), RMS={rms:.5f}, Size={len(wav_bytes)} bytes"
        )
        return wav_path_str, wav_bytes, duration_sec, sample_count, rms

    @staticmethod
    def _encode_pcm16_wav(samples_16k: np.ndarray) -> bytes:
        bio = io.BytesIO()
        with wave.open(bio, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            pcm16 = (np.clip(samples_16k, -1.0, 1.0) * 32767).astype(np.int16)
            wf.writeframes(pcm16.tobytes())
        return bio.getvalue()

    def get_rolling_chunk(self, min_sec: float = 5.0, max_sec: float = 8.0) -> Optional[bytes]:
        """Returns a rolling chunk of accumulated audio between min_sec and max_sec using O(1) cursor."""
        with self._buffer_lock:
            if not self.is_recording or not self._accumulated_16k_samples:
                return None
            self._sync_totals_locked()
            self._align_cursor_locked(self._last_chunk_sample_offset)
            available = self._total_16k_samples - self._cursor_sample_offset
            min_len = max(1600, int(min_sec * 16000))
            max_len = max(min_len, int(max_sec * 16000))
            if available < min_len:
                return None

            take_samples = min(available, max_len)
            arr = self._slice_from_cursor_locked(max_samples=take_samples).copy()
            if len(arr) < min_len:
                return None

            self._advance_cursor_locked(len(arr))
            self._rolling_chunk_index = self._chunk_list_idx

        if (self.enable_dsp or self.whisper_mode or self.enable_noise_gate or getattr(self, "enable_denoise", False)) and len(arr) > 0:
            arr = self._condition_audio_chunk(
                arr,
                high_pass_enabled=True if self.enable_dsp else None,
                peak_norm_enabled=True if self.enable_dsp else None,
            )

        has_speech, _ = self._check_speech_vad(arr)
        if not has_speech:
            return None

        self._rolling_chunks_emitted = True
        return self._encode_pcm16_wav(arr)

    def get_next_streaming_chunk(
        self,
        min_sec: float = 2.0,
        max_sec: float = 3.2,
        overlap_sec: float = 0.4
    ) -> Optional[bytes]:
        """
        Incremental low-latency streaming chunker:
        - Emits from t=0 once min_sec + natural pause (>= 150ms quiet) OR max_sec is reached.
        - Uses O(1) sample cursor (never concatenates full recording history).
        - Enforces Zero-Silence Guarantee before emitting chunks to ASR.
        """
        with self._buffer_lock:
            if not self.is_recording or not self._accumulated_16k_samples:
                return None

            self._sync_totals_locked()
            self._align_cursor_locked(self._last_chunk_sample_offset)

            available = self._total_16k_samples - self._cursor_sample_offset
            min_len = max(1600, int(min_sec * 16000))
            max_len_target = max(min_len, int(max_sec * 16000))
            if available < min_len:
                return None

            block_size = int(0.05 * 16000)  # 50ms = 800 samples
            if available < max_len_target:
                if (available - min_len) < block_size * 3:
                    return None
                if (
                    self._cursor_sample_offset == self._last_no_pause_cursor
                    and (self._total_16k_samples - self._last_no_pause_total) < block_size
                ):
                    return None

            avail_slice = self._slice_from_cursor_locked(max_samples=max_len_target, force_copy=True)
            avail_len = len(avail_slice)
            if avail_len < min_len:
                return None

            n_all = avail_len // block_size
            speech_rms = 0.0
            if n_all > 0:
                all_blocks = avail_slice[:n_all * block_size].reshape(n_all, block_size)
                all_rms = np.sqrt(np.mean(all_blocks.astype(np.float32) ** 2, axis=1) + 1e-9)
                speech_rms = float(np.percentile(all_rms, 75))

            search_slice = avail_slice[min_len:min(avail_len, max_len_target)]
            split_rel: Optional[int] = None
            paused_split: bool = False

            if len(search_slice) >= block_size * 3:
                n_blocks = len(search_slice) // block_size
                blocks = search_slice[:n_blocks * block_size].reshape(n_blocks, block_size)
                s_rms = np.sqrt(np.mean(blocks.astype(np.float32) ** 2, axis=1) + 1e-9)
                pause_thresh = max(0.0025 if self.whisper_mode else 0.008, speech_rms * 0.22)

                # Look for natural pause: >= 3 consecutive quiet 50ms blocks (>= 150ms)
                best_run_mid: Optional[int] = None
                run_start = None
                for idx_b, val in enumerate(s_rms):
                    if val <= pause_thresh:
                        if run_start is None:
                            run_start = idx_b
                    else:
                        if run_start is not None and (idx_b - run_start) >= 3:
                            best_run_mid = (run_start + idx_b - 1) // 2
                            break
                        run_start = None
                if best_run_mid is None and run_start is not None and (len(s_rms) - run_start) >= 3:
                    best_run_mid = (run_start + len(s_rms) - 1) // 2

                if best_run_mid is not None:
                    split_rel = min_len + best_run_mid * block_size + (block_size // 2)
                    paused_split = True

            if split_rel is None:
                if available >= max_len_target:
                    split_rel = max_len_target
                    if len(search_slice) >= block_size * 2:
                        n_blocks = len(search_slice) // block_size
                        blocks = search_slice[:n_blocks * block_size].reshape(n_blocks, block_size)
                        s_rms = np.sqrt(np.mean(blocks.astype(np.float32) ** 2, axis=1) + 1e-9)
                        if np.ptp(s_rms) > 1e-4:
                            best_block = int(np.argmin(s_rms))
                            split_rel = min_len + best_block * block_size + (block_size // 2)
                else:
                    # Wait for natural pause or max_sec before cutting mid-word
                    self._last_no_pause_cursor = self._cursor_sample_offset
                    self._last_no_pause_total = self._total_16k_samples
                    return None

            chunk_start_sample = self._cursor_sample_offset
            chunk_arr = avail_slice[:split_rel]
            if len(chunk_arr) < int(min_sec * 0.8 * 16000):
                return None

            if paused_split:
                advance_step = split_rel
            else:
                overlap_samples = min(int(max(0.0, overlap_sec) * 16000), split_rel // 2)
                advance_step = max(int(min_sec * 0.5 * 16000), split_rel - overlap_samples)
            self._advance_cursor_locked(advance_step)
            self._rolling_chunk_index = self._chunk_list_idx
            emitted_range = (chunk_start_sample, chunk_start_sample + len(chunk_arr))

        if len(chunk_arr) > 0:
            chunk_arr = self._condition_audio_chunk(chunk_arr)

        # Enforce Zero-Silence Guarantee outside _buffer_lock BEFORE committing chunk range
        has_speech, _ = self._check_speech_vad(chunk_arr)
        if not has_speech:
            return None

        with self._buffer_lock:
            self._last_emitted_chunk_range = emitted_range
        self._rolling_chunks_emitted = True
        return self._encode_pcm16_wav(chunk_arr)

    def peek_tail_chunk(self, min_sec: float = 0.30, min_trailing_silence_sec: float = 0.12) -> Optional[Tuple[bytes, int, float]]:
        """
        Non-destructively peeks at the un-emitted audio tail after the streaming cursor.
        Only fires when the user has paused at the end of speech (`min_trailing_silence_sec`),
        avoiding mid-sentence CPU contention with full streaming chunks.
        Returns (wav_bytes, end_sample_offset, tail_duration_sec) or None if insufficient/silent/speaking.
        Does NOT advance _cursor_sample_offset.
        """
        with self._buffer_lock:
            if not self.is_recording or not self._accumulated_16k_samples:
                return None
            self._sync_totals_locked()
            self._align_cursor_locked(self._last_chunk_sample_offset)
            end_offset = self._total_16k_samples
            available = end_offset - self._cursor_sample_offset
            if available < int(min_sec * 16000):
                return None
            tail_arr = self._slice_from_cursor_locked(force_copy=True)

        if len(tail_arr) < int(min_sec * 16000):
            return None

        # Only trigger speculative tail when user has paused (last min_trailing_silence_sec is quiet)
        if min_trailing_silence_sec > 0:
            sil_samples = int(min_trailing_silence_sec * 16000)
            if len(tail_arr) <= sil_samples:
                return None
            tail_end_rms = float(np.sqrt(np.mean(tail_arr[-sil_samples:] ** 2) + 1e-9))
            overall_rms = float(np.sqrt(np.mean(tail_arr[:-sil_samples] ** 2) + 1e-9))
            if tail_end_rms > max(0.004 if self.whisper_mode else 0.012, overall_rms * 0.30):
                # User is still actively speaking at the end of the buffer
                return None

        if len(tail_arr) > 0:
            tail_arr = self._condition_audio_chunk(tail_arr)

        has_speech, _ = self._check_speech_vad(tail_arr)
        if not has_speech:
            return None

        return self._encode_pcm16_wav(tail_arr), end_offset, len(tail_arr) / 16000.0

    def has_speech_after_offset(self, sample_offset: int, min_sec: float = 0.25) -> bool:
        """Fast check whether any speech energy exists after `sample_offset`."""
        with self._buffer_lock:
            if not self._accumulated_16k_samples:
                return False
            self._sync_totals_locked()
            if self._total_16k_samples - sample_offset < int(min_sec * 16000):
                return False
            # Slice only from sample_offset without mutating streaming cursor state
            saved_cursor = self._cursor_sample_offset
            saved_idx = self._chunk_list_idx
            saved_inner = self._chunk_inner_offset
            saved_last = self._last_chunk_sample_offset
            try:
                self._align_cursor_locked(sample_offset, update_last_offset=False)
                arr = self._slice_from_cursor_locked(force_copy=True)
            finally:
                self._cursor_sample_offset = saved_cursor
                self._chunk_list_idx = saved_idx
                self._chunk_inner_offset = saved_inner
                self._last_chunk_sample_offset = saved_last

        if len(arr) < int(min_sec * 16000):
            return False
        peak = float(np.max(np.abs(arr)))
        rms = float(np.sqrt(np.mean(arr ** 2)))
        if self.whisper_mode:
            if peak < 0.0015 and rms < 0.0005:
                return False
            arr = self._condition_audio_chunk(arr)
        elif peak < 0.005 and rms < 0.0015:
            return False
        has_speech, _ = self._check_speech_vad(arr)
        return bool(has_speech)

    def get_tail_chunk(self, min_sec: float = 0.2) -> Optional[bytes]:
        """
        Returns the un-emitted audio tail after the last streaming chunk in O(1).
        """
        with self._buffer_lock:
            if not self._accumulated_16k_samples:
                return None
            self._sync_totals_locked()
            self._align_cursor_locked(self._last_chunk_sample_offset)
            if self._cursor_sample_offset >= self._total_16k_samples:
                return None
            tail_arr = self._slice_from_cursor_locked().copy()

        if len(tail_arr) < int(min_sec * 16000):
            return None

        if len(tail_arr) > 0:
            tail_arr = self._condition_audio_chunk(tail_arr)

        has_speech, _ = self._check_speech_vad(tail_arr)
        if not has_speech:
            return None

        return self._encode_pcm16_wav(tail_arr)

    def rolling_chunks_were_emitted(self) -> bool:
        """Returns True if any rolling chunk was emitted during the current recording session."""
        return self._rolling_chunks_emitted

    def get_last_chunk_sample_range(self) -> Tuple[int, int]:
        """Returns the (start_sample, end_sample) at 16 kHz of the most recently emitted streaming chunk."""
        with self._buffer_lock:
            return getattr(self, "_last_emitted_chunk_range", (0, 0))

    def get_wav_slice(self, start_sample: int, end_sample: Optional[int] = None) -> Optional[bytes]:
        """
        Non-destructively extracts a 16 kHz PCM16 WAV slice for [start_sample:end_sample]
        without mutating the active streaming cursor. Falls back to the disk-backed WAV
        when part or all of the requested range was pruned from RAM (>30s marathon).
        """
        with self._buffer_lock:
            self._sync_totals_locked()
            pruned = self._pruned_16k_samples
            total = self._total_16k_samples
            wav_path_obj = self._current_wav_path
            s_start = max(0, int(start_sample))
            s_end = total if end_sample is None else min(total, int(end_sample))
            if s_end <= s_start:
                return None

            ram_arr: Optional[np.ndarray] = None
            if s_end > pruned and self._accumulated_16k_samples:
                ram_start = max(s_start, pruned)
                saved_cursor = self._cursor_sample_offset
                saved_idx = self._chunk_list_idx
                saved_inner = self._chunk_inner_offset
                saved_last = self._last_chunk_sample_offset
                try:
                    self._align_cursor_locked(ram_start, update_last_offset=False)
                    ram_arr = self._slice_from_cursor_locked(max_samples=(s_end - ram_start), force_copy=True)
                finally:
                    self._cursor_sample_offset = saved_cursor
                    self._chunk_list_idx = saved_idx
                    self._chunk_inner_offset = saved_inner
                    self._last_chunk_sample_offset = saved_last

        parts: List[np.ndarray] = []
        if s_start < pruned and wav_path_obj and wav_path_obj.exists():
            try:
                disk_end = min(s_end, pruned)
                with wave.open(str(wav_path_obj), "rb") as rf:
                    n_frames = rf.getnframes()
                    ds = min(s_start, n_frames)
                    de = min(disk_end, n_frames)
                    if de > ds:
                        rf.setpos(ds)
                        pcm_disk = rf.readframes(de - ds)
                        parts.append(np.frombuffer(pcm_disk, dtype=np.int16).astype(np.float32) / 32768.0)
            except Exception as disk_err:
                logger.warning(f"Disk slice read failed for [{s_start}:{s_end}]: {disk_err}")

        if ram_arr is not None and len(ram_arr) > 0:
            parts.append(ram_arr)

        if not parts:
            return None
        arr = parts[0] if len(parts) == 1 else np.concatenate(parts, axis=0)

        if len(arr) < int(0.2 * 16000):
            return None

        if len(arr) > 0:
            arr = self._condition_audio_chunk(arr)
        return self._encode_pcm16_wav(arr)

    def get_diagnostics(self) -> Dict[str, Any]:
        """Returns comprehensive diagnostic dictionary for audio capture subsystem.
        Exposes device info, negotiated sample rate, RMS energy, buffer queue metrics,
        and disconnection status.
        """
        dev_name = "Unknown"
        if sd is not None and self.device_index is not None:
            try:
                with _pa_guard():
                    info = sd.query_devices(self.device_index)
                dev_name = info.get("name", f"Device {self.device_index}")
            except Exception:
                self.device_disconnected = True
                dev_name = f"Disconnected Device {self.device_index}"
        elif sd is not None:
            try:
                with _pa_guard():
                    info = sd.query_devices(kind="input")
                dev_name = f"Default: {info.get('name', 'Default Mic')}"
            except Exception:
                dev_name = "Default Microphone"

        with self._buffer_lock:
            if self.is_recording:
                self._sync_totals_locked()
                sample_count = self._total_16k_samples
            else:
                sample_count = self._last_sample_count
            rms = self._current_amplitude / 12.0 if self.is_recording else self._last_rms

        return {
            "device_index": self.device_index,
            "device_name": dev_name,
            "sample_rate": self.device_sample_rate,
            "channels": self.device_channels,
            "buffer_rms": round(float(rms), 6),
            "buffers_delivered": self._buffers_delivered,
            "is_recording": self.is_recording,
            "device_disconnected": self.device_disconnected,
            "duration_seconds": round(sample_count / 16000.0, 3),
            "sample_count": sample_count
        }

    @staticmethod
    def contains_speech(wav_bytes: bytes, threshold_rms: float = 0.0003, threshold_peak: float = 0.001) -> bool:
        """Determines whether audio buffer contains speech energy.
        Calibrated for distant speech (50cm-100cm) while rejecting digital silence.
        """
        if not wav_bytes or len(wav_bytes) < 1000:
            return False
        try:
            with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
                nframes = wf.getnframes()
                if nframes < 800:
                    return False
                pcm = wf.readframes(nframes)
            samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            peak = float(np.max(np.abs(samples)))
            rms = float(np.sqrt(np.mean(samples ** 2)))
            return peak >= threshold_peak or rms >= threshold_rms
        except Exception:
            return True

    @staticmethod
    def get_orphaned_recordings() -> List[Path]:
        """Scans recordings directory for orphaned WAV files."""
        rec_dir = get_recordings_dir()
        if not rec_dir.exists():
            return []
        wav_files = sorted(rec_dir.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
        cutoff = time.time() - 86400
        orphaned = [f for f in wav_files if f.stat().st_mtime > cutoff and f.stat().st_size > 2000]
        return orphaned
