"""
Verification tests for all 4 offline acceleration & accuracy options:
- Option #1: RTX 2050 CUDA int8_float16 + portable CPU fallback
- Option #2: Non-greedy beam_size=5 on short/auto/final offline utterances & chunk sizing
- Option #3: OllamaEngine 22-anchor prompt parity, context/vocab biasing, num_ctx=1536, keep_alive=10m
- Option #4: End-to-end Quick Text sentinel shielding, VocabEngine phonetic + Custom Dictionary & Auto-Learner sync
"""
import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.e2e.e2e_helpers  # noqa: F401
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    HeadlessGeminiFlowHarness,
    build_duration_wav_bytes,
)
from app.offline.offline_engine import OfflineSpeechEngine
from app.transcription.engine import UnifiedTranscriptionEngine
from app.intelligence.ollama_engine import OllamaEngine, OLLAMA_SYSTEM_PROMPT
from app.vocabulary.vocab_engine import VocabEngine


class TestCudaAndOfflineDecoding(IsolatedE2ETestCase):
    def setUp(self):
        super().setUp()
        VocabEngine._cached_instance = None

    def test_cuda_discovery_and_cpu_fallback_portability(self):
        if OfflineSpeechEngine.is_cuda_available():
            m = OfflineSpeechEngine.get_whisper_model("small.en")
            self.assertIsNotNone(m)
            self.assertTrue(OfflineSpeechEngine.is_cuda_active("small.en"))

            cfg = self.workspace.create_config({"whisper_model": "small.en"})
            diag = UnifiedTranscriptionEngine(config_manager=cfg).get_all_models_diagnostics()
            self.assertIn("CUDA GPU", diag["offline-whisper"]["details"])

        orig_models = dict(OfflineSpeechEngine._whisper_models)
        orig_devs = dict(OfflineSpeechEngine._model_devices)
        try:
            OfflineSpeechEngine._whisper_models.pop("tiny.en", None)
            OfflineSpeechEngine._model_devices.pop("tiny.en", None)
            with patch("ctranslate2.get_cuda_device_count", return_value=0):
                m_cpu = OfflineSpeechEngine.get_whisper_model("tiny.en")
                self.assertIsNotNone(m_cpu)
                self.assertFalse(OfflineSpeechEngine.is_cuda_active("tiny.en"))
        finally:
            OfflineSpeechEngine._whisper_models.update(orig_models)
            OfflineSpeechEngine._model_devices.update(orig_devs)

    def test_short_auto_and_final_use_beam3_while_streaming_keeps_beam1(self):
        captured = []

        class _FakeWhisper:
            def transcribe(self, audio_src, **kwargs):
                captured.append(kwargs)
                return iter([SimpleNamespace(start=0.0, end=1.0, text="Context-Aware Cleanup Routing.")]), SimpleNamespace(language="en")

        cfg = self.workspace.create_config({"whisper_model": "small.en"})
        eng = UnifiedTranscriptionEngine(config_manager=cfg)
        wav_short = build_duration_wav_bytes(2.0)

        with patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=_FakeWhisper()):
            eng.transcribe(wav_short, model_name="offline-whisper", decode_mode="streaming")
            eng.transcribe(wav_short, model_name="offline-whisper", decode_mode="auto")
            eng.transcribe(wav_short, model_name="offline-whisper", decode_mode="final")

        self.assertEqual(len(captured), 3)
        self.assertEqual(captured[0]["beam_size"], 1)
        self.assertTrue(captured[0]["without_timestamps"])
        self.assertFalse(captured[0]["vad_filter"])
        self.assertEqual(captured[1]["beam_size"], 5)
        self.assertFalse(captured[1]["without_timestamps"])
        self.assertTrue(captured[1]["vad_filter"])
        self.assertEqual(captured[2]["beam_size"], 5)
        self.assertFalse(captured[2]["without_timestamps"])
        self.assertTrue(captured[2]["vad_filter"])

    def test_ollama_engine_22_anchors_context_vocab_and_shield_guard(self):
        self.assertIn("22 FEW-SHOT GOLDEN ANCHOR DEMONSTRATIONS", OLLAMA_SYSTEM_PROMPT)
        self.assertIn("__SNIPPET_PLACEHOLDER_<idx>__", OLLAMA_SYSTEM_PROMPT)
        self.assertIn("Yesterday I went to the office and saw him.", OLLAMA_SYSTEM_PROMPT)

        captured_payloads = []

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

        def _fake_urlopen(req, timeout=2.0):
            payload = json.loads(req.data.decode("utf-8"))
            captured_payloads.append(payload)
            if len(captured_payloads) == 1:
                return _FakeResp({"response": "Yesterday Sriniwas went home. __SNIPPET_PLACEHOLDER_0__"})
            # Second call simulates an LLM accidentally dropping a shielded placeholder token
            return _FakeResp({"response": "Corrupted response without placeholder"})

        with patch("app.intelligence.ollama_engine.urllib.request.urlopen", side_effect=_fake_urlopen):
            ok1, out1 = OllamaEngine.polish_text(
                "yesterday sriniwas go home. __SNIPPET_PLACEHOLDER_0__",
                model_name="qwen3:1.7b",
                app_context={"app_name": "VS Code"},
                writing_style="code",
                is_code_context=True,
                vocab_terms=["Sriniwas", "userId"],
            )
            self.assertTrue(ok1)
            self.assertIn("__SNIPPET_PLACEHOLDER_0__", out1)
            self.assertEqual(captured_payloads[0]["options"]["num_ctx"], 1536)
            self.assertEqual(captured_payloads[0]["options"]["num_predict"], 512)
            self.assertEqual(captured_payloads[0]["keep_alive"], "10m")
            self.assertIn("Preferred Spellings / Domain Terms: Sriniwas, userId", captured_payloads[0]["prompt"])
            self.assertIn("Software Developer / Code editor", captured_payloads[0]["prompt"])

            # Guard: if Ollama drops __SNIPPET_PLACEHOLDER_0__, fallback retains placeholder verbatim
            ok2, out2 = OllamaEngine.polish_text(
                "yesterday i go home. __SNIPPET_PLACEHOLDER_0__",
                model_name="qwen3:1.7b",
            )
            self.assertTrue(ok2)
            self.assertIn("__SNIPPET_PLACEHOLDER_0__", out2)

    def test_all_4_options_offline_pipeline_quicktext_vocab_scoping(self):
        cfg = self.workspace.create_config({
            "api_key": "",
            "groq_api_key": "",
            "model_name": "offline-whisper",
            "model_mode": "offline-whisper",
            "whisper_model": "small.en",
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
            "snippets": [{"trigger": "my developer bio", "content": "Srinivas Awasthi | AI Engineer"}],
            "dictionary": [],
        })
        cfg.add_dictionary_pair("srinivas", "Sriniwas", app_scope="global", auto_learned=True)
        cfg.add_dictionary_pair("user id", "userId", app_scope="code", auto_learned=True)
        ve = VocabEngine.get_instance()
        ve.add_pair("srinivas", "Sriniwas", app_scope="global", auto_learned=True)
        ve.add_pair("user id", "userId", app_scope="code", auto_learned=True)

        harness = HeadlessGeminiFlowHarness(cfg)
        wav = build_duration_wav_bytes(1.5)
        ol_calls = []

        class _FakeStage1:
            def transcribe(self, audio_src, **kwargs):
                # Emulate phonetic drift 'shrinivas' + unformatted code + quick text trigger
                return iter([SimpleNamespace(
                    start=0.0,
                    end=1.4,
                    text="yesterday shrinivas send the user id and insert my developer bio",
                )]), SimpleNamespace(language="en")

        def _fake_ol_polish(raw_txt, **kwargs):
            ol_calls.append((raw_txt, kwargs))
            # Ollama preserves __SNIPPET_PLACEHOLDER_0__ and fixes tense while leaving phonetic/scoped terms intact
            return True, raw_txt.replace("yesterday shrinivas send", "Yesterday shrinivas sent")

        from app.intelligence.app_intelligence import AppContext
        code_ctx = AppContext("Visual Studio Code", "code", "offline-whisper", "Code.", "Code.")

        with patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=_FakeStage1()), \
             patch("app.intelligence.app_intelligence.AppIntelligenceManager.get_active_app_context", return_value=code_ctx), \
             patch.object(harness.app.text_injector, "get_target_app_name", return_value="Visual Studio Code"), \
             patch.object(harness.app.text_injector, "get_foreground_context", return_value={"app_name": "Visual Studio Code", "category": "code"}), \
             patch("app.intelligence.ollama_engine.OllamaEngine.is_available", return_value=True), \
             patch("app.intelligence.ollama_engine.OllamaEngine.polish_text", side_effect=_fake_ol_polish):
            sig = harness.run_full_dictation(wav, 1.5)

        self.assertTrue(sig[0], f"Dictation failed: {sig}")
        final_out = sig[1]
        # Verify Quick Text shielding happened BEFORE Ollama saw the text
        self.assertTrue(ol_calls)
        self.assertIn("__SNIPPET_PLACEHOLDER_0__", ol_calls[0][0])
        self.assertIn("Sriniwas", ol_calls[0][1].get("vocab_terms", []))
        # Verify all 4 options harmonized in final pasted output
        self.assertIn("Sriniwas", final_out)
        self.assertIn("userId", final_out)
        self.assertIn("Srinivas Awasthi | AI Engineer", final_out)


if __name__ == "__main__":
    unittest.main()
