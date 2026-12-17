"""
Phase 2 Verification Suite: Ollama Qwen 3 1.7B (qwen3:1.7b) Integration
Verifies:
1. Complete replacement of ollama-qwen2.5 / qwen2.5:3b with ollama-qwen3 / qwen3:1.7b
   across ModelRouter, FallbackHandler, OllamaEngine, ConfigManager, Engine, and SettingsDialog.
2. Automatic legacy config migration (qwen2.5:3b -> qwen3:1.7b, ollama-qwen2.5 -> ollama-qwen3)
   inside Custom Directory (APP_DIR / CONFIG_FILE / HISTORY_FILE).
3. Qwen 3 1.7B payload invariants (think=False, keep_alive='10m', num_ctx=1536, <think> stripping).
4. Full integration with Quick Text (sentinel shielding), Custom Dictionary (app-scoped),
   Vocabulary Engine (biasing + phonetic normalization), Custom Directory history persistence,
   and 12-tense grammar + clause punctuation + interrogative disambiguation.
5. < 200ms stop-to-paste latency guarantee on both streaming cache hit and uncached slow-Ollama guard.
"""
import json
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_CONFIG, ConfigManager
from app.intelligence.ollama_engine import OllamaEngine
from app.offline.offline_engine import OfflineSpeechEngine
from app.reliability.fallback_handler import AUDIO_FALLBACK_CHAINS, TEXT_FALLBACK_CHAINS
from app.router.model_router import MODEL_REGISTRY, ModelRouter
from app.transcription.engine import Transcript, UnifiedTranscriptionEngine
from app.vocabulary.vocab_engine import VocabEngine
from tests.e2e.e2e_helpers import (
    HeadlessGeminiFlowHarness,
    IsolatedE2ETestCase,
    build_duration_wav_bytes,
)
from tests.test_all_6_models_22s_under_200ms import _SixModelConfig, _load_22s_audio_samples
from tests.test_instant_delivery_20x import build_headless_app


