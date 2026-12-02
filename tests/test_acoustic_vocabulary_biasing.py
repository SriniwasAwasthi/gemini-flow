"""
Tests for Solution #4: Unified Acoustic Vocabulary Biasing across ASR providers.
Verifies:
1. _build_biasing_terms merges get_dictionary(), custom_dictionary, and VocabEngine with case-insensitive deduplication.
2. Offline Whisper receives Custom Dictionary + VocabEngine terms in initial_prompt.
3. Groq Whisper Turbo receives merged terms in data['prompt'] even when VocabEngine is independent of config.
4. Gemini receives Protected Vocabulary terms in system_instruction.
5. Deepgram receives merged dictionary_terms.
"""
import io
import sys
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.transcription.engine import UnifiedTranscriptionEngine


def _make_sine_wav(duration_sec: float = 1.2, sample_rate: int = 16000) -> bytes:
    t = np.linspace(0, duration_sec, int(sample_rate * duration_sec), endpoint=False)
    pcm = (np.sin(2 * np.pi * 220.0 * t) * 8000).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class _MockConfig:
    def get_dictionary(self):
        return [{"spoken": "sri", "replacement": "Srinivas"}, {"spoken": "kube", "replacement": "Kubernetes"}]

    def get(self, key, default=None):
        if key == "custom_dictionary":
            return [{"replacement": "FastAPI"}, {"replacement": "kubernetes"}]
        if key == "groq_api_key":
            return "gsk_test_key_1234567890"
        return default


class TestAcousticVocabularyBiasing(unittest.TestCase):
    def test_build_biasing_terms_merges_and_deduplicates(self):
        engine = UnifiedTranscriptionEngine(config_manager=_MockConfig())
        terms = engine._build_biasing_terms(max_terms=30)
        self.assertIn("Srinivas", terms)
        self.assertIn("Kubernetes", terms)
        self.assertIn("FastAPI", terms)
        # Case-insensitive dedup: only one kubernetes variant
        kube_matches = [t for t in terms if t.lower() == "kubernetes"]
        self.assertEqual(len(kube_matches), 1)
        # VocabEngine terms also included
        self.assertTrue(any(t.lower() == "antigravity" for t in terms))

    def test_whisper_and_groq_receive_custom_dictionary_biasing(self):
        engine = UnifiedTranscriptionEngine(config_manager=_MockConfig())
        wav_bytes = _make_sine_wav()

        captured_whisper = []

        class FakeWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                captured_whisper.append(kwargs)
                return iter([SimpleNamespace(start=0.0, end=1.0, text="Srinivas uses FastAPI.")]), SimpleNamespace(language="en")

        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=FakeWhisperModel()):
            res_w = engine.transcribe(wav_bytes, model_name="tiny.en")
        self.assertTrue(res_w.success)
        self.assertIn("Srinivas", captured_whisper[0]["initial_prompt"])
        self.assertIn("FastAPI", captured_whisper[0]["initial_prompt"])

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"text": "Srinivas deployed Kubernetes."}
        with patch.object(engine.session, "post", return_value=mock_resp) as mock_post:
            res_g = engine.transcribe(wav_bytes, model_name="groq-whisper-turbo")
        self.assertTrue(res_g.success)
        groq_prompt = mock_post.call_args.kwargs["data"]["prompt"]
        self.assertIn("Srinivas", groq_prompt)
        self.assertIn("FastAPI", groq_prompt)

    def test_gemini_and_deepgram_receive_biasing_terms(self):
        engine = UnifiedTranscriptionEngine(api_key="AIzaSyTestKey123456", config_manager=_MockConfig())
        wav_bytes = _make_sine_wav()

        with patch.object(engine, "_transcribe_single_gemini", return_value=SimpleNamespace(success=True, text="ok", model="gemini-2.5-flash", segments=[], warnings=[])) as mock_gem:
            engine.transcribe(wav_bytes, model_name="gemini-2.5-flash")
        sys_inst = mock_gem.call_args.args[2]
        self.assertIn("Srinivas", sys_inst)
        self.assertIn("FastAPI", sys_inst)

        with patch("app.transcription.engine.DeepgramProvider") as MockDG:
            inst = MockDG.return_value
            inst.is_available.return_value = True
            inst.transcribe.return_value = (True, "Srinivas", {})
            res_dg = engine.transcribe(wav_bytes, model_name="deepgram-nova-3")
        self.assertTrue(res_dg.success)
        dg_terms = inst.transcribe.call_args.kwargs["dictionary_terms"]
        self.assertIn("Srinivas", dg_terms)
        self.assertIn("FastAPI", dg_terms)


if __name__ == "__main__":
    unittest.main()
