"""Unit tests verifying Step 3 Native Hotwords, Confidence Retry, and Tier-2 Escalation."""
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
from app.transcription.deepgram_provider import DeepgramProvider


def _make_speech_wav(duration_sec: float = 1.5, sr: int = 16000, amp: float = 7000) -> bytes:
    t = np.linspace(0, duration_sec, int(sr * duration_sec), endpoint=False)
    pcm = (np.sin(2 * np.pi * 240.0 * t) * amp).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class _Step3Config:
    def __init__(self, vocab=None, groq_key="", dg_key=""):
        self._vocab = vocab or ["Kubernetes", "Srinivas"]
        self._groq_key = groq_key
        self._dg_key = dg_key

    def get_selected_languages(self):
        return ["English"]

    def get_primary_language_code(self):
        return "en"

    def get(self, key, default=None):
        if key == "custom_vocabulary":
            return list(self._vocab)
        if key == "groq_api_key":
            return self._groq_key
        if key == "deepgram_api_key":
            return self._dg_key
        return default


class TestStep3DecodingAndEscalation(unittest.TestCase):
    def test_faster_whisper_receives_native_hotwords_and_safe_signature_check(self):
        wav = _make_speech_wav()
        captured = []

        class KwargsWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                captured.append(kwargs)
                return iter([SimpleNamespace(start=0.0, end=1.2, text="Kubernetes ready.", avg_logprob=-0.2)]), SimpleNamespace(language="en")

        class StrictWhisperModel:
            def transcribe(self, audio_source, beam_size=1, best_of=1, temperature=0.0,
                           condition_on_previous_text=False, no_speech_threshold=0.6,
                           log_prob_threshold=-1.0, compression_ratio_threshold=2.4,
                           without_timestamps=False, vad_filter=True, vad_parameters=None,
                           initial_prompt=None, language=None):
                captured.append({"strict": True, "beam_size": beam_size})
                return iter([SimpleNamespace(start=0.0, end=1.2, text="Strict ok.")]), SimpleNamespace(language="en")

        eng = UnifiedTranscriptionEngine(config_manager=_Step3Config())
        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=KwargsWhisperModel()):
            res1 = eng.transcribe(wav, model_name="tiny.en", decode_mode="final")
        self.assertTrue(res1.success)
        self.assertIn("Kubernetes", captured[0].get("hotwords", ""))
        self.assertEqual(captured[0]["beam_size"], 3)
        self.assertEqual(captured[0]["temperature"], 0.0)

        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=StrictWhisperModel()):
            res2 = eng.transcribe(wav, model_name="tiny.en", decode_mode="final")
        self.assertTrue(res2.success)
        self.assertTrue(captured[1]["strict"])

    def test_low_confidence_whisper_triggers_beam5_retry_and_keeps_better_result(self):
        wav = _make_speech_wav()
        calls = []

        class RetryWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                calls.append(kwargs)
                if kwargs.get("beam_size") == 3:
                    return iter([SimpleNamespace(
                        start=0.0, end=1.5, text="Cooper netties ready.",
                        avg_logprob=-1.25, compression_ratio=1.1, no_speech_prob=0.05
                    )]), SimpleNamespace(language="en")
                return iter([SimpleNamespace(
                    start=0.0, end=1.5, text="Kubernetes ready.",
                    avg_logprob=-0.18, compression_ratio=1.0, no_speech_prob=0.02
                )]), SimpleNamespace(language="en")

        eng = UnifiedTranscriptionEngine(config_manager=_Step3Config())
        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=RetryWhisperModel()):
            res = eng.transcribe(wav, model_name="tiny.en", decode_mode="final")

        self.assertTrue(res.success)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["beam_size"], 3)
        self.assertEqual(calls[1]["beam_size"], 5)
        self.assertEqual(calls[1]["temperature"], 0.0)
        self.assertEqual(res.text, "Kubernetes ready.")
        self.assertFalse(res.metadata.get("low_confidence", False))
        self.assertGreater(res.metadata.get("confidence_score", 0.0), 0.75)

    def test_deepgram_extracts_low_confidence_words_and_score(self):
        wav = _make_speech_wav()
        dg = DeepgramProvider(api_key="dg_test_key")
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "results": {
                "channels": [{
                    "detected_language": "en",
                    "alternatives": [{
                        "transcript": "Deploy Kubernetes now.",
                        "confidence": 0.62,
                        "words": [
                            {"word": "deploy", "punctuated_word": "Deploy", "confidence": 0.96},
                            {"word": "kubernetes", "punctuated_word": "Kubernetes", "confidence": 0.55},
                            {"word": "now", "punctuated_word": "now.", "confidence": 0.91},
                        ]
                    }]
                }]
            }
        }
        with patch.object(dg.session, "post", return_value=fake_resp):
            ok, txt, meta = dg.transcribe(wav, language="en")
        self.assertTrue(ok)
        self.assertEqual(txt, "Deploy Kubernetes now.")
        self.assertEqual(meta["low_confidence_words"], ["Kubernetes"])
        self.assertAlmostEqual(meta["confidence"], 0.62, places=2)

    def test_groq_segment_confidence_triggers_gemini_tier2_escalation(self):
        wav = _make_speech_wav()
        cfg = _Step3Config(groq_key="gsk_valid_key")
        eng = UnifiedTranscriptionEngine(api_key="AIzaSy_ValidGeminiKey", config_manager=cfg)

        groq_resp = MagicMock()
        groq_resp.status_code = 200
        groq_resp.json.return_value = {
            "text": "Cooper netties.",
            "duration": 1.5,
            "language": "en",
            "segments": [{
                "start": 0.0, "end": 1.5, "text": "Cooper netties.",
                "avg_logprob": -1.35, "compression_ratio": 1.1, "no_speech_prob": 0.05,
            }],
        }
        gem_resp = MagicMock()
        gem_resp.status_code = 200
        gem_resp.json.return_value = {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Kubernetes."}]}}]
        }

        def _route_post(url, *args, **kwargs):
            if "groq.com" in url:
                return groq_resp
            return gem_resp

        with patch.object(eng.session, "post", side_effect=_route_post):
            res = eng.transcribe(wav, model_name="groq-whisper-turbo", decode_mode="final")

        self.assertTrue(res.success)
        self.assertEqual(res.text, "Kubernetes.")
        self.assertTrue(res.metadata.get("confidence_escalated"))
        self.assertEqual(res.metadata.get("tier1_model"), "groq-whisper-turbo")
        self.assertEqual(res.metadata.get("escalation_reason"), "low_confidence")
        self.assertFalse(res.metadata.get("fallback_occurred"))

    def test_non_16khz_beam5_retry_gets_fresh_bytesio_not_eof(self):
        wav_48k = _make_speech_wav(duration_sec=1.5, sr=48000)
        read_lengths = []

        class StreamReadingWhisperModel:
            def transcribe(self, audio_source, **kwargs):
                if hasattr(audio_source, "read"):
                    read_lengths.append(len(audio_source.read()))
                if kwargs.get("beam_size") == 3:
                    return iter([SimpleNamespace(
                        start=0.0, end=1.5, text="Cooper netties.",
                        avg_logprob=-1.20, compression_ratio=1.1, no_speech_prob=0.05
                    )]), SimpleNamespace(language="en")
                return iter([SimpleNamespace(
                    start=0.0, end=1.5, text="Kubernetes.",
                    avg_logprob=-0.15, compression_ratio=1.0, no_speech_prob=0.02
                )]), SimpleNamespace(language="en")

        eng = UnifiedTranscriptionEngine(config_manager=_Step3Config())
        with patch("app.offline.offline_engine.OfflineSpeechEngine.get_whisper_model", return_value=StreamReadingWhisperModel()):
            res = eng.transcribe(wav_48k, model_name="tiny.en", decode_mode="final")

        self.assertTrue(res.success)
        self.assertEqual(len(read_lengths), 2)
        self.assertGreater(read_lengths[0], 1000)
        self.assertEqual(read_lengths[0], read_lengths[1])
        self.assertEqual(res.text, "Kubernetes.")

    def test_empty_moonshine_on_speech_escalates_and_streaming_skips_escalation(self):
        wav = _make_speech_wav()
        cfg = _Step3Config(groq_key="gsk_valid_key")
        eng = UnifiedTranscriptionEngine(api_key="", config_manager=cfg)

        groq_resp = MagicMock()
        groq_resp.status_code = 200
        groq_resp.json.return_value = {"text": "Hello team.", "duration": 1.5, "segments": []}

        with patch.object(eng.session, "post", return_value=groq_resp) as mock_post:
            from app.transcription.contract import Transcript
            empty_t = Transcript(text="", segments=[], audio_seconds=1.5, covered_seconds=0.0, model="moonshine-onnx", success=True)
            with patch.object(eng, "_transcribe_moonshine_onnx", return_value=empty_t):
                res_stream = eng.transcribe(wav, model_name="moonshine-onnx", decode_mode="streaming")
                self.assertEqual(mock_post.call_count, 0)
                self.assertEqual(res_stream.text, "")

            # Final mode MUST escalate empty-on-speech to Groq
            empty_t2 = Transcript(text="", segments=[], audio_seconds=1.5, covered_seconds=0.0, model="moonshine-onnx", success=True)
            with patch.object(eng, "_transcribe_moonshine_onnx", return_value=empty_t2):
                res_final = eng.transcribe(wav, model_name="moonshine-onnx", decode_mode="final")
            self.assertEqual(mock_post.call_count, 1)
            self.assertEqual(res_final.text, "Hello team.")
            self.assertTrue(res_final.metadata.get("confidence_escalated"))
            self.assertEqual(res_final.metadata.get("escalation_reason"), "empty_on_speech")


if __name__ == "__main__":
    unittest.main()
