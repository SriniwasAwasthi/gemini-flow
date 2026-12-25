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
import math
import time
import wave
import base64
import inspect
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
    _gemini_invalid_keys: set = set()
    _groq_rate_limited_until: Dict[str, float] = {}
    _moonshine_cache: Dict[str, Any] = {}

    @classmethod
    def invalidate_auth_cache(cls):
        """Clears cached rejected cloud credentials when user updates settings."""
        cls._groq_invalid_keys.clear()
        cls._gemini_invalid_keys.clear()
        cls._groq_rate_limited_until.clear()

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

    def _is_offline_fallback_enabled(self) -> bool:
        """Checks whether automatic local Faster-Whisper fallback is enabled in config."""
        if self.config is None:
            return True
        try:
            if hasattr(self.config, "get"):
                val = self.config.get("offline_fallback_enabled", None)
                if isinstance(val, bool):
                    return val
            if hasattr(self.config, "get_offline_fallback_enabled"):
                res = self.config.get_offline_fallback_enabled()
                if isinstance(res, bool):
                    return res
        except Exception:
            pass
        return True

    def _build_biasing_terms(
        self,
        max_terms: int = 30,
        app_category: str = "",
        app_name: str = "",
    ) -> List[str]:
        """
        Collects deduplicated acoustic biasing terms prioritizing app_scope-matched
        VocabEngine entries, followed by user custom_vocabulary/custom_dictionary,
        auto-learned/global VocabEngine entries, dictionary entries, and built-in defaults.
        """
        scoped_terms: List[str] = []
        priority_terms: List[str] = []
        secondary_terms: List[str] = []
        builtin_terms: List[str] = []

        cat_low = (app_category or "").strip().lower()
        app_low = (app_name or "").strip().lower()
        active_scopes = set()
        if cat_low and cat_low != "general":
            active_scopes.add(cat_low)
        if app_low and app_low != "general":
            active_scopes.add(app_low)
        if active_scopes & {"code", "coding", "ide", "terminal", "developer", "programming", "technical"}:
            active_scopes.update({"code", "coding", "ide", "terminal", "developer", "programming", "technical"})

        def _extract_to(items: Any, dest: List[str]) -> None:
            if not isinstance(items, (list, tuple)):
                return
            _u_toks = {
                w.lower()
                for raw_u in (os.environ.get("USERNAME", ""), Path.home().name)
                for w in re.findall(r"[A-Za-z0-9]{3,}", str(raw_u or ""))
            }
            for item in items:
                if isinstance(item, dict):
                    spoken_raw = (item.get("spoken") or "").strip()
                    term = (item.get("replacement") or item.get("word") or item.get("term") or spoken_raw).strip()
                    is_auto_item = bool(item.get("auto_learned"))
                    if is_auto_item:
                        if _u_toks and any(w in _u_toks for w in re.findall(r"[A-Za-z0-9]+", term.lower())):
                            continue
                        try:
                            from app.vocabulary.auto_learner import AutoLearner as _AL
                            if _AL.is_sensitive_correction(spoken_raw or term, term):
                                continue
                            if spoken_raw and spoken_raw.lower() != term.lower() and not _AL.is_valid_learning_candidate(spoken_raw, term):
                                continue
                        except Exception:
                            pass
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

        # 2. Auto-learned & User VocabEngine entries prioritized strictly ahead of static defaults,
        #    with app_scope-matched entries ranked at the very top.
        #    Keep explicit user Personal entries (e.g. speaker name), while blocking auto-learned
        #    OS username tokens and stopwords to prevent unsolicited poison.
        os_user_tokens = {
            w.lower()
            for raw_u in (os.environ.get("USERNAME", ""), Path.home().name)
            for w in re.findall(r"[A-Za-z0-9]{3,}", str(raw_u or ""))
        }
        auto_learned_terms: List[str] = []
        try:
            if VocabEngine is not None:
                ve = VocabEngine.get_instance()
                try:
                    from app.vocabulary.auto_learner import AutoLearner as _AL, _UNLEARNABLE_STOPWORDS as _AL_STOP
                except Exception:
                    _AL = None
                    _AL_STOP = set()
                for entry in getattr(ve, "entries", []):
                    if getattr(entry, "enabled", True):
                        ct = (getattr(entry, "canonical_term", "") or "").strip()
                        if len(ct) > 1:
                            is_auto = bool(getattr(entry, "auto_learned", False))
                            if is_auto:
                                if os_user_tokens and any(t in os_user_tokens for t in re.findall(r"[A-Za-z0-9]+", ct.lower())):
                                    continue
                                if ct.lower() in _AL_STOP:
                                    continue
                                if _AL is not None:
                                    aliases = getattr(entry, "aliases", None) or []
                                    sample_alias = str(aliases[0]) if aliases else ct
                                    if _AL.is_sensitive_correction(sample_alias, ct):
                                        continue
                                    if sample_alias.lower() != ct.lower() and not _AL.is_valid_learning_candidate(sample_alias, ct):
                                        continue
                            entry_scope = str(getattr(entry, "app_scope", "global") or "global").strip().lower()
                            scope_hit = bool(
                                active_scopes
                                and entry_scope
                                and entry_scope != "global"
                                and (entry_scope in active_scopes or any(sc in entry_scope for sc in active_scopes))
                            )
                            if scope_hit:
                                scoped_terms.append(ct)
                            elif is_auto and (" " not in ct or len(ct.split()) <= 3):
                                auto_learned_terms.append(ct)
                            elif ct.lower() in builtin_vocab_terms:
                                builtin_terms.append(ct)
                            else:
                                priority_terms.append(ct)
        except Exception:
            pass
        if auto_learned_terms:
            priority_terms = auto_learned_terms + priority_terms
        if scoped_terms:
            priority_terms = scoped_terms + priority_terms

        # 3. Config dictionary (user entity/proper-noun terms ranked before multi-word prose & defaults)
        try:
            if self.config is not None:
                dict_entries: List[Any] = []
                if hasattr(self.config, "get_dictionary"):
                    dict_entries = self.config.get_dictionary() or []
                elif hasattr(self.config, "get"):
                    dict_entries = self.config.get("dictionary", []) or []
                tmp_dict: List[str] = []
                _extract_to(dict_entries, tmp_dict)
                dict_proper_terms: List[str] = []
                dict_short_terms: List[str] = []
                for t in tmp_dict:
                    if t.lower() in builtin_dict_terms:
                        builtin_terms.append(t)
                    else:
                        words_t = t.split()
                        has_entity_shape = any(c.isupper() or c.isdigit() or c in "_-./" for c in t)
                        if len(words_t) <= 2 and has_entity_shape:
                            dict_proper_terms.append(t)
                        elif len(words_t) <= 2:
                            dict_short_terms.append(t)
                        else:
                            secondary_terms.append(t)
                if dict_proper_terms:
                    keep_head = len(scoped_terms) + len(auto_learned_terms)
                    priority_terms = (
                        priority_terms[:keep_head]
                        + dict_proper_terms
                        + priority_terms[keep_head:]
                    )
                secondary_terms = dict_short_terms + secondary_terms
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

    def _resolve_single_language_code(self, language: Optional[str]) -> Optional[str]:
        """
        Resolves an explicit ISO-639-1 language code to pin in ASR decoders when a single
        language is active. Returns None in multi-language / 'All' / auto-detect mode.
        """
        sel_langs: List[str] = []
        try:
            if self.config and hasattr(self.config, "get_selected_languages"):
                sel_langs = self.config.get_selected_languages() or []
        except Exception:
            sel_langs = []
        sel_low = {s.strip().lower() for s in sel_langs if isinstance(s, str) and s.strip()}
        if "all" in sel_low or len(sel_low) > 1:
            return None

        raw_lang = (language or "").strip().lower()
        if raw_lang in ("", "auto", "all"):
            try:
                if self.config and hasattr(self.config, "get_primary_language_code"):
                    cfg_code = self.config.get_primary_language_code()
                    raw_lang = (cfg_code or "").strip().lower()
            except Exception:
                raw_lang = ""
        if not raw_lang or raw_lang in ("auto", "all"):
            return None
        base_code = raw_lang.split("-")[0].strip()
        # Whisper / Groq use 'jw' for Javanese (ISO 639-1 is 'jv')
        whisper_code_map = {"jv": "jw"}
        return whisper_code_map.get(base_code, base_code)

    def _build_whisper_prompt(
        self,
        previous_context: str = "",
        max_chars: int = 850,
        max_terms: int = 30,
        app_category: str = "",
        app_name: str = "",
        language: Optional[str] = None,
    ) -> str:
        """
        Constructs a priority-packed Whisper decoder prompt without metadata labels.
        Prioritizes: (1) app-scoped custom vocabulary/dictionary terms + (2) recent spoken/caret
        continuity context, then prepends language-appropriate style priming if space allows.
        """
        vocab_terms = self._build_biasing_terms(
            max_terms=max_terms,
            app_category=app_category,
            app_name=app_name,
        )
        terms_str = f"{', '.join(vocab_terms)}." if vocab_terms else ""

        ctx_tail = ""
        if previous_context and previous_context.strip():
            # Strip app/window/category/key-terms metadata labels; retain spoken & caret continuity text.
            clean_ctx = re.sub(
                r'(?:Application|Window|Category|Key\s*Terms)\s*:[^.]*\.?\s*',
                '',
                previous_context,
                flags=re.IGNORECASE,
            )
            clean_ctx = re.sub(r'\bCaret\s*Text\s*:\s*', '', clean_ctx, flags=re.IGNORECASE).strip()
            if clean_ctx:
                ctx_tail = " ".join(clean_ctx.split()[-40:])[:280]

        core_parts = [p for p in (terms_str, ctx_tail) if p]
        core = " ".join(core_parts).strip()

        # Select language-appropriate primer so non-English speech is never biased toward Latin/English
        sel_langs: List[str] = []
        try:
            if self.config and hasattr(self.config, "get_selected_languages"):
                sel_langs = self.config.get_selected_languages() or []
        except Exception:
            sel_langs = []
        sel_low = {s.strip().lower() for s in sel_langs if isinstance(s, str) and s.strip()}
        raw_l = (language or "").strip()
        is_english_only = (
            (not sel_low or (len(sel_low) == 1 and ("english" in sel_low or "en" in sel_low)))
            and raw_l.lower() in ("", "en", "eng", "english")
        )
        if not is_english_only:
            native_primer = ""
            try:
                from app.languages import get_language_by_code, get_language_by_name
                target_item = None
                if raw_l and raw_l.lower() not in ("auto", "all"):
                    target_item = get_language_by_code(raw_l) or get_language_by_name(raw_l)
                elif len(sel_langs) == 1 and str(sel_langs[0]).strip().lower() != "all":
                    target_item = get_language_by_name(str(sel_langs[0])) or get_language_by_code(str(sel_langs[0]))
                if target_item and target_item.sample_hints:
                    native_primer = f"{target_item.native_name}: {target_item.sample_hints}."
            except Exception:
                native_primer = ""
            primers = [p for p in (native_primer,) if p]
            if not core:
                return (native_primer or "")[:max_chars]
            for primer in primers:
                candidate = f"{primer} {core}".strip()
                if len(candidate) <= max_chars:
                    return candidate
            return core[:max_chars]

        if not core:
            return WHISPER_INITIAL_PROMPT[:max_chars]

        for primer in (WHISPER_INITIAL_PROMPT, "Properly punctuated dictation."):
            candidate = f"{primer} {core}".strip()
            if len(candidate) <= max_chars:
                return candidate

        # Budget tight: preserve custom terms and latest context tail without boilerplate truncation.
        if terms_str and ctx_tail:
            avail_ctx = max_chars - len(terms_str) - 1
            if avail_ctx >= 40:
                return f"{terms_str} {ctx_tail[-avail_ctx:]}".strip()
        return core[:max_chars]

    def _is_prompt_bias_echo(
        self,
        text: str,
        biasing_terms: Optional[List[str]] = None,
        avg_logprob: Optional[float] = None,
        max_no_speech: float = 0.0,
    ) -> bool:
        """
        Detects when Whisper echoes back injected biasing vocabulary lists, prompt boilerplate,
        or unsolicited 1-2 word personal/OS-user names instead of real speech.
        Short intentional utterances with strong acoustic confidence are preserved.
        """
        if not text or not text.strip():
            return False
        low = re.sub(r"\s+", " ", text.lower().strip())
        if (
            "this is a properly punctuated" in low
            or "grammatically correct english dictation" in low
            or "with commas, periods, and question marks" in low
        ):
            return True

        os_name_words: set[str] = set()
        for raw_u in (os.environ.get("USERNAME", ""), Path.home().name):
            for w in re.findall(r"[a-z]{3,}", str(raw_u or "").lower()):
                os_name_words.add(w)

        term_words: set[str] = set(os_name_words)
        if biasing_terms:
            for t in biasing_terms:
                for w in re.findall(r"[a-z0-9]+", str(t).lower()):
                    if len(w) >= 3:
                        term_words.add(w)
        if not term_words:
            return False
        tokens = [w for w in re.findall(r"[a-z0-9]+", low) if len(w) >= 2]
        if not tokens:
            return False
        match_ratio = sum(1 for tok in tokens if tok in term_words) / len(tokens)
        if len(tokens) <= 2 and match_ratio >= 1.0:
            is_os_only = bool(os_name_words and all(tok in os_name_words for tok in tokens))
            if (
                max_no_speech >= 0.30
                or (avg_logprob is not None and avg_logprob < -0.60)
                or (is_os_only and (avg_logprob is None or avg_logprob < -0.30))
            ):
                return True
        if len(tokens) >= 3 and match_ratio >= 0.80:
            # Multi-term regurgitation with weak acoustics or >= 4 consecutive prompt-list terms
            if (avg_logprob is not None and avg_logprob < -0.75) or max_no_speech >= 0.40 or len(tokens) >= 4:
                return True
        return False

    @staticmethod
    def _whisper_supports_hotwords(model: Any) -> bool:
        """Checks whether model.transcribe accepts 'hotwords' or **kwargs safely."""
        try:
            sig = inspect.signature(model.transcribe)
            for p in sig.parameters.values():
                if p.name == "hotwords" or p.kind == inspect.Parameter.VAR_KEYWORD:
                    return True
        except Exception:
            pass
        return False

    @staticmethod
    def _compute_segment_confidence_metrics(
        seg_records: List[Tuple[str, Optional[float], Optional[float]]],
        full_text: str,
        wav_bytes: bytes,
        audio_seconds: float,
        vad_speech_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Computes confidence_score, avg_logprob, completeness_gap, and low_confidence flags uniformly."""
        logprobs = [lp for _, lp, _ in seg_records if isinstance(lp, (int, float))]
        comps = [cr for _, _, cr in seg_records if isinstance(cr, (int, float))]
        low_segs = [txt for txt, lp, _ in seg_records if txt and isinstance(lp, (int, float)) and lp < -0.75]

        mean_lp = round(sum(logprobs) / len(logprobs), 4) if logprobs else None
        max_comp = round(max(comps), 3) if comps else None
        empty_on_speech = (
            not (full_text or "").strip()
            and audio_seconds >= 0.4
            and bool(wav_bytes)
            and AudioRecorder.contains_speech(wav_bytes, threshold_rms=0.002, threshold_peak=0.008)
        )
        word_count = len((full_text or "").strip().split())
        completeness_gap = bool(
            vad_speech_seconds is not None
            and float(vad_speech_seconds) >= 3.0
            and (word_count / max(float(vad_speech_seconds), 0.1)) < 1.0
        )
        low_conf = bool(
            empty_on_speech
            or completeness_gap
            or (mean_lp is not None and mean_lp < -0.75)
            or (max_comp is not None and max_comp > 2.25)
        )

        meta: Dict[str, Any] = {}
        if mean_lp is not None:
            meta["avg_logprob"] = mean_lp
            meta["confidence_score"] = round(max(0.0, min(1.0, math.exp(mean_lp))), 3)
        if max_comp is not None:
            meta["max_compression_ratio"] = max_comp
        if completeness_gap:
            meta["completeness_gap"] = True
            meta["vad_speech_seconds"] = round(float(vad_speech_seconds), 3)
        if low_conf:
            meta["low_confidence"] = True
        if low_segs:
            meta["low_confidence_segments"] = low_segs
        return meta

    @classmethod
    def _extract_whisper_confidence(
        cls,
        segments: List[Any],
        full_text: str,
        wav_bytes: bytes,
        audio_seconds: float,
    ) -> Dict[str, Any]:
        records: List[Tuple[str, Optional[float], Optional[float]]] = []
        for s in segments or []:
            txt = str(getattr(s, "text", "") or "").strip()
            if not txt or getattr(s, "no_speech_prob", 0.0) > 0.65:
                continue
            lp = getattr(s, "avg_logprob", None)
            cr = getattr(s, "compression_ratio", None)
            records.append((txt, float(lp) if isinstance(lp, (int, float)) else None, float(cr) if isinstance(cr, (int, float)) else None))
        return cls._compute_segment_confidence_metrics(records, full_text, wav_bytes, audio_seconds)

    @classmethod
    def _extract_dict_segments_confidence(
        cls,
        segments: List[Dict[str, Any]],
        full_text: str,
        wav_bytes: bytes,
        audio_seconds: float,
    ) -> Dict[str, Any]:
        records: List[Tuple[str, Optional[float], Optional[float]]] = []
        for s in segments or []:
            if not isinstance(s, dict):
                continue
            txt = str(s.get("text", "") or "").strip()
            if not txt or float(s.get("no_speech_prob", 0.0) or 0.0) > 0.65:
                continue
            lp = s.get("avg_logprob")
            cr = s.get("compression_ratio")
            records.append((txt, float(lp) if isinstance(lp, (int, float)) else None, float(cr) if isinstance(cr, (int, float)) else None))
        return cls._compute_segment_confidence_metrics(records, full_text, wav_bytes, audio_seconds)

    def _get_valid_groq_key(self) -> str:
        groq_key = ""
        if self.api_key and str(self.api_key).startswith("gsk_"):
            groq_key = str(self.api_key)
        else:
            try:
                if self.config and hasattr(self.config, "get_groq_api_key"):
                    groq_key = self.config.get_groq_api_key() or ""
                elif self.config and hasattr(self.config, "get"):
                    groq_key = self.config.get("groq_api_key") or ""
                else:
                    groq_key = os.environ.get("GROQ_API_KEY", "")
            except Exception:
                groq_key = os.environ.get("GROQ_API_KEY", "")
        groq_key = str(groq_key or "").strip()
        if not groq_key or groq_key in self._groq_invalid_keys:
            return ""
        return groq_key

    def _maybe_escalate_low_confidence(
        self,
        transcript: Transcript,
        wav_bytes: bytes,
        duration: float,
        requested_model: str,
        system_instruction: str = "",
        language: str = "en",
        previous_context: str = "",
        decode_mode: str = "auto",
        pre_vad_trimmed: bool = False,
        vad_speech_seconds: Optional[float] = None,
        untrimmed_wav_bytes: Optional[bytes] = None,
        app_category: str = "",
        app_name: str = "",
        has_vision_context: bool = False,
    ) -> Transcript:
        """
        Confidence & Completeness-driven Tier-2 escalation on final (non-streaming) decodes:
        Re-decodes low-confidence, low-word-density, or empty-on-speech Tier-1 outputs using
        un-trimmed audio and a stronger Tier-2 verifier (Gemini 2.5 Flash multimodal audio
        when online & permitted -> Groq Whisper Turbo -> local small.en beam_size=5).
        """
        if not transcript or not transcript.success:
            return transcript
        if has_vision_context and "gemini" in (transcript.model or "").lower():
            return transcript
        if (decode_mode or "auto").strip().lower() == "streaming":
            return transcript

        meta = getattr(transcript, "metadata", None)
        if not isinstance(meta, dict):
            meta = {}
            transcript.metadata = meta
        if meta.get("fallback_occurred"):
            return transcript

        t1_text = (transcript.text or "").strip()
        if vad_speech_seconds is not None and float(vad_speech_seconds) >= 3.0:
            w_density = len(t1_text.split()) / max(float(vad_speech_seconds), 0.1)
            if w_density < 1.0:
                meta["completeness_gap"] = True
                meta["vad_speech_seconds"] = round(float(vad_speech_seconds), 3)
                meta["low_confidence"] = True

        esc_wav = untrimmed_wav_bytes if (untrimmed_wav_bytes and len(untrimmed_wav_bytes) >= 800) else wav_bytes
        empty_on_speech = (
            not t1_text
            and duration >= 0.4
            and AudioRecorder.contains_speech(esc_wav, threshold_rms=0.002, threshold_peak=0.008)
        )
        low_conf_words = list(meta.get("low_confidence_words") or [])
        is_low_conf = bool(meta.get("low_confidence", False) or meta.get("completeness_gap", False) or low_conf_words)
        if not (empty_on_speech or is_low_conf):
            return transcript

        t1_model_low = (transcript.model or requested_model or "").strip().lower()
        req_low = (requested_model or "").strip().lower()
        reason = (
            "empty_on_speech"
            if empty_on_speech
            else ("completeness_gap" if meta.get("completeness_gap") else ("low_confidence_words" if low_conf_words else "low_confidence"))
        )

        # Strict offline privacy guard: never send audio to cloud if user explicitly picked an offline/local model
        is_explicit_offline = (
            any(tok in req_low for tok in ("offline", "whisper", "moonshine", "sherpa", "ollama", "qwen", "gemma"))
            and not any(tok in req_low for tok in ("groq", "whisper-large"))
        )
        allow_cloud_esc = True
        if self.config is not None and hasattr(self.config, "get"):
            try:
                val = self.config.get("allow_cloud_confidence_escalation", True)
                if isinstance(val, bool):
                    allow_cloud_esc = val
            except Exception:
                pass

        gem_key = str(self.api_key or "").strip()
        if not gem_key and self.config is not None:
            try:
                if hasattr(self.config, "get_api_key"):
                    gem_key = str(self.config.get_api_key() or "").strip()
                elif hasattr(self.config, "get"):
                    gem_key = str(self.config.get("api_key") or "").strip()
            except Exception:
                gem_key = ""
        has_gemini = bool(
            gem_key
            and not gem_key.startswith("gsk_")
            and gem_key not in self._gemini_invalid_keys
        )
        groq_key = self._get_valid_groq_key()
        project_root = Path(__file__).resolve().parent.parent.parent
        has_small_local = (project_root / "models" / "small.en" / "model.bin").exists()

        esc_dur = duration
        if esc_wav is untrimmed_wav_bytes:
            try:
                esc_dur_calc, _, _, _ = get_audio_info(esc_wav)
                if esc_dur_calc > 0:
                    esc_dur = esc_dur_calc
            except Exception:
                pass

        t2: Optional[Transcript] = None
        if allow_cloud_esc and not is_explicit_offline and has_gemini and "gemini" not in t1_model_low:
            if not self.api_key:
                self.api_key = gem_key
            verify_instr = system_instruction or VERBATIM_PROMPT
            if t1_text or low_conf_words:
                low_words_note = f" Uncertain words flagged: {', '.join(low_conf_words[:8])}." if low_conf_words else ""
                verify_instr = (
                    f"{verify_instr}\n\n"
                    f"Verification Context: A prior ASR pass produced this draft (which may have missed quiet clauses "
                    f"or misheard technical/proper terms): \"{t1_text}\".{low_words_note} "
                    f"Re-transcribe the spoken audio with 100% completeness, restoring any omitted words and resolving "
                    f"uncertain words directly from the audio."
                )
            t2 = self._transcribe_gemini(
                model="gemini-2.5-flash",
                wav_bytes=esc_wav,
                duration=esc_dur,
                system_instruction=verify_instr,
                language=language,
                previous_context=previous_context,
                decode_mode="final",
            )
        elif allow_cloud_esc and not is_explicit_offline and groq_key and not any(tok in t1_model_low for tok in ("groq", "gemini")):
            t2 = self._transcribe_groq(
                wav_bytes=esc_wav,
                audio_seconds=esc_dur,
                language=language,
                previous_context=previous_context,
                decode_mode="final",
                app_category=app_category,
                app_name=app_name,
            )
        elif has_small_local and (
            any(tok in t1_model_low for tok in ("moonshine", "sherpa", "tiny", "base"))
            or esc_wav is not wav_bytes
        ):
            t2 = self._transcribe_faster_whisper(
                wav_bytes=esc_wav,
                audio_seconds=esc_dur,
                language=language,
                previous_context=previous_context,
                model_size="small.en",
                decode_mode="final",
                pre_vad_trimmed=False if esc_wav is untrimmed_wav_bytes else pre_vad_trimmed,
                app_category=app_category,
                app_name=app_name,
            )

        if t2 is None or not t2.success:
            return transcript

        t2_text = (t2.text or "").strip()
        if not t2_text or detect_hallucination_loop(t2_text):
            return transcript

        # Guard against short truncation unless Tier-1 was empty or looping
        if t1_text and not detect_hallucination_loop(t1_text):
            if len(t2_text.split()) < max(1, int(len(t1_text.split()) * 0.4)):
                return transcript

        if t2.metadata is None:
            t2.metadata = {}
        t2.metadata["confidence_escalated"] = True
        t2.metadata["tier1_model"] = transcript.model or requested_model
        t2.metadata["escalation_reason"] = reason
        if esc_wav is untrimmed_wav_bytes:
            t2.metadata["used_untrimmed_audio"] = True
        logger.info(
            f"[CONFIDENCE ESCALATION] Tier-1 '{transcript.model}' ({reason}) -> Tier-2 '{t2.model}' succeeded."
        )
        return t2

    def transcribe(
        self,
        wav_path_or_bytes: Any,
        model_name: str = "gemini-2.5-flash",
        system_instruction: str = "",
        language: str = "en",
        previous_context: str = "",
        image_b64: Optional[str] = None,
        decode_mode: str = "auto",
        pre_vad_trimmed: bool = False,
        vad_speech_seconds: Optional[float] = None,
        untrimmed_wav_bytes: Optional[bytes] = None,
        app_category: str = "",
        app_name: str = "",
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
            if (
                not fb_occ
                and not transcript_obj.metadata.get("confidence_escalated")
                and requested_model
                and getattr(transcript_obj, "model", None)
            ):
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

        t1_res = self._dispatch_single_chunk(
            wav_bytes=wav_bytes,
            duration=duration,
            model_name=model_name,
            system_instruction=system_instruction,
            language=language,
            previous_context=previous_context,
            image_b64=image_b64,
            decode_mode=decode_mode,
            pre_vad_trimmed=pre_vad_trimmed,
            app_category=app_category,
            app_name=app_name,
        )
        t1_res = self._maybe_escalate_low_confidence(
            transcript=t1_res,
            wav_bytes=wav_bytes,
            duration=duration,
            requested_model=model_name,
            system_instruction=system_instruction,
            language=language,
            previous_context=previous_context,
            decode_mode=decode_mode,
            pre_vad_trimmed=pre_vad_trimmed,
            vad_speech_seconds=vad_speech_seconds,
            untrimmed_wav_bytes=untrimmed_wav_bytes,
            app_category=app_category,
            app_name=app_name,
            has_vision_context=bool(image_b64),
        )
        return _finalize(t1_res, duration)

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
        pre_vad_trimmed: bool = False,
        app_category: str = "",
        app_name: str = "",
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
                wav_bytes, duration, language=language, previous_context=previous_context,
                app_category=app_category, app_name=app_name,
            )

        # -------------------------------------------------------------
        # Route 0: Groq Whisper Large V3 Turbo (Ultra-Low Latency Cloud LPU)
        # Checked strictly BEFORE "whisper" to prevent "groq-whisper-turbo" hijacking
        # -------------------------------------------------------------
        if "groq" in model_clean or "turbo" in model_clean or "whisper-large" in model_clean:
            return self._transcribe_groq(
                wav_bytes, duration, language=language, previous_context=previous_context, decode_mode=decode_mode,
                pre_vad_trimmed=pre_vad_trimmed, app_category=app_category, app_name=app_name,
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
                wav_bytes, duration, language=language, previous_context=previous_context,
                model_size=target_size, decode_mode=decode_mode, pre_vad_trimmed=pre_vad_trimmed,
                app_category=app_category, app_name=app_name,
            )

        # -------------------------------------------------------------
        # Route 2: Moonshine ONNX
        # -------------------------------------------------------------
        if "moonshine" in model_clean:
            return self._transcribe_moonshine_onnx(wav_bytes, duration, language=language, decode_mode=decode_mode)

        # -------------------------------------------------------------
        # Route 3: Sherpa-ONNX
        # -------------------------------------------------------------
        if "sherpa" in model_clean:
            return self._transcribe_sherpa_onnx(wav_bytes, duration, language=language)

        # Route 6: Ollama Qwen 3 1.7B (Offline Whisper ASR + Local Qwen 3 Text Correction)
        # -------------------------------------------------------------
        if "ollama" in model_clean or "qwen" in model_clean or "gemma" in model_clean:
            return self._transcribe_ollama_qwen(wav_bytes, duration, language=language, decode_mode=decode_mode, requested_model=model_name)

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
            image_b64=image_b64,
            decode_mode=decode_mode,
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
        pre_vad_trimmed: bool = False,
        app_category: str = "",
        app_name: str = "",
    ) -> Transcript:
        """
        Executes faster-whisper offline ASR with:
        - Streaming preview: tiny.en (CPU) / beam_size=1
        - Final/single-shot: small.en (or base.en with offline_fast_cpu_profile) + beam_size=5 + hotwords
        - vad_filter with threshold=0.18, min_silence_duration_ms=600, speech_pad_ms=450
        - Audio > 30s coverage fallback & hallucination loop detection
        """
        from app.offline.offline_engine import OfflineSpeechEngine

        effective_mode = (decode_mode or "auto").strip().lower()
        fast_cpu_profile = False
        configured_size = None
        if self.config and hasattr(self.config, "get"):
            try:
                fast_cpu_profile = bool(self.config.get("offline_fast_cpu_profile", False))
                configured_size = self.config.get("whisper_model", None)
            except Exception:
                fast_cpu_profile = False
                configured_size = None

        # Use explicitly requested model_size, else prefer accurate base.en/small.en over tiny.en on streaming CPU
        selected_size = model_size
        if not selected_size:
            if effective_mode == "streaming" and not OfflineSpeechEngine.is_cuda_available():
                if configured_size and str(configured_size) == "tiny.en":
                    selected_size = "tiny.en"
                else:
                    selected_size = OfflineSpeechEngine.resolve_default_model_size(
                        decode_mode=effective_mode, fast_cpu_profile=fast_cpu_profile
                    )
            elif configured_size:
                if fast_cpu_profile and not OfflineSpeechEngine.is_cuda_available() and str(configured_size) == "small.en":
                    selected_size = OfflineSpeechEngine.resolve_default_model_size(
                        decode_mode=effective_mode, fast_cpu_profile=True
                    )
                else:
                    selected_size = str(configured_size)
            else:
                selected_size = OfflineSpeechEngine.resolve_default_model_size(
                    decode_mode=effective_mode, fast_cpu_profile=fast_cpu_profile
                )

        model = OfflineSpeechEngine.get_whisper_model(selected_size)
        if model is None:
            model = OfflineSpeechEngine.get_whisper_model("small.en")
        if model is None:
            model = OfflineSpeechEngine.get_whisper_model("base.en")
        if model is None:
            model = OfflineSpeechEngine.get_whisper_model("tiny.en")
        if model is None:
            return Transcript(
                text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                model="offline-whisper", success=False, error_message="Whisper model failed to load."
            )

        whisper_prompt = self._build_whisper_prompt(
            previous_context=previous_context,
            max_chars=850,
            max_terms=25,
            app_category=app_category,
            app_name=app_name,
            language=language,
        )

        # Directive 3 (SYSTRAN/faster-whisper & snakers4/silero-vad benchmarks)
        # Skip redundant second-pass VAD when AudioRecorder already ran Silero VAD + 450ms padding.
        vad_params = dict(threshold=0.18, min_silence_duration_ms=600, speech_pad_ms=450)
        if pre_vad_trimmed or (audio_seconds < 3.5 and effective_mode == "streaming"):
            use_vad = False
        else:
            use_vad = True

        # Pass 16kHz mono PCM16 WAV directly as float32 numpy array to skip PyAV container decode overhead
        whisper_input: Any = None
        if len(wav_bytes) >= 44 and wav_bytes[:4] == b"RIFF":
            try:
                with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                    if wf.getframerate() == 16000 and wf.getnchannels() == 1 and wf.getsampwidth() == 2:
                        pcm_raw = wf.readframes(wf.getnframes())
                        if pcm_raw:
                            whisper_input = np.frombuffer(pcm_raw, dtype=np.int16).astype(np.float32) / 32768.0
            except Exception:
                whisper_input = None
        if whisper_input is None:
            whisper_input = io.BytesIO(wav_bytes)

        # Streaming chunks use greedy beam_size=1 when tiny.en or fast_cpu_profile is active,
        # and beam_size=2 on base.en/small.en to avoid consonant/word substitutions ('correct'->'character');
        # final/single-shot utterances use beam_size=5 for maximum accuracy.
        if effective_mode == "streaming":
            if str(selected_size) == "tiny.en" or fast_cpu_profile:
                beam_val = 1
                best_of_val = 1
            else:
                beam_val = 2
                best_of_val = 2
        else:
            beam_val = 5
            best_of_val = 5
        kwargs: Dict[str, Any] = {
            "beam_size": beam_val,
            "best_of": best_of_val,
            "temperature": 0.0,
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "log_prob_threshold": -1.0,
            "compression_ratio_threshold": 2.4,
            "without_timestamps": (effective_mode == "streaming"),
            "vad_filter": use_vad,
            "vad_parameters": vad_params,
            "initial_prompt": whisper_prompt
        }
        pinned_lang = self._resolve_single_language_code(language)
        if pinned_lang:
            kwargs["language"] = pinned_lang

        # Inject native faster-whisper hotwords for non-personal technical vocabulary boosting
        hotword_terms = [
            t for t in self._build_biasing_terms(
                max_terms=20,
                app_category=app_category,
                app_name=app_name,
            )
            if len(t.strip()) >= 3
        ]
        if hotword_terms and self._whisper_supports_hotwords(model):
            kwargs["hotwords"] = " ".join(hotword_terms)

        # Strategy A: Whole-file transcription
        try:
            segments_iter, info = model.transcribe(whisper_input, **kwargs)
            # Fully consume generator
            segments = list(segments_iter)
        except Exception as ex:
            logger.error(f"Whisper whole-file transcription error: {ex}")
            segments = []

        seg_dicts = [
            {"start": float(s.start), "end": float(s.end), "text": s.text.strip()}
            for s in segments
            if (
                s.text.strip()
                and getattr(s, "no_speech_prob", 0.0) <= 0.60
                and getattr(s, "compression_ratio", 0.0) <= 2.4
                and not (getattr(s, "no_speech_prob", 0.0) > 0.40 and getattr(s, "avg_logprob", 0.0) < -1.25)
                and not detect_hallucination_loop(s.text.strip())
            )
        ]
        text_whole = " ".join([s["text"] for s in seg_dicts]).strip()
        covered_sec_whole = seg_dicts[-1]["end"] if seg_dicts else 0.0
        conf_meta = self._extract_whisper_confidence(segments, text_whole, wav_bytes, audio_seconds)
        if text_whole and self._is_prompt_bias_echo(
            text_whole,
            biasing_terms=self._build_biasing_terms(max_terms=25, app_category=app_category, app_name=app_name),
            avg_logprob=conf_meta.get("avg_logprob"),
            max_no_speech=max((float(getattr(s, "no_speech_prob", 0.0) or 0.0) for s in segments), default=0.0),
        ):
            logger.warning(f"Whisper prompt-bias echo purged: '{text_whole}'")
            text_whole = ""
            seg_dicts = []

        # Targeted high-beam retry (beam_size=5, temperature=0.0) when final pass has low confidence
        if (
            effective_mode != "streaming"
            and beam_val < 5
            and conf_meta.get("low_confidence")
            and not detect_hallucination_loop(text_whole)
        ):
            retry_kwargs = dict(kwargs)
            retry_kwargs["beam_size"] = 5
            retry_kwargs["best_of"] = 5
            retry_kwargs["temperature"] = 0.0
            try:
                retry_audio = whisper_input if isinstance(whisper_input, np.ndarray) else io.BytesIO(wav_bytes)
                r_iter, r_info = model.transcribe(
                    retry_audio,
                    **retry_kwargs
                )
                r_segs = list(r_iter)
                r_dicts = [
                    {"start": float(s.start), "end": float(s.end), "text": s.text.strip()}
                    for s in r_segs
                    if s.text.strip() and getattr(s, "no_speech_prob", 0.0) <= 0.65
                ]
                r_text = " ".join([s["text"] for s in r_dicts]).strip()
                r_conf = self._extract_whisper_confidence(r_segs, r_text, wav_bytes, audio_seconds)
                old_lp = conf_meta.get("avg_logprob")
                new_lp = r_conf.get("avg_logprob")
                better_lp = (new_lp is not None and (old_lp is None or new_lp > old_lp))
                rescued_empty = (not text_whole and bool(r_text))
                if r_text and not detect_hallucination_loop(r_text) and (better_lp or rescued_empty):
                    segments = r_segs
                    seg_dicts = r_dicts
                    text_whole = r_text
                    covered_sec_whole = seg_dicts[-1]["end"] if seg_dicts else 0.0
                    conf_meta = r_conf
                    if r_info is not None:
                        info = r_info
            except Exception as hb_err:
                logger.debug(f"High-beam retry skipped: {hb_err}")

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

        detected_fw_lang = str(getattr(info, "language", "") or "").strip() if "info" in locals() and info is not None else ""
        out_meta: Dict[str, Any] = dict(conf_meta) if conf_meta else {}
        if detected_fw_lang:
            out_meta["detected_language"] = detected_fw_lang
        return Transcript(
            text=text_whole,
            segments=seg_dicts,
            audio_seconds=audio_seconds,
            covered_seconds=covered_sec_whole,
            model="offline-whisper",
            metadata=out_meta,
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
        image_b64: Optional[str] = None,
        decode_mode: str = "auto",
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
            vision_prompt = (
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
            try:
                from app.languages import format_language_prompt_instruction
                sel_langs_vis = None
                if self.config and hasattr(self.config, "get_selected_languages"):
                    sel_langs_vis = self.config.get_selected_languages()
                elif language and str(language).strip().lower() not in ("", "auto"):
                    sel_langs_vis = [str(language).strip()]
                if sel_langs_vis:
                    vis_lang_instr = format_language_prompt_instruction(sel_langs_vis)
                    if vis_lang_instr:
                        vision_prompt = f"{vision_prompt}\n\n{vis_lang_instr}"
            except Exception:
                pass
            system_instruction = vision_prompt
        pinned_lang = self._resolve_single_language_code(language)
        if pinned_lang and "[active spoken" not in (system_instruction or "").lower():
            try:
                from app.languages import format_language_prompt_instruction, get_language_by_code
                l_obj = get_language_by_code(pinned_lang)
                lang_label = l_obj.name if l_obj else pinned_lang
                lang_instr = format_language_prompt_instruction([lang_label])
                if lang_instr:
                    system_instruction = f"{system_instruction or VERBATIM_PROMPT}\n\n{lang_instr}"
            except Exception:
                pass
        bias_terms = self._build_biasing_terms(max_terms=30)
        if bias_terms:
            system_instruction = f"{system_instruction or VERBATIM_PROMPT}\n\nProtected Vocabulary / Key Terms (use these exact spellings when heard): {', '.join(bias_terms)}."
        if previous_context and previous_context.strip():
            system_instruction = f"{system_instruction or VERBATIM_PROMPT}\n\nPrevious transcription context for continuity:\n{previous_context.strip()}"
        if not self.api_key:
            if not self._is_offline_fallback_enabled():
                return Transcript(
                    text="", segments=[], audio_seconds=duration, covered_seconds=0.0,
                    model=model, success=False,
                    error_message="Gemini API key missing and offline fallback is disabled."
                )
            logger.warning("No Gemini API key provided. Falling back to offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, duration, language=language, previous_context=previous_context, decode_mode=decode_mode)
            t.warnings.append("Gemini API key missing; routed to offline Whisper.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = model
            return t

        if self.api_key in self._gemini_invalid_keys:
            if not self._is_offline_fallback_enabled():
                return Transcript(
                    text="", segments=[], audio_seconds=duration, covered_seconds=0.0,
                    model=model, success=False,
                    error_message="Invalid API key: Current Gemini API key is not recognized."
                )
            logger.warning("Cached invalid Gemini API key. Fast-failing directly to offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, duration, language=language, previous_context=previous_context, decode_mode=decode_mode)
            t.warnings.append("Invalid API key: Current Gemini API key is not recognized (cached fast-fail); rescued by offline Whisper.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = model
            t.metadata["auth_error"] = "Invalid API key: Current Gemini API key is not recognized."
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
        t = self._transcribe_single_gemini(model, wav_bytes, system_instruction, duration=duration, image_b64=image_b64, decode_mode=decode_mode)
        if t.success and t.text:
            return t

        # Directive 1: Universal Fallback & Fast-Fail Routing
        # If primary Gemini model hit 400 (bad key), 401, 403, or network failure,
        # immediately fast-fail to Offline Whisper AI without retrying secondary cloud models with the same invalid credentials!
        is_auth_or_net_failure = any(
            code in str(t.error_message) or any(code in str(w) for w in t.warnings)
            for code in ("400", "401", "403", "Auth", "API_KEY_INVALID", "API key not valid", "network error", "needs internet", "Connection")
        )
        if not is_auth_or_net_failure:
            # Resilient Cloud-to-Cloud Failover (strictly for 429 quota exhaustion or transient 503):
            fallback_cloud_model = "gemini-3.5-flash-lite" if "2.5" in model else "gemini-2.5-flash"
            logger.warning(f"Gemini {model} did not succeed ({t.error_message or t.warnings}). Attempting cloud failover to {fallback_cloud_model}...")
            t_fallback = self._transcribe_single_gemini(fallback_cloud_model, wav_bytes, system_instruction, duration=duration, image_b64=image_b64, decode_mode=decode_mode)
            if t_fallback.success and t_fallback.text:
                logger.info(f"Cloud failover to {fallback_cloud_model} succeeded!")
                t_fallback.metadata["fallback_occurred"] = True
                t_fallback.metadata["requested_model"] = model
                t_fallback.metadata["fallback_reason"] = str(t.error_message or "cloud_failover")
                return t_fallback

        # Fast-fail rescue via Offline Whisper AI (when enabled)
        if not self._is_offline_fallback_enabled():
            return Transcript(
                text="",
                segments=[],
                audio_seconds=duration,
                covered_seconds=0.0,
                model=model,
                warnings=list(getattr(t, "warnings", []) or []),
                success=False,
                error_message=t.error_message or "Gemini transcription failed and offline fallback is disabled.",
            )
        logger.warning(f"Gemini {model} failed. Rescuing immediately via offline Whisper AI...")
        t_off = self._transcribe_faster_whisper(wav_bytes, duration, language=language, previous_context=previous_context, decode_mode=decode_mode)
        if is_auth_or_net_failure and any(
            code in str(t.error_message) or any(code in str(w) for w in t.warnings)
            for code in ("400", "401", "403", "API_KEY_INVALID", "API key not valid", "Auth")
        ):
            t_off.warnings.append("Invalid API key: Current Gemini API key is not recognized; rescued by offline Whisper.")
            t_off.metadata["auth_error"] = "Invalid API key: Current Gemini API key is not recognized."
        else:
            t_off.warnings.append("Gemini models unavailable; rescued by offline Whisper.")
        t_off.metadata["fallback_occurred"] = True
        t_off.metadata["requested_model"] = model
        return t_off

    @staticmethod
    def _resolve_gemini_api_model(model: str) -> str:
        """Maps UI/legacy model aliases to live Gemini API generateContent endpoints."""
        low = (model or "").strip().lower()
        alias_map = {
            "gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
        }
        return alias_map.get(low, model)

    def _transcribe_single_gemini(
        self,
        model: str,
        wav_bytes: bytes,
        system_instruction: str,
        duration: Optional[float] = None,
        image_b64: Optional[str] = None,
        decode_mode: str = "auto",
    ) -> Transcript:
        dur = duration if duration is not None else (len(wav_bytes) / 32000.0)
        api_model = self._resolve_gemini_api_model(model)

        # Check for 15MB Files API boundary
        is_large_file = len(wav_bytes) > 15 * 1024 * 1024
        if is_large_file:
            return self._transcribe_gemini_files_api(api_model, wav_bytes, dur, system_instruction, image_b64=image_b64)

        audio_b64 = base64.b64encode(wav_bytes).decode("utf-8")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{api_model}:generateContent"

        gen_config = {
            "temperature": 0.0,
            "maxOutputTokens": 2048 if dur < 30.0 else 8192
        }
        # Minimize thinking overhead per Gemini generation
        low_model = api_model.lower()
        if "2.5" in low_model and "pro" not in low_model:
            gen_config["thinkingConfig"] = {"thinkingBudget": 0}
        elif any(v in low_model for v in ("3.0", "3.5", "3.6", "3.7", "3.8", "4.0")) and "pro" not in low_model:
            gen_config["thinkingConfig"] = {"thinkingLevel": "minimal"}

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

        read_limit = 3.8 if (decode_mode or "").strip().lower() == "streaming" else min(10.0, max(6.0, float(dur * 0.4) + 4.0))
        req_timeout = (2.0, read_limit)
        try:
            resp = self.session.post(url, headers=headers, json=payload, timeout=req_timeout)
            if (
                resp.status_code == 400
                and "thinkingConfig" in gen_config
                and "API_KEY" not in resp.text
                and any(kw in resp.text.lower() for kw in ("thinkingconfig", "thinking_config", "thinkingbudget", "thinkinglevel", "unknown name"))
            ):
                gen_config.pop("thinkingConfig", None)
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
            elif resp.status_code in (401, 403) or (
                resp.status_code == 400
                and any(tok in resp.text.lower() for tok in ("api key", "api_key", "api_key_invalid"))
            ):
                if self.api_key:
                    self._gemini_invalid_keys.add(self.api_key)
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
        system_instruction: str,
        image_b64: Optional[str] = None,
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
                file_parts = [{"text": system_instruction}]
                if image_b64:
                    file_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": image_b64}})
                file_parts.append({"file_data": {"mime_type": "audio/wav", "file_uri": file_uri}})
                payload = {
                    "contents": [
                        {
                            "parts": file_parts
                        }
                    ],
                    "generationConfig": {"temperature": 0.0, "maxOutputTokens": 8192},
                    "store": False,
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
    # MODEL -1: DEEPGRAM NOVA-3 (STREAMING CLOUD ASR)
    # -------------------------------------------------------------------------
    def _transcribe_deepgram(
        self,
        wav_bytes: bytes,
        audio_seconds: float,
        language: str = "en",
        previous_context: str = "",
        app_category: str = "",
        app_name: str = "",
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

        dict_terms = self._build_biasing_terms(max_terms=50, app_category=app_category, app_name=app_name)

        dg_lang = language or "auto"
        ok, text, meta = provider.transcribe(wav_bytes, language=dg_lang, dictionary_terms=dict_terms)
        if ok and text:
            dg_meta: Dict[str, Any] = {}
            if isinstance(meta, dict):
                det_lang = str(meta.get("detected_language", "") or "").strip()
                if det_lang:
                    dg_meta["detected_language"] = det_lang
                low_words = meta.get("low_confidence_words") or []
                if low_words:
                    dg_meta["low_confidence_words"] = list(low_words)
                if "confidence" in meta and isinstance(meta["confidence"], (int, float)):
                    conf_val = float(meta["confidence"])
                    dg_meta["confidence_score"] = round(conf_val, 3)
                    dg_meta["low_confidence"] = (conf_val < 0.72) or bool(low_words)
                elif low_words:
                    dg_meta["low_confidence"] = True
            return Transcript(
                text=text,
                segments=[{"start": 0.0, "end": audio_seconds, "text": text}],
                audio_seconds=audio_seconds,
                covered_seconds=audio_seconds,
                model="Deepgram Nova-3",
                metadata=dg_meta,
                success=True,
                warnings=[]
            )
        else:
            logger.warning(f"Deepgram returned empty or failed ({text}). Falling back to Groq Whisper Turbo...")
            t = self._transcribe_groq(wav_bytes, audio_seconds, language=language, previous_context=previous_context)
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "deepgram-nova-3"
            err_code = meta.get("status_code") if isinstance(meta, dict) else None
            if err_code in (401, 403) or "invalid" in str(text or "").lower() or "401" in str(text or ""):
                t.metadata["auth_error"] = "Invalid API key: Current Deepgram API key is not recognized."
            return t

    # -------------------------------------------------------------------------
    # MODEL 0: GROQ WHISPER LARGE V3 TURBO (CLOUD LPU)
    # -------------------------------------------------------------------------
    def _transcribe_groq(
        self,
        wav_bytes: bytes,
        audio_seconds: float,
        language: str = "en",
        previous_context: str = "",
        decode_mode: str = "auto",
        pre_vad_trimmed: bool = False,
        app_category: str = "",
        app_name: str = "",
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
            is_known_invalid = bool(groq_key and groq_key in self._groq_invalid_keys)
            if not self._is_offline_fallback_enabled():
                msg = (
                    "Invalid API key: Current Groq API key is not recognized (HTTP 401)."
                    if is_known_invalid else "GROQ_API_KEY not configured and offline fallback is disabled."
                )
                return Transcript(
                    text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                    model="groq-whisper-turbo", success=False, error_message=msg
                )
            if is_known_invalid:
                logger.info("Groq API key is known to be unauthorized/invalid. Fast-failing instantly to Offline Whisper AI (0ms delay).")
            else:
                logger.warning("GROQ_API_KEY not configured. Falling back gracefully to Offline Whisper AI...")
            t = self._transcribe_faster_whisper(
                wav_bytes, audio_seconds, language=language, previous_context=previous_context, decode_mode=decode_mode,
                pre_vad_trimmed=pre_vad_trimmed, app_category=app_category, app_name=app_name,
            )
            if is_known_invalid:
                t.warnings.append("Invalid API key: Current Groq API key is not recognized; rescued by Offline Whisper AI.")
                t.metadata["auth_error"] = "Invalid API key: Current Groq API key is not recognized (HTTP 401)."
            else:
                t.warnings.append("GROQ_API_KEY unavailable or unauthorized; rescued by Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "groq-whisper-turbo"
            return t

        rl_until = self._groq_rate_limited_until.get(groq_key, 0.0)
        if rl_until > time.time() and self._is_offline_fallback_enabled():
            logger.info("Groq Whisper API daily rate-limit cooldown active; bypassing directly to Offline Whisper AI.")
            t = self._transcribe_faster_whisper(
                wav_bytes, audio_seconds, language=language, previous_context=previous_context, decode_mode=decode_mode,
                pre_vad_trimmed=pre_vad_trimmed, app_category=app_category, app_name=app_name,
            )
            t.warnings.append("Groq API rate-limit cooldown active; rescued by Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "groq-whisper-turbo"
            t.metadata["rate_limited"] = True
            return t

        # 2. Audio Transmission Setup (16kHz WAV multipart payload)
        url = "https://api.groq.com/openai/v1/audio/transcriptions"
        headers = {
            "Authorization": f"Bearer {groq_key.strip()}"
        }
        files = {
            "file": ("audio.wav", wav_bytes, "audio/wav")
        }
        sel_langs = ["English"]
        try:
            if self.config and hasattr(self.config, "get_selected_languages"):
                sel_langs = self.config.get_selected_languages() or ["English"]
        except Exception:
            sel_langs = ["English"]
        sel_low = {s.strip().lower() for s in sel_langs if s and s.strip()}
        is_english_only_cfg = (not sel_low) or (len(sel_low) == 1 and ("english" in sel_low or "en" in sel_low))

        # Always request verbose_json so segment confidence telemetry (no_speech_prob, avg_logprob,
        # compression_ratio) is available to filter silent hallucinations in both streaming and final modes.
        data: Dict[str, Any] = {
            "model": "whisper-large-v3-turbo",
            "response_format": "verbose_json",
            "temperature": "0.0"
        }
        # Pin Groq language whenever a single language is selected (streaming AND final)
        # to eliminate short/accented utterance misdetection; leave unset in multi-language/'All' mode.
        pinned_lang = self._resolve_single_language_code(language)
        if pinned_lang:
            data["language"] = pinned_lang

        # Priority-packed Custom Dictionary, VocabEngine, and continuity prompt (bounded to avoid prompt bleed).
        groq_terms = self._build_biasing_terms(
            max_terms=15,
            app_category=app_category,
            app_name=app_name,
        )
        groq_prompt = self._build_whisper_prompt(
            previous_context=previous_context,
            max_chars=650,
            max_terms=15,
            app_category=app_category,
            app_name=app_name,
            language=language,
        )
        if groq_prompt:
            data["prompt"] = groq_prompt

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
                if not self._is_offline_fallback_enabled():
                    return Transcript(
                        text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                        model="groq-whisper-turbo", success=False,
                        error_message=f"Invalid API key: Current Groq API key is not recognized (HTTP {resp.status_code})."
                    )
                t = self._transcribe_faster_whisper(
                    wav_bytes, audio_seconds, language=language, previous_context=previous_context, decode_mode=decode_mode,
                    pre_vad_trimmed=pre_vad_trimmed, app_category=app_category, app_name=app_name,
                )
                t.warnings.append(f"Invalid API key: Current Groq API key is not recognized (HTTP {resp.status_code}); rescued by Offline Whisper AI.")
                t.metadata["fallback_occurred"] = True
                t.metadata["requested_model"] = "groq-whisper-turbo"
                t.metadata["auth_error"] = f"Invalid API key: Current Groq API key is not recognized (HTTP {resp.status_code})."
                return t

            # 4. Handle non-200 responses (including 429 RPD exhaustion cooldown)
            if resp.status_code != 200:
                if resp.status_code == 429:
                    resp_body = str(getattr(resp, "text", "") or "")
                    if any(tok in resp_body.lower() for tok in ("rate_limit_exceeded", "requests per day", "try again in")) or (
                        hasattr(resp, "headers") and resp.headers.get("retry-after")
                    ):
                        cooldown_sec = 600.0
                        m_retry = re.search(r'try again in\s+(?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?', resp_body, re.I)
                        if m_retry and any(m_retry.groups()):
                            hrs = float(m_retry.group(1) or 0.0)
                            mins = float(m_retry.group(2) or 0.0)
                            secs = float(m_retry.group(3) or 0.0)
                            parsed_cd = hrs * 3600.0 + mins * 60.0 + secs
                            if parsed_cd > 0:
                                cooldown_sec = min(max(parsed_cd, 60.0), 1800.0)
                        elif hasattr(resp, "headers") and resp.headers.get("retry-after"):
                            try:
                                cooldown_sec = min(max(float(resp.headers.get("retry-after")), 30.0), 1800.0)
                            except Exception:
                                pass
                        self._groq_rate_limited_until[groq_key] = time.time() + cooldown_sec
                logger.warning(f"Groq API error ({resp.status_code}): {resp.text}. Rescuing with Offline Whisper AI...")
                if not self._is_offline_fallback_enabled():
                    return Transcript(
                        text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                        model="groq-whisper-turbo", success=False,
                        error_message=f"Groq API error ({resp.status_code}): {resp.text[:200]}"
                    )
                t = self._transcribe_faster_whisper(
                    wav_bytes, audio_seconds, language=language, previous_context=previous_context, decode_mode=decode_mode,
                    pre_vad_trimmed=pre_vad_trimmed, app_category=app_category, app_name=app_name,
                )
                t.warnings.append(f"Groq API error ({resp.status_code}); rescued by Offline Whisper AI.")
                t.metadata["fallback_occurred"] = True
                t.metadata["requested_model"] = "groq-whisper-turbo"
                return t

            # 5. Response Parsing into Transcript Contract + Segment Confidence Gating
            resp_data = resp.json()
            raw_text = resp_data.get("text", "").strip()
            detected_lang = str(resp_data.get("language", "") or "").strip()

            segments = resp_data.get("segments", []) or []
            dropped_segments = 0
            if segments:
                filtered_segments = []
                max_ns = 0.0
                for seg in segments:
                    if not isinstance(seg, dict):
                        continue
                    seg_txt = str(seg.get("text", "") or "").strip()
                    if not seg_txt:
                        continue
                    ns_prob = float(seg.get("no_speech_prob", 0.0) or 0.0)
                    avg_lp = float(seg.get("avg_logprob", 0.0) or 0.0)
                    comp_ratio = float(seg.get("compression_ratio", 1.0) or 1.0)
                    max_ns = max(max_ns, ns_prob)
                    if ns_prob > 0.85:
                        logger.warning(f"Groq dropped high-silence hallucination segment (no_speech_prob={ns_prob:.2f}): '{seg_txt}'")
                        dropped_segments += 1
                        continue
                    if ns_prob > 0.60 and avg_lp < -1.00:
                        logger.warning(f"Groq dropped low-confidence non-speech segment (ns={ns_prob:.2f}, lp={avg_lp:.2f}): '{seg_txt}'")
                        dropped_segments += 1
                        continue
                    if comp_ratio > 2.4:
                        logger.warning(f"Groq dropped repetitive high-compression segment (ratio={comp_ratio:.2f}): '{seg_txt}'")
                        dropped_segments += 1
                        continue
                    if detect_hallucination_loop(seg_txt):
                        logger.warning(f"Groq dropped hallucination loop segment: '{seg_txt}'")
                        dropped_segments += 1
                        continue
                    filtered_segments.append(seg)
                segments = filtered_segments
                raw_text = " ".join(str(s.get("text", "") or "").strip() for s in segments).strip()
            else:
                max_ns = 0.0

            if detect_hallucination_loop(raw_text):
                logger.warning(f"Groq hallucination ghost phrase purged: '{raw_text}'")
                raw_text = ""
                segments = []

            dur = float(resp_data.get("duration", audio_seconds or 0.0))
            covered_sec = dur if dur > 0 else audio_seconds

            if not segments and raw_text:
                segments = [{"start": 0.0, "end": covered_sec, "text": raw_text}]

            groq_meta = self._extract_dict_segments_confidence(segments, raw_text, wav_bytes, audio_seconds)
            if dropped_segments > 0 and AudioRecorder.contains_speech(wav_bytes, threshold_rms=0.002, threshold_peak=0.008):
                groq_meta["dropped_segments"] = dropped_segments
                groq_meta["low_confidence"] = True
                groq_meta["completeness_gap"] = True
            if raw_text and self._is_prompt_bias_echo(
                raw_text,
                biasing_terms=groq_terms,
                avg_logprob=groq_meta.get("avg_logprob"),
                max_no_speech=max_ns,
            ):
                logger.warning(f"Groq prompt-bias echo purged: '{raw_text}'")
                raw_text = ""
                segments = []
                groq_meta["low_confidence"] = True
                groq_meta["low_confidence_reason"] = "prompt_bias_echo_purged"
            if detected_lang:
                groq_meta["detected_language"] = detected_lang
            logger.info(f"Groq Whisper Turbo completed in {elapsed:.2f}s (lang={detected_lang or language}): {raw_text[:60]}...")
            return Transcript(
                text=raw_text,
                segments=segments,
                audio_seconds=audio_seconds if audio_seconds > 0 else dur,
                covered_seconds=covered_sec,
                model="groq-whisper-turbo",
                metadata=groq_meta,
                success=True
            )

        except requests.exceptions.Timeout as to_ex:
            logger.warning(f"Groq API request timed out ({to_ex}). Rescuing with Offline Whisper AI...")
            if not self._is_offline_fallback_enabled():
                return Transcript(
                    text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                    model="groq-whisper-turbo", success=False, error_message=f"Groq API request timed out ({to_ex})."
                )
            t = self._transcribe_faster_whisper(
                wav_bytes, audio_seconds, language=language, previous_context=previous_context, decode_mode=decode_mode,
                pre_vad_trimmed=pre_vad_trimmed, app_category=app_category, app_name=app_name,
            )
            t.warnings.append("Groq API request timed out; rescued by Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "groq-whisper-turbo"
            return t
        except Exception as ex:
            logger.warning(f"Groq transcription network error ({ex}). Rescuing with Offline Whisper AI...")
            if not self._is_offline_fallback_enabled():
                return Transcript(
                    text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                    model="groq-whisper-turbo", success=False, error_message=f"Groq connection failed ({ex})."
                )
            t = self._transcribe_faster_whisper(
                wav_bytes, audio_seconds, language=language, previous_context=previous_context, decode_mode=decode_mode,
                pre_vad_trimmed=pre_vad_trimmed, app_category=app_category, app_name=app_name,
            )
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
                if any(c.glob("*.ort")) or any(c.glob("*.onnx")):
                    return c.resolve()
                for sub in sorted(c.iterdir()):
                    if sub.is_dir() and (any(sub.glob("*.ort")) or any(sub.glob("*.onnx"))):
                        return sub.resolve()
        return None

    def _transcribe_moonshine_onnx(self, wav_bytes: bytes, audio_seconds: float, language: str = "en", decode_mode: str = "auto") -> Transcript:
        """
        Offline Moonshine ONNX edge recognition without internet dependency.
        Loads strictly from local model path (models/moonshine/) or cached moonshine_voice TINY model.
        Ensures 16kHz mono float32 normalization and <200ms chunk latency.
        """
        try:
            # 1. Clean audio conversion to 16kHz mono float32
            audio_samples, sample_rate = self._prepare_moonshine_audio(wav_bytes)

            # 2. Check local model path (models/moonshine/ or already-cached local moonshine_voice directory — zero network download)
            local_model_dir = self._find_moonshine_model_dir()
            dl_arch = None
            if not local_model_dir:
                try:
                    import moonshine_voice as mv
                    cache_root = Path(os.environ.get("LOCALAPPDATA", "")) / "moonshine_voice"
                    has_local_ms_cache = cache_root.exists() and any(cache_root.rglob("*.ort"))
                    if has_local_ms_cache and hasattr(mv, "get_model_for_language"):
                        wanted_arch = getattr(mv.ModelArch, "TINY", None)
                        try:
                            dl_path, dl_arch = mv.get_model_for_language(language or "en", wanted_model_arch=wanted_arch)
                        except TypeError:
                            dl_path, dl_arch = mv.get_model_for_language(language or "en")
                        if dl_path and Path(dl_path).exists():
                            local_model_dir = Path(dl_path)
                except Exception:
                    pass

            if not local_model_dir:
                if not self._is_offline_fallback_enabled():
                    return Transcript(
                        text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                        model="moonshine-onnx", success=False,
                        error_message="Moonshine ONNX model files missing and offline Whisper fallback is disabled."
                    )
                logger.warning("Moonshine ONNX model files not found in models/moonshine/. Rescuing with Offline Whisper AI...")
                t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language, decode_mode=decode_mode)
                t.warnings.append("Moonshine ONNX weights not found in models/moonshine/; rescued by Offline Whisper AI.")
                t.metadata["fallback_occurred"] = True
                t.metadata["requested_model"] = "moonshine-onnx"
                return t

            # 3. Model execution via moonshine_onnx or moonshine_voice (cached singleton for <100ms CPU)
            try:
                import moonshine_onnx as ms
                cache_key = f"onnx:{local_model_dir}"
                model = self._moonshine_cache.get(cache_key)
                if model is None:
                    model = ms.MoonshineOnnxModel(model_dir=str(local_model_dir))
                    self._moonshine_cache[cache_key] = model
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
                    if dl_arch is not None:
                        arch_candidates = [dl_arch]
                    elif "base" in str(local_model_dir).lower():
                        arch_candidates = [mv.ModelArch.BASE, mv.ModelArch.TINY]
                    else:
                        arch_candidates = [mv.ModelArch.TINY, mv.ModelArch.BASE]

                    cache_key = f"voice:{local_model_dir}"
                    transcriber = self._moonshine_cache.get(cache_key)
                    res = None
                    if transcriber is not None:
                        res = transcriber.transcribe_without_streaming(audio_samples.tolist(), sample_rate=sample_rate)
                    else:
                        last_ms_err = None
                        for arch in arch_candidates:
                            try:
                                candidate_tr = Transcriber(model_path=str(local_model_dir), model_arch=arch)
                                res = candidate_tr.transcribe_without_streaming(audio_samples.tolist(), sample_rate=sample_rate)
                                self._moonshine_cache[cache_key] = candidate_tr
                                transcriber = candidate_tr
                                break
                            except Exception as ms_arch_err:
                                last_ms_err = ms_arch_err
                        if res is None:
                            raise last_ms_err or RuntimeError("Moonshine Transcriber failed to load.")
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
            if not self._is_offline_fallback_enabled():
                return Transcript(
                    text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                    model="moonshine-onnx", success=False, error_message=f"Moonshine error ({ex})."
                )
            logger.warning(f"Moonshine ONNX local execution error: {ex}. Rescuing with Offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language, decode_mode=decode_mode)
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
            if not self._is_offline_fallback_enabled():
                return Transcript(
                    text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                    model="sherpa-onnx", success=False, error_message="Sherpa-ONNX package not installed."
                )
            logger.warning("Sherpa-ONNX package not installed. Safely transcribing with Offline Whisper AI...")
            t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
            t.warnings.append("Sherpa-ONNX package not installed. Safely converted using Offline Whisper AI.")
            t.metadata["fallback_occurred"] = True
            t.metadata["requested_model"] = "sherpa-onnx"
            return t
        ok, res = SherpaONNXBackend.transcribe(wav_bytes)
        if ok and res:
            return Transcript(text=res, segments=[], audio_seconds=audio_seconds, covered_seconds=audio_seconds, model="sherpa-onnx", success=True)
        if not self._is_offline_fallback_enabled():
            return Transcript(
                text="", segments=[], audio_seconds=audio_seconds, covered_seconds=0.0,
                model="sherpa-onnx", success=False, error_message=f"Sherpa-ONNX files missing ({res})."
            )
        logger.warning(f"Sherpa-ONNX model files not found ({res}). Safely transcribing with Offline Whisper AI...")
        t = self._transcribe_faster_whisper(wav_bytes, audio_seconds, language=language)
        t.warnings.append(f"Sherpa-ONNX files missing ({res}). Safely converted using Offline Whisper AI.")
        t.metadata["fallback_occurred"] = True
        t.metadata["requested_model"] = "sherpa-onnx"
        return t

    # -------------------------------------------------------------------------
    # MODEL 6: OLLAMA QWEN 3 1.7B (Offline Whisper ASR + Local Qwen 3 Text Polish)
    # -------------------------------------------------------------------------
    def _transcribe_ollama_qwen(self, wav_bytes: bytes, audio_seconds: float, language: str = "en", decode_mode: str = "auto", requested_model: str = "ollama-qwen3") -> Transcript:
        """
        Stage 1: Speech-to-text via Offline Whisper AI (Faster-Whisper INT8).
        Stage 2: Contextual grammar, punctuation, and 12-tense polish via local Ollama Qwen 3 1.7B (think: false).
        Note: Qwen 3 1.7B is a text language model; speech is transcribed locally first.
        """
        from app.intelligence.ollama_engine import OllamaEngine

        # Stage 1: Whisper ASR (fast streaming decode when in streaming mode)
        whisper_t = self._transcribe_faster_whisper(
            wav_bytes, audio_seconds, language=language, decode_mode=decode_mode
        )
        if not whisper_t.success or not whisper_t.text.strip():
            return whisper_t

        raw_text = whisper_t.text.strip()

        # Gather snippets, dictionary, and prioritized auto-learned + custom vocab terms upfront
        from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
        snippets = None
        dictionary = None
        w_style = "auto"
        c_level = "light"
        if self.config:
            if hasattr(self.config, "get_snippets"):
                snippets = self.config.get_snippets()
            elif hasattr(self.config, "get"):
                snippets = self.config.get("snippets", [])
            if hasattr(self.config, "get_dictionary"):
                dictionary = self.config.get_dictionary()
            elif hasattr(self.config, "get"):
                dictionary = self.config.get("dictionary", [])
            if hasattr(self.config, "get"):
                w_style = str(self.config.get("writing_style", "auto") or "auto").strip().lower()
                c_level = str(self.config.get("cleanup_level", "auto") or "auto").strip().lower()
        vocab_terms = self._build_biasing_terms(max_terms=25)

        app_name = ""
        app_category = ""
        is_code_ctx = False
        try:
            from app.intelligence.app_intelligence import AppIntelligenceManager, AutoCleanupRouter
            app_ctx = AppIntelligenceManager.get_active_app_context()
            if app_ctx:
                app_name = getattr(app_ctx, "app_name", "") or ""
                app_category = getattr(app_ctx, "category", "") or ""
            resolved_lvl, resolved_style, _, _ = AutoCleanupRouter.decide(
                raw_text,
                app_context=app_ctx,
                app_name=app_name,
                app_category=app_category,
                configured_cleanup=c_level,
                configured_style=w_style,
            )
            if resolved_lvl:
                c_level = resolved_lvl
            if resolved_style:
                w_style = resolved_style
            is_code_ctx = w_style == "code" or str(app_category).lower() in ("dev", "developer", "code", "ide", "terminal")
        except Exception:
            pass
        active_scope = "code" if is_code_ctx else "prose"

        # In streaming chunk mode, skip blocking Ollama HTTP call per chunk so queue never stalls
        if (decode_mode or "").strip().lower() != "streaming":
            chosen_model = None
            if self.config and hasattr(self.config, "get"):
                chosen_model = self.config.get("ollama_model", None)
            if chosen_model and "qwen2.5" in str(chosen_model).lower():
                chosen_model = "qwen3:1.7b"
            if not chosen_model:
                req_low = str(requested_model or "").lower()
                if "gemma" in req_low:
                    chosen_model = "gemma2:2b"
                elif "qwen" in req_low:
                    chosen_model = "qwen3:1.7b"
            if OllamaEngine.ensure_daemon_running(timeout=2.0) and OllamaEngine.is_available(timeout=0.4, force_refresh=True):
                active_model = OllamaEngine.get_preferred_model(chosen_model)
                expanded_raw = VoiceTriggerExpander.expand_triggers(raw_text, snippets) if snippets else raw_text
                shielded_in, shield_pairs = VoiceTriggerExpander.shield_snippets(expanded_raw, snippets or [])
                OllamaEngine.last_used_fallback = False
                ok, polished_sh = OllamaEngine.polish_text(
                    shielded_in,
                    model_name=active_model,
                    timeout=6.0,
                    app_context={"app_name": app_name} if app_name else None,
                    writing_style=w_style,
                    is_code_context=is_code_ctx,
                    vocab_terms=vocab_terms,
                    cleanup_level=c_level,
                )
                used_fallback = bool(getattr(OllamaEngine, "last_used_fallback", False))
                fidelity_rejected = False
                fidelity_reason = ""
                if ok and polished_sh and not used_fallback:
                    try:
                        from app.intelligence.post_processing import fidelity_gate
                        gate_ok, _, gate_reason = fidelity_gate(
                            shielded_in,
                            polished_sh,
                            filler_normalized_baseline=True,
                            vocab_terms=vocab_terms,
                        )
                        if not gate_ok:
                            logger.warning(f"[FIDELITY GATE] Local Ollama output rejected ({gate_reason}); rescuing via AIPolishBrain.")
                            fidelity_rejected = True
                            fidelity_reason = gate_reason
                            used_fallback = True
                            from app.intelligence.ai_polish_brain import AIPolishBrain
                            polished_sh = AIPolishBrain.polish_speech(
                                shielded_in,
                                cleanup_level=c_level,
                                writing_style=w_style,
                            ) or shielded_in
                    except Exception as fg_err:
                        logger.debug(f"Fidelity gate check note: {fg_err}")
                if ok and polished_sh:
                    try:
                        from app.vocabulary.vocab_engine import VocabEngine
                        v_inst = VocabEngine.get_instance()
                        try:
                            polished_sh = v_inst.normalize(polished_sh, app_scope=active_scope)
                        except TypeError:
                            polished_sh = v_inst.normalize(polished_sh)
                    except Exception:
                        pass
                    pipe = UniversalPipeline(self.config)
                    # Enforce grammar, punctuation, 12 tenses, and dictionary while Quick Text bodies remain shielded
                    polished_clean = pipe.process(
                        polished_sh,
                        language=language,
                        snippets=None,
                        dictionary=dictionary,
                        cleanup_level=c_level,
                        app_name=app_name,
                        app_category=app_category,
                        auto_routed=True,
                        writing_style=w_style,
                    )
                    final_ol = VoiceTriggerExpander.restore_snippets(polished_clean, shield_pairs)
                    meta = {
                        "ollama_polished": not used_fallback,
                        "ollama_model": active_model,
                        "ollama_latency_ms": getattr(OllamaEngine, "last_latency_ms", 0.0),
                    }
                    if fidelity_rejected:
                        meta["fidelity_rejected"] = True
                        meta["fidelity_reason"] = fidelity_reason
                    if used_fallback:
                        meta["fallback_occurred"] = True
                        meta["fallback_reason"] = fidelity_reason or getattr(OllamaEngine, "last_error", "") or "ollama_fallback"
                    return Transcript(
                        text=final_ol,
                        segments=whisper_t.segments,
                        audio_seconds=audio_seconds,
                        covered_seconds=whisper_t.covered_seconds,
                        model=f"ollama-{active_model}" if not used_fallback else "offline-whisper",
                        warnings=(["Ollama unavailable/timed out; used on-device AIPolishBrain."] if used_fallback else []),
                        metadata=meta,
                        success=True
                    )

        # In streaming chunk mode, return raw Stage-1 text directly so CumulativeContextReconciler
        # handles open clauses & cross-chunk seam tenses without premature per-chunk periods.
        is_stream = (decode_mode or "").strip().lower() == "streaming"
        if is_stream:
            return Transcript(
                text=raw_text,
                segments=whisper_t.segments,
                audio_seconds=audio_seconds,
                covered_seconds=whisper_t.covered_seconds,
                model=requested_model or "ollama-qwen3",
                warnings=[],
                metadata={"ollama_polished": False},
                success=True,
            )

        # Fallback to Universal Pipeline when Ollama daemon is not active (non-streaming)
        pipe = UniversalPipeline(self.config)
        clean = pipe.process(
            raw_text,
            language=language,
            snippets=snippets,
            dictionary=dictionary,
            cleanup_level=c_level,
            app_name=app_name,
            app_category=app_category,
            auto_routed=True,
            writing_style=w_style,
        )
        return Transcript(
            text=clean,
            segments=whisper_t.segments,
            audio_seconds=audio_seconds,
            covered_seconds=whisper_t.covered_seconds,
            model=requested_model or "ollama-qwen3",
            warnings=["Ollama daemon not running; used on-device Universal Pipeline."],
            metadata={"ollama_polished": False},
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

        hw_backend = "CUDA GPU (int8_float16)" if (OfflineSpeechEngine.is_cuda_active() or OfflineSpeechEngine.is_cuda_available()) else "INT8 CPU"
        diag["offline-whisper"] = {
            "name": "Offline Whisper AI",
            "installed": whisper_installed,
            "weights_present": len(sizes_found) > 0,
            "available": whisper_installed and len(sizes_found) > 0,
            "details": f"Faster-Whisper {hw_backend}. Models on disk: {', '.join(sizes_found) if sizes_found else 'none'}.",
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
        groq_invalid = bool(groq_key and groq_key.strip() in self._groq_invalid_keys)
        diag["groq-whisper-turbo"] = {
            "name": "Groq Whisper Large V3 Turbo",
            "installed": True,
            "weights_present": True,
            "available": has_groq_key and not groq_invalid,
            "details": (
                "Invalid API key: Current Groq API key is not recognized (HTTP 401)."
                if groq_invalid
                else ("Ultra-low latency cloud LPU (< 0.25s) active." if has_groq_key else "GROQ_API_KEY missing in environment or Settings.")
            ),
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
        moon_weights = self._find_moonshine_model_dir() is not None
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
        gemini_invalid = bool(self.api_key and self.api_key.strip() in self._gemini_invalid_keys)
        diag["gemini-2.5-flash"] = {
            "name": "Gemini 2.5 Flash",
            "installed": True,
            "weights_present": True,
            "available": has_api_key and not gemini_invalid,
            "details": (
                "Invalid API key: Current Gemini API key is not recognized."
                if gemini_invalid
                else ("Configured and active." if has_api_key else "Gemini API key missing. Enter key in Settings.")
            ),
            "languages": "Multilingual (English, Hindi, Marathi, German, French, Telugu)"
        }

        # 5. Gemini 3.5 Flash-Lite
        diag["gemini-3.5-flash-lite"] = {
            "name": "Gemini 3.5 Flash-Lite",
            "installed": True,
            "weights_present": True,
            "available": has_api_key and not gemini_invalid,
            "details": (
                "Invalid API key: Current Gemini API key is not recognized."
                if gemini_invalid
                else ("Configured and active." if has_api_key else "Gemini API key missing. Enter key in Settings.")
            ),
            "languages": "Multilingual (English, Hindi, Marathi, German, French, Telugu)"
        }

        # 6. Ollama Qwen 3 1.7B
        ollama_installed = OllamaEngine.is_installed()
        ollama_active = OllamaEngine.is_available(timeout=0.3, force_refresh=True)
        ollama_models = OllamaEngine.get_available_models(timeout=0.3) if ollama_active else []
        has_qwen3 = any("qwen3" in m.lower() for m in ollama_models)
        diag["ollama-qwen3"] = {
            "name": "Ollama Qwen 3 1.7B",
            "installed": ollama_installed,
            "weights_present": has_qwen3 if ollama_active else ollama_installed,
            "available": ollama_active and (has_qwen3 or bool(ollama_models)),
            "details": (
                f"Ollama daemon running at 127.0.0.1:11434 (models: {', '.join(ollama_models[:3])})."
                if ollama_active and has_qwen3
                else (
                    f"Ollama daemon running at 127.0.0.1:11434, but 'qwen3:1.7b' not found (run 'ollama pull qwen3:1.7b')."
                    if ollama_active
                    else ("Ollama installed; daemon offline (auto-starts on demand)." if ollama_installed else "Ollama not installed.")
                )
            ),
            "languages": "Multilingual Text Polish (Paired with Offline Whisper ASR)"
        }

        return diag
