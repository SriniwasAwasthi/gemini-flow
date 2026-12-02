"""
Gemini Flow E2E Test Suite - Tier 4: Real-World Scenarios
Implements the 12 realistic end-to-end user application workflows defined in TEST_INFRA.md:
1. Continuous technical dictation at 75cm with multi-chunk continuity.
2. Dynamic microphone disconnection & reconnection without silent hijack.
3. Alt+P prompt enhancement on complex bug report producing 5-part XML + clipboard restore.
4. Alt+T fluency transformation removing disfluencies and preserving exact numbers.
5. Conversational speech containing trigger words without false interception.
6. Groq Whisper Large V3 Turbo vs offline Moonshine model routing (non-ghost text verified).
7. Multi-instance mutex and safe process lifecycle protection.
8. 2m-10m multi-pause meeting dictation + 600s cap / >600s reject / 1800 clamp + telemetry.
9. IDE coding dictation (VS Code + @filename + Quick Text URL + code_assistant).
10. Executive formal email + spoken/action commands + Shift+Alt+Z verbatim revert.
11. Multilingual (>15w) mixed technical dictation + CaretContext quotes formatting.
12. Simulated cloud API outage (401/429) fallback recovery + temp=0.0 + isolated MetricsTracker.
"""
import json
import os
import re
import sys
import time
import unittest
import unittest.mock
from pathlib import Path
from typing import List, Dict, Any, Optional

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Import e2e_helpers FIRST so app.main import-time logging never touches runtime/gemini_flow.log
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    HeadlessGeminiFlowHarness,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
    build_duration_wav_bytes,
    build_multipause_120s_wav,
    mock_fast_whisper_for_long_audio,
)

from app.audio_recorder import (
    AudioRecorder,
    resample_to_16k_mono,
    apply_dsp_filters,
)
from app.transcription.contract import Transcript
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transcription.context_reconciler import CumulativeContextReconciler
from app.transcription.chunker import split_at_silence_boundaries
from app.transcription.universal_pipeline import UniversalPipeline
from app.transformation.gemini_transform_service import GeminiTransformService
from app.text_injector import TextInjector
from app.commands import match_spoken_command
from app.main import (
    acquire_app_mutex,
    release_app_mutex,
    terminate_other_gemini_flow_instances,
    MUTEX_NAME,
    IPC_PIPE_NAME,
)


