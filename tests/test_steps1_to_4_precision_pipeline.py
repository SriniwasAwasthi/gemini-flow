"""
Verification Suite for Steps 1 through 4 High-Precision Speech-to-Text Pipeline:
- Step 1: RNNoise ONNX shape validation + Wiener fallback, 450ms VAD edge padding,
          vad_speech_seconds tracking, and raw_untrimmed_wav_bytes retention.
- Step 2: small.en default promotion for final/auto decodes (tiny.en for CPU streaming),
          beam_size=5 + hotwords injection across OfflineSpeechEngine and UnifiedTranscriptionEngine.
- Step 3: Completeness-ratio (<1.0 w/s on >=3s speech) & low_confidence_words escalation,
          Gemini multimodal reconciliation with Tier-1 draft + un-trimmed WAV,
          and strict offline privacy guard.
- Step 4: app_scope-ranked VocabEngine biasing and Caret surrounding_text + low_confidence_words
          forwarding into polish_strict_verbatim (respecting share_caret_context_with_llm toggle).
"""
import io
import json
import sys
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.audio.noise_suppressor import NoiseSuppressor
from app.audio_recorder import AudioRecorder
from app.config import DEFAULT_CONFIG
from app.offline.offline_engine import OfflineSpeechEngine
from app.transcription.contract import Transcript
from app.transcription.engine import UnifiedTranscriptionEngine
from app.transformation.gemini_transform_service import GeminiTransformService
from app.vocabulary.vocab_engine import VocabEngine, VocabularyEntry


def _make_wav(duration_sec: float = 2.0, freq_hz: float = 220.0, amp: float = 0.25, sr: int = 16000) -> bytes:
    t = np.linspace(0, duration_sec, int(sr * duration_sec), endpoint=False)
    pcm = (np.sin(2 * np.pi * freq_hz * t) * amp * 32767).astype(np.int16)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return bio.getvalue()


