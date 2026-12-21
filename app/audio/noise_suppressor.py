"""
Noise Suppression and Audio Pre-Processing Module for Gemini Flow.
Provides real-time DSP noise gating, 80Hz high-pass filtering (AC hum / desk rumble removal),
Whisper Mode quiet speech amplification with soft-limiter saturation, and
silence gating to prevent downstream Whisper hallucinations.
"""
import logging
from typing import Tuple, Optional, Any
import numpy as np
from scipy import signal

logger = logging.getLogger("GeminiFlow.NoiseSuppressor")


class NoiseSuppressor:
    """
    Real-time noise suppressor and speech conditioner.
    Implements:
    - 4th-order Butterworth High-Pass Filter (80 Hz cutoff).
    - Spectral noise floor tracking and soft noise gate.
    - Whisper Mode soft-saturation gain boost for low-volume dictation.
    - Pre-VAD energy threshold verification.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        high_pass_hz: float = 85.0,
        gate_threshold_db: float = -42.0,
        whisper_mode: bool = False,
        whisper_gain_db: float = 10.5,  # +10.5 dB (~3.35x) soft-limited boost (+9 to +12 dB range)
        clean_snr_bypass_db: float = 22.0,
    ):
        self.sample_rate = sample_rate
        self.high_pass_hz = high_pass_hz
        self.gate_threshold_db = gate_threshold_db
        self.whisper_mode = whisper_mode
        self.whisper_gain_db = whisper_gain_db
        self.clean_snr_bypass_db = clean_snr_bypass_db

        # Pre-compute Butterworth SOS filter for 16 kHz
        try:
            self._hp_sos = signal.butter(
                4, self.high_pass_hz, btype="highpass", fs=self.sample_rate, output="sos"
            )
        except Exception as e:
            logger.warning(f"Failed to pre-compute Butterworth SOS filter: {e}")
            self._hp_sos = None

        # Exponential moving average for noise floor estimation
        self._noise_floor_rms: float = 0.005
        self._alpha_noise: float = 0.05
        self._gtcrn_denoiser: Optional[Any] = None
        self._rnnoise_session = self._load_optional_rnnoise_onnx()
        if (
            self._rnnoise_session is not None
            and hasattr(self._rnnoise_session, "run")
            and not hasattr(self._rnnoise_session, "get_inputs")
        ):
            self._gtcrn_denoiser = self._rnnoise_session
            self._rnnoise_session = None

    def reset_noise_floor(self, default_rms: float = 0.005) -> None:
        """Resets tracked ambient noise floor at the start of a new capture session."""
        self._noise_floor_rms = float(default_rms)

    def estimate_snr_db(self, audio: np.ndarray) -> float:
        """
        Estimates speech-to-noise ratio (dB) from 20 ms frame RMS percentiles
        and gently adapts the persistent noise floor estimate from quiet frames.
        """
        if audio is None or len(audio) < 640:
            return 0.0
        x = np.asarray(audio, dtype=np.float32)
        frame_len = max(160, int(self.sample_rate * 0.02))
        n_frames = len(x) // frame_len
        if n_frames < 3:
            return 0.0
        frames = x[:n_frames * frame_len].reshape(n_frames, frame_len)
        frame_rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
        speech_rms = float(np.percentile(frame_rms, 90))
        quiet_rms = float(np.percentile(frame_rms, 10))
        if quiet_rms > 1e-6 and quiet_rms < speech_rms * 0.65:
            self._noise_floor_rms = (
                (1.0 - self._alpha_noise) * self._noise_floor_rms + self._alpha_noise * quiet_rms
            )
        noise_ref = max(quiet_rms, min(self._noise_floor_rms, speech_rms), 1e-6)
        if speech_rms <= noise_ref:
            return 0.0
        return float(20.0 * np.log10(speech_rms / noise_ref))

    def should_bypass_denoise(self, audio: np.ndarray) -> bool:
        """
        Returns True when microphone input already has high SNR (>= clean_snr_bypass_db)
        and low ambient floor (< 0.006), bypassing heavy neural/spectral denoising to preserve crisp consonants.
        """
        if audio is None or len(audio) < 640:
            return False
        snr_db = self.estimate_snr_db(audio)
        return snr_db >= self.clean_snr_bypass_db and self._noise_floor_rms < 0.006

    def _apply_rnnoise_onnx(self, audio: np.ndarray) -> Optional[np.ndarray]:
        """Runs optional local neural denoiser (GTCRN via sherpa-onnx or RNNoise ONNX)."""
        if audio is None or len(audio) == 0:
            return None
        if self._gtcrn_denoiser is not None:
            try:
                x = np.asarray(audio, dtype=np.float32)
                denoised = self._gtcrn_denoiser.run(x.tolist(), self.sample_rate)
                out_arr = np.asarray(getattr(denoised, "samples", []), dtype=np.float32)
                if len(out_arr) > 0:
                    if len(out_arr) > len(x):
                        out_arr = out_arr[:len(x)]
                    elif len(out_arr) < len(x):
                        out_arr = np.pad(out_arr, (0, len(x) - len(out_arr)))
                    return np.clip(out_arr, -1.0, 1.0).astype(np.float32)
            except Exception as gt_ex:
                logger.debug(f"GTCRN neural denoiser fallback to Wiener denoiser: {gt_ex}")
            return None
        if self._rnnoise_session is None:
            return None
        try:
            inp_meta = self._rnnoise_session.get_inputs()[0]
            inp_name = inp_meta.name
            shape = inp_meta.shape
            x = np.asarray(audio, dtype=np.float32)
            if len(shape) == 1:
                out = self._rnnoise_session.run(None, {inp_name: x})[0]
                return np.clip(np.asarray(out, dtype=np.float32).reshape(-1), -1.0, 1.0)
            if len(shape) == 2 and (shape[1] in (480, 160, 320, None)):
                hop = int(shape[1]) if isinstance(shape[1], int) and shape[1] > 0 else 480
                pad = (-len(x)) % hop
                x_pad = np.pad(x, (0, pad)) if pad else x
                frames = x_pad.reshape(-1, hop)
                out = self._rnnoise_session.run(None, {inp_name: frames})[0]
                rec = np.asarray(out, dtype=np.float32).reshape(-1)[:len(x)]
                return np.clip(rec, -1.0, 1.0)
        except Exception as ex:
            logger.debug(f"RNNoise ONNX execution fallback to Wiener denoiser: {ex}")
        return None

    @staticmethod
    def validate_rnnoise_onnx_session(session: Any) -> Tuple[bool, str]:
        """Verifies an ONNX InferenceSession exposes a supported 1D or frame-based speech input shape."""
        if session is None:
            return False, "Session is None"
        try:
            inputs = session.get_inputs()
            if not inputs:
                return False, "ONNX model has no inputs"
            shape = inputs[0].shape
            if len(shape) == 1:
                return True, f"1D input shape={shape}"
            if len(shape) == 2 and (shape[1] in (480, 320, 160, None)):
                return True, f"2D frame input shape={shape}"
            return False, f"Unsupported input shape={shape}"
        except Exception as exc:
            return False, f"Shape inspection failed: {exc}"

    def has_rnnoise_model(self) -> bool:
        """Returns True when a validated local neural denoiser (GTCRN or RNNoise ONNX) is loaded."""
        return (self._rnnoise_session is not None) or (self._gtcrn_denoiser is not None)

    @classmethod
    def _load_optional_rnnoise_onnx(cls) -> Optional[Any]:
        """Loads and validates an optional local neural denoiser ONNX model if present in models/rnnoise/."""
        try:
            from pathlib import Path
            rn_dir = Path(__file__).resolve().parent.parent.parent / "models" / "rnnoise"
            if rn_dir.exists():
                candidates = sorted(rn_dir.glob("*.onnx"))
                for cand in candidates:
                    if "gtcrn" in cand.name.lower():
                        try:
                            import sherpa_onnx
                            cfg = sherpa_onnx.OfflineSpeechDenoiserConfig(
                                model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
                                    gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=str(cand)),
                                    num_threads=2,
                                    provider="cpu",
                                )
                            )
                            denoiser = sherpa_onnx.OfflineSpeechDenoiser(cfg)
                            logger.info(f"Loaded validated GTCRN neural speech denoiser: {cand.name}")
                            return denoiser
                        except Exception as gt_load_err:
                            logger.warning(f"Failed loading GTCRN ONNX '{cand.name}': {gt_load_err}")
                if candidates:
                    import onnxruntime as ort
                    for cand in candidates:
                        if "gtcrn" in cand.name.lower():
                            continue
                        try:
                            sess = ort.InferenceSession(str(cand), providers=["CPUExecutionProvider"])
                            valid, detail = cls.validate_rnnoise_onnx_session(sess)
                            if valid:
                                logger.info(f"Loaded validated RNNoise ONNX denoiser: {cand.name} ({detail})")
                                return sess
                            logger.warning(f"Skipping incompatible RNNoise ONNX '{cand.name}': {detail}")
                        except Exception as load_err:
                            logger.warning(f"Failed loading RNNoise ONNX '{cand.name}': {load_err}")
        except Exception as ex:
            logger.debug(f"Neural denoiser ONNX discovery note: {ex}")
        logger.debug("Neural denoiser ONNX not present in models/rnnoise/; using SNR-aware Wiener spectral denoiser.")
        return None

    def apply_spectral_denoise(
        self,
        audio: np.ndarray,
        floor_gain: float = 0.16,
        alpha_dd: float = 0.90
    ) -> np.ndarray:
        """
        RNNoise-inspired Decision-Directed Ephraim-Malah Wiener Spectral Denoiser.
        Suppresses stationary & non-stationary background noise across STFT bands
        while preserving harmonic speech formants and unvoiced consonants (/s/, /t/, /f/).
        Guards clean/constant signals by estimating noise PSD strictly from low-energy frames.
        """
        if audio is None or len(audio) < 640:
            return audio.astype(np.float32) if audio is not None else np.zeros((0,), dtype=np.float32)

        x = np.asarray(audio, dtype=np.float32)
        if not np.all(np.isfinite(x)):
            x = np.nan_to_num(x, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32)

        rms_in = float(np.sqrt(np.mean(x ** 2) + 1e-12))
        if rms_in < 1e-6:
            return x

        try:
            nperseg = 512
            noverlap = 352  # 160-sample (10ms) hop at 16kHz
            _, _, Zxx = signal.stft(x, fs=self.sample_rate, window="hann", nperseg=nperseg, noverlap=noverlap)
            mag = np.abs(Zxx)
            power = mag ** 2  # shape: (F, T)
            n_frames = power.shape[1]
            if n_frames < 4:
                return x

            frame_rms = np.sqrt(np.mean(power, axis=0) + 1e-12)
            med_rms = float(np.median(frame_rms))
            max_rms = float(np.percentile(frame_rms, 95))
            min_rms = float(np.percentile(frame_rms, 5))
            # Only estimate ambient noise floor if the clip actually has quiet background variation
            if max_rms <= max(min_rms * 1.6, 1e-9):
                return x
            quiet_mask = frame_rms <= max(med_rms * 0.65, min_rms * 1.4)
            # Need at least 2 quiet frames (and not 100% of frames) to estimate noise without attenuating constant signals
            if int(np.sum(quiet_mask)) < 2 or int(np.sum(quiet_mask)) >= n_frames:
                return x
            quiet_power = power[:, quiet_mask]
            noise_psd = np.median(quiet_power, axis=1, keepdims=True)
            quiet_est = float(np.mean(frame_rms[quiet_mask]))
            self._noise_floor_rms = (
                (1.0 - self._alpha_noise) * self._noise_floor_rms + self._alpha_noise * quiet_est
            )

            noise_psd = np.maximum(noise_psd, 1e-12)
            # Decision-directed a-priori SNR estimation across frames
            gains = np.ones_like(power, dtype=np.float32)
            prev_post_snr = np.ones((power.shape[0],), dtype=np.float32)
            prev_gain = np.ones((power.shape[0],), dtype=np.float32)

            for t_idx in range(n_frames):
                gamma = power[:, t_idx] / noise_psd[:, 0]
                xi = alpha_dd * (prev_gain ** 2) * prev_post_snr + (1.0 - alpha_dd) * np.maximum(gamma - 1.0, 0.0)
                g_t = xi / (1.0 + xi + 1e-12)
                g_t = np.clip(g_t, floor_gain, 1.0).astype(np.float32)
                # Smooth gain slightly across adjacent frequency bins to avoid musical noise
                if len(g_t) >= 3:
                    g_t[1:-1] = 0.2 * g_t[:-2] + 0.6 * g_t[1:-1] + 0.2 * g_t[2:]
                gains[:, t_idx] = g_t
                prev_gain = g_t
                prev_post_snr = np.minimum(gamma, 50.0)

            Zxx_clean = Zxx * gains
            _, x_rec = signal.istft(Zxx_clean, fs=self.sample_rate, window="hann", nperseg=nperseg, noverlap=noverlap)
            x_out = x_rec[:len(x)].astype(np.float32)
            if len(x_out) < len(x):
                x_out = np.pad(x_out, (0, len(x) - len(x_out))).astype(np.float32)
            return np.clip(x_out, -1.0, 1.0).astype(np.float32)
        except Exception as ex:
            logger.debug(f"Spectral denoise fallback: {ex}")
            return x

    def filter_highpass(self, audio: np.ndarray) -> np.ndarray:
        """Applies 80 Hz high-pass Butterworth filter to strip DC offset and sub-audible hum."""
        if audio is None or len(audio) < 32 or self._hp_sos is None:
            return audio
        try:
            return signal.sosfilt(self._hp_sos, audio).astype(np.float32)
        except Exception as e:
            logger.debug(f"Highpass filter fallback: {e}")
            return audio

    def apply_soft_noise_gate(
        self,
        audio: np.ndarray,
        threshold_db: Optional[float] = None,
        attenuation_db: float = -14.0
    ) -> np.ndarray:
        """
        Applies a smooth soft noise gate to suppress background fan hiss and room reverberation.
        Unlike a hard gate which creates audio clicking, this uses a smooth sigmoid attenuation curve.
        """
        if audio is None or len(audio) == 0:
            return audio

        th_db = threshold_db if threshold_db is not None else self.gate_threshold_db
        linear_threshold = 10.0 ** (th_db / 20.0)
        rms = float(np.sqrt(np.mean(audio ** 2) + 1e-9))

        # Update noise floor estimate when energy is low
        if rms < linear_threshold * 1.5:
            self._noise_floor_rms = (
                (1.0 - self._alpha_noise) * self._noise_floor_rms + self._alpha_noise * rms
            )

        # Calculate frame envelope
        envelope = np.abs(audio)
        # Smoothing window ~10ms (160 samples at 16kHz)
        win_size = min(len(audio), int(self.sample_rate * 0.01))
        if win_size > 4:
            kernel = np.ones(win_size) / win_size
            smooth_env = np.convolve(envelope, kernel, mode="same")
        else:
            smooth_env = envelope

        # Soft sigmoid gain mask: values above threshold get gain ~1.0; below get attenuation
        scale = 10.0 / (linear_threshold + 1e-6)
        exp_arg = np.clip(-scale * (smooth_env - linear_threshold), -60.0, 60.0)
        gain = 1.0 / (1.0 + np.exp(exp_arg))
        min_gain = 10.0 ** (attenuation_db / 20.0)  # e.g. -14dB ~ 0.20
        effective_gain = min_gain + (1.0 - min_gain) * gain

        return (audio * effective_gain).astype(np.float32)

    def apply_whisper_mode_gain(
        self,
        audio: np.ndarray,
        gain_db: Optional[float] = None
    ) -> np.ndarray:
        """
        Whisper Mode: Boosts quiet speech (+9dB to +12dB) with hyperbolic tangent (tanh)
        soft limiter, gated by frame-level speech SNR so paused whispers are boosted cleanly
        while stationary background fan hiss is never amplified into phantom words.
        """
        if audio is None or len(audio) == 0:
            return audio

        x = np.asarray(audio, dtype=np.float32)
        peak = float(np.max(np.abs(x)))
        whole_rms = float(np.sqrt(np.mean(x ** 2) + 1e-9))

        # Measure active speech frames (90th percentile 20ms frame RMS) so pauses/silence don't suppress whisper boost
        if len(x) >= 640:
            frame_len = max(160, int(self.sample_rate * 0.02))
            n_frames = len(x) // frame_len
            frames = x[:n_frames * frame_len].reshape(n_frames, frame_len)
            frame_rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
            speech_rms = float(np.percentile(frame_rms, 90))
            quiet_rms = float(np.percentile(frame_rms, 10))
        else:
            speech_rms = whole_rms
            quiet_rms = whole_rms

        if peak < 0.0012 and speech_rms < 0.0005:
            return x
        if quiet_rms > 1e-5 and speech_rms < max(0.0015, quiet_rms * 1.35) and speech_rms < self._noise_floor_rms * 1.2:
            return x
        if len(x) < 640 and speech_rms < max(0.0015, self._noise_floor_rms * 1.2):
            return x

        g_db = gain_db if gain_db is not None else self.whisper_gain_db
        linear_gain = min(10.0 ** (g_db / 20.0), 2.5)

        boosted = x * linear_gain
        # Soft-saturating tanh limiter keeps amplitudes bounded in [-0.98, 0.98]
        limited = np.tanh(boosted) * 0.98
        return limited.astype(np.float32)

    def process(
        self,
        audio: np.ndarray,
        is_whisper_mode: Optional[bool] = None,
        apply_gate: bool = True,
        apply_denoise: bool = True,
        bypass_clean_denoise: bool = True,
    ) -> Tuple[np.ndarray, bool, float]:
        """
        Full conditioning pipeline:
        1. 80 Hz high-pass filtering
        2. RNNoise ONNX or SNR-aware spectral Wiener denoising (skipped on clean mics)
        3. Soft noise gate
        4. Optional Whisper Mode gain boost
        Returns (conditioned_audio, contains_speech, rms).
        """
        if audio is None or len(audio) == 0:
            return np.zeros((0,), dtype=np.float32), False, 0.0

        # Step 1: Strip low-frequency room and electrical noise
        conditioned = self.filter_highpass(audio)

        # Step 2: Update ambient noise-floor tracker & run neural/Wiener denoiser (skip on high-SNR clean mics)
        if apply_denoise:
            clean_mic = bypass_clean_denoise and self.should_bypass_denoise(conditioned)
            if not bypass_clean_denoise:
                # Always adapt quiet-frame noise floor even when clean bypass is explicitly disabled
                self.estimate_snr_db(conditioned)
            if not clean_mic:
                rn_out = self._apply_rnnoise_onnx(conditioned) if (self._rnnoise_session is not None or self._gtcrn_denoiser is not None) else None
                if rn_out is not None:
                    conditioned = rn_out
                else:
                    conditioned = self.apply_spectral_denoise(conditioned)

        # Step 3: Soft noise gate
        if apply_gate:
            conditioned = self.apply_soft_noise_gate(conditioned)

        # Step 4: Whisper Mode boost if enabled
        active_whisper = is_whisper_mode if is_whisper_mode is not None else self.whisper_mode
        if active_whisper:
            conditioned = self.apply_whisper_mode_gain(conditioned)

        # Step 5: Metrics and speech presence
        rms = float(np.sqrt(np.mean(conditioned ** 2) + 1e-9))
        peak = float(np.max(np.abs(conditioned))) if len(conditioned) > 0 else 0.0

        # Speech threshold: must have energy above ambient noise floor
        speech_threshold = max(0.006, self._noise_floor_rms * 1.8)
        contains_speech = (rms >= speech_threshold) and (peak >= 0.02)

        return conditioned, contains_speech, rms


def condition_audio_for_transcription(
    audio_16k: np.ndarray,
    whisper_mode: bool = False,
    gate_threshold_db: float = -42.0,
    suppressor: Optional[NoiseSuppressor] = None,
) -> Tuple[np.ndarray, bool, float]:
    """Convenience helper for conditioning 16kHz mono audio before VAD and ASR."""
    if suppressor is None:
        suppressor = NoiseSuppressor(
            sample_rate=16000,
            gate_threshold_db=gate_threshold_db,
            whisper_mode=whisper_mode
        )
    else:
        suppressor.whisper_mode = whisper_mode
        suppressor.gate_threshold_db = gate_threshold_db
    return suppressor.process(audio_16k)
