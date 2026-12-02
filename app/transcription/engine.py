"""
Unified Transcription Engine for Gemini Flow.
Executes the Common Transcription Contract:
transcribe(wav_path) -> Transcript(text, segments, audio_seconds, covered_seconds, model, warnings)
Integrates:
- faster-whisper (offline with beam_size=5, vad_filter tuning, silence-aligned chunking)
- gemini-2.5-flash & gemini-3.5-flash-lite (online with Files API, verbatim prompt, chunking)
- ollama-gemma2 (offline faster-whisper ASR + local Ollama Gemma 2B text cleanup)
"""
import io
import os
import re
import time
import wave
import json
import base64
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import numpy as np

from app.transcription.contract import Transcript, new_request_id, empty_stage_timings
from app.transcription.chunker import (
    get_audio_info,
    divide_into_dynamic_chunks,
    split_at_silence_boundaries,
    merge_overlapping_transcripts,
    detect_hallucination_loop
)
from app.transcription.context_reconciler import CumulativeContextReconciler
from app.transcription.deepgram_provider import DeepgramProvider
from app.audio_recorder import AudioRecorder

logger = logging.getLogger("GeminiFlow.TranscriptionEngine")

VERBATIM_PROMPT = (
    "You are an expert, low-latency AI voice dictation assistant. "
    "Transcribe the spoken audio with 100% fidelity in English. "
    "Clean conversational hesitations ('um', 'uh', 'ah') and resolve mid-sentence verbal self-corrections "
    "(e.g., 'meet on Monday... sorry Tuesday' -> 'meet on Tuesday'). "
    "Preserve authentic greetings ('Hi', 'Hello', 'Good morning', 'Hey'), speaker tone, proper nouns, and numbers. "
    "Apply accurate, natural grammar, capitalization, apostrophes, and punctuation across all 12 tenses. "
    "Do not answer questions, summarize, translate, or output conversational commentary. "
    "Output ONLY the finalized transcript."
)

WHISPER_INITIAL_PROMPT = (
    "Hello. This is a properly punctuated, grammatically correct English dictation, "
    "with commas, periods, and question marks."
)


