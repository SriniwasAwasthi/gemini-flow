"""
Intelligent Model Router for Gemini Flow.
Curated to the fastest, production-verified models:
1. gemini-2.5-flash (Dedicated Multimodal Speech & Text — Ultra-Fast < 1.5s)
2. gemini-3.5-flash-lite (Lowest Latency < 1.0s)
3. offline-whisper (Offline Whisper AI - 100% Local On-Device)
4. ollama-gemma2 (Ollama Gemma 2B - 100% Local GPU Offline Brain)
"""
import logging
from dataclasses import dataclass
from typing import Dict, List, Optional

logger = logging.getLogger("GeminiFlow.ModelRouter")


@dataclass
class ModelMetadata:
    model_name: str
    display_name: str
    speed_rating: int  # 1 to 5 stars
    typical_latency: str
    punctuation_style: str
    reasoning_capability: str  # "low", "balanced", "high", "deep"
    technical_capability: str  # "standard", "high", "expert"
    recommended_tasks: List[str]
    availability: str = "healthy"  # "healthy", "degraded", "unavailable"


MODEL_REGISTRY: Dict[str, ModelMetadata] = {
    "groq-whisper-turbo": ModelMetadata(
        model_name="groq-whisper-turbo",
        display_name="Groq Whisper Turbo (Ultra-Low Latency < 0.25s — Groq LPU)",
        speed_rating=5,
        typical_latency="< 0.25s",
        punctuation_style="Near-instant cloud transcription powered by Groq LPU silicon",
        reasoning_capability="high",
        technical_capability="expert",
        recommended_tasks=["Instant dictation", "Ultra-fast voice notes", "Zero-lag typing"]
    ),
    "moonshine-onnx": ModelMetadata(
        model_name="moonshine-onnx",
        display_name="Moonshine ONNX (Sub-100ms Edge Dictation — Low Compute)",
        speed_rating=5,
        typical_latency="< 0.10s",
        punctuation_style="Edge on-device speech recognition without internet dependency",
        reasoning_capability="balanced",
        technical_capability="high",
        recommended_tasks=["Offline dictation", "Low compute edge speech", "Zero cloud latency"]
    ),
    "gemini-2.5-flash": ModelMetadata(
        model_name="gemini-2.5-flash",
        display_name="Gemini 2.5 Flash (Flagship Speech & Multimodal — Ultra Fast — Recommended)",
        speed_rating=5,
        typical_latency="< 1.5s",
        punctuation_style="Dedicated audio transcription, verbatim accuracy, rich formatting",
        reasoning_capability="high",
        technical_capability="expert",
        recommended_tasks=["Speech Dictation", "Voice Notes", "Technical Audio", "Meeting Notes"]
    ),
    "gemini-3.5-flash-lite": ModelMetadata(
        model_name="gemini-3.5-flash-lite",
        display_name="Gemini 3.5 Flash-Lite (Lowest Latency < 1.0s)",
        speed_rating=5,
        typical_latency="< 1.0s",
        punctuation_style="Rapid streaming transcription, clean formatting",
        reasoning_capability="high",
        technical_capability="high",
        recommended_tasks=["Instant dictation", "Text transformations", "Fast short notes"]
    ),
    "offline-whisper": ModelMetadata(
        model_name="offline-whisper",
        display_name="Offline Whisper AI (100% On-Device / Faster-Whisper)",
        speed_rating=5,
        typical_latency="~0.3s – 1.4s",
        punctuation_style="Direct local speech transcription + on-device AI Polish Brain, 100% offline privacy",
        reasoning_capability="balanced",
        technical_capability="high",
        recommended_tasks=["Offline dictation", "Airplane mode", "Zero latency local notes"]
    ),
    "ollama-qwen3": ModelMetadata(
        model_name="ollama-qwen3",
        display_name="Ollama Qwen 3 1.7B (100% Local GPU Offline Brain)",
        speed_rating=5,
        typical_latency="< 0.20s",
        punctuation_style="Direct local Qwen 3 1.7B (think: false) grammar, tense & punctuation refinement + on-device AI Polish Brain fallback",
        reasoning_capability="high",
        technical_capability="high",
        recommended_tasks=["100% Offline Dictation", "Local AI Polish", "Zero API Key"]
    ),
    "ollama-gemma2": ModelMetadata(
        model_name="ollama-gemma2",
        display_name="Ollama Gemma 2B (100% Local GPU Offline Brain)",
        speed_rating=5,
        typical_latency="~0.4s – 1.2s",
        punctuation_style="Direct local LLM text refinement + on-device AI Polish Brain fallback, 100% offline privacy",
        reasoning_capability="high",
        technical_capability="high",
        recommended_tasks=["100% Offline Dictation", "Local AI Polish", "Zero API Key"]
    )
}


