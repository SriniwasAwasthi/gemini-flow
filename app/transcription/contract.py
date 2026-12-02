"""
Common Transcription Contract for Gemini Flow.
Standardized interface across all 4 models:
1. gemini-2.5-flash
2. gemini-3.5-flash-lite
3. offline-whisper
4. ollama-gemma2 (offline-whisper ASR + Ollama Gemma 2B text cleanup)
"""
import uuid
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple, Union


STAGE_TIMING_KEYS: Tuple[str, ...] = (
    "capture_encode_ms",
    "resample_ms",
    "dsp_ms",
    "vad_ms",
    "chunk_split_ms",
    "asr_init_ms",
    "asr_upload_network_ms",
    "asr_inference_ms",
    "chunk_merge_ms",
    "vocab_ms",
    "quick_text_ms",
    "dictation_polish_ms",
    "pipeline_ms",
    "history_db_ms",
    "ui_delivery_ms",
    "post_speech_finalize_ms",
    "e2e_total_ms",
)


def new_request_id() -> str:
    """Generates a 12-character hex UUID for end-to-end pipeline correlation."""
    return uuid.uuid4().hex[:12]


def empty_stage_timings() -> Dict[str, float]:
    """Returns a fresh zero-initialized stage timings dictionary for all 17 pipeline stages."""
    return {key: 0.0 for key in STAGE_TIMING_KEYS}


def build_transcript_metadata(
    request_id: Optional[str] = None,
    chunk_id: Optional[Union[int, str]] = None,
    requested_model: str = "",
    model_used: str = "",
    fallback_occurred: bool = False,
    fallback_reason: Optional[str] = None,
    temperature: float = 0.0,
    mode: str = "",
    stage_timings_ms: Optional[Dict[str, float]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Builds a canonical Transcript.metadata dictionary preserving backward-compatible keys."""
    timings = empty_stage_timings()
    if isinstance(stage_timings_ms, dict):
        for k, v in stage_timings_ms.items():
            if v is not None:
                try:
                    timings[str(k)] = round(float(v), 3)
                except (TypeError, ValueError):
                    pass

    payload: Dict[str, Any] = {
        "request_id": str(request_id) if request_id else new_request_id(),
        "chunk_id": chunk_id,
        "requested_model": str(requested_model or ""),
        "model_used": str(model_used or ""),
        "fallback_occurred": bool(fallback_occurred),
        "fallback_reason": str(fallback_reason) if fallback_reason else None,
        "temperature": float(temperature),
        "mode": str(mode or ""),
        "stage_timings_ms": timings,
    }
    if isinstance(extra, dict) and extra:
        payload.update(extra)
    return payload


@dataclass
class Segment:
    start: float
    end: float
    text: str
    confidence: float = 1.0


@dataclass
class Transcript:
    text: str
    segments: List[Dict[str, Any]]
    audio_seconds: float
    covered_seconds: float
    model: str
    warnings: List[str] = field(default_factory=list)
    success: bool = True
    error_message: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.segments is None:
            self.segments = []
        if self.warnings is None:
            self.warnings = []
        if self.metadata is None:
            self.metadata = {}

    def attach_telemetry(
        self,
        request_id: Optional[str] = None,
        chunk_id: Optional[Union[int, str]] = None,
        requested_model: Optional[str] = None,
        model_used: Optional[str] = None,
        fallback_occurred: Optional[bool] = None,
        fallback_reason: Optional[str] = None,
        temperature: Optional[float] = None,
        mode: Optional[str] = None,
        stage_timings_ms: Optional[Dict[str, float]] = None,
        **extra: Any,
    ) -> "Transcript":
        """Merges canonical telemetry fields into Transcript.metadata without clobbering existing fallback info."""
        if self.metadata is None:
            self.metadata = {}

        if request_id is not None:
            self.metadata["request_id"] = str(request_id)
        elif "request_id" not in self.metadata:
            self.metadata["request_id"] = new_request_id()

        if chunk_id is not None:
            self.metadata["chunk_id"] = chunk_id

        if requested_model is not None and (requested_model != "" or "requested_model" not in self.metadata):
            self.metadata["requested_model"] = str(requested_model)

        if model_used is not None:
            self.metadata["model_used"] = str(model_used)
        elif "model_used" not in self.metadata:
            self.metadata["model_used"] = str(self.model or "")

        if fallback_occurred is not None:
            if fallback_occurred or "fallback_occurred" not in self.metadata:
                self.metadata["fallback_occurred"] = bool(fallback_occurred)
        elif "fallback_occurred" not in self.metadata:
            self.metadata["fallback_occurred"] = False

        if fallback_reason is not None:
            self.metadata["fallback_reason"] = str(fallback_reason)
        elif "fallback_reason" not in self.metadata:
            self.metadata["fallback_reason"] = None

        if temperature is not None:
            self.metadata["temperature"] = float(temperature)

        if mode is not None:
            self.metadata["mode"] = str(mode)

        if stage_timings_ms is not None:
            existing_timings = self.metadata.get("stage_timings_ms")
            merged_timings = empty_stage_timings()
            if isinstance(existing_timings, dict):
                for k, v in existing_timings.items():
                    if v is not None:
                        try:
                            merged_timings[str(k)] = round(float(v), 3)
                        except (TypeError, ValueError):
                            pass
            for k, v in stage_timings_ms.items():
                if v is not None:
                    try:
                        merged_timings[str(k)] = round(float(v), 3)
                    except (TypeError, ValueError):
                        pass
            self.metadata["stage_timings_ms"] = merged_timings

        for k, v in extra.items():
            self.metadata[k] = v

        return self

    @property
    def is_fully_covered(self) -> bool:
        """Verifies if the speech is covered within 1.5s of the total duration."""
        if self.audio_seconds <= 1.5:
            return True
        return self.covered_seconds >= (self.audio_seconds - 1.5)
