"""
Non-Invasive Runtime Telemetry Hooks for Unmodified Gemini Flow Modules (M1).
Uses scoped unittest.mock.patch wrappers around unmodified M2-M5 modules to capture
all 17 canonical PipelineTracer stage timings without double-counting, plus
request_id, monotonic chunk_ids, fallback metadata, and observed ASR/LLM temperatures.
"""
import functools
import threading
import time
import unittest.mock
from collections import defaultdict
from contextlib import ExitStack
from typing import Any, Dict, List, Optional, Tuple

from app.benchmark.benchmark_engine import PipelineTracer


class NonInvasivePipelineProfiler:
    """
    Scoped runtime profiler wrapping unmodified app/ functions & methods into a PipelineTracer.
    Safe across worker threads (_writer_worker, _sequential_consumer, _process_speech_worker, UI thread).
    """

    def __init__(self, tracer: Optional[PipelineTracer] = None, **tracer_kwargs: Any):
        self.tracer: PipelineTracer = tracer or PipelineTracer(**tracer_kwargs)
        self._stack: Optional[ExitStack] = None
        self._tlocal = threading.local()
        self._chunk_lock = threading.Lock()
        self._next_chunk_seq: int = 0
        self._tail_pending: bool = False
        self._session_start_ns: int = 0
        self._stop_entry_ns: int = 0
        self._finalize_done_ns: int = 0
        self.observed_temperatures: List[Dict[str, Any]] = []
        self.observed_models_used: List[str] = []
        self.observed_fallbacks: List[Dict[str, Any]] = []
        self.active_whisper_model_sizes: List[str] = []

    def _state(self):
        if not hasattr(self._tlocal, "cum_ns"):
            self._tlocal.cum_ns = defaultdict(float)
            self._tlocal.depths = defaultdict(int)
        return self._tlocal

    def _next_chunk_id(self) -> Any:
        with self._chunk_lock:
            if self._tail_pending:
                self._tail_pending = False
                return "tail"
            cid = self._next_chunk_seq
            self._next_chunk_seq += 1
            return cid

    def mark_session_start(self) -> None:
        self._session_start_ns = time.perf_counter_ns()

    def mark_stop_entry(self) -> None:
        self._stop_entry_ns = time.perf_counter_ns()

    def mark_finalize_done(self) -> None:
        self._finalize_done_ns = time.perf_counter_ns()
        if self._stop_entry_ns > 0:
            self.tracer.set_stage_ms(
                "post_speech_finalize_ms",
                (self._finalize_done_ns - self._stop_entry_ns) / 1_000_000.0,
            )
        if self._session_start_ns > 0:
            self.tracer.set_stage_ms(
                "e2e_total_ms",
                (self._finalize_done_ns - self._session_start_ns) / 1_000_000.0,
            )

    def _record_temp(self, source: str, temp: Any, model: str = "") -> None:
        with self._chunk_lock:
            self.observed_temperatures.append({
                "source": source,
                "temperature": temp,
                "model": model,
            })

    def _patch_attr(self, target_obj: Any, attr_name: str, wrapper_fn: Any) -> None:
        assert self._stack is not None
        p = unittest.mock.patch.object(target_obj, attr_name, wrapper_fn)
        self._stack.enter_context(p)

    def __enter__(self) -> "NonInvasivePipelineProfiler":
        import requests
        import app.audio_recorder as audio_recorder
        import app.config as app_config
        import app.main as app_main
        import app.offline.offline_engine as offline_engine
        import app.transcription.chunker as chunker
        import app.transcription.context_reconciler as context_reconciler
        import app.transcription.engine as trans_engine
        import app.transcription.universal_pipeline as universal_pipeline
        import app.transformation.gemini_transform_service as gemini_transform
        import app.intelligence.ollama_engine as ollama_engine
        import app.intelligence.ai_polish_brain as ai_polish_brain
        import app.vocabulary.vocab_engine as vocab_engine
        import app.text_injector as text_injector

        self._stack = ExitStack()
        self._stack.__enter__()
        self._session_start_ns = time.perf_counter_ns()
        profiler = self

        # 1. Resampling
        orig_resample = audio_recorder.resample_to_16k_mono

        @functools.wraps(orig_resample)
        def wrapped_resample(*args, **kwargs):
            st = profiler._state()
            st.depths["resample"] += 1
            t0 = time.perf_counter_ns()
            try:
                return orig_resample(*args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                st.depths["resample"] -= 1
                if st.depths["resample"] == 0:
                    st.cum_ns["resample"] += dt
                    profiler.tracer.add_stage_ms("resample_ms", dt / 1_000_000.0)

        self._patch_attr(audio_recorder, "resample_to_16k_mono", wrapped_resample)

        # 2. DSP filters
        orig_dsp = audio_recorder.apply_dsp_filters

        @functools.wraps(orig_dsp)
        def wrapped_dsp(*args, **kwargs):
            st = profiler._state()
            st.depths["dsp"] += 1
            t0 = time.perf_counter_ns()
            try:
                return orig_dsp(*args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                st.depths["dsp"] -= 1
                if st.depths["dsp"] == 0:
                    st.cum_ns["dsp"] += dt
                    profiler.tracer.add_stage_ms("dsp_ms", dt / 1_000_000.0)

        self._patch_attr(audio_recorder, "apply_dsp_filters", wrapped_dsp)

        # 3. VAD
        orig_vad = audio_recorder.AudioRecorder._check_speech_vad

        @functools.wraps(orig_vad)
        def wrapped_vad(rec_self, *args, **kwargs):
            st = profiler._state()
            st.depths["vad"] += 1
            t0 = time.perf_counter_ns()
            try:
                return orig_vad(rec_self, *args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                st.depths["vad"] -= 1
                if st.depths["vad"] == 0:
                    st.cum_ns["vad"] += dt
                    profiler.tracer.add_stage_ms("vad_ms", dt / 1_000_000.0)

        self._patch_attr(audio_recorder.AudioRecorder, "_check_speech_vad", wrapped_vad)

        # 4. AudioRecorder.stop_recording -> capture_encode_ms (excluding nested dsp + vad)
        orig_stop_rec = audio_recorder.AudioRecorder.stop_recording

        @functools.wraps(orig_stop_rec)
        def wrapped_stop_rec(rec_self, *args, **kwargs):
            st = profiler._state()
            dsp0 = st.cum_ns["dsp"]
            vad0 = st.cum_ns["vad"]
            t0 = time.perf_counter_ns()
            try:
                return orig_stop_rec(rec_self, *args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                child = (st.cum_ns["dsp"] - dsp0) + (st.cum_ns["vad"] - vad0)
                excl = max(0.0, dt - child)
                st.cum_ns["capture_encode"] += excl
                profiler.tracer.add_stage_ms("capture_encode_ms", excl / 1_000_000.0)

        self._patch_attr(audio_recorder.AudioRecorder, "stop_recording", wrapped_stop_rec)

        # 5. Chunk splitters -> chunk_split_ms (excluding nested dsp + vad)
        def _wrap_chunk_split(orig_fn, is_tail: bool = False):
            @functools.wraps(orig_fn)
            def _wrapped(*args, **kwargs):
                st = profiler._state()
                st.depths["chunk_split"] += 1
                dsp0 = st.cum_ns["dsp"]
                vad0 = st.cum_ns["vad"]
                t0 = time.perf_counter_ns()
                res = None
                try:
                    res = orig_fn(*args, **kwargs)
                    return res
                finally:
                    dt = time.perf_counter_ns() - t0
                    st.depths["chunk_split"] -= 1
                    if st.depths["chunk_split"] == 0:
                        child = (st.cum_ns["dsp"] - dsp0) + (st.cum_ns["vad"] - vad0)
                        excl = max(0.0, dt - child)
                        st.cum_ns["chunk_split"] += excl
                        profiler.tracer.add_stage_ms("chunk_split_ms", excl / 1_000_000.0)
                    if is_tail and res:
                        with profiler._chunk_lock:
                            profiler._tail_pending = True

            return _wrapped

        self._patch_attr(
            audio_recorder.AudioRecorder,
            "get_next_streaming_chunk",
            _wrap_chunk_split(audio_recorder.AudioRecorder.get_next_streaming_chunk),
        )
        self._patch_attr(
            audio_recorder.AudioRecorder,
            "get_tail_chunk",
            _wrap_chunk_split(audio_recorder.AudioRecorder.get_tail_chunk, is_tail=True),
        )
        for mod in (chunker, trans_engine):
            if hasattr(mod, "split_at_silence_boundaries"):
                self._patch_attr(
                    mod,
                    "split_at_silence_boundaries",
                    _wrap_chunk_split(getattr(mod, "split_at_silence_boundaries")),
                )
            if hasattr(mod, "divide_into_dynamic_chunks"):
                self._patch_attr(
                    mod,
                    "divide_into_dynamic_chunks",
                    _wrap_chunk_split(getattr(mod, "divide_into_dynamic_chunks")),
                )

        # 6. OfflineSpeechEngine.get_whisper_model -> asr_init_ms
        orig_get_whisper = offline_engine.OfflineSpeechEngine.get_whisper_model.__func__

        @classmethod  # type: ignore[misc]
        def wrapped_get_whisper(cls, *args, **kwargs):
            model_size = kwargs.get("model_size") or (args[0] if args else "tiny.en")
            st = profiler._state()
            st.depths["asr_init"] += 1
            t0 = time.perf_counter_ns()
            try:
                res = orig_get_whisper(cls, *args, **kwargs)
                with profiler._chunk_lock:
                    profiler.active_whisper_model_sizes.append(str(getattr(cls, "_active_model_name", model_size)))
                return res
            finally:
                dt = time.perf_counter_ns() - t0
                st.depths["asr_init"] -= 1
                if st.depths["asr_init"] == 0:
                    st.cum_ns["asr_init"] += dt
                    profiler.tracer.add_stage_ms("asr_init_ms", dt / 1_000_000.0)

        self._patch_attr(offline_engine.OfflineSpeechEngine, "get_whisper_model", wrapped_get_whisper)

        # 7. faster_whisper.WhisperModel.transcribe -> observe temperature
        try:
            import faster_whisper

            orig_fw_transcribe = faster_whisper.WhisperModel.transcribe

            @functools.wraps(orig_fw_transcribe)
            def wrapped_fw_transcribe(fw_self, *args, **kwargs):
                if "temperature" in kwargs:
                    profiler._record_temp("faster_whisper", kwargs.get("temperature"))
                else:
                    profiler._record_temp("faster_whisper", "default(0.0..1.0)")
                return orig_fw_transcribe(fw_self, *args, **kwargs)

            self._patch_attr(faster_whisper.WhisperModel, "transcribe", wrapped_fw_transcribe)
        except Exception:
            pass

        # 8. requests.Session.post -> asr_upload_network_ms + temperature inspection
        orig_post = requests.Session.post

        @functools.wraps(orig_post)
        def wrapped_post(sess_self, url, *args, **kwargs):
            st = profiler._state()
            low_url = str(url).lower()
            is_asr_url = (
                "api.groq.com/openai/v1/audio" in low_url
                or "api.deepgram.com/v1/listen" in low_url
                or ("generativelanguage.googleapis.com" in low_url and st.depths["asr_transcribe"] > 0)
            )
            is_transform_url = (
                "api.groq.com/openai/v1/chat" in low_url
                or ("generativelanguage.googleapis.com" in low_url and st.depths["asr_transcribe"] == 0)
            )

            data_arg = kwargs.get("data")
            json_arg = kwargs.get("json")
            if is_asr_url:
                if isinstance(data_arg, dict) and "temperature" in data_arg:
                    profiler._record_temp("cloud_asr_form", data_arg.get("temperature"), str(data_arg.get("model", "")))
                if isinstance(json_arg, dict):
                    gen_cfg = json_arg.get("generationConfig") or {}
                    if "temperature" in gen_cfg:
                        profiler._record_temp("gemini_asr", gen_cfg.get("temperature"), str(url))
            elif is_transform_url and isinstance(json_arg, dict):
                if "temperature" in json_arg:
                    profiler._record_temp("groq_transform", json_arg.get("temperature"), str(json_arg.get("model", "")))
                gen_cfg = json_arg.get("generationConfig") or {}
                if "temperature" in gen_cfg:
                    profiler._record_temp("gemini_transform", gen_cfg.get("temperature"), str(url))

            t0 = time.perf_counter_ns()
            try:
                return orig_post(sess_self, url, *args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                if is_asr_url:
                    st.cum_ns["asr_net"] += dt
                    profiler.tracer.add_stage_ms("asr_upload_network_ms", dt / 1_000_000.0)

        self._patch_attr(requests.Session, "post", wrapped_post)

        # 9. Chunk merge / reconciler -> chunk_merge_ms
        def _wrap_merge(orig_fn):
            @functools.wraps(orig_fn)
            def _wrapped(*args, **kwargs):
                st = profiler._state()
                st.depths["chunk_merge"] += 1
                t0 = time.perf_counter_ns()
                try:
                    return orig_fn(*args, **kwargs)
                finally:
                    dt = time.perf_counter_ns() - t0
                    st.depths["chunk_merge"] -= 1
                    if st.depths["chunk_merge"] == 0:
                        st.cum_ns["chunk_merge"] += dt
                        profiler.tracer.add_stage_ms("chunk_merge_ms", dt / 1_000_000.0)

            return _wrapped

        self._patch_attr(
            context_reconciler.CumulativeContextReconciler,
            "add_chunk",
            _wrap_merge(context_reconciler.CumulativeContextReconciler.add_chunk),
        )
        self._patch_attr(
            context_reconciler.CumulativeContextReconciler,
            "finalize",
            _wrap_merge(context_reconciler.CumulativeContextReconciler.finalize),
        )
        for mod in (chunker, trans_engine):
            if hasattr(mod, "merge_overlapping_transcripts"):
                self._patch_attr(
                    mod,
                    "merge_overlapping_transcripts",
                    _wrap_merge(getattr(mod, "merge_overlapping_transcripts")),
                )

        # 10. UnifiedTranscriptionEngine.transcribe -> asr_inference_ms + per-chunk trace
        orig_transcribe = trans_engine.UnifiedTranscriptionEngine.transcribe

        @functools.wraps(orig_transcribe)
        def wrapped_transcribe(eng_self, *args, **kwargs):
            model_name = kwargs.get("model_name") or (args[1] if len(args) > 1 else "gemini-2.5-flash")
            st = profiler._state()
            st.depths["asr_transcribe"] += 1
            init0 = st.cum_ns["asr_init"]
            net0 = st.cum_ns["asr_net"]
            split0 = st.cum_ns["chunk_split"]
            merge0 = st.cum_ns["chunk_merge"]
            dsp0 = st.cum_ns["dsp"]
            vad0 = st.cum_ns["vad"]
            t0 = time.perf_counter_ns()
            res = None
            try:
                res = orig_transcribe(eng_self, *args, **kwargs)
                return res
            finally:
                dt = time.perf_counter_ns() - t0
                st.depths["asr_transcribe"] -= 1
                if st.depths["asr_transcribe"] == 0:
                    nested = (
                        (st.cum_ns["asr_init"] - init0)
                        + (st.cum_ns["asr_net"] - net0)
                        + (st.cum_ns["chunk_split"] - split0)
                        + (st.cum_ns["chunk_merge"] - merge0)
                        + (st.cum_ns["dsp"] - dsp0)
                        + (st.cum_ns["vad"] - vad0)
                    )
                    excl_ns = max(0.0, dt - nested)
                    excl_ms = excl_ns / 1_000_000.0
                    profiler.tracer.add_stage_ms("asr_inference_ms", excl_ms)

                    cid = profiler._next_chunk_id()
                    meta = getattr(res, "metadata", {}) or {}
                    used_m = getattr(res, "model", "") or str(model_name)
                    req_m = meta.get("requested_model") or str(model_name)
                    fb = bool(meta.get("fallback_occurred", False))
                    fb_reason = None
                    if fb:
                        warnings = getattr(res, "warnings", []) or []
                        fb_reason = warnings[-1] if warnings else getattr(res, "error_message", "fallback")
                    aud_s = float(getattr(res, "audio_seconds", 0.0) or 0.0)
                    chunk_timings = {
                        "asr_init_ms": round((st.cum_ns["asr_init"] - init0) / 1_000_000.0, 3),
                        "asr_upload_network_ms": round((st.cum_ns["asr_net"] - net0) / 1_000_000.0, 3),
                        "asr_inference_ms": round(excl_ms, 3),
                        "chunk_split_ms": round((st.cum_ns["chunk_split"] - split0) / 1_000_000.0, 3),
                        "chunk_merge_ms": round((st.cum_ns["chunk_merge"] - merge0) / 1_000_000.0, 3),
                    }
                    profiler.tracer.record_chunk(
                        chunk_id=cid,
                        audio_seconds=aud_s,
                        model_requested=req_m,
                        model_used=used_m,
                        fallback_occurred=fb,
                        fallback_reason=fb_reason,
                        timings_ms=chunk_timings,
                    )
                    with profiler._chunk_lock:
                        profiler.observed_models_used.append(used_m)
                        if fb:
                            profiler.observed_fallbacks.append({
                                "chunk_id": cid,
                                "requested_model": req_m,
                                "model_used": used_m,
                                "reason": fb_reason,
                            })

        self._patch_attr(trans_engine.UnifiedTranscriptionEngine, "transcribe", wrapped_transcribe)

        # 11. Dictation Polish -> dictation_polish_ms (skip if inside UniversalPipeline)
        def _wrap_polish(orig_fn):
            @functools.wraps(orig_fn)
            def _wrapped(*args, **kwargs):
                st = profiler._state()
                st.depths["polish"] += 1
                t0 = time.perf_counter_ns()
                try:
                    return orig_fn(*args, **kwargs)
                finally:
                    dt = time.perf_counter_ns() - t0
                    st.depths["polish"] -= 1
                    if st.depths["polish"] == 0 and st.depths["universal_pipeline"] == 0:
                        st.cum_ns["polish"] += dt
                        profiler.tracer.add_stage_ms("dictation_polish_ms", dt / 1_000_000.0)

            return _wrapped

        self._patch_attr(
            gemini_transform.GeminiTransformService,
            "transform_universal_text",
            _wrap_polish(gemini_transform.GeminiTransformService.transform_universal_text),
        )
        self._patch_attr(
            ollama_engine.OllamaEngine,
            "polish_text",
            staticmethod(_wrap_polish(ollama_engine.OllamaEngine.polish_text)),
        )
        self._patch_attr(
            ai_polish_brain.AIPolishBrain,
            "polish_speech",
            staticmethod(_wrap_polish(ai_polish_brain.AIPolishBrain.polish_speech)),
        )

        # 12. UniversalPipeline.process + out-of-pipeline VocabEngine.normalize / VoiceTriggerExpander.expand_triggers
        orig_up_process = universal_pipeline.UniversalPipeline.process

        @functools.wraps(orig_up_process)
        def wrapped_up_process(up_self, *args, **kwargs):
            st = profiler._state()
            st.depths["universal_pipeline"] += 1
            caller_timing = kwargs.get("timing_out")
            local_timing: Dict[str, float] = caller_timing if isinstance(caller_timing, dict) else {}
            if "timing_out" not in kwargs or kwargs["timing_out"] is None:
                kwargs["timing_out"] = local_timing
            t0 = time.perf_counter_ns()
            try:
                return orig_up_process(up_self, *args, **kwargs)
            finally:
                wall_ms = (time.perf_counter_ns() - t0) / 1_000_000.0
                st.depths["universal_pipeline"] -= 1
                if st.depths["universal_pipeline"] == 0:
                    qt_ms = float(local_timing.get("quick_text_ms", 0.0) or 0.0)
                    v_ms = float(local_timing.get("dictionary_ms", 0.0) or 0.0) + float(
                        local_timing.get("vocabulary_ms", 0.0) or 0.0
                    )
                    pipe_ms = float(local_timing.get("pipeline_total_ms", 0.0) or 0.0)
                    if pipe_ms <= 0.0:
                        pipe_ms = wall_ms
                    profiler.tracer.add_stage_ms("quick_text_ms", qt_ms)
                    profiler.tracer.add_stage_ms("vocab_ms", v_ms)
                    profiler.tracer.add_stage_ms("pipeline_ms", pipe_ms)

        self._patch_attr(universal_pipeline.UniversalPipeline, "process", wrapped_up_process)

        orig_vocab_norm = vocab_engine.VocabularyEngine.normalize

        @functools.wraps(orig_vocab_norm)
        def wrapped_vocab_norm(ve_self, *args, **kwargs):
            st = profiler._state()
            t0 = time.perf_counter_ns()
            try:
                return orig_vocab_norm(ve_self, *args, **kwargs)
            finally:
                if st.depths["universal_pipeline"] == 0:
                    dt = time.perf_counter_ns() - t0
                    profiler.tracer.add_stage_ms("vocab_ms", dt / 1_000_000.0)

        self._patch_attr(vocab_engine.VocabularyEngine, "normalize", wrapped_vocab_norm)

        orig_qt_expand = universal_pipeline.VoiceTriggerExpander.expand_triggers

        @staticmethod  # type: ignore[misc]
        def wrapped_qt_expand(*args, **kwargs):
            st = profiler._state()
            t0 = time.perf_counter_ns()
            try:
                return orig_qt_expand(*args, **kwargs)
            finally:
                if st.depths["universal_pipeline"] == 0:
                    dt = time.perf_counter_ns() - t0
                    profiler.tracer.add_stage_ms("quick_text_ms", dt / 1_000_000.0)

        self._patch_attr(universal_pipeline.VoiceTriggerExpander, "expand_triggers", wrapped_qt_expand)

        # 13. History & Audio persistence -> history_db_ms
        orig_save_audio = app_config.ConfigManager.save_recorded_audio
        orig_add_history = app_config.ConfigManager.add_history_entry

        @staticmethod  # type: ignore[misc]
        def wrapped_save_audio(*args, **kwargs):
            st = profiler._state()
            t0 = time.perf_counter_ns()
            try:
                return orig_save_audio(*args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                st.cum_ns["history_db"] += dt
                profiler.tracer.add_stage_ms("history_db_ms", dt / 1_000_000.0)

        @functools.wraps(orig_add_history)
        def wrapped_add_history(cfg_self, *args, **kwargs):
            st = profiler._state()
            t0 = time.perf_counter_ns()
            try:
                return orig_add_history(cfg_self, *args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                st.cum_ns["history_db"] += dt
                profiler.tracer.add_stage_ms("history_db_ms", dt / 1_000_000.0)

        self._patch_attr(app_config.ConfigManager, "save_recorded_audio", wrapped_save_audio)
        self._patch_attr(app_config.ConfigManager, "add_history_entry", wrapped_add_history)

        # 14. UI delivery & paste -> ui_delivery_ms (excluding nested history_db)
        orig_finished = app_main.GeminiFlowApp._on_transcription_finished

        @functools.wraps(orig_finished)
        def wrapped_finished(app_self, *args, **kwargs):
            st = profiler._state()
            st.depths["ui_delivery"] += 1
            hist0 = st.cum_ns["history_db"]
            t0 = time.perf_counter_ns()
            try:
                return orig_finished(app_self, *args, **kwargs)
            finally:
                dt = time.perf_counter_ns() - t0
                st.depths["ui_delivery"] -= 1
                if st.depths["ui_delivery"] == 0:
                    excl = max(0.0, dt - (st.cum_ns["history_db"] - hist0))
                    profiler.tracer.add_stage_ms("ui_delivery_ms", excl / 1_000_000.0)
                    profiler.mark_finalize_done()

        self._patch_attr(app_main.GeminiFlowApp, "_on_transcription_finished", wrapped_finished)

        orig_paste = text_injector.TextInjector.paste_text

        @functools.wraps(orig_paste)
        def wrapped_paste(inj_self, *args, **kwargs):
            st = profiler._state()
            t0 = time.perf_counter_ns()
            try:
                return orig_paste(inj_self, *args, **kwargs)
            finally:
                if st.depths["ui_delivery"] == 0:
                    dt = time.perf_counter_ns() - t0
                    profiler.tracer.add_stage_ms("ui_delivery_ms", dt / 1_000_000.0)

        self._patch_attr(text_injector.TextInjector, "paste_text", wrapped_paste)

        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._stack is not None:
            self._stack.__exit__(exc_type, exc_val, exc_tb)
            self._stack = None
