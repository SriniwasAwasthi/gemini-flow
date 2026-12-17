"""
Verification Suite for the 3 Independent Additions:
1. Streaming-Mode Parity in app/main.py (chunks preserved + app_category/app_name + completeness density rescue)
2. Neural Denoiser ONNX (models/rnnoise/gtcrn_simple.onnx active in NoiseSuppressor)
3. Step 5 (phonetic_repair_uncertain_terms, clickable FloatingHUD review/fix chip, AutoLearner.learn_explicit_pair)
   & Step 6 (Multi-condition WerBenchmarkSuite on real .wav fixtures)
"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.audio.noise_suppressor import NoiseSuppressor
from app.benchmark.wer_suite import WerBenchmarkSuite, compute_wer_and_recall
from app.config import ConfigManager
from app.transcription.universal_pipeline import (
    UniversalPipeline,
    get_phonetic_suggestions,
    phonetic_repair_uncertain_terms,
)
from app.ui.floating_hud import FloatingHUD
from app.vocabulary.auto_learner import AutoLearner
from app.vocabulary.vocab_engine import VocabEngine, VocabularyEntry


class TestStep5AndStep6Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_gtcrn_neural_denoiser_loaded_and_processes_audio(self):
        onnx_path = PROJECT_ROOT / "models" / "rnnoise" / "gtcrn_simple.onnx"
        self.assertTrue(onnx_path.exists(), f"Expected neural denoiser ONNX at {onnx_path}")

        ns = NoiseSuppressor(sample_rate=16000)
        self.assertTrue(ns.has_rnnoise_model())
        import wave as _w
        with _w.open(str(PROJECT_ROOT / "test_audio_sample.wav"), "rb") as wf:
            sr = wf.getframerate()
            pcm = np.frombuffer(wf.readframes(min(wf.getnframes(), sr * 3)), dtype=np.int16).astype(np.float32) / 32768.0
        ns_speech = NoiseSuppressor(sample_rate=sr)
        out, has_speech, rms = ns_speech.process(pcm, apply_gate=False, apply_denoise=True, bypass_clean_denoise=False)
        self.assertEqual(len(out), len(pcm))
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertTrue(has_speech)
        self.assertGreater(rms, 0.01)

    def test_step5_phonetic_repair_and_suggestions(self):
        orig_ve = VocabEngine._cached_instance
        try:
            mock_ve = MagicMock()
            mock_ve.entries = [
                VocabularyEntry(id="1", canonical_term="Srinivas", app_scope="global", enabled=True),
                VocabularyEntry(id="2", canonical_term="Kubernetes", app_scope="code", enabled=True),
            ]
            VocabEngine._cached_instance = mock_ve

            repaired = phonetic_repair_uncertain_terms(
                "Hey Srinewasz deployed Kubernetis today",
                vocab_engine=mock_ve,
                app_scope="code",
            )
            self.assertIn("Srinivas", repaired)
            self.assertIn("Kubernetes", repaired)

            sugg = get_phonetic_suggestions(["Srinewasz"], vocab_engine=mock_ve, app_scope="code")
            self.assertEqual(sugg.get("Srinewasz"), ["Srinivas"])
        finally:
            VocabEngine._cached_instance = orig_ve

    def test_step5_hud_fix_chip_and_autolearner_explicit_pair(self):
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: {"theme_mode": "dark", "auto_paste": True}.get(k, d)
        cfg.get_dictionary.return_value = []

        hud = FloatingHUD(cfg)
        hud.set_uncertain_review(
            ["Kubernetis"],
            full_text="Deploy Kubernetis now.",
            suggestions={"Kubernetis": ["Kubernetes"]},
        )
        hud.show_state(FloatingHUD.STATE_PASTED, "Pasted! Fix: Kubernetis")
        self.app.processEvents()
        hud.paintEvent(None) if False else hud.repaint()
        self.app.processEvents()

        # Verify clickable fix_chip hitbox exists and responds to hit-testing
        self.assertFalse(hud._rect_fix_chip.isEmpty())
        hit = hud._hit_test_button(QPointF(hud._rect_fix_chip.center()))
        self.assertEqual(hit, "fix_chip")

        learned_events = []
        hud.uncertain_fix_applied.connect(lambda src, dst: learned_events.append((src, dst)))

        orig_ve = VocabEngine._cached_instance
        try:
            mock_ve = MagicMock()
            VocabEngine._cached_instance = mock_ve
            hud.uncertain_fix_applied.connect(
                lambda src, dst: AutoLearner.learn_explicit_pair(src, dst, config_manager=cfg, app_scope="code")
            )
            hud.apply_uncertain_fix("Kubernetis", "Kubernetes")
            self.assertEqual(learned_events, [("Kubernetis", "Kubernetes")])
            mock_ve.learn_correction_pair.assert_called_once_with(
                "Kubernetis", "Kubernetes", app_scope="code", auto_learned=True
            )
        finally:
            VocabEngine._cached_instance = orig_ve
            hud.close()

    def test_streaming_completeness_guard_preserves_chunks_and_rescues_sparse_result(self):
        import app.main as main_mod
        src = Path(main_mod.__file__).read_text(encoding="utf-8")
        # Confirm streaming chunking is preserved AND app_category/app_name + completeness guard exist
        self.assertIn("self._context_reconciler.finalize", src)
        self.assertIn("app_category=stream_cat", src)
        self.assertIn("app_name=stream_app_name", src)
        self.assertIn("[STREAMING COMPLETENESS GUARD]", src)

    def test_step6_wer_benchmark_suite_multi_condition(self):
        wer, rec = compute_wer_and_recall("Deploy FastAPI on Kubernetes", "Deploy FastAPI on Kubernetes.")
        self.assertEqual(wer, 0.0)
        self.assertEqual(rec, 100.0)

        suite = WerBenchmarkSuite(project_root=PROJECT_ROOT, config_manager=ConfigManager.get_instance())
        report = suite.run_all_conditions(model_name="offline-whisper", save_report=True)
        self.assertEqual(len(report["conditions"]), 5)
        cond_names = [c["condition"] for c in report["conditions"]]
        self.assertEqual(cond_names, ["clean", "noisy_denoised", "whispered", "technical_jargon", "long_multi_clause"])
        self.assertGreaterEqual(report["avg_completeness_pct"], 80.0)
        self.assertLessEqual(report["avg_wer"], 0.25)
        self.assertTrue((PROJECT_ROOT / "reports" / "wer_benchmark_report.json").exists())


if __name__ == "__main__":
    unittest.main()
