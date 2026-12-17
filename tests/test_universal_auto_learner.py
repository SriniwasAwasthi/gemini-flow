"""
Worst-case, Security, Privacy, Phonetic, Phrase-Diff, App-Scoping, and Undo tests
for the Universal Hybrid Auto-Learner (#1 + #2 + #3 + #4 + #5).
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.e2e.e2e_helpers  # noqa: F401
from tests.e2e.e2e_helpers import IsolatedE2ETestCase
from app.vocabulary.auto_learner import AutoLearner
from app.vocabulary.vocab_engine import VocabEngine, phonetic_key
from app.transcription.universal_pipeline import UniversalPipeline
from app.transcription.engine import UnifiedTranscriptionEngine


class TestUniversalHybridAutoLearner(IsolatedE2ETestCase):
    def setUp(self):
        super().setUp()
        AutoLearner.stop_monitor()
        AutoLearner._last_learned_pair = None
        AutoLearner._learned_history.clear()
        AutoLearner._pending_candidates.clear()
        VocabEngine._cached_instance = None

    def tearDown(self):
        AutoLearner.stop_monitor()
        AutoLearner._last_learned_pair = None
        AutoLearner._learned_history.clear()
        AutoLearner._pending_candidates.clear()
        super().tearDown()

    def test_phonetic_key_and_variant_normalization_with_priority_biasing(self):
        self.assertEqual(phonetic_key("srinivas"), phonetic_key("Sriniwas"))
        self.assertEqual(phonetic_key("shrinivas"), phonetic_key("Sriniwas"))
        self.assertEqual(phonetic_key("sreenivas"), phonetic_key("Sriniwas"))

        cfg = self.workspace.create_config({"dictionary": []})
        ve = VocabEngine.get_instance()
        ve.add_pair("srinivas", "Sriniwas", auto_learned=True)

        # Phonetic variants never seen literally still resolve to Sriniwas
        self.assertEqual(ve.normalize("send email to shrinivas"), "Send email to Sriniwas")
        self.assertEqual(ve.normalize("meet sreenivas tomorrow"), "Meet Sriniwas tomorrow")

        # Auto-learned terms are pinned at the very front of Whisper prompt & biasing terms
        wp = ve.get_whisper_prompt()
        self.assertTrue(wp.startswith("Vocabulary: Sriniwas"))
        terms = UnifiedTranscriptionEngine(config_manager=cfg)._build_biasing_terms(max_terms=10)
        self.assertEqual(terms[0], "Sriniwas")

    def test_confirmation_gate_prevents_worst_case_false_learning(self):
        cfg = self.workspace.create_config({"dictionary": []})

        # 1. High-similarity / case fix -> instant learn (1 confirmation)
        promoted1, c1 = AutoLearner._record_or_confirm("srinivas", "Sriniwas", "global", cfg)
        self.assertTrue(promoted1)
        self.assertEqual(c1, 1)

        # 2. Multi-word phrase / grammar correction -> staged on 1st occurrence, promoted on 2nd
        promoted_p1, cp1 = AutoLearner._record_or_confirm("I go yesterday", "I went yesterday", "prose", cfg)
        self.assertFalse(promoted_p1)
        self.assertEqual(cp1, 1)

        promoted_p2, cp2 = AutoLearner._record_or_confirm("I go yesterday", "I went yesterday", "prose", cfg)
        self.assertTrue(promoted_p2)
        self.assertEqual(cp2, 2)

        # 3. Low-similarity single-word rephrase -> staged on 1st occurrence
        promoted_low, cl1 = AutoLearner._record_or_confirm("apple", "apricot", "prose", cfg)
        self.assertFalse(promoted_low)
        self.assertEqual(cl1, 1)

    def test_multi_word_phrase_snapshot_and_keystroke_diff(self):
        # Snapshot diff for 2-4 word grammatical/tense correction
        pair_snap = AutoLearner.diff_snapshots(
            "Yesterday I go home early",
            "Yesterday I went home early",
            "Yesterday I go home early",
        )
        self.assertIsNotNone(pair_snap)
        self.assertEqual(pair_snap, ("go", "went"))

        pair_multi = AutoLearner.diff_snapshots(
            "Please revert back to me soon",
            "Please reply to me soon",
            "Please revert back to me soon",
        )
        self.assertEqual(pair_multi, ("revert back", "reply"))

        # Keystroke-only worst-case fallback (no snapshot available in browsers/Electron/terminals)
        pair_keys = AutoLearner.evaluate_correction(
            ["Please", "revert", "back"],
            backspace_count=11,
            typed_chars=list("reply today"),
            word_deleted=True,
        )
        self.assertEqual(pair_keys, ("revert back", "reply today"))

    def test_app_scoping_isolates_code_vs_prose_rules(self):
        cfg = self.workspace.create_config({"dictionary": []})
        self.assertEqual(
            AutoLearner.resolve_app_scope(app_name="Visual Studio Code", app_category="code", spoken="user id", replacement="userId"),
            "code",
        )
        self.assertEqual(
            AutoLearner.resolve_app_scope(app_name="Gmail", app_category="email", spoken="revert back", replacement="reply"),
            "prose",
        )

        cfg.add_dictionary_pair("user id", "userId", app_scope="code", auto_learned=True)
        cfg.add_dictionary_pair("revert back", "reply", app_scope="prose", auto_learned=True)
        cfg.add_dictionary_pair("srinivas", "Sriniwas", app_scope="global", auto_learned=True)

        pipe = UniversalPipeline(cfg)
        # In VS Code: 'user id' -> 'userId' and global 'srinivas' -> 'Sriniwas', while prose-only 'revert back' stays intact
        out_code = pipe.process(
            "check user id for srinivas and revert back",
            cleanup_level="none",
            app_name="Visual Studio Code",
            app_category="code",
        )
        self.assertIn("userId", out_code)
        self.assertIn("Sriniwas", out_code)
        self.assertIn("revert back", out_code)

        # In Gmail: 'revert back' -> 'reply' and global 'srinivas' -> 'Sriniwas', while code-only 'user id' stays prose
        out_prose = pipe.process(
            "please revert back to srinivas about user id",
            cleanup_level="none",
            app_name="Gmail",
            app_category="email",
        )
        self.assertIn("reply", out_prose)
        self.assertIn("Sriniwas", out_prose)
        self.assertIn("user id", out_prose)

    def test_security_and_privacy_rejects_secrets_and_pii(self):
        self.assertTrue(AutoLearner.is_sensitive_correction("token", "gsk_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234"))
        self.assertTrue(AutoLearner.is_sensitive_correction("key", "AIzaSyD1234567890abcdefGHIJK"))
        self.assertTrue(AutoLearner.is_sensitive_correction("auth", "Bearer eyJhbGciOiJIUzI1NiJ9.payload"))
        self.assertTrue(AutoLearner.is_sensitive_correction("ssn", "123-45-6789"))
        self.assertTrue(AutoLearner.is_sensitive_correction("secret", "a1b2c3d4e5f6g7h8i9j0k1l2m3n4"))
        self.assertFalse(AutoLearner.is_sensitive_correction("srinivas", "Sriniwas"))

    def test_safety_net_undo_history_stack_reverts_cleanly(self):
        cfg = self.workspace.create_config({"dictionary": []})
        cfg.add_dictionary_pair("srinivas", "Sriniwas", app_scope="global", auto_learned=True)
        VocabEngine.get_instance().add_pair("srinivas", "Sriniwas", app_scope="global", auto_learned=True)
        cfg.add_dictionary_pair("user id", "userId", app_scope="code", auto_learned=True)
        VocabEngine.get_instance().add_pair("user id", "userId", app_scope="code", auto_learned=True)

        AutoLearner._learned_history = [("srinivas", "Sriniwas", "global"), ("user id", "userId", "code")]
        AutoLearner._last_learned_pair = ("user id", "userId")

        self.assertTrue(AutoLearner.undo_last_learned(cfg))
        self.assertFalse(any(d["spoken"] == "user id" for d in cfg.get_dictionary()))
        self.assertTrue(any(d["spoken"] == "srinivas" for d in cfg.get_dictionary()))

        self.assertTrue(AutoLearner.undo_last_learned(cfg))
        self.assertFalse(any(d["spoken"] == "srinivas" for d in cfg.get_dictionary()))
        self.assertFalse(AutoLearner.undo_last_learned(cfg))


if __name__ == "__main__":
    unittest.main()
