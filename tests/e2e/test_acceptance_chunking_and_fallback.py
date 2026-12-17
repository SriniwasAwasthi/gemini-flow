"""
Acceptance Suite (AC3 + R3/R4/R6):
Streaming Pause-Boundary Chunking from t=0, Zero Dropped Tail Audio, 600s Safety Cap
& >600s Rejection / 1800 Clamp, Hallucination Guard Non-False-Positive,
temperature=0.0 Compliance, Telemetry Metadata, and Provider Transport Failure / Fast-Fail / Fallback.
"""
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

import numpy as np
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Import e2e_helpers FIRST so app.main import-time logging never touches runtime/gemini_flow.log
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
    build_duration_wav_bytes,
    build_multipause_120s_wav,
    build_speech_pause_wav,
    feed_wav_via_recorder_callback,
    load_wav_float32,
    mock_fast_whisper_for_long_audio,
)

from app.audio_recorder import AudioRecorder
from app.transcription.chunker import (
    detect_hallucination_loop,
    get_audio_info,
    split_at_silence_boundaries,
)
from app.transcription.context_reconciler import CumulativeContextReconciler
from app.transcription.engine import UnifiedTranscriptionEngine


class TestAcceptanceChunkingAndFallback(IsolatedE2ETestCase):
    """AC3 Acceptance Tests: Multi-Chunk Streaming, 10m Cap, Hallucination Guard & Provider Fallbacks."""

    def test_streaming_chunk_emission_starts_before_25s_with_zero_dropped_tail(self):
        """
        AC3 / Feature 4: AudioRecorder.get_next_streaming_chunk must emit chunks incrementally
        well before 25s on natural pause boundaries, and get_tail_chunk must preserve all
        remaining audio for monotonic CumulativeContextReconciler assembly.
        """
        samples, sr = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_5s.wav")
        s30, sr30 = load_wav_float32(SYNTHETIC_AUDIO_DIR / "clip_30s.wav")
        from app.audio_recorder import resample_to_16k_mono
        s5_16 = resample_to_16k_mono(samples, sr)
        s5_16 = s5_16[0] if isinstance(s5_16, tuple) else s5_16
        s30_16 = resample_to_16k_mono(s30, sr30)
        s30_16 = s30_16[0] if isinstance(s30_16, tuple) else s30_16
        pause = np.zeros(16000, dtype=np.float32)

        blocks = [
            s5_16[:64000],        # 4.0s
            s5_16[64000:],        # +2.2s (6.2s)
            pause,                # +1.0s pause (7.2s)
            s5_16[:64000],        # +4.0s (11.2s)
            s5_16[64000:],        # +2.2s (13.4s)
            pause,                # +1.0s pause (14.4s)
            s30_16[:33600],       # +2.1s tail (16.5s total < 25s!)
        ]

        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        recorder = AudioRecorder(sample_rate=16000, channels=1, config_manager=cfg)
        recorder.is_recording = True
        recorder.start_time = time.time()

        emitted_chunks = []
        first_emit_elapsed_audio_sec = None

        for blk in blocks:
            with recorder._buffer_lock:
                recorder._accumulated_16k_samples.append(blk)
                curr_audio_sec = sum(len(c) for c in recorder._accumulated_16k_samples) / 16000.0
            chunk = recorder.get_next_streaming_chunk(min_sec=2.5, max_sec=4.5, overlap_sec=0.4)
            if chunk:
                emitted_chunks.append(chunk)
                if first_emit_elapsed_audio_sec is None:
                    first_emit_elapsed_audio_sec = curr_audio_sec

        self.assertIsNotNone(first_emit_elapsed_audio_sec)
        self.assertLess(first_emit_elapsed_audio_sec, 10.0)
        self.assertTrue(recorder.rolling_chunks_were_emitted())

        recorder.stop_recording()
        tail_wav = recorder.get_tail_chunk(min_sec=0.2)

        all_chunks = list(emitted_chunks)
        if tail_wav:
            all_chunks.append(tail_wav)

        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        reconciler = CumulativeContextReconciler()
        for seq_id, c_wav in enumerate(all_chunks):
            c_dur, _, _, _ = get_audio_info(c_wav)
            prev_ctx = reconciler.get_context_prompt_for_model(max_words=40) if seq_id > 0 else ""
            tr = engine.transcribe(c_wav, model_name="offline-whisper", previous_context=prev_ctx)
            self.assertTrue(tr.success)
            if tr.text.strip():
                reconciler.add_chunk(seq_id, tr.text.strip(), duration=c_dur)

        final_text = reconciler.finalize(language="en")
        self.assertIn("welcome", final_text.lower())
        self.assertIn("windows", final_text.lower())

    def test_2min_multipause_chunking_ordered_with_reconciler(self):
        """
        AC3: Multi-chunk >120s speech split at silence boundaries produces complete,
        ordered, non-empty output via CumulativeContextReconciler.
        """
        wav_bytes, total_dur, _ = build_multipause_120s_wav(min_duration_sec=120.5)
        self.assertGreaterEqual(total_dur, 120.0)

        chunks = split_at_silence_boundaries(wav_bytes, max_chunk_sec=25.0, min_chunk_sec=12.0, overlap_sec=1.5)
        self.assertGreaterEqual(len(chunks), 5)

        self.assertEqual(chunks[0][0], 0.0)
        self.assertAlmostEqual(chunks[-1][1], total_dur, delta=0.5)
        for i in range(1, len(chunks)):
            self.assertGreater(chunks[i][0], chunks[i - 1][0])

        reconciler = CumulativeContextReconciler()
        for idx, (s, e, _) in enumerate(chunks):
            reconciler.add_chunk(idx, f"Segment {idx} verified cleanly.", start_sec=s, end_sec=e)
        merged = reconciler.finalize()
        for idx in range(len(chunks)):
            self.assertIn(f"Segment {idx}", merged)

    def test_safety_cap_preserved_and_callback_wired(self):
        """
        Feature 5 & R4:
        1. AudioRecorder.SAFETY_CAP_SECONDS == 600.0 (10 minutes).
        2. Stale config max_recording_seconds=1800 clamps to <= 600.0 on load.
        3. UnifiedTranscriptionEngine accepts 300s & 600s and rejects >600s (605s) without silent truncation.
        4. on_safety_cap callback fires cleanly when AudioRecorder reaches SAFETY_CAP_SECONDS.
        """
        self.assertEqual(AudioRecorder.SAFETY_CAP_SECONDS, 600.0)

        # 1. Stale config 1800 clamp check
        cfg_stale = self.workspace.create_config({"max_recording_seconds": 1800, "whisper_model": "tiny.en"})
        self.assertLessEqual(float(cfg_stale.get("max_recording_seconds", 0)), 600.0)

        # 2. Engine 300s/600s acceptance & 605s rejection check
        engine = UnifiedTranscriptionEngine(config_manager=cfg_stale)
        with mock_fast_whisper_for_long_audio("Long audio accepted."):
            t_300 = engine.transcribe(build_duration_wav_bytes(300.0), model_name="offline-whisper")
            t_600 = engine.transcribe(build_duration_wav_bytes(600.0), model_name="offline-whisper")
            t_605 = engine.transcribe(build_duration_wav_bytes(605.0), model_name="offline-whisper")
        self.assertTrue(t_300.success)
        self.assertTrue(t_600.success)
        self.assertFalse(t_605.success, ">600s audio must be rejected cleanly without silent truncation")
        self.assertIn("600", t_605.error_message)

        # 3. AudioRecorder safety cap callback check
        cap_events = []
        recorder = AudioRecorder(
            sample_rate=16000,
            channels=1,
            config_manager=cfg_stale,
            on_safety_cap=lambda *args: cap_events.append(args[0] if args else "capped"),
        )
        recorder.SAFETY_CAP_SECONDS = 1.5
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        feed_wav_via_recorder_callback(recorder, wav_bytes, block_ms=200)
        recorder.stop_recording()
        self.assertGreaterEqual(len(cap_events), 1, "on_safety_cap must fire when duration crosses SAFETY_CAP_SECONDS")

    def test_hallucination_guard_preserves_legitimate_repeated_3word_phrases(self):
        """
        Feature 6: Legitimate speech containing a natural repeated 3-word phrase must NOT
        trigger detect_hallucination_loop or wipe real Whisper output.
        """
        legit_sentence = (
            "We need to verify the pipeline in staging and verify the pipeline in production "
            "before we publish the final release notes for our engineering team."
        )
        self.assertFalse(detect_hallucination_loop(legit_sentence))
        self.assertTrue(detect_hallucination_loop("Thank you for watching!"))
        self.assertTrue(detect_hallucination_loop("you you you you"))

        wav_rep, _ = build_speech_pause_wav(["clip_5s.wav", "clip_5s.wav"], pause_sec=0.8)
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        t = engine.transcribe(wav_rep, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertGreater(len(t.text.strip().split()), 8)

    def test_gemini_400_401_403_fast_fail_without_secondary_cloud_retry(self):
        """
        Features 10 & 12: HTTP 400 (API_KEY_INVALID), 401, 403 on Gemini ASR must fast-fail
        immediately to offline-whisper WITHOUT retrying secondary cloud models with the same invalid key,
        and record Transcript.model + metadata['fallback_occurred'] + temperature=0.0.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        for status_code, err_msg in [
            (400, "API_KEY_INVALID: API key not valid."),
            (401, "Unauthorized API key."),
            (403, "Permission denied."),
        ]:
            with self.subTest(status_code=status_code):
                cfg = self.workspace.create_config({
                    "api_key": f"AIzaSy_BAD_KEY_{status_code}",
                    "whisper_model": "tiny.en",
                })
                engine = UnifiedTranscriptionEngine(api_key=f"AIzaSy_BAD_KEY_{status_code}", config_manager=cfg)
                with MockCloudHTTPRouter(routes={
                    "gemini_asr": (status_code, {"error": {"message": err_msg}})
                }) as router:
                    t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
                    reqs = router.requests_for("gemini_asr")
                    self.assertEqual(len(reqs), 1)
                    self.assertEqual(reqs[0].json_body["generationConfig"]["temperature"], 0.0)
                    self.assertTrue(t.success)
                    self.assertEqual(t.model, "offline-whisper")
                    meta = getattr(t, "metadata", {})
                    self.assertTrue(meta.get("fallback_occurred"))
                    self.assertEqual(meta.get("requested_model"), "gemini-2.5-flash")

    def test_gemini_429_cloud_failover_and_offline_rescue_without_loop(self):
        """
        Features 10 & 12: Gemini 429 must attempt bounded cloud failover to secondary Gemini model,
        preserving temperature=0.0 and rescuing cleanly to offline-whisper if 429 persists.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Quota_Key", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(api_key="AIzaSy_Quota_Key", config_manager=cfg)

        with MockCloudHTTPRouter(routes={
            "gemini_asr": [
                (429, {"error": {"message": "Quota exceeded"}}),
                (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Failover cloud text."}]}}]}),
            ]
        }) as router:
            t = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
            reqs = router.requests_for("gemini_asr")
            self.assertEqual(len(reqs), 2)
            for req in reqs:
                self.assertEqual(req.json_body["generationConfig"]["temperature"], 0.0)
            self.assertTrue(t.success)
            self.assertEqual(t.text, "Failover cloud text.")
            self.assertIn("3.5", t.model)

        with MockCloudHTTPRouter(routes={
            "gemini_asr": (429, {"error": {"message": "Quota exceeded"}}),
        }) as router:
            t2 = engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
            self.assertLessEqual(len(router.requests_for("gemini_asr")), 2)
            self.assertTrue(t2.success)
            self.assertEqual(t2.model, "offline-whisper")

    def test_groq_deepgram_moonshine_sherpa_fallback_metadata(self):
        """
        Features 8, 9, 11, 12: Groq (429/503/Timeout), Deepgram (empty/401),
        Moonshine, and Sherpa all fall back cleanly to offline-whisper with accurate metadata.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        for route_spec in [
            (429, {"error": {"message": "Rate limit"}}),
            (503, {"error": {"message": "Service unavailable"}}),
            requests.exceptions.Timeout("Groq read timeout"),
        ]:
            cfg = self.workspace.create_config({"groq_api_key": "gsk_test_fb", "whisper_model": "tiny.en"})
            engine = UnifiedTranscriptionEngine(config_manager=cfg)
            with MockCloudHTTPRouter(routes={"groq_asr": route_spec}):
                t = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
                self.assertTrue(t.success)
                self.assertEqual(t.model, "offline-whisper")
                self.assertTrue(t.metadata.get("fallback_occurred"))

        cfg_dg = self.workspace.create_config({"deepgram_api_key": "", "groq_api_key": "", "whisper_model": "tiny.en"})
        engine_dg = UnifiedTranscriptionEngine(config_manager=cfg_dg)
        with MockCloudHTTPRouter():
            t_dg_empty = engine_dg.transcribe(wav_bytes, model_name="deepgram-nova-3")
            self.assertTrue(t_dg_empty.success)
            self.assertEqual(t_dg_empty.model, "offline-whisper")

        cfg_dg_auth = self.workspace.create_config({"deepgram_api_key": "dg_bad_key", "groq_api_key": "", "whisper_model": "tiny.en"})
        engine_dg_auth = UnifiedTranscriptionEngine(config_manager=cfg_dg_auth)
        with MockCloudHTTPRouter(routes={"deepgram_asr": (401, {"err_msg": "Invalid credentials"})}):
            t_dg_401 = engine_dg_auth.transcribe(wav_bytes, model_name="deepgram-nova-3")
            self.assertTrue(t_dg_401.success)
            self.assertEqual(t_dg_401.model, "offline-whisper")

        cfg_local = self.workspace.create_config({"whisper_model": "tiny.en"})
        engine_local = UnifiedTranscriptionEngine(config_manager=cfg_local)
        with unittest.mock.patch.object(UnifiedTranscriptionEngine, "_find_moonshine_model_dir", return_value=None):
            t_ms = engine_local.transcribe(wav_bytes, model_name="moonshine-onnx")
        t_sh = engine_local.transcribe(wav_bytes, model_name="sherpa-onnx")
        self.assertTrue(t_ms.success)
        self.assertEqual(t_ms.model, "offline-whisper")
        self.assertTrue(t_sh.success)
        self.assertEqual(t_sh.model, "offline-whisper")

    def test_ollama_qwen_offline_fallback_applies_snippets_and_dictionary(self):
        """
        Feature 13: When Ollama daemon is offline, _transcribe_ollama_qwen
        falls back cleanly to UniversalPipeline AND passes configured snippets & dictionary.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "whisper_model": "tiny.en",
            "dictionary": [{"spoken": "windows", "replacement": "Windows-11-Enterprise"}],
            "snippets": [{"trigger": "fast accurate speech dictation", "text": "OLLAMA_FALLBACK_SNIPPET"}],
        })
        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        with unittest.mock.patch("app.intelligence.ollama_engine.OllamaEngine.ensure_daemon_running", return_value=False):
            with unittest.mock.patch("app.intelligence.ollama_engine.OllamaEngine.is_available", return_value=False):
                t = engine.transcribe(wav_bytes, model_name="ollama-qwen3")
        self.assertTrue(t.success)
        self.assertIn("Windows-11-Enterprise", t.text)
        self.assertIn("OLLAMA_FALLBACK_SNIPPET", t.text)

    def test_telemetry_contract_request_id_and_stage_timings(self):
        """
        R2 / PROJECT.md § Interface Contracts:
        UnifiedTranscriptionEngine populates 12-char hex request_id, temperature=0.0,
        and stage_timings_ms on Transcript.metadata.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"whisper_model": "tiny.en"})
        t = UnifiedTranscriptionEngine(config_manager=cfg).transcribe(wav_bytes, model_name="offline-whisper")
        self.assertTrue(t.success)
        self.assertRegex(t.metadata.get("request_id", ""), r"^[0-9a-f]{12}$")
        self.assertEqual(t.metadata.get("temperature"), 0.0)
        timings = t.metadata.get("stage_timings_ms", {})
        self.assertIn("asr_inference_ms", timings)
        self.assertIn("e2e_total_ms", timings)


if __name__ == "__main__":
    unittest.main()
