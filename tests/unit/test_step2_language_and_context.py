"""Unit tests verifying Step 2 Language Pinning & Context/Dictionary Priming."""
import io
import sys
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.transcription.engine import UnifiedTranscriptionEngine


def _make_wav(duration_sec: float = 1.5, sr: int = 16000) -> bytes:
    t = np.linspace(0, duration_sec, int(sr * duration_sec), endpoint=False)
    pcm = (np.sin(2 * np.pi * 240.0 * t) * 7000).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class _FakeConfig:
    def __init__(self, langs, primary_code, vocab=None):
        self._langs = langs
        self._primary = primary_code
        self._vocab = vocab or []

    def get_selected_languages(self):
        return list(self._langs)

    def get_primary_language_code(self):
        return self._primary

    def get(self, key, default=None):
        if key == "groq_api_key":
            return "gsk_step2_test_key"
        if key == "custom_vocabulary":
            return list(self._vocab)
        return default


class TestStep2LanguageAndContext(unittest.TestCase):
    def test_groq_pins_single_language_for_final_and_non_english(self):
        wav = _make_wav()

        for langs, code, req_lang, mode in [
            (["English"], "en", "en", "final"),
            (["English"], "en", "en", "streaming"),
            (["Spanish"], "es", "es", "final"),
            (["Hindi"], "hi", None, "final"),
        ]:
            cfg = _FakeConfig(langs, code)
            eng = UnifiedTranscriptionEngine(config_manager=cfg)
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"text": "Ok.", "duration": 1.5, "segments": []}
            with patch.object(eng.session, "post", return_value=mock_resp) as mock_post:
                res = eng.transcribe(wav, model_name="groq-whisper-turbo", language=req_lang, decode_mode=mode)
            self.assertTrue(res.success)
            payload = mock_post.call_args.kwargs["data"]
            self.assertEqual(payload.get("language"), code)

    def test_groq_omits_language_in_multilingual_and_all_modes(self):
        wav = _make_wav()
        for langs in (["English", "Hindi"], ["All"]):
            cfg = _FakeConfig(langs, None)
            eng = UnifiedTranscriptionEngine(config_manager=cfg)
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"text": "Hola team.", "duration": 1.5, "segments": []}
            with patch.object(eng.session, "post", return_value=mock_resp) as mock_post:
                res = eng.transcribe(wav, model_name="groq-whisper-turbo", language=None, decode_mode="final")
            self.assertTrue(res.success)
            payload = mock_post.call_args.kwargs["data"]
            self.assertNotIn("language", payload)

    def test_priority_prompt_preserves_long_vocab_and_caret_context(self):
        long_terms = [f"CustomServiceAlpha{i}" for i in range(18)]
        cfg = _FakeConfig(["English"], "en", vocab=long_terms)
        eng = UnifiedTranscriptionEngine(config_manager=cfg)

        prev_ctx = (
            "Application: VS Code. Window: engine.py. Category: coding. "
            "Key Terms: old. Caret Text: The deployment pipeline now routes through"
        )
        prompt = eng._build_whisper_prompt(previous_context=prev_ctx, max_chars=850, max_terms=20)

        self.assertNotIn("Application:", prompt)
        self.assertNotIn("Caret Text:", prompt)
        self.assertIn("CustomServiceAlpha0", prompt)
        self.assertIn("CustomServiceAlpha17", prompt)
        self.assertIn("The deployment pipeline now routes through", prompt)

    def test_faster_whisper_pins_en_and_non_en_single_language(self):
        wav = _make_wav()
        captured = []

        class FakeWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                captured.append(kwargs)
                return iter([SimpleNamespace(start=0.0, end=1.0, text="Test.")]), SimpleNamespace(language="en")

        eng_en = UnifiedTranscriptionEngine(config_manager=_FakeConfig(["English"], "en"))
        eng_multi = UnifiedTranscriptionEngine(config_manager=_FakeConfig(["English", "Spanish"], None))

        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=FakeWhisperModel()):
            eng_en.transcribe(wav, model_name="small.en", language="en")
            eng_multi.transcribe(wav, model_name="small", language=None)

        self.assertEqual(captured[0].get("language"), "en")
        self.assertNotIn("language", captured[1])

    def test_gemini_injects_language_constraint_when_missing(self):
        wav = _make_wav()
        eng = UnifiedTranscriptionEngine(api_key="AIzaSyTestKeyStep2", config_manager=_FakeConfig(["Spanish"], "es"))
        with patch.object(
            eng,
            "_transcribe_single_gemini",
            return_value=SimpleNamespace(success=True, text="Hola.", model="gemini-2.5-flash", segments=[], warnings=[]),
        ) as mock_gem:
            eng.transcribe(wav, model_name="gemini-2.5-flash", language="es")
        sys_inst = mock_gem.call_args.args[2]
        self.assertIn("Spanish", sys_inst)

    def test_caret_preceding_snippet_respects_password_guard(self):
        from app.main import GeminiFlowApp
        from app.intelligence.caret_context_reader import CaretContext

        dummy = SimpleNamespace()
        dummy._active_caret_context = CaretContext(is_password=False, preceding_text="Hello\n  world   from cursor")
        self.assertEqual(GeminiFlowApp._get_caret_preceding_snippet(dummy), "Hello world from cursor")

        dummy._active_caret_context = CaretContext(is_password=True, preceding_text="secret123")
        self.assertEqual(GeminiFlowApp._get_caret_preceding_snippet(dummy), "")


if __name__ == "__main__":
    unittest.main()