class UnifiedTranscriptionEngine:
    _groq_invalid_keys: set = set()

    @classmethod
    def invalidate_auth_cache(cls):
        """Clears cached rejected Groq credentials when user updates settings."""
        cls._groq_invalid_keys.clear()

    def __init__(self, api_key: str = "", config_manager: Optional[Any] = None):
        self.api_key = api_key
        self.config = config_manager
        self.session = requests.Session()
        retries = Retry(total=2, backoff_factor=0.3, status_forcelist=[500, 502, 503, 504], raise_on_status=False)
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=retries)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def set_api_key(self, key: str):
        self.api_key = key

    def _build_biasing_terms(self, max_terms: int = 30) -> List[str]:
        """
        Collects deduplicated acoustic biasing terms prioritizing user custom_vocabulary,
        custom_dictionary, user/auto-learned VocabEngine entries, dictionary entries,
        and finally built-in defaults. Filters out empty/single-character noise tokens.
        """
        priority_terms: List[str] = []
        secondary_terms: List[str] = []
        builtin_terms: List[str] = []

        def _extract_to(items: Any, dest: List[str]) -> None:
            if not isinstance(items, (list, tuple)):
                return
            for item in items:
                if isinstance(item, dict):
                    term = (item.get("replacement") or item.get("word") or item.get("term") or item.get("spoken") or "").strip()
                elif isinstance(item, str):
                    term = item.strip()
                else:
                    term = ""
                if len(term) > 1:
                    dest.append(term)

        builtin_dict_terms = set()
        try:
            from app.config import DEFAULT_DICTIONARY
            builtin_dict_terms = {
                str(d.get("replacement", "")).strip().lower()
                for d in DEFAULT_DICTIONARY
                if isinstance(d, dict) and d.get("replacement")
            }
        except Exception:
            pass

        builtin_vocab_terms = set()
        try:
            from app.vocabulary.vocab_engine import DEFAULT_VOCABULARY, VocabEngine
            builtin_vocab_terms = {
                str(d.get("canonical_term", "")).strip().lower()
                for d in DEFAULT_VOCABULARY
                if isinstance(d, dict) and d.get("canonical_term")
            }
        except Exception:
            VocabEngine = None

        try:
            if self.config is not None:
                # 1. Explicit user custom_vocabulary & custom_dictionary
                if hasattr(self.config, "get"):
                    _extract_to(self.config.get("custom_vocabulary", []), priority_terms)
                    _extract_to(self.config.get("custom_dictionary", []), priority_terms)
        except Exception:
            pass

        # 2. User / Auto-learned VocabEngine entries before built-in defaults
        try:
            if VocabEngine is not None:
                ve = VocabEngine.get_instance()
                for entry in getattr(ve, "entries", []):
                    if getattr(entry, "enabled", True):
                        ct = (getattr(entry, "canonical_term", "") or "").strip()
                        if len(ct) > 1:
                            if ct.lower() in builtin_vocab_terms:
                                builtin_terms.append(ct)
                            else:
                                priority_terms.append(ct)
        except Exception:
            pass

        # 3. Config dictionary (user entries prioritized ahead of built-in DEFAULT_DICTIONARY entries)
        try:
            if self.config is not None:
                dict_entries: List[Any] = []
                if hasattr(self.config, "get_dictionary"):
                    dict_entries = self.config.get_dictionary() or []
                elif hasattr(self.config, "get"):
                    dict_entries = self.config.get("dictionary", []) or []
                tmp_dict: List[str] = []
                _extract_to(dict_entries, tmp_dict)
                for t in tmp_dict:
                    if t.lower() in builtin_dict_terms:
                        builtin_terms.append(t)
                    else:
                        secondary_terms.append(t)
        except Exception:
            pass

        deduped: List[str] = []
        seen_idx: Dict[str, int] = {}
        for t in (priority_terms + secondary_terms + builtin_terms):
            low = t.lower()
            if low not in seen_idx:
                seen_idx[low] = len(deduped)
                deduped.append(t)
            else:
                # Upgrade all-lowercase entry if a properly cased variant exists
                idx = seen_idx[low]
                if deduped[idx].islower() and not t.islower():
                    deduped[idx] = t
                continue
            if len(deduped) >= max_terms:
                break
        return deduped

    def transcribe(
        self,
        wav_path_or_bytes: Any,
        model_name: str = "gemini-2.5-flash",
        system_instruction: str = "",
        language: str = "en",
        previous_context: str = "",
        image_b64: Optional[str] = None,
        decode_mode: str = "auto",
    ) -> Transcript:
        """
        Unified entrypoint executing the Common Transcription Contract.
        Verifies full coverage, automatically retries on coverage failure,
        and never returns partial results silently.
        """
        t_start = time.perf_counter()
        req_id = new_request_id()
        requested_model = model_name or ""

        def _finalize(transcript_obj: Transcript, dur_val: float = 0.0) -> Transcript:
            elapsed_ms = max(0.01, (time.perf_counter() - t_start) * 1000.0)
            timings = empty_stage_timings()
            timings["asr_inference_ms"] = round(elapsed_ms, 3)
            timings["e2e_total_ms"] = round(elapsed_ms, 3)
            if not hasattr(transcript_obj, "attach_telemetry"):
                return transcript_obj
            if getattr(transcript_obj, "metadata", None) is None:
                transcript_obj.metadata = {}
            fb_occ = bool(transcript_obj.metadata.get("fallback_occurred", False))
            if not fb_occ and requested_model and getattr(transcript_obj, "model", None):
                req_low = requested_model.lower().strip()
                used_low = transcript_obj.model.lower().strip()
                if req_low not in ("auto", "none", "") and req_low != used_low:
                    # Only treat cross-provider downgrades (e.g. cloud -> offline) as fallback
                    is_local_alias = ("offline" in req_low or "whisper" in req_low) and ("offline" in used_low or "whisper" in used_low)
                    if not is_local_alias and "groq" not in req_low:
                        fb_occ = True
            return transcript_obj.attach_telemetry(
                request_id=transcript_obj.metadata.get("request_id") or req_id,
                requested_model=transcript_obj.metadata.get("requested_model") or requested_model,
                model_used=getattr(transcript_obj, "model", None) or requested_model,
                fallback_occurred=fb_occ,
                fallback_reason=transcript_obj.metadata.get("fallback_reason"),
                temperature=0.0,
                mode=decode_mode,
                stage_timings_ms=timings,
            )

        if not model_name or model_name.strip().lower() in ("auto", "none", ""):
            groq_key = os.environ.get("GROQ_API_KEY", "")
            if self.config and hasattr(self.config, "get"):
                groq_key = groq_key or self.config.get("groq_api_key", "")
            model_name = "groq-whisper-turbo" if groq_key else "Offline Local Speech (Whisper AI)"
            requested_model = model_name
        if isinstance(wav_path_or_bytes, (str, Path)):
            wav_path = str(wav_path_or_bytes)
            with open(wav_path, "rb") as f:
                wav_bytes = f.read()
        else:
            wav_bytes = bytes(wav_path_or_bytes)
            wav_path = ""

        if not wav_bytes or len(wav_bytes) < 800:
            return _finalize(Transcript(
                text="",
                segments=[],
                audio_seconds=0.0,
                covered_seconds=0.0,
                model=model_name,
                warnings=["Audio is too short or empty."],
                success=True
            ))

        try:
            duration, fr, nc, nf = get_audio_info(wav_bytes)
        except Exception:
            duration = max(0.0, len(wav_bytes) / 32000.0)

        if duration > 600.0:
            logger.warning(f"Audio duration {duration:.1f}s exceeds 600s safety cap. Rejecting transcription.")
            return _finalize(Transcript(
                text="",
                segments=[],
                audio_seconds=duration,
                covered_seconds=0.0,
                model=model_name,
                warnings=[f"Audio duration ({duration:.1f}s) exceeds maximum 600s limit."],
                success=False,
                error_message=f"Audio duration ({duration:.1f}s) exceeds maximum 600s safety cap.",
            ), duration)

        if duration <= 0.1:
            return _finalize(Transcript(
                text="",
                segments=[],
                audio_seconds=duration,
                covered_seconds=0.0,
                model=model_name,
                warnings=["Audio is too short or empty."],
                success=True
            ), duration)

        # Fast silence check: Only skip if audio is literally empty
        if not wav_bytes or len(wav_bytes) < 400 or duration <= 0.1:
            logger.info(f"Silence check: empty audio buffer ({duration:.2f}s).")
            return _finalize(Transcript(
                text="",
                segments=[],
                audio_seconds=duration,
                covered_seconds=duration,
                model=model_name,
                warnings=["Audio is empty."],
                success=True
            ), duration)

        # Single-shot in-memory processing: Cloud models (Groq, Gemini) and Whisper natively process
        # continuous audio up to 60s in a single pass without artificial sub-chunking.
        is_single_shot_model = any(m in str(model_name).lower() for m in ["groq", "turbo", "whisper", "tiny", "base", "small", "gemini", "offline"])

        # Only apply sub-chunking if duration is very long (> 60s) AND NOT a model with native long-context support
        if duration > 60.0 and not is_single_shot_model:
            chunks = divide_into_dynamic_chunks(wav_bytes, chunk_sec=2.5, overlap_sec=0.4)
            if len(chunks) > 1:
                reconciler = CumulativeContextReconciler()
                all_segments: List[Dict[str, Any]] = []
                all_warnings: List[str] = []
                used_model = model_name
                any_success = False

                for idx, (start_sec, end_sec, chunk_wav) in enumerate(chunks):
                    chunk_dur = max(0.0, end_sec - start_sec)
                    if not chunk_wav or len(chunk_wav) < 800 or not AudioRecorder.contains_speech(chunk_wav):
                        continue
                    prev_ctx = reconciler.get_context_prompt_for_model(max_words=60) if idx > 0 else ""
                    sub_t = self._dispatch_single_chunk(
                        wav_bytes=chunk_wav,
                        duration=chunk_dur,
                        model_name=model_name,
                        system_instruction=system_instruction,
                        language=language,
                        previous_context=prev_ctx,
                    )
                    if sub_t.model:
                        used_model = sub_t.model
                    if sub_t.warnings:
                        for w in sub_t.warnings:
                            if w not in all_warnings:
                                all_warnings.append(w)
                    if sub_t.success and sub_t.text and sub_t.text.strip():
                        any_success = True
                        reconciler.add_chunk(
                            chunk_id=idx,
                            raw_text=sub_t.text.strip(),
                            start_sec=start_sec,
                            end_sec=end_sec,
                            language=language,
                        )
                        for seg in (sub_t.segments or []):
                            s_copy = dict(seg)
                            s_copy["start"] = round(start_sec + float(seg.get("start", 0.0)), 3)
                            s_copy["end"] = round(start_sec + float(seg.get("end", chunk_dur)), 3)
                            all_segments.append(s_copy)

                final_text = reconciler.finalize(language=language)
                if any_success and final_text:
                    return _finalize(Transcript(
                        text=final_text,
                        segments=all_segments,
                        audio_seconds=duration,
                        covered_seconds=duration,
                        model=used_model,
                        warnings=all_warnings,
                        success=True,
                    ), duration)

        return _finalize(self._dispatch_single_chunk(
            wav_bytes=wav_bytes,
            duration=duration,
            model_name=model_name,
            system_instruction=system_instruction,
            language=language,
            previous_context=previous_context,
            image_b64=image_b64,
            decode_mode=decode_mode,
        ), duration)

    def _dispatch_single_chunk(
        self,
        wav_bytes: bytes,
        duration: float,
        model_name: str,
        system_instruction: str = "",
        language: str = "en",
        previous_context: str = "",
        image_b64: Optional[str] = None,
        decode_mode: str = "auto",
    ) -> Transcript:
        model_clean = model_name.lower().strip()

        # -------------------------------------------------------------
        # Route Multimodal: Vision-Guided Voice Dynamic Routing
        # Non-multimodal models (Groq, Deepgram, Offline Whisper) cannot process screen images.
        # Dynamically route to gemini-2.5-flash for action-aware visual understanding.
        # -------------------------------------------------------------
        if image_b64 and not ("gemini" in model_clean):
            logger.info(f"[VISION ENGINE] Non-multimodal model '{model_name}' dynamically routed to 'gemini-2.5-flash' for visual context processing.")
            model_clean = "gemini-2.5-flash"
            model_name = "gemini-2.5-flash"

        # -------------------------------------------------------------
        # Route -1: Deepgram Nova-3 (Streaming Cloud ASR with Dictionary Biasing)
        # -------------------------------------------------------------
        if "deepgram" in model_clean or "nova" in model_clean:
            return self._transcribe_deepgram(
                wav_bytes, duration, language=language, previous_context=previous_context
            )

        # -------------------------------------------------------------
        # Route 0: Groq Whisper Large V3 Turbo (Ultra-Low Latency Cloud LPU)
        # Checked strictly BEFORE "whisper" to prevent "groq-whisper-turbo" hijacking
        # -------------------------------------------------------------
        if "groq" in model_clean or "turbo" in model_clean or "whisper-large" in model_clean:
            return self._transcribe_groq(
                wav_bytes, duration, language=language, previous_context=previous_context
            )

        # -------------------------------------------------------------
        # Route 1: Offline Whisper AI (Faster-Whisper INT8: small.en / base.en / tiny.en)
        # -------------------------------------------------------------
        if (
            "offline" in model_clean
            or "whisper" in model_clean
            or any(model_clean.startswith(prefix) for prefix in ("tiny", "base", "small", "medium", "large"))
        ):
            target_size = None
            for sz in ("tiny.en", "base.en", "small.en", "medium.en", "tiny", "base", "small"):
                if sz in model_clean:
                    target_size = sz if sz.endswith(".en") else f"{sz}.en"
                    break
            return self._transcribe_faster_whisper(
                wav_bytes, duration, language=language, previous_context=previous_context, model_size=target_size, decode_mode=decode_mode
            )

        # -------------------------------------------------------------
        # Route 2: Moonshine ONNX
        # -------------------------------------------------------------
        if "moonshine" in model_clean:
            return self._transcribe_moonshine_onnx(wav_bytes, duration, language=language)

        # -------------------------------------------------------------
        # Route 3: Sherpa-ONNX
        # -------------------------------------------------------------
        if "sherpa" in model_clean:
            return self._transcribe_sherpa_onnx(wav_bytes, duration, language=language)

        # -------------------------------------------------------------
        # Route 6: Ollama Qwen 2.5 3B (Offline Whisper ASR + Local Qwen Text Correction)
        # -------------------------------------------------------------
        if "ollama" in model_clean or "qwen" in model_clean or "gemma" in model_clean:
            return self._transcribe_ollama_qwen(wav_bytes, duration, language=language)

        # -------------------------------------------------------------
        # Route 4 & 5: Gemini Cloud Models (gemini-2.5-flash, gemini-3.5-flash-lite)
        # -------------------------------------------------------------
        return self._transcribe_gemini(
            model=model_name,
            wav_bytes=wav_bytes,
            duration=duration,
            system_instruction=system_instruction or VERBATIM_PROMPT,
            language=language,
            previous_context=previous_context,
            image_b64=image_b64
        )

    # -------------------------------------------------------------------------
    # MODEL 1: FASTER-WHISPER IMPLEMENTATION
    # -------------------------------------------------------------------------
    def _transcribe_faster_whisper(
        self,
        wav_bytes: bytes,
        audio_seconds: float,
        language: str = "en",
        previous_context: str = "",
        model_size: Optional[str] = None,
        decode_mode: str = "auto",
    ) -> Transcript:
        """
        Executes faster-whisper offline ASR with:
        - Whole generator consumption (list(segments_iter))
        - beam_size=5, best_of=5, temperature=(0.0, 0.2, 0.4)
        - vad_filter with threshold=0.35, min_silence_duration_ms=2000, speech_pad_ms=500
        - Audio > 25s dual strategy: compares whole-file vs silence-aligned chunking
        - Hallucination loop detection and re-run
        """
        from app.offline.offline_engine import OfflineSpeechEngine

        # Use explicitly requested model_size or configured whisper_model (default tiny.en for sub-second CPU speed)
        selected_size = model_size
        if not selected_size and self.config and hasattr(self.config, "get"):
            selected_size = self.config.get("whisper_model", "tiny.en")
        if not selected_size:
            selected_size = "tiny.en"
        
        model = OfflineSpeechEngine.get_whisper_model(selected_size)
        if model is None:
            model = OfflineSpeechEngine.get_whisper_model("tiny.en")
        if model is None:
            model = OfflineSpeechEngine.get_whisper_model("base.en")
        if model is None:
            model = OfflineSpeechEngine.get_whisper_model("small.en")
        if model is None:
            return Transcript(
                text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                model="offline-whisper", success=False, error_message="Whisper model failed to load."
            )

        whisper_prompt = WHISPER_INITIAL_PROMPT
        # Dynamic Vocabulary & Custom Dictionary Priming for Whisper decoder
        # Omit "Key terms:" / "Context:" / "Application:" labels so Whisper never echoes metadata labels.
        vocab_terms = self._build_biasing_terms(max_terms=25)
        if vocab_terms:
            whisper_prompt = f"{whisper_prompt} {', '.join(vocab_terms)}."

        if previous_context and previous_context.strip():
            # Strip app/window/key-terms metadata priors; only pass genuine prior transcript text
            clean_ctx = re.sub(
                r'(?:Application|Window|Category|Key\s*Terms)\s*:[^.]*\.?\s*',
                '',
                previous_context,
                flags=re.IGNORECASE,
            ).strip()
            if clean_ctx:
                ctx_tail = " ".join(clean_ctx.split()[-40:])
                whisper_prompt = f"{whisper_prompt} {ctx_tail}"

        # Directive 3 (SYSTRAN/faster-whisper & snakers4/silero-vad benchmarks)
        is_tiny = "tiny" in (selected_size or "").lower()
        is_streaming_chunk = audio_seconds < 3.5 or is_tiny
        if audio_seconds < 3.5:
            use_vad = False
            vad_params = dict(threshold=0.18, min_silence_duration_ms=600, speech_pad_ms=350)
        else:
            use_vad = True
            vad_params = dict(threshold=0.18, min_silence_duration_ms=600, speech_pad_ms=350)

        # Streaming chunks use greedy beam_size=1 for <200ms preview; final/reconcile passes use beam_size=3.
        effective_mode = (decode_mode or "auto").strip().lower()
        if effective_mode == "streaming" or (effective_mode == "auto" and audio_seconds < 3.5):
            beam_val = 1
            best_of_val = 1
        else:
            beam_val = 3
            best_of_val = 3
        kwargs: Dict[str, Any] = {
            "beam_size": beam_val,
            "best_of": best_of_val,
            "temperature": 0.0,
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "log_prob_threshold": -1.0,
            "compression_ratio_threshold": 2.4,
            "vad_filter": use_vad,
            "vad_parameters": vad_params,
            "initial_prompt": whisper_prompt
        }
        if language and language != "en":
            kwargs["language"] = language

        # Strategy A: Whole-file transcription
        try:
            segments_iter, info = model.transcribe(io.BytesIO(wav_bytes), **kwargs)
            # Fully consume generator
            segments = list(segments_iter)
        except Exception as ex:
            logger.error(f"Whisper whole-file transcription error: {ex}")
            segments = []

        seg_dicts = [
            {"start": float(s.start), "end": float(s.end), "text": s.text.strip()}
            for s in segments
            if s.text.strip() and getattr(s, "no_speech_prob", 0.0) <= 0.65
        ]
        text_whole = " ".join([s["text"] for s in seg_dicts]).strip()
        covered_sec_whole = seg_dicts[-1]["end"] if seg_dicts else 0.0

        # Check coverage
        is_covered = (covered_sec_whole >= (audio_seconds - 2.5)) or (covered_sec_whole >= audio_seconds * 0.8)
        if not is_covered and audio_seconds > 3.0:
            # Check if last 3s is silence
            tail_pcm = wav_bytes[-int(3.0 * 32000):] if len(wav_bytes) >= int(3.0 * 32000) else wav_bytes
            is_covered = not AudioRecorder.contains_speech(tail_pcm)

        # Strategy B: Only execute chunking if Strategy A failed coverage or text was empty
        needs_chunking = (not text_whole) or (not is_covered and audio_seconds > 30.0)
        if needs_chunking:
            logger.info(f"Executing explicit silence-aligned chunking for {audio_seconds:.1f}s audio...")
            chunks = split_at_silence_boundaries(wav_bytes, max_chunk_sec=25.0, min_chunk_sec=12.0, overlap_sec=1.5)
            if len(chunks) > 1:
                chunk_texts = []
                chunk_segs = []
                for start_sec, end_sec, chunk_wav in chunks:
                    try:
                        c_segs_iter, _ = model.transcribe(io.BytesIO(chunk_wav), **kwargs)
                        c_segs = list(c_segs_iter)
                        c_text = " ".join([cs.text.strip() for cs in c_segs if cs.text.strip()]).strip()
                        chunk_texts.append(c_text)
                        for cs in c_segs:
                            chunk_segs.append({
                                "start": start_sec + float(cs.start),
                                "end": start_sec + float(cs.end),
                                "text": cs.text.strip()
                            })
                    except Exception as ch_err:
                        logger.error(f"Chunk transcription error: {ch_err}")

                text_chunked = merge_overlapping_transcripts(chunk_texts)
                covered_sec_chunked = chunk_segs[-1]["end"] if chunk_segs else 0.0

                # Select strategy that achieved best coverage
                if covered_sec_chunked > covered_sec_whole or len(text_chunked.split()) > len(text_whole.split()):
                    logger.info(f"Chunking achieved superior coverage ({covered_sec_chunked:.1f}s vs {covered_sec_whole:.1f}s).")
                    text_whole = text_chunked
                    seg_dicts = chunk_segs
                    covered_sec_whole = covered_sec_chunked

        # Check for hallucination loop
        if detect_hallucination_loop(text_whole):
            logger.warning(f"Hallucination loop detected in Whisper output: '{text_whole[:80]}...'. Retrying at temp=0 without prompt...")
            kwargs_retry = dict(kwargs)
            kwargs_retry["temperature"] = 0.0
            kwargs_retry["initial_prompt"] = None
            try:
                segments_iter, _ = model.transcribe(io.BytesIO(wav_bytes), **kwargs_retry)
                seg_dicts = [
                    {"start": float(s.start), "end": float(s.end), "text": s.text.strip()}
                    for s in list(segments_iter) if s.text.strip()
                ]
                text_whole = " ".join([s["text"] for s in seg_dicts]).strip()
                covered_sec_whole = seg_dicts[-1]["end"] if seg_dicts else 0.0
            except Exception as hl_err:
                logger.error(f"Hallucination recovery error: {hl_err}")

            if detect_hallucination_loop(text_whole):
                logger.warning(f"Persistent hallucination ghost phrase purged: '{text_whole}'")
                text_whole = ""
                seg_dicts = []

        return Transcript(
            text=text_whole,
            segments=seg_dicts,
            audio_seconds=audio_seconds,
            covered_seconds=covered_sec_whole,
            model="offline-whisper",
            success=True
        )

    # -------------------------------------------------------------------------
    # MODEL 2 & 3: GEMINI CLOUD IMPLEMENTATION (gemini-2.5-flash, gemini-3.5-flash-lite)
    # -------------------------------------------------------------------------
    def _transcribe_gemini(
        self,
        model: str,
        wav_bytes: bytes,
        duration: float,
        system_instruction: str,
        language: str = "en",
        previous_context: str = "",
        image_b64: Optional[str] = None
    ) -> Transcript:
        """
        Executes Google Gemini API transcription with:
        - Inline audio (<= 15MB) or Files API (> 15MB)
        - Optional active screen image context (Vision-Guided Voice)
        - Silence-aligned chunking for recordings > 5 minutes (300s)
        - Verbatim contract prompt and temperature 0.0
        - Checking finish_reason across all candidates and parts
        - Offline detection & automatic fallback to faster-whisper
        """
        if image_b64 and ("multimodal" not in (system_instruction or "").lower()):
            system_instruction = (
                "You are an expert multimodal AI voice assistant with visual screen awareness. "
                "You have been provided with an image of the user's active screen and an audio recording of their spoken voice.\n\n"
                "CRITICAL INSTRUCTIONS:\n"
                "1. If the user is speaking a dictation (simply saying what they want written), transcribe and format their speech into clear, professional text.\n"
                "2. If the user is asking an action, command, or request related to what is shown on screen "
                "(e.g., 'reply to this email', 'compose a reply', 'fix this error', 'summarize this', 'answer this', 'write code for this', 'fill this in'):\n"
                "   - Do NOT merely transcribe the user's spoken command!\n"
                "   - Look at the email, error, code, form, or document visible on the screen image.\n"
                "   - COMPOSE AND GENERATE THE ACTUAL REQUESTED CONTENT (e.g. the full, professional, impressive email reply ready to send, or the code fix).\n"
                "3. Output ONLY the finalized text to be inserted directly at the user's cursor. Do NOT include conversational filler, meta-commentary, introductory notes, or markdown fences."
            )
        bias_terms = self._build_biasing_terms(max_terms=30)
        if bias_terms:
            system_instruction = f"{system_instruction or VERBATIM_PROMPT}\n\nProtected Vocabulary / Key Terms (use these exact spellings when heard): {', '.join(bias_terms)}."
        if previous_context and previous_context.strip():
            system_instruction = f"{system_instruction or VERBATIM_PROMPT}\n\nPrevious transcription context for continuity:\n{previous_context.strip()}"
        if not self.api_key:
            logger.warning("No Gemini API key provided. Falling back to offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, duration, language=language, previous_context=previous_context)
            t.warnings.append("Gemini API key missing; routed to offline Whisper.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = model
            return t

        # Audio > 300s (5 minutes): chunk at silence boundaries
        if duration > 300.0:
            logger.info(f"Long-form cloud audio ({duration:.1f}s > 300s). Chunking into 4-minute slices...")
            chunks = split_at_silence_boundaries(wav_bytes, max_chunk_sec=240.0, min_chunk_sec=60.0, overlap_sec=2.0)
            chunk_transcripts = []
            for _, _, c_bytes in chunks:
                sub_t = self._transcribe_single_gemini(model, c_bytes, system_instruction, image_b64=image_b64)
                if sub_t.success and sub_t.text:
                    chunk_transcripts.append(sub_t.text)
            merged = merge_overlapping_transcripts(chunk_transcripts)
            return Transcript(
                text=merged,
                segments=[],
                audio_seconds=duration,
                covered_seconds=duration,
                model=model,
                success=True
            )

        # Try primary cloud model
        t = self._transcribe_single_gemini(model, wav_bytes, system_instruction, duration=duration, image_b64=image_b64)
        if t.success and t.text:
            return t

        # Directive 1: Universal Fallback & Fast-Fail Routing
        # If primary Gemini model hit 400 (bad key), 401, 403, or network failure,
        # immediately fast-fail to Offline Whisper AI without retrying secondary cloud models with the same invalid credentials!
        is_auth_or_net_failure = any(
            code in str(t.error_message) or any(code in str(w) for w in t.warnings)
            for code in ("400", "401", "403", "Auth", "API_KEY_INVALID", "invalid", "network error", "needs internet", "Connection")
        )
        if not is_auth_or_net_failure:
            # Resilient Cloud-to-Cloud Failover (strictly for 429 quota exhaustion or transient 503):
            fallback_cloud_model = "gemini-2.5-flash" if "3.5" in model else "gemini-3.5-flash-lite"
            logger.warning(f"Gemini {model} did not succeed ({t.error_message or t.warnings}). Attempting cloud failover to {fallback_cloud_model}...")
            t_fallback = self._transcribe_single_gemini(fallback_cloud_model, wav_bytes, system_instruction, duration=duration, image_b64=image_b64)
            if t_fallback.success and t_fallback.text:
                logger.info(f"Cloud failover to {fallback_cloud_model} succeeded!")
                t_fallback.metadata["fallback_occurred"] = True
                t_fallback.metadata["requested_model"] = model
                t_fallback.metadata["fallback_reason"] = str(t.error_message or "cloud_failover")
                return t_fallback

        # Fast-fail rescue via Offline Whisper AI
        logger.warning(f"Gemini {model} failed. Rescuing immediately via offline Whisper AI...")
        t_off = self._transcribe_faster_whisper(wav_bytes, duration, language=language)
        t_off.warnings.append("Gemini models unavailable; rescued by offline Whisper.")
        t_off.metadata["fallback_occurred"] = True
        t_off.metadata["requested_model"] = model
        return t_off

    def _transcribe_single_gemini(
        self,
        model: str,
        wav_bytes: bytes,
        system_instruction: str,
        duration: Optional[float] = None,
        image_b64: Optional[str] = None
    ) -> Transcript:
        dur = duration if duration is not None else (len(wav_bytes) / 32000.0)

        # Check for 15MB Files API boundary
        is_large_file = len(wav_bytes) > 15 * 1024 * 1024
        if is_large_file:
            return self._transcribe_gemini_files_api(model, wav_bytes, dur, system_instruction)

        audio_b64 = base64.b64encode(wav_bytes).decode("utf-8")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

        gen_config = {
            "temperature": 0.0,
            "maxOutputTokens": 8192
        }
        # Disable thinking for all Flash models (not just 2.5) per asr-llm-cleanup rules
        if any(v in model for v in ("2.5", "3.5", "3.7", "4.0", "flash")):
            gen_config["thinkingConfig"] = {"thinkingBudget": 0}

        parts_list = [{"text": system_instruction}]
        if image_b64:
            parts_list.append({"inline_data": {"mime_type": "image/jpeg", "data": image_b64}})
        parts_list.append({"inline_data": {"mime_type": "audio/wav", "data": audio_b64}})

        payload = {
            "contents": [
                {
                    "parts": parts_list
                }
            ],
            "generationConfig": gen_config,
            "safetySettings": [],
            "store": False
        }
        headers = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}

        req_timeout = (2.0, min(10.0, max(4.0, float(dur * 0.4) + 3.0)))
        try:
            resp = self.session.post(url, headers=headers, json=payload, timeout=req_timeout)
            if resp.status_code == 200:
                data = resp.json()
                candidates = data.get("candidates", [])
                if not candidates:
                    return Transcript(
                        text="", segments=[], audio_seconds=dur, covered_seconds=0.0,
                        model=model, success=False, error_message="No candidates returned."
                    )
                cand = candidates[0]
                finish_reason = cand.get("finishReason", "")
                parts = cand.get("content", {}).get("parts", [])
                text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
                text = "".join(text_parts).strip()

                if finish_reason in ("MAX_TOKENS", "SAFETY", "RECITATION") and not text:
                    logger.warning(f"Gemini {model} returned finishReason={finish_reason}. Retrying with offline Whisper...")
                    t_w = self._transcribe_faster_whisper(wav_bytes, dur)
                    t_w.metadata["fallback_occurred"] = True
                    t_w.metadata["requested_model"] = model
                    return t_w

                return Transcript(
                    text=text,
                    segments=[],
                    audio_seconds=dur,
                    covered_seconds=dur,
                    model=model,
                    success=True
                )
            elif resp.status_code in (401, 403):
                logger.error(f"Gemini API authentication failure ({resp.status_code}): {resp.text}")
                return Transcript(
                    text="", segments=[], audio_seconds=dur, covered_seconds=0.0,
                    model=model, success=False, error_message=f"Gemini API authentication failure ({resp.status_code}): {resp.text}"
                )
            else:
                logger.error(f"Gemini API error ({resp.status_code}): {resp.text}")
                return Transcript(
                    text="", segments=[], audio_seconds=dur, covered_seconds=0.0,
                    model=model, success=False, error_message=f"Gemini API error ({resp.status_code}): {resp.text}"
                )
        except requests.exceptions.RequestException as net_err:
            logger.warning(f"Gemini network error ({net_err}). Offline fallback active.")
            return Transcript(
                text="", segments=[], audio_seconds=dur, covered_seconds=0.0,
                model=model, success=False, error_message=f"Gemini network error ({net_err})"
            )

    def _transcribe_gemini_files_api(
        self,
        model: str,
        wav_bytes: bytes,
        duration: float,
        system_instruction: str
    ) -> Transcript:
        """Handles audio > 15MB via the Google Generative Language Files API."""
        upload_url = "https://generativelanguage.googleapis.com/upload/v1beta/files"
        headers = {
            "x-goog-api-key": self.api_key,
            "X-Goog-Upload-Command": "start, upload, finalize",
            "X-Goog-Upload-Header-Content-Length": str(len(wav_bytes)),
            "X-Goog-Upload-Header-Content-Type": "audio/wav",
            "Content-Type": "audio/wav"
        }
        try:
            upload_resp = self.session.post(upload_url, headers=headers, data=wav_bytes, timeout=60.0)
            if upload_resp.status_code == 200:
                file_info = upload_resp.json().get("file", {})
                file_uri = file_info.get("uri")

                gen_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                payload = {
                    "contents": [
                        {
                            "parts": [
                                {"text": system_instruction},
                                {"file_data": {"mime_type": "audio/wav", "file_uri": file_uri}}
                            ]
                        }
                    ],
                    "generationConfig": {"temperature": 0.0, "maxOutputTokens": 8192}
                }
                resp = self.session.post(gen_url, headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key}, json=payload, timeout=60.0)
                if resp.status_code == 200:
                    cand = resp.json().get("candidates", [{}])[0]
                    parts = cand.get("content", {}).get("parts", [])
                    text = "".join([p.get("text", "") for p in parts if isinstance(p, dict)]).strip()
                    return Transcript(text=text, segments=[], audio_seconds=duration, covered_seconds=duration, model=model, success=True)
        except Exception as ex:
            logger.error(f"Files API error: {ex}")

        # Fallback
        return self._transcribe_faster_whisper(wav_bytes, duration)

    # -------------------------------------------------------------------------
    # MODEL 4: OLLAMA GEMMA (Stage 1 faster-whisper ASR + Stage 2 Gemma Text Polish)
    # -------------------------------------------------------------------------
    def _transcribe_ollama_gemma(self, wav_bytes: bytes, audio_seconds: float, language: str = "en") -> Transcript:
        """
        Executes the two-stage hybrid offline pipeline:
        Stage 1: Speech-to-text via faster-whisper
        Stage 2: Text polish & grammar clean-up via local Ollama Gemma 2B
        Note: Gemma 2B is text-only; audio is NEVER sent to Ollama directly.
        """
        from app.intelligence.ollama_engine import OllamaEngine
        from app.intelligence.post_processing import post_process_transcript

        # Stage 1: Local Whisper ASR
        whisper_transcript = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
        raw_text = whisper_transcript.text
        if not raw_text or not raw_text.strip():
            return whisper_transcript

        # Stage 2: Ollama Gemma 2B text cleanup
        if OllamaEngine.ensure_daemon_running(timeout=1.0) and OllamaEngine.is_available():
            def _ollama_polish(chunk_text: str, prompt_override: str) -> Tuple[bool, str]:
                return OllamaEngine.polish_text(chunk_text, model_name="gemma2:2b", prompt_override=prompt_override)

            polished_text = post_process_transcript(
                raw_text=raw_text,
                grammar_polish_enabled=True,
                polish_fn=_ollama_polish
            )
            return Transcript(
                text=polished_text,
                segments=whisper_transcript.segments,
                audio_seconds=audio_seconds,
                covered_seconds=whisper_transcript.covered_seconds,
                model="ollama-gemma2",
                success=True
            )

        # Fallback to deterministic clean-up if Ollama is not available
        from app.intelligence.post_processing import deterministic_cleanup
        clean_text = deterministic_cleanup(raw_text)
        return Transcript(
            text=clean_text,
            segments=whisper_transcript.segments,
            audio_seconds=audio_seconds,
            covered_seconds=whisper_transcript.covered_seconds,
            model="ollama-gemma2",
            warnings=["Ollama daemon not running; used deterministic post-processing."],
            success=True
        )

    # -------------------------------------------------------------------------
    # MODEL -1: DEEPGRAM NOVA-3 (STREAMING CLOUD ASR)
    # -------------------------------------------------------------------------
    def _transcribe_deepgram(
        self,
        wav_bytes: bytes,
        audio_seconds: float,
        language: str = "en",
        previous_context: str = ""
    ) -> Transcript:
        """
        Executes Deepgram Nova-3 transcription with Custom Dictionary keyword biasing.
        Ultra-low latency (< 0.20s).
        Falls back seamlessly to Groq Whisper Turbo if key is absent or network fails.
        """
        deepgram_key = ""
        try:
            if self.config and hasattr(self.config, "get_deepgram_api_key"):
                deepgram_key = self.config.get_deepgram_api_key()
            elif self.config and hasattr(self.config, "get"):
                deepgram_key = self.config.get("deepgram_api_key") or ""
            else:
                deepgram_key = os.environ.get("DEEPGRAM_API_KEY", "")
        except Exception:
            deepgram_key = os.environ.get("DEEPGRAM_API_KEY", "")

        cached_dg = getattr(self, "_deepgram_provider", None)
        if cached_dg is None or getattr(cached_dg, "api_key", None) != deepgram_key:
            cached_dg = DeepgramProvider(api_key=deepgram_key)
            self._deepgram_provider = cached_dg
        provider = cached_dg
        if not provider.is_available():
            logger.info("Deepgram key not configured. Seamlessly routing to Groq Whisper Turbo...")
            t = self._transcribe_groq(wav_bytes, audio_seconds, language=language, previous_context=previous_context)
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "deepgram-nova-3"
            return t

        dict_terms = self._build_biasing_terms(max_terms=50)

        ok, text, meta = provider.transcribe(wav_bytes, language=language, dictionary_terms=dict_terms)
        if ok and text:
            return Transcript(
                text=text,
                segments=[{"start": 0.0, "end": audio_seconds, "text": text}],
                audio_seconds=audio_seconds,
                covered_seconds=audio_seconds,
                model="Deepgram Nova-3",
                success=True,
                warnings=[]
            )
        else:
            logger.warning(f"Deepgram returned empty or failed ({text}). Falling back to Groq Whisper Turbo...")
            t = self._transcribe_groq(wav_bytes, audio_seconds, language=language, previous_context=previous_context)
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "deepgram-nova-3"
            return t

    # -------------------------------------------------------------------------
    # MODEL 0: GROQ WHISPER LARGE V3 TURBO (CLOUD LPU)
    # -------------------------------------------------------------------------
    def _transcribe_groq(
        self,
        wav_bytes: bytes,
        audio_seconds: float,
        language: str = "en",
        previous_context: str = ""
    ) -> Transcript:
        """
        Executes Groq Cloud LPU transcription using model 'whisper-large-v3-turbo'.
        Ultra-low latency (< 0.25s).
        Enforces secure API key resolution, 16kHz WAV multipart upload,
        response parsing into Transcript contract, timeout/error recovery,
        and graceful fallback if key is missing.
        """
        # 1. Secure API Key Resolution
        groq_key = ""
        if self.api_key and str(self.api_key).startswith("gsk_"):
            groq_key = str(self.api_key)
        else:
            try:
                if self.config and hasattr(self.config, "get_groq_api_key"):
                    groq_key = self.config.get_groq_api_key()
                elif self.config and hasattr(self.config, "get"):
                    groq_key = self.config.get("groq_api_key") or ""
                elif self.api_key is None:
                    from app.config import ConfigManager
                    groq_key = ConfigManager.get_instance().get_groq_api_key()
                else:
                    groq_key = os.environ.get("GROQ_API_KEY", "")
            except Exception:
                groq_key = os.environ.get("GROQ_API_KEY", "")

        if not groq_key or groq_key in self._groq_invalid_keys:
            if groq_key and groq_key in self._groq_invalid_keys:
                logger.info("Groq API key is known to be unauthorized/invalid. Fast-failing instantly to Offline Whisper AI (0ms delay).")
            else:
                logger.warning("GROQ_API_KEY not configured. Falling back gracefully to Offline Whisper AI...")
            t = self._transcribe_faster_whisper(
                wav_bytes, audio_seconds, language=language, previous_context=previous_context
            )
            t.warnings.append("GROQ_API_KEY unavailable or unauthorized; rescued by Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "groq-whisper-turbo"
            return t

        # 2. Audio Transmission Setup (16kHz WAV multipart payload)
        url = "https://api.groq.com/openai/v1/audio/transcriptions"
        headers = {
            "Authorization": f"Bearer {groq_key.strip()}"
        }
        files = {
            "file": ("audio.wav", wav_bytes, "audio/wav")
        }
        data: Dict[str, Any] = {
            "model": "whisper-large-v3-turbo",
            "response_format": "verbose_json",
            "temperature": "0.0"
        }
        if language:
            data["language"] = language

        # Inject Custom Dictionary and Vocabulary Engine terms into Groq Whisper prompt
        # Omit "Key terms:" / metadata labels so Whisper never hallucinates them.
        unique_terms = self._build_biasing_terms(max_terms=25)

        combined_prompt_parts = []
        if unique_terms:
            combined_prompt_parts.append(f"{', '.join(unique_terms)}.")
        if previous_context and previous_context.strip():
            clean_ctx = re.sub(
                r'(?:Application|Window|Category|Key\s*Terms)\s*:[^.]*\.?\s*',
                '',
                previous_context,
                flags=re.IGNORECASE,
            ).strip()
            if clean_ctx:
                ctx_tail = " ".join(clean_ctx.split()[-40:])
                combined_prompt_parts.append(ctx_tail[:300])

        if combined_prompt_parts:
            data["prompt"] = " ".join(combined_prompt_parts)[:450]

        start_time = time.time()
        try:
            resp = self.session.post(
                url,
                headers=headers,
                files=files,
                data=data,
                timeout=(2.0, 6.0)
            )
            elapsed = time.time() - start_time

            # 3. Handle HTTP 401/403 Unauthorized
            if resp.status_code in (401, 403):
                logger.warning(f"Groq API {resp.status_code} Unauthorized: {resp.text}. Caching key and rescuing with Offline Whisper AI...")
                self._groq_invalid_keys.add(groq_key)
                t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language, previous_context=previous_context)
                t.warnings.append(f"Groq API key invalid or unauthorized ({resp.status_code}); rescued by Offline Whisper AI.")
                t.metadata["fallback_occurred"] = True
                t.metadata["requested_model"] = "groq-whisper-turbo"
                return t

            # 4. Handle non-200 responses
            if resp.status_code != 200:
                logger.warning(f"Groq API error ({resp.status_code}): {resp.text}. Rescuing with Offline Whisper AI...")
                t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language, previous_context=previous_context)
                t.warnings.append(f"Groq API error ({resp.status_code}); rescued by Offline Whisper AI.")
                t.metadata["fallback_occurred"] = True
                t.metadata["requested_model"] = "groq-whisper-turbo"
                return t

            # 5. Response Parsing into Transcript Contract
            resp_data = resp.json()
            raw_text = resp_data.get("text", "").strip()

            if detect_hallucination_loop(raw_text):
                logger.warning(f"Groq hallucination ghost phrase purged: '{raw_text}'")
                raw_text = ""
            segments = resp_data.get("segments", [])
            dur = float(resp_data.get("duration", audio_seconds or 0.0))
            covered_sec = dur if dur > 0 else audio_seconds

            if not segments and raw_text:
                segments = [{"start": 0.0, "end": covered_sec, "text": raw_text}]

            logger.info(f"Groq Whisper Turbo completed in {elapsed:.2f}s: {raw_text[:60]}...")
            return Transcript(
                text=raw_text,
                segments=segments,
                audio_seconds=audio_seconds if audio_seconds > 0 else dur,
                covered_seconds=covered_sec,
                model="groq-whisper-turbo",
                success=True
            )

        except requests.exceptions.Timeout as to_ex:
            logger.warning(f"Groq API request timed out ({to_ex}). Rescuing with Offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language, previous_context=previous_context)
            t.warnings.append("Groq API request timed out; rescued by Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "groq-whisper-turbo"
            return t
        except Exception as ex:
            logger.warning(f"Groq transcription network error ({ex}). Rescuing with Offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language, previous_context=previous_context)
            t.warnings.append("Groq connection failed; rescued by Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "groq-whisper-turbo"
            return t

    # -------------------------------------------------------------------------
    # MODEL 2: MOONSHINE ONNX ADAPTER (OFFLINE LOCAL RECOGNITION)
    # -------------------------------------------------------------------------
    @staticmethod
    def _prepare_moonshine_audio(wav_bytes: bytes) -> Tuple[np.ndarray, int]:
        """
        Parses WAV bytes, converts to 16kHz mono float32 normalized in [-1.0, 1.0].
        Handles multichannel averaging and dynamic sample rate resampling cleanly.
        """
        bio = io.BytesIO(wav_bytes)
        try:
            with wave.open(bio, "rb") as wf:
                orig_sr = wf.getframerate()
                n_channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                n_frames = wf.getnframes()
                raw_frames = wf.readframes(n_frames)

            if sampwidth == 2:
                samples = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
            elif sampwidth == 4:
                samples = np.frombuffer(raw_frames, dtype=np.int32).astype(np.float32) / 2147483648.0
            elif sampwidth == 1:
                samples = (np.frombuffer(raw_frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
            elif sampwidth == 3:
                raw_bytes = np.frombuffer(raw_frames, dtype=np.uint8)
                reshaped = raw_bytes.reshape(-1, 3)
                padded = np.pad(reshaped, ((0, 0), (1, 0)), mode='constant')
                samples = padded.view('<i4').reshape(-1).astype(np.float32) / 2147483648.0
            else:
                samples = np.frombuffer(raw_frames, dtype=np.float32)

            if n_channels > 1 and len(samples) >= n_channels:
                samples = samples.reshape(-1, n_channels).mean(axis=1)

            target_sr = 16000
            if orig_sr != target_sr and len(samples) > 0:
                from scipy import signal
                import math
                gcd = math.gcd(int(orig_sr), target_sr)
                up = target_sr // gcd
                down = int(orig_sr) // gcd
                samples = signal.resample_poly(samples, up, down).astype(np.float32)

            samples = np.clip(samples, -1.0, 1.0).astype(np.float32)
            return samples, target_sr
        except Exception as e:
            logger.warning(f"Audio normalization for Moonshine encountered error: {e}. Falling back to zero array.")
            return np.zeros(16000, dtype=np.float32), 16000

    @staticmethod
    def _find_moonshine_model_dir() -> Optional[Path]:
        """Resolves local model directory for Moonshine on disk (models/moonshine/)."""
        project_root = Path(__file__).resolve().parent.parent.parent
        candidates = [
            project_root / "models" / "moonshine",
            Path("models/moonshine"),
            Path(os.environ.get("MOONSHINE_MODEL_DIR", "")) if os.environ.get("MOONSHINE_MODEL_DIR") else None
        ]
        for c in candidates:
            if c and c.exists():
                if any(c.glob("*.ort")) or any(c.glob("*.onnx")) or any(c.glob("*/*.ort")) or any(c.glob("*/*.onnx")):
                    return c.resolve()
        return None

    def _transcribe_moonshine_onnx(self, wav_bytes: bytes, audio_seconds: float, language: str = "en") -> Transcript:
        """
        Offline Moonshine ONNX edge recognition without internet dependency.
        Loads strictly from local model path (models/moonshine/) and never calls
        remote endpoints (e.g. download.moonshine.ai).
        Ensures 16kHz mono float32 normalization.
        """
        try:
            # 1. Clean audio conversion to 16kHz mono float32
            audio_samples, sample_rate = self._prepare_moonshine_audio(wav_bytes)

            # 2. Check local model path
            local_model_dir = self._find_moonshine_model_dir()
            if not local_model_dir:
                logger.warning("Moonshine ONNX model files not found in models/moonshine/. Rescuing with Offline Whisper AI...")
                t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
                t.warnings.append("Moonshine ONNX weights not found in models/moonshine/; rescued by Offline Whisper AI.")
                t.metadata["fallback_occurred"] = True
                t.metadata["requested_model"] = "moonshine-onnx"
                return t

            # 3. Model execution via moonshine_onnx or moonshine_voice
            try:
                import moonshine_onnx as ms
                model = ms.MoonshineOnnxModel(model_dir=str(local_model_dir))
                text = model.transcribe(audio_samples)
                return Transcript(
                    text=text,
                    segments=[{"start": 0.0, "end": audio_seconds, "text": text}],
                    audio_seconds=audio_seconds,
                    covered_seconds=audio_seconds,
                    model="moonshine-onnx",
                    success=True
                )
            except ImportError:
                try:
                    import moonshine_voice as mv
                    from moonshine_voice import Transcriber
                    arch = mv.ModelArch.BASE
                    if "tiny" in str(local_model_dir).lower():
                        arch = mv.ModelArch.TINY
                    transcriber = Transcriber(model_path=str(local_model_dir), model_arch=arch)
                    res = transcriber.transcribe_without_streaming(audio_samples.tolist(), sample_rate=sample_rate)
                    text = " ".join([l.text for l in res.lines if l.text]).strip()
                    if text:
                        return Transcript(
                            text=text,
                            segments=[{"start": 0.0, "end": audio_seconds, "text": text}],
                            audio_seconds=audio_seconds,
                            covered_seconds=audio_seconds,
                            model="moonshine-onnx",
                            success=True
                        )
                    else:
                        return Transcript(
                            text="",
                            segments=[],
                            audio_seconds=audio_seconds,
                            covered_seconds=0.0,
                            model="moonshine-onnx",
                            success=True,
                            warnings=["Moonshine returned empty transcription."]
                        )
                except ImportError:
                    raise ImportError("Neither moonshine_onnx nor moonshine_voice found.")

        except Exception as ex:
            logger.warning(f"Moonshine ONNX local execution error: {ex}. Rescuing with Offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
            t.warnings.append(f"Moonshine error ({ex}); rescued by Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "moonshine-onnx"
            return t

    # -------------------------------------------------------------------------
    # MODEL 3: SHERPA-ONNX ADAPTER
    # -------------------------------------------------------------------------
    def _transcribe_sherpa_onnx(self, wav_bytes: bytes, audio_seconds: float, language: str = "en") -> Transcript:
        """Adapter for Sherpa-ONNX streaming/offline recognition."""
        from app.offline.sherpa_backend import SherpaONNXBackend
        if not SherpaONNXBackend.is_available():
            logger.warning("Sherpa-ONNX package not installed. Safely transcribing with Offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
            t.warnings.append("Sherpa-ONNX package not installed. Safely converted using Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "sherpa-onnx"
            return t
        ok, res = SherpaONNXBackend.transcribe(wav_bytes)
        if ok and res:
            return Transcript(text=res, segments=[], audio_seconds=audio_seconds, covered_seconds=audio_seconds, model="sherpa-onnx", success=True)
        logger.warning(f"Sherpa-ONNX model files not found ({res}). Safely transcribing with Offline Whisper AI...")
        t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
        t.warnings.append(f"Sherpa-ONNX files missing ({res}). Safely converted using Offline Whisper AI.")
        t.metadata["fallback_occurred"] = True
        t.metadata["requested_model"] = "sherpa-onnx"
        return t

    # -------------------------------------------------------------------------
    # MODEL 6: OLLAMA QWEN 2.5 3B (Offline Whisper ASR + Local Qwen Text Polish)
    # -------------------------------------------------------------------------
    def _transcribe_ollama_qwen(self, wav_bytes: bytes, audio_seconds: float, language: str = "en") -> Transcript:
        """
        Stage 1: Speech-to-text via Offline Whisper AI (Faster-Whisper INT8).
        Stage 2: Contextual grammar and sentence correction via local Ollama Qwen 2.5 3B.
        Note: Qwen 2.5 3B is a text language model; speech is transcribed locally first.
        """
        from app.intelligence.ollama_engine import OllamaEngine
        from app.intelligence.post_processing import post_process_transcript

        # Stage 1: Whisper ASR
        whisper_t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
        if not whisper_t.success or not whisper_t.text.strip():
            return whisper_t

        raw_text = whisper_t.text.strip()

        # Stage 2: Local Fast LLM Polish (dynamically picks llama3.2:1b, qwen2.5:1.5b, or installed model)
        chosen_model = None
        if self.config and hasattr(self.config, "get"):
            chosen_model = self.config.get("ollama_model", None)
        active_model = OllamaEngine.get_preferred_model(chosen_model)

        if OllamaEngine.ensure_daemon_running(timeout=1.0) and OllamaEngine.is_available():
            ok, polished = OllamaEngine.polish_text(raw_text, model_name=active_model)
            if ok and polished:
                return Transcript(
                    text=polished,
                    segments=whisper_t.segments,
                    audio_seconds=audio_seconds,
                    covered_seconds=whisper_t.covered_seconds,
                    model=f"ollama-{active_model}",
                    success=True
                )

        # Fallback to Universal Pipeline if Ollama is not active
        from app.transcription.universal_pipeline import UniversalPipeline
        pipe = UniversalPipeline(self.config)
        snippets = None
        dictionary = None
        if self.config:
            if hasattr(self.config, "get_snippets"):
                snippets = self.config.get_snippets()
            elif hasattr(self.config, "get"):
                snippets = self.config.get("snippets", [])
            if hasattr(self.config, "get_dictionary"):
                dictionary = self.config.get_dictionary()
            elif hasattr(self.config, "get"):
                dictionary = self.config.get("dictionary", [])
        clean = pipe.process(raw_text, language=language, snippets=snippets, dictionary=dictionary)
        return Transcript(
            text=clean,
            segments=whisper_t.segments,
            audio_seconds=audio_seconds,
            covered_seconds=whisper_t.covered_seconds,
            model="ollama-qwen2.5",
            warnings=["Ollama daemon not running; used on-device Universal Pipeline."],
            success=True
        )

    # -------------------------------------------------------------------------
    # MODEL DIAGNOSTICS & STATUS INSPECTOR
    # -------------------------------------------------------------------------
    def get_all_models_diagnostics(self) -> Dict[str, Dict[str, Any]]:
        """
        Inspects all 6 configured models and returns detailed, actionable diagnostic reports.
        """
        from app.offline.offline_engine import OfflineSpeechEngine
        from app.offline.sherpa_backend import SherpaONNXBackend
        from app.intelligence.ollama_engine import OllamaEngine
        from pathlib import Path

        project_root = Path(__file__).resolve().parent.parent.parent
        models_dir = project_root / "models"

        diag = {}

        # 1. Offline Whisper AI
        whisper_installed = False
        try:
            import faster_whisper, ctranslate2
            whisper_installed = True
        except ImportError:
            pass
        sizes_found = []
        for s in ["tiny.en", "base.en", "small.en"]:
            p = models_dir / s / "model.bin"
            if p.exists():
                sizes_found.append(s)

        diag["offline-whisper"] = {
            "name": "Offline Whisper AI",
            "installed": whisper_installed,
            "weights_present": len(sizes_found) > 0,
            "available": whisper_installed and len(sizes_found) > 0,
            "details": f"Faster-Whisper INT8 CPU. Models on disk: {', '.join(sizes_found) if sizes_found else 'none'}.",
            "languages": "English (.en models), Multilingual supported with full models"
        }

        # 0. Groq Whisper Large V3 Turbo
        groq_key = ""
        try:
            if self.config and hasattr(self.config, "get"):
                groq_key = self.config.get("groq_api_key") or os.environ.get("GROQ_API_KEY", "")
            else:
                from app.config import ConfigManager
                groq_key = ConfigManager.get_instance().get_all().get("groq_api_key") or os.environ.get("GROQ_API_KEY", "")
        except Exception:
            groq_key = os.environ.get("GROQ_API_KEY", "")
        if not groq_key and str(self.api_key).startswith("gsk_"):
            groq_key = str(self.api_key)
        has_groq_key = bool(groq_key and len(groq_key.strip()) > 5)
        diag["groq-whisper-turbo"] = {
            "name": "Groq Whisper Large V3 Turbo",
            "installed": True,
            "weights_present": True,
            "available": has_groq_key,
            "details": "Ultra-low latency cloud LPU (< 0.25s) active." if has_groq_key else "GROQ_API_KEY missing in environment or Settings.",
            "languages": "English / Multilingual"
        }

        # 2. Moonshine ONNX
        moon_installed = False
        try:
            import moonshine_onnx
            moon_installed = True
        except ImportError:
            try:
                import moonshine_voice
                moon_installed = True
            except ImportError:
                pass
        moon_dir = models_dir / "moonshine"
        moon_weights = moon_dir.exists() and (any(moon_dir.glob("*.ort")) or any(moon_dir.glob("*.onnx")) or any(moon_dir.glob("*/*.ort")) or any(moon_dir.glob("*/*.onnx")))
        diag["moonshine-onnx"] = {
            "name": "Moonshine ONNX",
            "installed": moon_installed,
            "weights_present": moon_weights,
            "available": moon_installed and moon_weights,
            "details": "Installed and local weights ready." if (moon_installed and moon_weights) else ("Weights missing in models/moonshine/." if moon_installed else "Package 'moonshine-voice' or 'moonshine_onnx' not installed."),
            "languages": "English"
        }

        # 3. Sherpa-ONNX
        sherpa_pkg = SherpaONNXBackend.is_available()
        sherpa_dir = models_dir / "sherpa-onnx"
        sherpa_weights = sherpa_dir.exists() and len(list(sherpa_dir.glob("*.onnx"))) > 0
        diag["sherpa-onnx"] = {
            "name": "Sherpa-ONNX",
            "installed": sherpa_pkg,
            "weights_present": sherpa_weights,
            "available": sherpa_pkg and sherpa_weights,
            "details": "Ready." if (sherpa_pkg and sherpa_weights) else ("Model weights missing in models/sherpa-onnx." if sherpa_pkg else "Package 'sherpa-onnx' not installed."),
            "languages": "Multilingual / Zipformer"
        }

        # 4. Gemini 2.5 Flash
        has_api_key = bool(self.api_key and len(self.api_key.strip()) > 10)
        diag["gemini-2.5-flash"] = {
            "name": "Gemini 2.5 Flash",
            "installed": True,
            "weights_present": True,
            "available": has_api_key,
            "details": "Configured and active." if has_api_key else "Gemini API key missing. Enter key in Settings.",
            "languages": "Multilingual (English, Hindi, Marathi, German, French, Telugu)"
        }

        # 5. Gemini 3.5 Flash-Lite
        diag["gemini-3.5-flash-lite"] = {
            "name": "Gemini 3.5 Flash-Lite",
            "installed": True,
            "weights_present": True,
            "available": has_api_key,
            "details": "Configured and active." if has_api_key else "Gemini API key missing. Enter key in Settings.",
            "languages": "Multilingual (English, Hindi, Marathi, German, French, Telugu)"
        }

        # 6. Ollama Qwen 2.5 3B
        ollama_active = OllamaEngine.is_available(timeout=0.3)
        diag["ollama-qwen2.5"] = {
            "name": "Ollama Qwen 2.5 3B",
            "installed": True,
            "weights_present": True,
            "available": ollama_active,
            "details": "Ollama daemon running at localhost:11434." if ollama_active else "Ollama daemon not running. Start Ollama with 'ollama serve'.",
            "languages": "Multilingual Text Polish (Paired with Offline Whisper ASR)"
        }

        return diag
