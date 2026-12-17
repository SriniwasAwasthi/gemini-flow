"""
Neural Speech Denoiser ONNX Model Downloader & Validator for Gemini Flow.
Downloads and validates the lightweight sherpa-onnx GTCRN speech enhancement ONNX model
into models/rnnoise/gtcrn_simple.onnx so NoiseSuppressor activates neural denoising
automatically when present, while keeping the SNR-aware Wiener fallback intact.
"""
import argparse
import hashlib
import logging
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger("GeminiFlow.RNNoiseModel")

DEFAULT_DENOISER_URLS = [
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/gtcrn_simple.onnx",
]


def get_rnnoise_model_path(project_root: Optional[Path] = None) -> Path:
    root = project_root or Path(__file__).resolve().parent.parent
    return root / "models" / "rnnoise" / "gtcrn_simple.onnx"


def validate_rnnoise_onnx(model_path: Path) -> Tuple[bool, str]:
    """Validates that an ONNX speech-denoiser model loads cleanly and supports audio inference."""
    if not model_path.exists() or not model_path.is_file():
        return False, f"Model file does not exist: {model_path}"
    if model_path.stat().st_size < 1024:
        return False, f"Model file is unexpectedly small ({model_path.stat().st_size} bytes)"

    if "gtcrn" in model_path.name.lower():
        try:
            import numpy as np
            import sherpa_onnx
            cfg = sherpa_onnx.OfflineSpeechDenoiserConfig(
                model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
                    gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=str(model_path)),
                    num_threads=2,
                    provider="cpu",
                )
            )
            denoiser = sherpa_onnx.OfflineSpeechDenoiser(cfg)
            out = denoiser.run(np.zeros(1600, dtype=np.float32).tolist(), 16000)
            if out is None or len(getattr(out, "samples", [])) == 0:
                return False, "GTCRN denoiser returned empty samples on test buffer."
            return True, f"Valid GTCRN neural denoiser ONNX ({model_path.stat().st_size} bytes, sr={out.sample_rate})"
        except Exception as exc:
            return False, f"GTCRN sherpa-onnx validation failed: {exc}"

    try:
        import onnxruntime as ort
        sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        inputs = sess.get_inputs()
        if not inputs:
            return False, "ONNX model exposes zero inputs."
        shape = inputs[0].shape
        if len(shape) == 1:
            return True, f"Valid 1D RNNoise ONNX model (shape={shape})"
        if len(shape) == 2 and shape[1] in (480, 320, 160, None):
            return True, f"Valid frame-based RNNoise ONNX model (shape={shape})"
        return False, f"Unsupported RNNoise input shape: {shape}"
    except Exception as exc:
        return False, f"ONNX validation failed: {exc}"


def ensure_rnnoise_model(
    target_path: Optional[Path] = None,
    url: Optional[str] = None,
    expected_sha256: Optional[str] = None,
    timeout: float = 30.0,
) -> Tuple[bool, str]:
    """Downloads (if missing) and validates the neural denoiser ONNX model."""
    dest = target_path or get_rnnoise_model_path()
    if dest.exists():
        ok, msg = validate_rnnoise_onnx(dest)
        if ok:
            return True, msg
        logger.warning(f"Existing neural denoiser model invalid ({msg}); attempting fresh download.")

    dest.parent.mkdir(parents=True, exist_ok=True)
    urls = [url] if url else list(DEFAULT_DENOISER_URLS)
    import requests

    last_err = "No candidate URLs succeeded."
    for candidate_url in urls:
        try:
            resp = requests.get(candidate_url, timeout=(5.0, timeout), allow_redirects=True)
            if resp.status_code != 200 or len(resp.content) < 1024:
                last_err = f"HTTP {resp.status_code} from {candidate_url}"
                continue
            if expected_sha256:
                digest = hashlib.sha256(resp.content).hexdigest().lower()
                if digest != expected_sha256.strip().lower():
                    last_err = f"SHA-256 mismatch from {candidate_url}: {digest}"
                    continue
            tmp_dest = dest.with_suffix(".onnx.tmp")
            tmp_dest.write_bytes(resp.content)
            ok, msg = validate_rnnoise_onnx(tmp_dest)
            if ok:
                tmp_dest.replace(dest)
                return True, f"Downloaded and validated neural denoiser ONNX at {dest} ({msg})"
            tmp_dest.unlink(missing_ok=True)
            last_err = msg
        except Exception as exc:
            last_err = str(exc)

    return False, last_err


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Download and validate neural speech denoiser ONNX model.")
    parser.add_argument("--url", default=None, help="Optional custom ONNX download URL")
    parser.add_argument("--sha256", default=None, help="Optional expected SHA-256 checksum")
    args = parser.parse_args()
    success, message = ensure_rnnoise_model(url=args.url, expected_sha256=args.sha256)
    print(f"[{'OK' if success else 'FALLBACK'}] {message}")
    raise SystemExit(0 if success else 1)