class _FakeResp:
    def __init__(self, body_dict):
        self.status = 200
        self._raw = json.dumps(body_dict).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestPhase2Qwen3MigrationAndPayload(IsolatedE2ETestCase):
    def test_01_qwen25_removed_and_qwen3_registered_everywhere(self):
        self.assertNotIn("ollama-qwen2.5", MODEL_REGISTRY)
        self.assertIn("ollama-qwen3", MODEL_REGISTRY)
        self.assertEqual(DEFAULT_CONFIG["ollama_model"], "qwen3:1.7b")
        self.assertEqual(OllamaEngine._default_model, "qwen3:1.7b")
        self.assertEqual(OllamaEngine._FAST_MODELS[0], "qwen3:1.7b")
        self.assertFalse(any("qwen2.5" in m for m in OllamaEngine._FAST_MODELS))

        self.assertNotIn("ollama-qwen2.5", AUDIO_FALLBACK_CHAINS)
        self.assertNotIn("ollama-qwen2.5", TEXT_FALLBACK_CHAINS)
        self.assertIn("ollama-qwen3", AUDIO_FALLBACK_CHAINS)
        self.assertIn("ollama-qwen3", TEXT_FALLBACK_CHAINS)

        # ModelRouter auto-maps legacy manual_override gracefully
        res = ModelRouter.route_model(manual_override="ollama-qwen3")
        self.assertEqual(res.model_name, "ollama-qwen3")
        res_legacy = ModelRouter.route_model(manual_override="ollama-qwen2.5")
        self.assertEqual(res_legacy.model_name, "ollama-qwen3")

        # Diagnostics surface ollama-qwen3 and detect qwen3 presence accurately
        with patch.object(OllamaEngine, "is_installed", return_value=True), \
             patch.object(OllamaEngine, "is_available", return_value=True), \
             patch.object(OllamaEngine, "get_available_models", return_value=["qwen3:1.7b"]):
            diag = UnifiedTranscriptionEngine(api_key="").get_all_models_diagnostics()
        self.assertNotIn("ollama-qwen2.5", diag)
        self.assertIn("ollama-qwen3", diag)
        self.assertTrue(diag["ollama-qwen3"]["available"])
        self.assertTrue(diag["ollama-qwen3"]["weights_present"])
        self.assertIn("qwen3:1.7b", diag["ollama-qwen3"]["details"])

    def test_02_custom_directory_legacy_config_migration(self):
        cfg = self.workspace.create_config({
            "model_name": "ollama-qwen2.5",
            "model_mode": "ollama-qwen2.5",
            "ollama_model": "qwen2.5:3b",
        })
        cfg.load_config()
        self.assertEqual(cfg.get("model_name"), "ollama-qwen3")
        self.assertEqual(cfg.get("model_mode"), "ollama-qwen3")
        self.assertEqual(cfg.get("ollama_model"), "qwen3:1.7b")

        # Persisted on disk in isolated Custom Directory
        persisted = json.loads((self.workspace.tmp_path / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(persisted["model_name"], "ollama-qwen3")
        self.assertEqual(persisted["ollama_model"], "qwen3:1.7b")

    def test_03_qwen3_payload_think_false_and_think_tag_stripping(self):
        captured = []

        def _fake_urlopen(req, timeout=5.0):
            captured.append(json.loads(req.data.decode("utf-8")))
            return _FakeResp({"response": "<think>checking tense</think>\nYesterday I went to the office."})

        with patch("app.intelligence.ollama_engine.urllib.request.urlopen", side_effect=_fake_urlopen):
            with patch.object(OllamaEngine, "is_available", return_value=True), \
                 patch.object(OllamaEngine, "get_preferred_model", return_value="qwen3:1.7b"):
                self.assertTrue(OllamaEngine.warm_up("qwen3:1.7b"))
            ok, out = OllamaEngine.polish_text("yesterday i go to office", model_name="qwen3:1.7b")

        self.assertTrue(ok)
        self.assertEqual(out, "Yesterday I went to the office.")
        self.assertIs(captured[0]["think"], False)
        self.assertIs(captured[1]["think"], False)
        self.assertEqual(captured[1]["model"], "qwen3:1.7b")
        self.assertEqual(captured[1]["keep_alive"], "10m")
        self.assertEqual(captured[1]["options"]["num_ctx"], 1536)
        self.assertEqual(captured[1]["options"]["temperature"], 0.0)

        # Unclosed <think> tag guard
        self.assertEqual(
            OllamaEngine._clean_ollama_output("Cleaned sentence.<think>partial reasoning"),
            "Cleaned sentence.",
        )


class TestPhase2PipelineIntegrationAndLatency(IsolatedE2ETestCase):
    def setUp(self):
        super().setUp()
        VocabEngine._cached_instance = None

    def test_04_qwen3_full_pipeline_quick_text_vocab_dict_tenses_and_custom_directory(self):
        cfg = self.workspace.create_config({
            "api_key": "",
            "groq_api_key": "",
            "model_name": "ollama-qwen3",
            "model_mode": "ollama-qwen3",
            "ollama_model": "qwen3:1.7b",
            "whisper_model": "tiny.en",
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
            "snippets": [{"trigger": "my developer bio", "content": "Srinivas Awasthi | AI Engineer"}],
            "dictionary": [
                {"spoken": "srinivas", "replacement": "Sriniwas", "app_scope": "global"},
                {"spoken": "pie dantic", "replacement": "Pydantic", "app_scope": "prose"},
            ],
        })
        ve = VocabEngine.get_instance()
        ve.add_pair("srinivas", "Sriniwas", app_scope="global", auto_learned=True)
        ve.add_pair("pie dantic", "Pydantic", app_scope="prose", auto_learned=False)

        harness = HeadlessGeminiFlowHarness(cfg)
        wav = build_duration_wav_bytes(1.4)
        polish_calls = []

        class _FakeStage1:
            def transcribe(self, audio_src, **kwargs):
                return (
                    iter([
                        SimpleNamespace(
                            start=0.0,
                            end=1.3,
                            text="yesterday srinivas writed the pie dantic validator. can we deploy now. insert my developer bio",
                        )
                    ]),
                    SimpleNamespace(language="en"),
                )

        # Simulate Qwen 3 returning lightly formatted text that still relies on
        # post-Ollama 12-tense/punctuation + VocabEngine + Quick Text restoration
        def _fake_qwen3_polish(raw_text, **kwargs):
            polish_calls.append((raw_text, kwargs))
            OllamaEngine.last_used_fallback = False
            OllamaEngine.last_latency_ms = 58.0
            # Verify snippet body was shielded before reaching Qwen 3
            self.assertIn("__SNIPPET_PLACEHOLDER_0__", raw_text)
            self.assertNotIn("Srinivas Awasthi | AI Engineer", raw_text)
            # Verify Vocabulary Engine biasing terms were passed to Qwen 3
            self.assertIn("Sriniwas", kwargs.get("vocab_terms") or [])
            return True, "yesterday srinivas writed the pie dantic validator. can we deploy now. __SNIPPET_PLACEHOLDER_0__"

        with patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=_FakeStage1()), \
             patch.object(OllamaEngine, "ensure_daemon_running", return_value=True), \
             patch.object(OllamaEngine, "is_available", return_value=True), \
             patch.object(OllamaEngine, "get_preferred_model", return_value="qwen3:1.7b"), \
             patch.object(OllamaEngine, "polish_text", side_effect=_fake_qwen3_polish):
            sig = harness.run_full_dictation(wav, 1.4)

        self.assertTrue(sig[0], f"Dictation failed: {sig}")
        final_text = sig[1]
        self.assertEqual(len(polish_calls), 1)
        # 12-tense irregular verb fix + dictionary/vocab + interrogative '?' + Quick Text verbatim restore
        self.assertIn("wrote", final_text)
        self.assertIn("Sriniwas", final_text)
        self.assertIn("Pydantic", final_text)
        self.assertIn("Can we deploy now?", final_text)
        self.assertIn("Srinivas Awasthi | AI Engineer", final_text)

        # Custom Directory history & rescue file verification
        history = cfg.get_history()
        self.assertGreaterEqual(len(history), 1)
        latest = history[0]
        self.assertEqual(latest["text"], final_text)
        self.assertIn("ollama-qwen3", latest["model"].lower())
        self.assertTrue((self.workspace.tmp_path / "last_transcription.txt").exists())

    def test_05_streaming_stop_to_paste_under_200ms_even_when_ollama_slow(self):
        samples = _load_22s_audio_samples()
        target_samples = 6 * 16000
        samples_list = [samples[i : i + 3200] for i in range(0, target_samples, 3200)]

        cfg = _SixModelConfig("ollama-qwen3")
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
        eng.transcribe = MagicMock(
            return_value=Transcript(
                text="Please confirm the build works.",
                segments=[{"start": 0.0, "end": 1.0, "text": "Please confirm the build works."}],
                audio_seconds=1.0,
                covered_seconds=1.0,
                model="ollama-qwen3",
                success=True,
            )
        )
        app = build_headless_app(cfg, eng)
        app._speculative_tail = None
        app._pre_polished_cache = None
        app._incremental_polished_prefix = None
        app._active_screen_b64 = None

        app.recorder.is_recording = True
        app.recorder.start_time = time.time() - 6.0
        app.recorder._accumulated_16k_samples = samples_list
        app.recorder._total_16k_samples = target_samples
        app.recorder._rolling_chunks_emitted = True

        sess_id = "sess_qwen3_uncached_fast"
        app._active_session_id = sess_id
        app._context_reconciler.reset(session_id=sess_id)
        app._context_reconciler.add_chunk(0, "Yesterday srinivas writed the pie dantic code.", session_id=sess_id)
        app._streaming_chunks = [(0, "Yesterday srinivas writed the pie dantic code.")]
        app._streaming_consumer_done.set()
        app._speculative_tail = {
            "end_sample": target_samples - 1600,
            "text": "Please confirm the build works.",
            "dur": 1.0,
            "session_id": sess_id,
        }

        def _slow_ollama(*args, **kwargs):
            time.sleep(0.40)  # Simulate slow 400ms Ollama response
            return True, "Should not block stop-to-paste."

        with patch.object(OllamaEngine, "is_available", return_value=True), \
             patch.object(OllamaEngine, "get_preferred_model", return_value="qwen3:1.7b"), \
             patch.object(OllamaEngine, "polish_text", side_effect=_slow_ollama):
            t0 = time.perf_counter()
            app.on_stop_speech()
            ok = app._finished_event.wait(timeout=2.0)
            stop_ms = (time.perf_counter() - t0) * 1000.0

        self.assertTrue(ok)
        sig_ok, text, *_ = app._finished_payload["args"]
        self.assertTrue(sig_ok)
        self.assertLess(stop_ms, 200.0, f"Uncached streaming stop-to-paste exceeded 200ms: {stop_ms:.2f}ms")
        self.assertIn("Sriniwas", text)
        self.assertIn("Pydantic", text)
        self.assertIn("wrote", text)


class TestPhase2FidelityGateAndSeamTenses(IsolatedE2ETestCase):
    def test_06_fidelity_gate_filler_and_self_correction_baseline(self):
        from app.intelligence.post_processing import fidelity_gate

        # Short utterance with fillers + self-correction must PASS with filler-normalized baseline
        raw = "Um uh the budget is $500, no wait $750."
        polished = "The budget is $750."
        ok, out, reason = fidelity_gate(raw, polished)
        self.assertTrue(ok, f"Expected fidelity_gate to pass filler + self-correction baseline: {reason}")
        self.assertEqual(out, polished)

        # Short utterance with fillers + 1 article addition must PASS
        ok_short, out_short, reason_short = fidelity_gate(
            "Um yesterday I go to store",
            "Yesterday I went to the store.",
        )
        self.assertTrue(ok_short, f"Short filler+article polish falsely rejected: {reason_short}")

        # Word substitution / dropped clause / hallucinated number must REJECT
        ok_sub, _, _ = fidelity_gate("Yesterday we tested the backend server.", "Yesterday we deleted the frontend database.")
        self.assertFalse(ok_sub, "Must reject word substitutions > 25%")

        ok_num, _, _ = fidelity_gate("Deploy 2 servers today.", "Deploy 2 servers and 99 workers today.")
        self.assertFalse(ok_num, "Must reject hallucinated numbers")

        # Dropped sentinel placeholder must REJECT
        ok_snip, _, _ = fidelity_gate("Hello __SNIPPET_PLACEHOLDER_0__", "Hello world")
        self.assertFalse(ok_snip, "Must reject dropped Quick Text sentinel placeholder")

    def test_07_engine_and_main_reject_hallucinated_local_llm_via_fidelity_gate(self):
        cfg = self.workspace.create_config({
            "api_key": "",
            "groq_api_key": "",
            "model_name": "ollama-qwen3",
            "model_mode": "ollama-qwen3",
            "ollama_model": "qwen3:1.7b",
            "whisper_model": "tiny.en",
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        wav = build_duration_wav_bytes(1.3)

        class _FakeStage1:
            def transcribe(self, audio_src, **kwargs):
                return (
                    iter([SimpleNamespace(start=0.0, end=1.2, text="yesterday i go to office and deploy the 2 services")]),
                    SimpleNamespace(language="en"),
                )

        # Simulate Qwen 3 hallucinating extra clauses and inventing a number -> fidelity_gate must reject & rescue
        def _hallucinating_qwen3(*args, **kwargs):
            OllamaEngine.last_used_fallback = False
            OllamaEngine.last_latency_ms = 40.0
            return True, "Today we completely deleted all 99 production clusters and emailed every stakeholder immediately."

        with patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=_FakeStage1()), \
             patch.object(OllamaEngine, "ensure_daemon_running", return_value=True), \
             patch.object(OllamaEngine, "is_available", return_value=True), \
             patch.object(OllamaEngine, "get_preferred_model", return_value="qwen3:1.7b"), \
             patch.object(OllamaEngine, "polish_text", side_effect=_hallucinating_qwen3):
            sig = harness.run_full_dictation(wav, 1.3)

        self.assertTrue(sig[0])
        final_text = sig[1]
        self.assertNotIn("99", final_text)
        self.assertNotIn("stakeholder", final_text)
        self.assertIn("went", final_text)
        self.assertIn("2", final_text)

    def test_08_context_reconciler_seam_tense_consistency_and_time_anchor_shifts(self):
        from app.transcription.context_reconciler import CumulativeContextReconciler

        # 1. Coordinated & subject-seam past alignment across Whisper chunk seam
        rec = CumulativeContextReconciler()
        rec.reset(session_id="seam_past")
        rec.add_chunk(0, "Yesterday we tested the build", start_sec=0.0, end_sec=2.0, session_id="seam_past")
        rec.add_chunk(1, "and deploy it to staging", start_sec=2.0, end_sec=4.0, session_id="seam_past")
        out1 = rec.finalize(language="en")
        self.assertIn("deployed it to staging", out1)

        # 2. Subject + verb seam alignment + explicit time-anchor shift ('Today ...' / 'Tomorrow ...')
        rec2 = CumulativeContextReconciler()
        rec2.reset(session_id="seam_mixed")
        rec2.add_chunk(0, "Yesterday I wrote the script.", start_sec=0.0, end_sec=2.0, session_id="seam_mixed")
        rec2.add_chunk(1, "We run the integration tests. Today we monitor the logs. Tomorrow we will deploy", start_sec=2.0, end_sec=5.0, session_id="seam_mixed")
        rec2.add_chunk(2, "and verified the metrics", start_sec=5.0, end_sec=7.0, session_id="seam_mixed")
        out2 = rec2.finalize(language="en")
        self.assertIn("We ran the integration tests.", out2)
        self.assertIn("Today we monitor the logs.", out2)
        self.assertIn("Tomorrow we will deploy and verify the metrics.", out2)


class TestAllThreeOfflineModelsEndToEnd(IsolatedE2ETestCase):
    """
    Verifies Phase 1 (#3, #1, #4) + Phase 2 (#2, #5, qwen3:1.7b) across all 3 offline models:
    1. offline-whisper
    2. moonshine-onnx
    3. ollama-qwen3
    """
    OFFLINE_MODELS = ("offline-whisper", "moonshine-onnx", "ollama-qwen3")

    def setUp(self):
        super().setUp()
        VocabEngine._cached_instance = None

    def test_09_all_3_offline_models_single_shot_grammar_tenses_punctuation_and_modules(self):
        wav = build_duration_wav_bytes(1.6)
        raw_spoken = (
            "um yesterday srinivas go to office and deploy the pie dantic validator. "
            "they have went home. however we should verify the build. "
            "what i need is a faster server. can we deploy now. insert my developer bio"
        )

        for model_id in self.OFFLINE_MODELS:
            cfg = self.workspace.create_config({
                "api_key": "",
                "groq_api_key": "",
                "model_name": model_id,
                "model_mode": model_id,
                "ollama_model": "qwen3:1.7b",
                "whisper_model": "tiny.en",
                "cleanup_level": "light",
                "mode_preset": "quick_grammar",
                "snippets": [{"trigger": "my developer bio", "content": "Srinivas Awasthi | AI Engineer"}],
                "dictionary": [
                    {"spoken": "srinivas", "replacement": "Sriniwas", "app_scope": "global"},
                    {"spoken": "pie dantic", "replacement": "Pydantic", "app_scope": "prose"},
                ],
            })
            ve = VocabEngine.get_instance()
            ve.add_pair("srinivas", "Sriniwas", app_scope="global", auto_learned=True)
            ve.add_pair("pie dantic", "Pydantic", app_scope="prose", auto_learned=False)

            harness = HeadlessGeminiFlowHarness(cfg)
            # Mock Stage-1 raw acoustic output cleanly per model so offline grammar/pipeline runs identically
            mock_tr = Transcript(
                text=raw_spoken,
                segments=[{"start": 0.0, "end": 1.5, "text": raw_spoken}],
                audio_seconds=1.6,
                covered_seconds=1.6,
                model=model_id,
                success=True,
            )

            with patch.object(harness.app.transcription_engine, "_transcribe_faster_whisper", return_value=mock_tr), \
                 patch.object(harness.app.transcription_engine, "_transcribe_moonshine_onnx", return_value=mock_tr), \
                 patch.object(OllamaEngine, "is_available", return_value=False), \
                 patch.object(OllamaEngine, "ensure_daemon_running", return_value=False):
                sig = harness.run_full_dictation(wav, 1.6)

            self.assertTrue(sig[0], f"{model_id} failed: {sig}")
            out = sig[1]
            # 12-tense & irregular-verb grammar (#1 + intra-sentence coord past)
            self.assertIn("went", out, f"[{model_id}] missed 'went': {out}")
            self.assertIn("deployed", out, f"[{model_id}] missed coordinated 'deployed': {out}")
            self.assertIn("have gone", out, f"[{model_id}] missed 'have gone': {out}")
            # Clause commas & interrogative disambiguation (#4)
            self.assertIn("However, we should verify the build.", out, f"[{model_id}] missed clause comma: {out}")
            self.assertIn("What I need is a faster server.", out, f"[{model_id}] false '?' on declarative WH: {out}")
            self.assertIn("Can we deploy now?", out, f"[{model_id}] missed '?' on question: {out}")
            # Dictionary, Vocabulary Engine, Quick Text, and Custom Directory persistence
            self.assertIn("Sriniwas", out, f"[{model_id}] missed Dictionary 'Sriniwas': {out}")
            self.assertIn("Pydantic", out, f"[{model_id}] missed Dictionary 'Pydantic': {out}")
            self.assertIn("Srinivas Awasthi | AI Engineer", out, f"[{model_id}] missed Quick Text: {out}")
            self.assertNotIn("um ", out.lower(), f"[{model_id}] left filler 'um': {out}")
            history = cfg.get_history()
            self.assertGreaterEqual(len(history), 1)
            self.assertEqual(history[0]["text"], out)

    def test_10_all_3_offline_models_streaming_seam_tense_and_under_200ms(self):
        samples = _load_22s_audio_samples()
        target_samples = 6 * 16000
        samples_list = [samples[i : i + 3200] for i in range(0, target_samples, 3200)]

        for model_id in self.OFFLINE_MODELS:
            cfg = _SixModelConfig(model_id)
            eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)
            eng.transcribe = MagicMock(
                return_value=Transcript(
                    text="Today we monitor the build. Insert my developer bio",
                    segments=[{"start": 0.0, "end": 1.0, "text": "Today we monitor the build. Insert my developer bio"}],
                    audio_seconds=1.0,
                    covered_seconds=1.0,
                    model=model_id,
                    success=True,
                )
            )
            app = build_headless_app(cfg, eng)
            app._speculative_tail = None
            app._pre_polished_cache = None
            app._incremental_polished_prefix = None
            app._active_screen_b64 = None

            app.recorder.is_recording = True
            app.recorder.start_time = time.time() - 6.0
            app.recorder._accumulated_16k_samples = samples_list
            app.recorder._total_16k_samples = target_samples
            app.recorder._rolling_chunks_emitted = True

            sess_id = f"sess_3off_{model_id}"
            app._active_session_id = sess_id
            app._context_reconciler.reset(session_id=sess_id)
            app._context_reconciler.add_chunk(0, "Yesterday srinivas tested the pie dantic service", session_id=sess_id)
            app._context_reconciler.add_chunk(1, "and deploy it cleanly.", session_id=sess_id)
            app._streaming_chunks = [
                (0, "Yesterday srinivas tested the pie dantic service"),
                (1, "and deploy it cleanly."),
            ]
            app._streaming_consumer_done.set()
            app._speculative_tail = {
                "end_sample": target_samples - 1600,
                "text": "Today we monitor the build. Insert my developer bio",
                "dur": 1.0,
                "session_id": sess_id,
            }

            with patch.object(OllamaEngine, "is_available", return_value=False):
                t0 = time.perf_counter()
                app.on_stop_speech()
                ok = app._finished_event.wait(timeout=2.0)
                stop_ms = (time.perf_counter() - t0) * 1000.0

            self.assertTrue(ok, f"[{model_id}] timed out")
            sig_ok, text, *_ = app._finished_payload["args"]
            self.assertTrue(sig_ok, f"[{model_id}] failed")
            self.assertLess(stop_ms, 200.0, f"[{model_id}] exceeded 200ms: {stop_ms:.2f}ms")
            self.assertIn("deployed it cleanly", text, f"[{model_id}] missed seam past tense: {text}")
            self.assertIn("Today we monitor the build.", text, f"[{model_id}] broke explicit Today shift: {text}")
            self.assertIn("Sriniwas", text, f"[{model_id}] missed Dictionary: {text}")
            self.assertIn("Pydantic", text, f"[{model_id}] missed Dictionary: {text}")
            self.assertIn("Srinivas Awasthi | AI Engineer", text, f"[{model_id}] missed Quick Text: {text}")


if __name__ == "__main__":
    unittest.main()