class TestSteps1To4PrecisionPipeline(unittest.TestCase):
    # ------------------------------------------------------------------
    # STEP 1: Audio Conditioning, 450ms VAD Padding & Un-trimmed Retention
    # ------------------------------------------------------------------
    def test_step1_rnnoise_session_validation_and_wiener_fallback(self):
        good_1d = MagicMock()
        good_1d.get_inputs.return_value = [SimpleNamespace(shape=[480], name="input")]
        ok_1d, _ = NoiseSuppressor.validate_rnnoise_onnx_session(good_1d)
        self.assertTrue(ok_1d)

        good_2d = MagicMock()
        good_2d.get_inputs.return_value = [SimpleNamespace(shape=[None, 480], name="input")]
        ok_2d, _ = NoiseSuppressor.validate_rnnoise_onnx_session(good_2d)
        self.assertTrue(ok_2d)

        bad_shape = MagicMock()
        bad_shape.get_inputs.return_value = [SimpleNamespace(shape=[1, 3, 224, 224], name="img")]
        ok_bad, _ = NoiseSuppressor.validate_rnnoise_onnx_session(bad_shape)
        self.assertFalse(ok_bad)

        # Ensure Wiener fallback produces finite float32 output cleanly when RNNoise absent
        ns = NoiseSuppressor(sample_rate=16000)
        t = np.linspace(0, 0.5, 8000, endpoint=False)
        sig = (np.sin(2 * np.pi * 300.0 * t) * 0.1).astype(np.float32)
        out = ns.apply_spectral_denoise(sig)
        self.assertEqual(len(out), len(sig))
        self.assertTrue(np.all(np.isfinite(out)))

    def test_step1_recorder_450ms_pad_untrimmed_and_vad_speech_seconds(self):
        rec = AudioRecorder()
        rec.enable_dsp = False
        rec.enable_denoise = False
        # 4.0s total buffer; speech sits in [1.0s, 3.0s] -> 2.0s active speech
        samples = (np.sin(2 * np.pi * 240.0 * np.linspace(0, 4.0, 64000)) * 0.2).astype(np.float32)
        rec._accumulated_16k_samples = [samples]
        rec._total_16k_samples = len(samples)

        fake_ts = [{"start": 16000, "end": 48000}]
        with patch.object(rec, "_check_speech_vad", return_value=(True, fake_ts)):
            _, wav_trimmed, dur_trimmed, _, _ = rec.build_full_wav_bytes(wall_duration=4.0)

        self.assertAlmostEqual(rec.get_last_vad_speech_seconds(), 2.0, places=2)
        untrimmed = rec.get_last_untrimmed_wav_bytes()
        self.assertTrue(len(untrimmed) > len(wav_trimmed))
        # Trimmed window = [16000 - 7200, 48000 + 7200] = [8800, 55200] -> 46400 samples = 2.90s
        self.assertAlmostEqual(dur_trimmed, 2.90, places=2)

    # ------------------------------------------------------------------
    # STEP 2: small.en Promotion & beam_size=5 + Hotwords Consistency
    # ------------------------------------------------------------------
    def test_step2_default_config_and_model_resolution(self):
        self.assertEqual(DEFAULT_CONFIG["whisper_model"], "small.en")
        with patch.object(OfflineSpeechEngine, "is_cuda_available", return_value=False):
            self.assertEqual(OfflineSpeechEngine.resolve_default_model_size("streaming"), "tiny.en")
            self.assertEqual(OfflineSpeechEngine.resolve_default_model_size("final", fast_cpu_profile=False), "small.en")
            self.assertEqual(OfflineSpeechEngine.resolve_default_model_size("final", fast_cpu_profile=True), "base.en")

    def test_step2_offline_engine_and_unified_engine_beam5_and_hotwords(self):
        captured_offline = []

        class _FakeModel:
            def transcribe(self, audio_src, hotwords=None, **kwargs):
                captured_offline.append({"hotwords": hotwords, **kwargs})
                return iter([SimpleNamespace(start=0.0, end=1.0, text="Kubernetes FastAPI.")]), SimpleNamespace(language="en")

        wav = _make_wav(1.5)
        with patch.object(OfflineSpeechEngine, "get_whisper_model", return_value=_FakeModel()):
            ok, txt = OfflineSpeechEngine.transcribe_wav(wav, decode_mode="final", hotwords="Kubernetes FastAPI")
            self.assertTrue(ok)
            self.assertIn("Kubernetes", txt)
        self.assertEqual(captured_offline[0]["beam_size"], 5)
        self.assertEqual(captured_offline[0]["best_of"], 5)
        self.assertEqual(captured_offline[0]["hotwords"], "Kubernetes FastAPI")

        # Streaming preview on UnifiedTranscriptionEngine routes to tiny.en (beam=1), final to small.en (beam=5)
        requested_sizes = []
        captured_unified = []

        def _fake_get_model(sz="tiny.en"):
            requested_sizes.append(sz)
            return _FakeModel()

        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {
            "whisper_model": "small.en",
            "offline_fast_cpu_profile": False,
        }.get(k, d)
        eng = UnifiedTranscriptionEngine(config_manager=cfg)

        with patch.object(OfflineSpeechEngine, "is_cuda_available", return_value=False), \
             patch.object(OfflineSpeechEngine, "get_whisper_model", side_effect=_fake_get_model):
            eng.transcribe(wav, model_name="offline-whisper", decode_mode="streaming")
            eng.transcribe(wav, model_name="offline-whisper", decode_mode="final")

        self.assertEqual(requested_sizes, ["tiny.en", "small.en"])
        self.assertEqual(captured_unified if captured_unified else captured_offline[1]["beam_size"], 1)
        self.assertEqual(captured_offline[2]["beam_size"], 5)
        self.assertEqual(captured_offline[2]["vad_parameters"]["speech_pad_ms"], 450)

    # ------------------------------------------------------------------
    # STEP 3: Completeness Gate & Gemini Multimodal Escalation + Privacy
    # ------------------------------------------------------------------
    def test_step3_completeness_gap_escalates_to_gemini_with_untrimmed_wav_and_draft(self):
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {
            "allow_cloud_confidence_escalation": True,
            "api_key": "AIzaSyTEST_FAKE_KEY",
            "groq_api_key": "",
        }.get(k, d)
        cfg.get_api_key.return_value = "AIzaSyTEST_FAKE_KEY"
        cfg.get_groq_api_key.return_value = ""
        eng = UnifiedTranscriptionEngine(api_key="AIzaSyTEST_FAKE_KEY", config_manager=cfg)

        trimmed_wav = _make_wav(2.0)
        untrimmed_wav = _make_wav(5.0)

        # Tier-1 returns only 2 words despite 5.0s VAD speech -> density 0.4 w/s < 1.0 w/s!
        t1 = Transcript(
            text="Hello world.",
            segments=[{"start": 0.0, "end": 1.0, "text": "Hello world."}],
            audio_seconds=2.0,
            covered_seconds=1.0,
            model="groq-whisper-turbo",
            metadata={"low_confidence_words": ["Kubernetes"]},
            success=True,
        )
        gem_calls = []

        def _fake_gemini(model, wav_bytes, duration, system_instruction, **kwargs):
            gem_calls.append({"wav_bytes": wav_bytes, "duration": duration, "sys": system_instruction})
            return Transcript(
                text="Hello world, deploy Kubernetes to production today.",
                segments=[],
                audio_seconds=duration,
                covered_seconds=duration,
                model="gemini-2.5-flash",
                success=True,
            )

        with patch.object(eng, "_dispatch_single_chunk", return_value=t1), \
             patch.object(eng, "_transcribe_gemini", side_effect=_fake_gemini):
            res = eng.transcribe(
                trimmed_wav,
                model_name="groq-whisper-turbo",
                decode_mode="final",
                vad_speech_seconds=5.0,
                untrimmed_wav_bytes=untrimmed_wav,
            )

        self.assertTrue(res.success)
        self.assertEqual(len(gem_calls), 1)
        self.assertEqual(gem_calls[0]["wav_bytes"], untrimmed_wav)
        self.assertIn("Hello world.", gem_calls[0]["sys"])
        self.assertIn("Kubernetes", gem_calls[0]["sys"])
        self.assertTrue(res.metadata.get("confidence_escalated"))
        self.assertTrue(res.metadata.get("used_untrimmed_audio"))
        self.assertEqual(res.metadata.get("escalation_reason"), "completeness_gap")

    def test_step3_explicit_offline_never_escalates_to_cloud(self):
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {
            "allow_cloud_confidence_escalation": True,
            "api_key": "AIzaSyTEST_FAKE_KEY",
        }.get(k, d)
        cfg.get_api_key.return_value = "AIzaSyTEST_FAKE_KEY"
        eng = UnifiedTranscriptionEngine(api_key="AIzaSyTEST_FAKE_KEY", config_manager=cfg)

        wav = _make_wav(4.0)
        t1 = Transcript(
            text="Short.",
            segments=[],
            audio_seconds=4.0,
            covered_seconds=1.0,
            model="offline-whisper",
            metadata={"low_confidence": True},
            success=True,
        )
        with patch.object(eng, "_dispatch_single_chunk", return_value=t1), \
             patch.object(eng, "_transcribe_gemini") as mock_gem, \
             patch.object(eng, "_transcribe_faster_whisper", return_value=Transcript(
                 text="Short transcript rescued locally.", segments=[], audio_seconds=4.0, covered_seconds=4.0, model="offline-whisper", success=True
             )) as mock_fw:
            res = eng.transcribe(
                wav,
                model_name="offline-whisper",
                decode_mode="final",
                vad_speech_seconds=4.0,
                untrimmed_wav_bytes=_make_wav(4.5),
            )
        mock_gem.assert_not_called()
        mock_fw.assert_called_once()
        self.assertEqual(res.text, "Short transcript rescued locally.")

    # ------------------------------------------------------------------
    # STEP 4: App-Scoped Vocab Ranking & Caret Context Stage-2 Polish
    # ------------------------------------------------------------------
    def test_step4_app_scope_ranking_and_caret_context_polish(self):
        orig_ve = VocabEngine._cached_instance
        try:
            mock_ve = MagicMock()
            mock_ve.entries = [
                VocabularyEntry(id="1", canonical_term="GlobalTerm", app_scope="global", enabled=True),
                VocabularyEntry(id="2", canonical_term="PytestFixture", app_scope="code", enabled=True),
                VocabularyEntry(id="3", canonical_term="MedicalTerm", app_scope="docs", enabled=True),
            ]
            VocabEngine._cached_instance = mock_ve

            eng = UnifiedTranscriptionEngine()
            ranked = eng._build_biasing_terms(max_terms=10, app_category="code", app_name="VS Code")
            self.assertGreater(len(ranked), 0)
            self.assertEqual(ranked[0], "PytestFixture")
        finally:
            VocabEngine._cached_instance = orig_ve

        svc = GeminiTransformService(api_key="AIzaSyTEST_FAKE_KEY")
        captured_sys_prompts = []

        def _fake_generate(system_instruction, user_content, **kwargs):
            captured_sys_prompts.append(system_instruction)
            return SimpleNamespace(
                success=True,
                text=json.dumps({"cleaned_text": "Deploy PytestFixture now.", "uncertain_spans": []}),
                model_used="gemini-2.5-flash",
                latency_seconds=0.1,
            )

        with patch.object(svc, "generate", side_effect=_fake_generate):
            res = svc.polish_strict_verbatim(
                "deploy pie test fixture now",
                app_context={
                    "app_name": "VS Code",
                    "category": "code",
                    "custom_vocab": "PytestFixture",
                    "surrounding_text": "def test_pipeline(): ",
                    "low_confidence_words": ["fixture"],
                },
                detect_uncertain=True,
            )

        self.assertTrue(res.success)
        self.assertEqual(res.text, "Deploy PytestFixture now.")
        self.assertIn("def test_pipeline():", captured_sys_prompts[0])
        self.assertIn("uncertain_asr_words='fixture'", captured_sys_prompts[0])
        self.assertIn("NEVER repeat or include it in your output", captured_sys_prompts[0])


if __name__ == "__main__":
    unittest.main()