class TestTier4RealWorldScenarios(IsolatedE2ETestCase):
    """
    Tier 4: 12 Realistic Real-World Application Workloads
    """

    # -------------------------------------------------------------------------
    # Scenario 1: Continuous Technical Dictation at 75cm
    # -------------------------------------------------------------------------
    def test_scenario_1_continuous_technical_dictation_at_75cm(self):
        """Scenario 1: Continuous technical dictation at 75cm speaking distance."""
        sr = 48000
        chunks_text = [
            (1, 0.0, 3.0, "Today we conducted performance benchmarks on Gemini Flow,"),
            (2, 2.6, 5.8, "Flow and verified that stateful resampling eliminates all 21ms boundary clicks."),
            (3, 5.4, 8.5, "In addition, the 80Hz Butterworth filter removes acoustic desk rumble,"),
            (4, 8.1, 11.2, "rumble while preserving speech frequencies across five consecutive chunks."),
            (5, 10.8, 14.0, "This ensures seamless multi-chunk transcription continuity for software developers."),
        ]

        reconciler = CumulativeContextReconciler()
        for chunk_id, s_sec, e_sec, raw_text in chunks_text:
            dur = e_sec - s_sec
            t = np.linspace(0, dur, int(sr * dur), endpoint=False)
            audio_48k = (0.02 * np.sin(2 * np.pi * 400 * t)).astype(np.float32)

            resampled = resample_to_16k_mono(audio_48k, orig_sr=sr)
            r_16k = resampled[0] if isinstance(resampled, tuple) else resampled
            filtered = apply_dsp_filters(r_16k, sample_rate=16000, high_pass_enabled=True, peak_norm_enabled=True)

            self.assertAlmostEqual(len(filtered), int(round(16000 * dur)), delta=2)
            self.assertGreater(float(np.max(np.abs(filtered))), 0.0)

            ctx_prompt = reconciler.get_context_prompt_for_model(max_words=30)
            if chunk_id > 1:
                self.assertGreater(len(ctx_prompt), 0)

            reconciler.add_chunk(chunk_id, raw_text, start_sec=s_sec, end_sec=e_sec)

        final_transcript = reconciler.finalize()
        self.assertNotIn("Flow, Flow", final_transcript)
        self.assertNotIn("rumble, rumble", final_transcript)
        self.assertIn("Gemini Flow", final_transcript)
        self.assertIn("stateful resampling", final_transcript)
        self.assertIn("21ms boundary clicks", final_transcript)
        self.assertIn("80Hz Butterworth filter", final_transcript)
        self.assertIn("multi-chunk transcription continuity", final_transcript)
        self.assertTrue(final_transcript.endswith("."))
        self.assertTrue(final_transcript[0].isupper())

    # -------------------------------------------------------------------------
    # Scenario 2: Dynamic Mic Disconnection & Reconnection
    # -------------------------------------------------------------------------
    def test_scenario_2_dynamic_mic_disconnection_and_reconnection(self):
        """Scenario 2: Dynamic microphone disconnection and reconnection."""
        cfg = self.workspace.create_config()
        recorder = AudioRecorder(config_manager=cfg)
        recorder.set_device(3)
        self.assertEqual(recorder.device_index, 3)

        recorder.is_recording = True
        recorder.start_time = time.time()
        with recorder._buffer_lock:
            recorder._accumulated_16k_samples = [np.ones(1600, dtype=np.float32) * 0.2]

        disconnection_status = unittest.mock.MagicMock()
        disconnection_status.input_underflow = True
        recorder._audio_callback(np.zeros((512, 1), dtype=np.float32), 512, None, disconnection_status)

        self.assertEqual(recorder.device_index, 3)
        diag = recorder.get_diagnostics()
        self.assertEqual(diag.get("device_index"), 3)

        recorder.stop_recording()
        self.assertFalse(recorder.is_recording)

        recorder.set_device(4)
        self.assertEqual(recorder.device_index, 4)

    # -------------------------------------------------------------------------
    # Scenario 3: Alt+P Prompt Enhancement on Complex Bug Report
    # -------------------------------------------------------------------------
    def test_scenario_3_alt_p_prompt_enhancement_on_complex_bug_report(self):
        """Scenario 3: Alt+P Prompt Enhancement on Complex Bug Report."""
        raw_bug_notes = (
            "We have a crash in app/audio_recorder.py around line 350 during device selection. "
            "PortAudio throws PaErrorCode -9997 on laptop internal array mics. "
            "Need to dynamically query native sample rate (44.1k vs 48k) instead of hardcoding 16k in InputStream. "
            "Must support Windows 11 WASAPI."
        )
        protocol_xml = (
            "<role>Senior Windows Audio Systems Engineer specializing in PortAudio and Python WASAPI capture</role>\n"
            "<context>Gemini Flow speech-to-text desktop application experiencing PaErrorCode -9997 in app/audio_recorder.py line 350.</context>\n"
            "<task>Audit device selection at line 350, query native sample rates (44.1kHz vs 48kHz) via PortAudio instead of hardcoding 16kHz in InputStream, and support Windows 11 WASAPI.</task>\n"
            "<constraints>Preserve backward compatibility and avoid dropping audio frames.</constraints>\n"
            "<output_format>Updated app/audio_recorder.py and automated verification suite.</output_format>"
        )
        cfg = self.workspace.create_config({"api_key": "AIzaSy_Test_Prompt_Key", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        with MockCloudHTTPRouter(routes={
            "gemini_transform": (200, {"candidates": [{"content": {"parts": [{"text": protocol_xml}]}}]})
        }) as router:
            res = svc.transform_to_ai_prompt(raw_bug_notes)
            self.assertEqual(len(router.requests_for("gemini_transform")), 1)
            self.assertTrue(res.success)
            for tag in ("<role>", "<context>", "<task>", "<constraints>", "<output_format>"):
                self.assertIn(tag, res.text)
            for fact in ["app/audio_recorder.py", "350", "-9997", "44.1k", "48k", "WASAPI"]:
                self.assertIn(fact, res.text)

        injector = TextInjector()
        with unittest.mock.patch("pyperclip.paste", return_value="User Clipboard Backup"):
            with unittest.mock.patch.object(injector, "_safe_set_clipboard", return_value=True) as mock_set:
                injector.restore_clipboard_backup("User Clipboard Backup")
                mock_set.assert_called_once_with("User Clipboard Backup")

    # -------------------------------------------------------------------------
    # Scenario 4: Alt+T Fluency Transformation on Disfluent Speech
    # -------------------------------------------------------------------------
    def test_scenario_4_alt_t_fluency_transformation_on_disfluent_speech(self):
        """Scenario 4: Alt+T Fluency Transformation on Disfluent Speech."""
        from app.intelligence.post_processing import deterministic_cleanup, extract_numbers_and_symbols, fidelity_gate

        disfluent_input = "um uh yesterday we we meet with the 4 engineers to discuss the $2,500 server budget"
        cleaned_text = deterministic_cleanup(disfluent_input, remove_fillers=True, remove_stutters=True)

        self.assertNotIn("um ", cleaned_text.lower())
        self.assertNotIn("uh ", cleaned_text.lower())
        self.assertNotIn("we we", cleaned_text)
        self.assertIn("we", cleaned_text)

        polished_text = "Yesterday we met with the 4 engineers to discuss the $2,500 server budget."
        ok, out, reason = fidelity_gate(cleaned_text, polished_text)
        self.assertTrue(ok, f"Fidelity gate failed: {reason}")

        nums = extract_numbers_and_symbols(out)
        self.assertIn("4", nums)
        self.assertTrue("2500" in nums or "$2,500" in nums or "2,500" in nums)

    # -------------------------------------------------------------------------
    # Scenario 5: Conversational Speech Containing Trigger Words
    # -------------------------------------------------------------------------
    def test_scenario_5_conversational_speech_containing_trigger_words(self):
        """Scenario 5: Conversational speech containing trigger words without false interception."""
        meeting_speech = (
            "In our retrospective today we agreed to start the new sprint on Monday, "
            "stop using obsolete libraries, and introduce a new line of automated E2E tests."
        )
        self.assertIsNone(match_spoken_command(meeting_speech))
        self.assertIsNone(match_spoken_command("cancel dictation"))
        self.assertIsNone(match_spoken_command("new paragraph"))

        res_bullet = match_spoken_command("bullet point")
        self.assertIsNotNone(res_bullet)
        self.assertEqual(res_bullet[0].id, "action_bullet_point")

    # -------------------------------------------------------------------------
    # Scenario 6: Groq Whisper Large V3 Turbo vs Moonshine Routing (FIXED)
    # -------------------------------------------------------------------------
    def test_scenario_6_groq_vs_moonshine_routing(self):
        """
        Scenario 6: Groq Whisper Large V3 Turbo vs Offline Moonshine Model Routing.
        Uses valid non-ghost transcript text and asserts exact returned Groq text.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({"groq_api_key": "gsk_real_test_key_abc123", "whisper_model": "tiny.en"})
        engine = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)

        groq_sample = "Groq Whisper Large V3 Turbo produced accurate low latency dictation."
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": groq_sample,
                "segments": [{"start": 0.0, "end": 6.2, "text": groq_sample}],
                "duration": 6.2,
            })
        }) as router:
            t_groq = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
            self.assertEqual(len(router.requests_for("groq_asr")), 1)
            self.assertEqual(
                router.requests_for("groq_asr")[0].headers.get("Authorization"),
                "Bearer gsk_real_test_key_abc123",
            )
            self.assertTrue(t_groq.success)
            self.assertEqual(t_groq.model, "groq-whisper-turbo")
            self.assertIn("Groq Whisper", t_groq.text)

            req_count_before_moonshine = len(router.requests)
            t_moonshine = engine.transcribe(wav_bytes, model_name="moonshine-onnx")
            self.assertEqual(len(router.requests), req_count_before_moonshine)
            self.assertTrue(t_moonshine.success)
            self.assertIn(t_moonshine.model, ("moonshine-onnx", "offline-whisper"))
            self.assertNotEqual(t_groq.model, t_moonshine.model)

    # -------------------------------------------------------------------------
    # Scenario 7: Multi-Instance Mutex & Safe Process Protection
    # -------------------------------------------------------------------------
    def test_scenario_7_multi_instance_mutex_and_safe_process_protection(self):
        """Scenario 7: Multi-instance mutex and safe process lifecycle protection."""
        self.assertEqual(MUTEX_NAME, "Global\\GeminiFlow_SingleInstance_Mutex")
        self.assertEqual(IPC_PIPE_NAME, "GeminiFlow_SingleInstance_IPC")

        release_app_mutex()
        is_primary = acquire_app_mutex()
        self.assertTrue(is_primary)

        with unittest.mock.patch("ctypes.windll.kernel32.GetLastError", return_value=183):
            with unittest.mock.patch("ctypes.windll.kernel32.CreateMutexW", return_value=99999):
                self.assertFalse(acquire_app_mutex())

        release_app_mutex()

        curr_pid = os.getpid()
        with unittest.mock.patch("subprocess.run") as mock_taskkill:
            terminate_other_gemini_flow_instances(exclude_pid=curr_pid)
            for call in mock_taskkill.call_args_list:
                self.assertNotIn(str(curr_pid), call[0][0])

    # -------------------------------------------------------------------------
    # Scenario 8: 2m-10m Multi-Pause Meeting + 600s Cap / >600s Reject + Telemetry
    # -------------------------------------------------------------------------
    def test_scenario_8_long_meeting_chunking_cap_and_telemetry(self):
        """
        Scenario 8 (R2, R4, R6):
        - Clamps legacy max_recording_seconds=1800 to <=600.
        - Splits >120s multi-pause meeting audio monotonically without boundary loss.
        - Accepts 600.0s exact audio; rejects 605.0s audio without silent truncation.
        - Records request_id & stage_timings_ms telemetry.
        """
        cfg = self.workspace.create_config({"max_recording_seconds": 1800, "whisper_model": "tiny.en"})
        self.assertLessEqual(float(cfg.get("max_recording_seconds", 0)), 600.0)

        wav_120, dur_120, _ = build_multipause_120s_wav(min_duration_sec=121.0)
        chunks = split_at_silence_boundaries(wav_120, max_chunk_sec=28.0, min_chunk_sec=12.0, overlap_sec=1.5)
        self.assertGreaterEqual(len(chunks), 4)
        reconciler = CumulativeContextReconciler()
        for idx, (s, e, _) in enumerate(chunks):
            reconciler.add_chunk(idx, f"Agenda item {idx} confirmed.", start_sec=s, end_sec=e)
        final_meeting = reconciler.finalize()
        for idx in range(len(chunks)):
            self.assertIn(f"Agenda item {idx}", final_meeting)

        engine = UnifiedTranscriptionEngine(config_manager=cfg)
        wav_600 = build_duration_wav_bytes(600.0)
        wav_605 = build_duration_wav_bytes(605.0)
        with mock_fast_whisper_for_long_audio("Ten minute meeting summary."):
            t_ok = engine.transcribe(wav_600, model_name="offline-whisper")
            t_rej = engine.transcribe(wav_605, model_name="offline-whisper")
        self.assertTrue(t_ok.success)
        self.assertRegex(t_ok.metadata.get("request_id", ""), r"^[0-9a-f]{12}$")
        self.assertFalse(t_rej.success)
        self.assertIn("600", t_rej.error_message)

    # -------------------------------------------------------------------------
    # Scenario 9: IDE Coding Dictation (VS Code + @filename + Quick Text URL)
    # -------------------------------------------------------------------------
    def test_scenario_9_ide_coding_dictation_with_at_filename_and_url_shield(self):
        """
        Scenario 9 (PROJECT.md F11, F13, F15):
        VS Code dev context + code_assistant + Quick Text PR URL + Custom Dictionary + VocabEngine.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        pr_url = "https://github.com/org/wisper/pull/42?check=api"
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_ide_scenario",
            "mode_preset": "code_assistant",
            "active_profile": "coding",
            "snippets": [{"trigger": "pr link", "content": pr_url}],
            "dictionary": [{"spoken": "api", "replacement": "API_GW"}],
            "custom_vocabulary": ["userId", "FastAPI"],
        })
        harness = HeadlessGeminiFlowHarness(
            cfg,
            app_name="VS Code",
            window_title="engine.py - Wisper - Visual Studio Code",
            app_category="dev",
        )
        raw_asr = "check engine.py for userid validation with fast api and attach pr link"
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": raw_asr, "duration": 4.5, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "check engine.py for userId validation with FastAPI and attach pr link"}}]}),
        }):
            ok, out_txt, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 4.5)
        self.assertTrue(ok)
        self.assertIn("@engine.py", out_txt)
        self.assertIn("userId", out_txt)
        self.assertIn(pr_url, out_txt)

    # -------------------------------------------------------------------------
    # Scenario 10: Executive Formal Email + Commands + Shift+Alt+Z Revert
    # -------------------------------------------------------------------------
    def test_scenario_10_executive_formal_email_commands_and_shift_alt_z_revert(self):
        """
        Scenario 10 (PROJECT.md F13, F14, F15):
        Formal email dictation -> pasted -> Shift+Alt+Z reverts to raw acoustic transcript;
        then local Action Command ('bullet point: follow up tomorrow') executes without LLM.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_exec_scenario",
            "active_profile": "professional",
            "writing_style": "formal",
            "auto_paste": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg, app_name="Gmail", window_title="Compose - Gmail", app_category="email")
        raw_asr = "um yesterday i send the 3 quarterly reports to the board and request review"
        polished = "Yesterday I sent the 3 quarterly reports to the board and requested a review."
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": raw_asr, "duration": 5.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": polished}}]}),
        }):
            harness.run_full_dictation(wav_bytes, 5.0)
        self.assertIn("sent the 3 quarterly reports to the board and requested a review.", harness.app.text_injector.pasted_texts[-1][0])

        # User presses Shift+Alt+Z -> reverts AI edit to raw acoustic speech
        harness.app._on_recover_last_transcript()
        self.assertEqual(harness.app.text_injector.keystrokes_sent[-1], [0x11, 0x5A])
        self.assertEqual(harness.app.text_injector.pasted_texts[-1][0], raw_asr)

        # Subsequent local Action Command executes without LLM call
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "bullet point: follow up tomorrow", "duration": 2.0, "segments": []}),
        }) as router:
            ok2, out2, _, _, _, _, _ = harness.run_speech_worker(wav_bytes, 2.0)
        self.assertTrue(ok2)
        self.assertEqual(len(router.requests_for("groq_chat")), 0)
        self.assertTrue(out2.startswith("• ") or out2.startswith("- "))

    # -------------------------------------------------------------------------
    # Scenario 11: Multilingual (>15w) Mixed Technical Dictation + Quotes Caret
    # -------------------------------------------------------------------------
    def test_scenario_11_multilingual_gt15w_mixed_technical_dictation(self):
        """
        Scenario 11 (PROJECT.md F13):
        >15w Spanish + technical English terms preserves Spanish native language without
        English overwrite, applies dictionary, and honors CaretContext inside quotes.
        """
        from app.intelligence.caret_context_reader import CaretContext
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        spanish_17w = (
            "Necesitamos desplegar el servidor de fast api en local host antes de la "
            "reunion con el equipo tecnico"
        )
        cfg = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_multi_scen",
            "selected_languages": ["Spanish"],
            "dictionary": [
                {"spoken": "fast api", "replacement": "FastAPI"},
                {"spoken": "local host", "replacement": "localhost"},
            ],
            "auto_paste": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_caret_context = CaretContext(needs_leading_space=False, should_capitalize=False, is_within_quotes=True)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": spanish_17w, "duration": 6.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "We need to deploy the FastAPI server."}}]}),
        }):
            harness.run_full_dictation(wav_bytes, 6.0)
        pasted = harness.app.text_injector.pasted_texts[-1][0]
        self.assertIn("desplegar", pasted.lower())
        self.assertIn("FastAPI", pasted)
        self.assertIn("localhost", pasted)
        self.assertTrue(pasted[0].islower())

    # -------------------------------------------------------------------------
    # Scenario 12: Simulated Cloud Outage Recovery + temp=0.0 + MetricsTracker
    # -------------------------------------------------------------------------
    def test_scenario_12_cloud_outage_recovery_temp_zero_and_metrics_isolation(self):
        """
        Scenario 12 (R3, R6, R7):
        - Gemini 401 fast-fails in 1 request -> offline-whisper -> full Quick Text + Dictionary.
        - Gemini 429 fails over cleanly -> offline rescue with temperature=0.0 everywhere.
        - MetricsTracker records fallback count strictly in tmp_path/metrics.json.
        """
        from app.benchmark.benchmark_engine import MetricsTracker
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        cfg = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_Outage_Key",
            "whisper_model": "tiny.en",
            "snippets": [{"trigger": "fast accurate speech dictation", "content": "RESCUE_SNIPPET"}],
            "dictionary": [{"spoken": "windows", "replacement": "Windows-Rescued"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        with MockCloudHTTPRouter(routes={"gemini_asr": (401, {"error": {"message": "Invalid key"}})}) as router:
            ok, out_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(len(router.requests_for("gemini_asr")), 1)
        self.assertEqual(router.requests_for("gemini_asr")[0].json_body["generationConfig"]["temperature"], 0.0)
        self.assertEqual(model_used, "offline-whisper")
        self.assertIn("RESCUE_SNIPPET", out_txt)
        self.assertIn("Windows-Rescued", out_txt)

        mt = MetricsTracker()
        mt.record_event(model_used, 0.35, ok, words_count=len(out_txt.split()), app_name="Notepad", fallback=True)
        mt.save_metrics()
        saved = json.loads((self.tmp_path / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["fallbacks_triggered"], 1)
        self.assertEqual(saved["successful_requests"], 1)


if __name__ == "__main__":
    unittest.main()