@dataclass
class RoutingResult:
    model_name: str
    metadata: ModelMetadata
    reason: str
    is_auto: bool = True
    confidence: float = 1.0


class ModelRouter:
    """Centralized routing layer tuned to Gemini 3.5 Flash and Flash-Lite for ultra-low latency and zero-drop dictation."""
    def __init__(self, default_model: str = "gemini-2.5-flash"):
        self.default_model = default_model
        self.model_registry = MODEL_REGISTRY

    @classmethod
    def route_model(
        cls,
        task_type: str = "dictate",
        duration_sec: float = 0.0,
        text_length: int = 0,
        app_name: str = "General",
        app_category: str = "general",
        profile_name: str = "Engineering",
        manual_override: Optional[str] = None,
        auto_cost_mode: bool = False
    ) -> RoutingResult:
        """Classmethod helper for quick routing."""
        router = cls()
        return router.route(
            task_type=task_type,
            duration_sec=duration_sec,
            text_length=text_length,
            app_name=app_name,
            app_category=app_category,
            profile_name=profile_name,
            manual_override=manual_override,
            auto_cost_mode=auto_cost_mode
        )

    def route(
        self,
        task_type: str = "dictate",
        duration_sec: float = 0.0,
        text_length: int = 0,
        app_name: str = "General",
        app_category: str = "general",
        profile_name: str = "Engineering",
        manual_override: Optional[str] = None,
        auto_cost_mode: bool = False
    ) -> RoutingResult:
        """
        Determines the most appropriate AI model.
        Binds execution context to gemini-2.5-flash for audio and gemini-3.5-flash-lite for text.
        """
        speech_meta = self.model_registry.get("gemini-2.5-flash", list(self.model_registry.values())[0])
        text_meta = self.model_registry.get("gemini-3.5-flash-lite", speech_meta)

        # 1. Check explicit manual override if not 'auto'
        if manual_override and manual_override == "ollama-qwen2.5":
            manual_override = "ollama-qwen3"
        if manual_override and manual_override != "auto" and manual_override in self.model_registry:
            return RoutingResult(
                model_name=manual_override,
                metadata=self.model_registry[manual_override],
                reason="Manual user override selection",
                is_auto=False
            )

        task = (task_type or "dictate").upper()

        # 2. Voice Audio Dictation Routing
        if task in ("DICTATE", "VOICE", "TRANSCRIPTION", "SPEECH", "AUDIO"):
            is_code_ctx = str(app_category or "").strip().lower() in ("dev", "code", "terminal", "ide", "developer")
            if auto_cost_mode and not is_code_ctx and float(duration_sec or 0.0) <= 45.0:
                return RoutingResult(
                    model_name="gemini-3.5-flash-lite",
                    metadata=text_meta,
                    reason="Auto Cost Mode (~85% cheaper): everyday dictation via Gemini 3.5 Flash-Lite",
                    is_auto=True
                )
            return RoutingResult(
                model_name="gemini-2.5-flash",
                metadata=speech_meta,
                reason="High-accuracy Gemini 2.5 Flash (< 1.5s turnaround, multimodal speech)",
                is_auto=True
            )

        # 3. Text Transformations & Prompt Polish
        if not auto_cost_mode and (int(text_length or 0) > 1500 or str(app_category or "").strip().lower() in ("dev", "code", "terminal", "ide", "developer")):
            return RoutingResult(
                model_name="gemini-2.5-flash",
                metadata=speech_meta,
                reason="Long/technical transformation via Gemini 2.5 Flash",
                is_auto=True
            )
        return RoutingResult(
            model_name="gemini-3.5-flash-lite",
            metadata=text_meta,
            reason="Ultra-low latency Gemini 3.5 Flash-Lite (< 1.0s turnaround)",
            is_auto=True
        )
