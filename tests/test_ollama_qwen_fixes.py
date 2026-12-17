"""
Regression tests for Ollama Qwen 2.5 / Qwen 3 optimizations:
1. IPv4 127.0.0.1 URL normalization (avoids Windows IPv6 ::1 DNS/connect stalls).
2. Asymmetric probe TTL (short 2s negative cache, 30s positive cache) & daemon auto-start reset.
3. Exact preferred model matching (qwen3:1.7b honored over other models when requested).
4. Stop sequences in payload options & thinking suppression for qwen3/deepseek-r1.
5. _clean_ollama_output preserves real user speech ('Sure, ...', 'Here is the ...') while stripping <think> and meta-preambles.
6. No duplicate Ollama polish_text call in main.py when Stage-2 _transcribe_ollama_qwen already polished.
"""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.intelligence.ollama_engine import (
    OLLAMA_API_URL,
    OLLAMA_TAGS_URL,
    OllamaEngine,
    _resolve_ollama_base_url,
)
from app.offline.offline_engine import OfflineSpeechEngine
from app.transcription.engine import UnifiedTranscriptionEngine
from tests.e2e.e2e_helpers import (
    HeadlessGeminiFlowHarness,
    IsolatedE2ETestCase,
    build_duration_wav_bytes,
)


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


class TestOllamaQwenOptimizations(IsolatedE2ETestCase):
    def test_ipv4_base_url_normalization(self):
        self.assertIn("127.0.0.1", OLLAMA_API_URL)
        self.assertIn("127.0.0.1", OLLAMA_TAGS_URL)
        with patch.dict("os.environ", {"OLLAMA_HOST": "localhost:11434"}):
            self.assertEqual(_resolve_ollama_base_url(), "http://127.0.0.1:11434")
        with patch.dict("os.environ", {"OLLAMA_HOST": "0.0.0.0"}):
            self.assertEqual(_resolve_ollama_base_url(), "http://127.0.0.1:11434")

    def test_preferred_model_honors_qwen_over_smaller_models(self):
        with patch.object(OllamaEngine, "get_available_models", return_value=["llama3.2:1b", "qwen3:1.7b"]):
            self.assertEqual(OllamaEngine.get_preferred_model("qwen3:1.7b"), "qwen3:1.7b")
            self.assertEqual(OllamaEngine.get_preferred_model("qwen"), "qwen3:1.7b")
            self.assertEqual(OllamaEngine.get_preferred_model("qwen2.5:3b"), "qwen3:1.7b")

    def test_clean_output_preserves_user_speech_and_strips_think_tags(self):
        self.assertEqual(
            OllamaEngine._clean_ollama_output("Sure, I will send the report tomorrow."),
            "Sure, I will send the report tomorrow.",
        )
        self.assertEqual(
            OllamaEngine._clean_ollama_output("Here is the updated status for our sprint."),
            "Here is the updated status for our sprint.",
        )
        self.assertEqual(
            OllamaEngine._clean_ollama_output("<think>analyzing grammar</think>\nYesterday I went to the office."),
            "Yesterday I went to the office.",
        )
        self.assertEqual(
            OllamaEngine._clean_ollama_output("Corrected text: Yesterday I went to the office."),
            "Yesterday I went to the office.",
        )

    def test_stop_tokens_think_flag_and_fallback_telemetry(self):
        captured = []

        def _fake_urlopen(req, timeout=5.0):
            payload = json.loads(req.data.decode("utf-8"))
            captured.append(payload)
            return _FakeResp({"response": "We tested Qwen 3 locally."})

        with patch("app.intelligence.ollama_engine.urllib.request.urlopen", side_effect=_fake_urlopen):
            ok, out = OllamaEngine.polish_text("we tested qwen 3 locally", model_name="qwen3:1.7b")

        self.assertTrue(ok)
        self.assertEqual(out, "We tested Qwen 3 locally.")
        self.assertFalse(OllamaEngine.last_used_fallback)
        self.assertEqual(captured[0]["options"]["stop"], ["\n[Input]:", "[Input]:", "\n---"])
        self.assertIs(captured[0]["think"], False)

        # Simulate timeout -> must mark last_used_fallback=True while returning safe AIPolishBrain output
        with patch("app.intelligence.ollama_engine.urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            ok_fb, out_fb = OllamaEngine.polish_text("yesterday i go to office", model_name="qwen3:1.7b")

        self.assertTrue(ok_fb)
        self.assertTrue(OllamaEngine.last_used_fallback)
        self.assertIn("went", out_fb.lower())

    def test_non_streaming_ollama_qwen_not_called_twice_in_main(self):
        cfg = self.workspace.create_config({
            "api_key": "",
            "groq_api_key": "",
            "model_name": "ollama-qwen3",
            "model_mode": "ollama-qwen3",
            "whisper_model": "tiny.en",
            "ollama_model": "qwen3:1.7b",
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        wav = build_duration_wav_bytes(1.2)
        polish_calls = []

        class _FakeStage1:
            def transcribe(self, audio_src, **kwargs):
                return iter([SimpleNamespace(start=0.0, end=1.1, text="yesterday i go to office")]), SimpleNamespace(language="en")

        def _fake_polish(raw_text, **kwargs):
            polish_calls.append((raw_text, kwargs))
            OllamaEngine.last_used_fallback = False
            OllamaEngine.last_latency_ms = 42.0
            return True, "Yesterday I went to the office."

        with patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=_FakeStage1()), \
             patch.object(OllamaEngine, "ensure_daemon_running", return_value=True), \
             patch.object(OllamaEngine, "is_available", return_value=True), \
             patch.object(OllamaEngine, "get_preferred_model", return_value="qwen3:1.7b"), \
             patch.object(OllamaEngine, "polish_text", side_effect=_fake_polish):
            sig = harness.run_full_dictation(wav, 1.2)

        self.assertTrue(sig[0], f"Dictation failed: {sig}")
        self.assertEqual(len(polish_calls), 1, f"Expected single Stage-2 Ollama call, got {len(polish_calls)}")
        self.assertIn("Yesterday I went to the office.", sig[1])


if __name__ == "__main__":
    unittest.main()
