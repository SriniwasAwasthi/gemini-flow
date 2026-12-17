"""
End-to-End & Regression Verification for Post-STT Auto-Learning & Custom Dictionary.
Covers:
- AutoLearner.evaluate_correction edge cases ('srinivas' -> 'Sriniwas', punctuation,
  space continuation, partial suffix edits, single-char edits, Ctrl+Backspace, Delete,
  prefix-divergent 'Shriniwas' vs unrelated words, control-char filtering).
- Hybrid start_post_paste_monitor: keystroke simulation + editable-control snapshot diffing
  (selection-overwrite with 0 backspaces, in-place edits, password field guard).
- Dual persistence across simulated app restart (ConfigManager + VocabEngine),
  VocabEngine middle-entry alias cache invalidation, and thread-safe ConfigManager.
- End-to-end HeadlessGeminiFlowHarness dictation -> auto-learn -> subsequent dictation
  (ASR biasing prompt, Tier-2 custom_vocab, UniversalPipeline, cleanup_level='none').
- SettingsDialog live refresh (notify_dictionary_changed), delete sync to VocabEngine,
  and undo_last_learned.
"""
import os
import sys
import time
import threading
import unittest
import unittest.mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import tests.e2e.e2e_helpers  # noqa: F401
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    HeadlessGeminiFlowHarness,
    MockCloudHTTPRouter,
    build_duration_wav_bytes,
)


class _FakeKeyListener:
    """Captures on_press/on_release callbacks for deterministic keystroke replay."""

    def __init__(self, script_fn):
        self._script_fn = script_fn
        self.stopped = threading.Event()
        self.on_press = None
        self.on_release = None

    def factory(self, on_press=None, on_release=None, **_kwargs):
        self.on_press = on_press
        self.on_release = on_release
        parent = self

        class _ListenerInstance:
            def start(self_inner):
                if parent._script_fn:
                    threading.Thread(
                        target=lambda: parent._script_fn(parent.on_press, parent.on_release),
                        daemon=True,
                    ).start()

            def stop(self_inner):
                parent.stopped.set()

        return _ListenerInstance()


class TestAutoLearnerE2E(IsolatedE2ETestCase):
    """Comprehensive verification of post-STT word-correction auto-learning."""

    def setUp(self):
        super().setUp()
        from app.vocabulary.auto_learner import AutoLearner
        AutoLearner.stop_monitor()
        AutoLearner._last_learned_pair = None

    def tearDown(self):
        from app.vocabulary.auto_learner import AutoLearner
        AutoLearner.stop_monitor()
        AutoLearner._last_learned_pair = None
        super().tearDown()

    # ------------------------------------------------------------------
    # 1. evaluate_correction edge cases
    # ------------------------------------------------------------------
    def test_evaluate_correction_srinivas_full_and_punctuation(self):
        from app.vocabulary.auto_learner import AutoLearner

        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 8, list("Sriniwas")),
            ("srinivas", "Sriniwas"),
        )
        # Trailing punctuation must be stripped rather than rejected
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas."], 8, list("Sriniwas.")),
            ("srinivas", "Sriniwas"),
        )
        # Space + continuation words must not concatenate into "Sriniwasishere"
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 8, list("Sriniwas is here")),
            ("srinivas", "Sriniwas"),
        )

    def test_evaluate_correction_partial_suffix_and_single_char(self):
        from app.vocabulary.auto_learner import AutoLearner

        # Partial suffix edit: backspaced "vas" (3x) and typed "was"
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 3, list("was")),
            ("srinivas", "sriniwas"),
        )
        # Partial suffix edit when original pasted word had trailing '.'
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas."], 4, list("was.")),
            ("srinivas", "sriniwas"),
        )
        # Single-char edit: 1 backspace + 's' on 'srinivaz'
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivaz"], 1, list("s")),
            ("srinivaz", "srinivas"),
        )
        # Delete key or Ctrl+Backspace word delete
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 0, list("Sriniwas"), delete_count=1),
            ("srinivas", "Sriniwas"),
        )
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 0, list("Sriniwas"), word_deleted=True),
            ("srinivas", "Sriniwas"),
        )

    def test_evaluate_correction_prefix_divergent_and_rejections(self):
        from app.vocabulary.auto_learner import AutoLearner

        # Prefix-divergent "Shriniwas" must match "srinivas", not "yesterday" (same length=9!)
        self.assertEqual(
            AutoLearner.evaluate_correction(["I", "saw", "srinivas", "yesterday"], 8, list("Shriniwas")),
            ("srinivas", "Shriniwas"),
        )
        # Unrelated random word must NOT be falsely learned
        self.assertIsNone(
            AutoLearner.evaluate_correction(["Hello", "world"], 5, list("completely"))
        )
        # Zero deletes must NOT trigger keystroke-only learning
        self.assertIsNone(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 0, list("Sriniwas"))
        )
        # Identical replacement must NOT be learned
        self.assertIsNone(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 8, list("srinivas"))
        )
        # Control characters filtered safely
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 8, list("\x16Sriniwas\x1a")),
            ("srinivas", "Sriniwas"),
        )

    # ------------------------------------------------------------------
    # 2. Hybrid start_post_paste_monitor (keystroke + snapshot diff)
    # ------------------------------------------------------------------
    def test_monitor_keystroke_ctrl_chords_punctuation_and_space_boundary(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.vocabulary.vocab_engine import VocabEngine
        from app.intelligence.caret_context_reader import CaretContext

        cfg = self.workspace.create_config({"dictionary": []})
        learned_events = []
        done = threading.Event()

        def _on_learned(sp, rep):
            learned_events.append((sp, rep))
            done.set()

        def _replay(on_press, on_release):
            time.sleep(0.03)
            # Simulate stray Ctrl+V / Ctrl+Z chord (must be ignored)
            on_press(Key.ctrl_l)
            on_press(KeyCode.from_char("\x16"))
            on_press(KeyCode.from_char("\x1a"))
            on_release(Key.ctrl_l)
            # Backspace "srinivas" (8x) and type "Sriniwas." + Space + "today"
            for _ in range(8):
                on_press(Key.backspace)
            for ch in "Sriniwas.":
                on_press(KeyCode.from_char(ch))
            on_press(Key.space)
            for ch in "today":
                on_press(KeyCode.from_char(ch))

        fake = _FakeKeyListener(_replay)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
            AutoLearner.start_post_paste_monitor(
                "Hello srinivas.",
                config_manager=cfg,
                on_learned_callback=_on_learned,
                timeout_seconds=2.0,
                idle_debounce_seconds=0.2,
            )
            self.assertTrue(done.wait(timeout=2.0), "AutoLearner did not learn on Space boundary")

        self.assertEqual(learned_events, [("srinivas", "Sriniwas")])
        self.assertTrue(any(d["spoken"] == "srinivas" and d["replacement"] == "Sriniwas" for d in cfg.get_dictionary()))
        ve = VocabEngine.get_instance()
        self.assertEqual(ve.normalize("hello srinivas"), "Hello Sriniwas")

    def test_monitor_ctrl_backspace_and_delete_key(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.intelligence.caret_context_reader import CaretContext

        cfg = self.workspace.create_config({"dictionary": []})
        learned = []
        done = threading.Event()

        def _replay_ctrl_bs(on_press, on_release):
            time.sleep(0.03)
            on_press(Key.ctrl_l)
            on_press(Key.backspace)
            on_release(Key.ctrl_l)
            for ch in "Sriniwas":
                on_press(KeyCode.from_char(ch))
            on_press(Key.space)

        fake1 = _FakeKeyListener(_replay_ctrl_bs)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake1.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
            AutoLearner.start_post_paste_monitor(
                "Send to srinivas",
                config_manager=cfg,
                on_learned_callback=lambda s, r: (learned.append((s, r)), done.set()),
                timeout_seconds=2.0,
                idle_debounce_seconds=0.15,
            )
            self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(learned, [("srinivas", "Sriniwas")])

        # Now test Key.delete on a fresh correction
        learned2 = []
        done2 = threading.Event()

        def _replay_del(on_press, on_release):
            time.sleep(0.03)
            on_press(Key.delete)
            for ch in "Shriniwas":
                on_press(KeyCode.from_char(ch))

        fake2 = _FakeKeyListener(_replay_del)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake2.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
            AutoLearner.start_post_paste_monitor(
                "Send to srinivas",
                config_manager=cfg,
                on_learned_callback=lambda s, r: (learned2.append((s, r)), done2.set()),
                timeout_seconds=0.8,
                idle_debounce_seconds=0.15,
            )
            self.assertTrue(done2.wait(timeout=2.0))
        self.assertEqual(learned2, [("srinivas", "Shriniwas")])

    def test_monitor_snapshot_diff_selection_overwrite_and_inplace_edit(self):
        from pynput.keyboard import KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.intelligence.caret_context_reader import CaretContext

        cfg = self.workspace.create_config({"dictionary": []})
        learned = []
        done = threading.Event()

        # Selection-overwrite: 0 backspaces, before -> after snapshot diff
        snapshots = [
            CaretContext(is_password=False, preceding_text="Hello srinivas.", following_text="", focused_hwnd=777),
            CaretContext(is_password=False, preceding_text="Hello Sriniwas.", following_text="", focused_hwnd=777),
            CaretContext(is_password=False, preceding_text="Hello Sriniwas.", following_text="", focused_hwnd=777),
        ]

        def _next_ctx(*_args, **_kwargs):
            return snapshots.pop(0) if len(snapshots) > 1 else snapshots[0]

        def _replay_overwrite(on_press, on_release):
            time.sleep(0.03)
            # Zero backspaces! User selected "srinivas" and typed "Sriniwas"
            for ch in "Sriniwas":
                on_press(KeyCode.from_char(ch))

        fake = _FakeKeyListener(_replay_overwrite)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", side_effect=_next_ctx):
            AutoLearner.start_post_paste_monitor(
                "Hello srinivas.",
                config_manager=cfg,
                on_learned_callback=lambda s, r: (learned.append((s, r)), done.set()),
                timeout_seconds=1.5,
                idle_debounce_seconds=0.15,
            )
            self.assertTrue(done.wait(timeout=2.0))

        self.assertEqual(learned, [("srinivas", "Sriniwas")])

        # Direct diff_snapshots checks: in-place 2-char edit + continuation, and non-edit continuation
        self.assertEqual(
            AutoLearner.diff_snapshots("Meet srinivas at noon", "Meet Sriniwas at noon today", "Meet srinivas at noon"),
            ("srinivas", "Sriniwas"),
        )
        self.assertIsNone(
            AutoLearner.diff_snapshots("Hello srinivas.", "Hello srinivas. How are you?", "Hello srinivas.")
        )

    def test_monitor_password_field_never_inspected_or_learned(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner

        cfg = self.workspace.create_config({"dictionary": []})
        learned = []

        def _replay(on_press, on_release):
            for _ in range(8):
                on_press(Key.backspace)
            for ch in "Sriniwas":
                on_press(KeyCode.from_char(ch))

        fake = _FakeKeyListener(_replay)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=True), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context") as mock_get_ctx:
            AutoLearner.start_post_paste_monitor(
                "Hello srinivas",
                config_manager=cfg,
                on_learned_callback=lambda s, r: learned.append((s, r)),
                timeout_seconds=0.4,
            )
            if AutoLearner._active_monitor_thread:
                AutoLearner._active_monitor_thread.join(timeout=1.5)
            mock_get_ctx.assert_not_called()

        self.assertEqual(learned, [])
        self.assertFalse(any(d["spoken"] == "srinivas" for d in cfg.get_dictionary()))

    # ------------------------------------------------------------------
    # 3. Persistence, VocabEngine cache invalidation & ConfigManager locking
    # ------------------------------------------------------------------
    def test_vocab_engine_middle_entry_cache_invalidation_and_whisper_prompt_priority(self):
        from app.vocabulary.vocab_engine import VocabEngine

        self.workspace.create_config()
        ve = VocabEngine.get_instance()
        ve.add_entry("AlphaTerm", aliases=["alpha term"], category="Technical")
        ve.add_entry("Sriniwas", aliases=["srinivas"], category="Technical")
        ve.add_entry("ZetaTerm", aliases=["zeta term"], category="Technical")

        # Warm the compiled regex cache
        self.assertEqual(ve.normalize("hello srinivas"), "Hello Sriniwas")
        # Mutate the middle entry in-place (same len(entries), same first/last id)
        ve.add_pair("shree niwas", "Sriniwas")
        self.assertEqual(ve.normalize("hello shree niwas"), "Hello Sriniwas")

        # User/auto-learned entries must precede built-in defaults in get_whisper_prompt()
        wp = ve.get_whisper_prompt()
        self.assertIn("Sriniwas", wp)
        self.assertLess(wp.index("Sriniwas"), wp.index("Antigravity"))

    def test_persistence_across_simulated_restart_and_concurrent_config_writes(self):
        from app.config import ConfigManager
        from app.vocabulary.vocab_engine import VocabEngine

        cfg = self.workspace.create_config({
            "dictionary": [],
            "custom_dictionary": [{"spoken": "oldword", "replacement": "OldWord"}],
        })
        cfg.add_dictionary_pair("srinivas", "Sriniwas")
        VocabEngine.get_instance().add_pair("srinivas", "Sriniwas")

        # Concurrent config mutations must not raise or corrupt config.json
        errors = []

        def _worker(idx):
            try:
                for j in range(5):
                    cfg.set(f"worker_k_{idx}_{j}", j)
                    cfg.get_dictionary()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])

        # Simulated restart: drop singletons and reload from disk
        ConfigManager._instance = None
        VocabEngine._cached_instance = None

        cfg2 = ConfigManager.get_instance()
        ve2 = VocabEngine.get_instance()
        self.assertTrue(any(d["spoken"] == "srinivas" and d["replacement"] == "Sriniwas" for d in cfg2.get_dictionary()))
        self.assertEqual(ve2.normalize("send to srinivas"), "Send to Sriniwas")
        self.assertIn("Sriniwas", ve2.get_whisper_prompt())

        # Removing an item from custom_dictionary must not resurrect
        self.assertTrue(cfg2.remove_dictionary_pair("oldword", "OldWord"))
        self.assertFalse(any(d["spoken"] == "oldword" for d in cfg2.get_dictionary()))

    # ------------------------------------------------------------------
    # 4. End-to-End Headless Dictation -> Learn -> Next Dictation Applied
    # ------------------------------------------------------------------
    def test_end_to_end_dictation_auto_learn_and_subsequent_application(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.vocabulary.vocab_engine import VocabEngine
        from app.transcription.universal_pipeline import UniversalPipeline
        from app.intelligence.caret_context_reader import CaretContext

        cfg = self.workspace.create_config({
            "api_key": "",
            "groq_api_key": "gsk_test_mock_key_12345",
            "model_name": "groq-whisper-turbo",
            "model_mode": "groq-whisper-turbo",
            "asr_provider": "groq",
            "cleanup_level": "light",
            "mode_preset": "quick_grammar",
            "dictionary": [],
            "auto_learn_enabled": True,
        })
        harness = HeadlessGeminiFlowHarness(cfg)
        wav = build_duration_wav_bytes(1.0)

        # Dictation 1: ASR outputs "hello srinivas" -> pasted, then user corrects to "Sriniwas"
        learned_done = threading.Event()
        orig_start = AutoLearner.start_post_paste_monitor

        def _replay(on_press, on_release):
            time.sleep(0.03)
            for _ in range(8):
                on_press(Key.backspace)
            for ch in "Sriniwas":
                on_press(KeyCode.from_char(ch))
            on_press(Key.space)

        fake = _FakeKeyListener(_replay)

        def _wrapped_start(pasted_text, config_manager, on_learned_callback=None, **_kwargs):
            def _cb(sp, rep):
                if on_learned_callback:
                    on_learned_callback(sp, rep)
                learned_done.set()

            return orig_start(
                pasted_text,
                config_manager=config_manager,
                on_learned_callback=_cb,
                timeout_seconds=2.0,
                idle_debounce_seconds=0.15,
            )

        routes1 = {
            "groq_asr": {"text": "hello srinivas"},
            "groq_chat": {"choices": [{"message": {"content": "Hello srinivas."}}]},
        }
        with MockCloudHTTPRouter(routes1), \
             unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()), \
             unittest.mock.patch.object(AutoLearner, "start_post_paste_monitor", side_effect=_wrapped_start):
            sig1 = harness.run_full_dictation(wav, 1.0)
            self.assertIn("srinivas", sig1[1])
            self.assertTrue(learned_done.wait(timeout=2.5), "AutoLearner did not complete after dictation 1")

        self.assertTrue(any("Learned: 'Sriniwas'" in msg for _, msg in harness.app.hud.events))

        # Dictation 2: Subsequent dictation emits "send email to srinivas"
        # Verify ASR prompt + Tier-2 custom_vocab both include "Sriniwas", and final pasted output has "Sriniwas"
        routes2 = {
            "groq_asr": {"text": "send email to srinivas"},
            "groq_chat": {"choices": [{"message": {"content": "Send email to srinivas."}}]},
        }
        with MockCloudHTTPRouter(routes2) as router2:
            sig2 = harness.run_full_dictation(wav, 1.0)

        self.assertIn("Sriniwas", sig2[1])
        self.assertEqual(sig2[1], "Send email to Sriniwas.")

        asr_reqs = router2.requests_for("groq_asr")
        self.assertTrue(asr_reqs)
        self.assertIn("Sriniwas", (asr_reqs[0].data or {}).get("prompt", ""))

        chat_reqs = router2.requests_for("groq_chat")
        self.assertTrue(chat_reqs)
        sys_msg = chat_reqs[0].json_body["messages"][0]["content"]
        self.assertIn("Sriniwas", sys_msg)

        # Also verify cleanup_level="none" applies the auto-learned dictionary word
        raw_pass = UniversalPipeline(cfg).process(
            "hello srinivas",
            cleanup_level="none",
            dictionary=cfg.get_dictionary(),
        )
        self.assertEqual(raw_pass, "hello Sriniwas")
        self.assertIn("Sriniwas", VocabEngine.get_instance().get_whisper_prompt())

    # ------------------------------------------------------------------
    # 5. SettingsDialog live refresh, delete sync, & undo
    # ------------------------------------------------------------------
    def test_settings_dialog_live_refresh_delete_sync_and_undo(self):
        from PyQt6.QtWidgets import QApplication
        from app.gemini_engine import GeminiEngine
        from app.ui.settings_dialog import SettingsDialog
        from app.vocabulary.auto_learner import AutoLearner
        from app.vocabulary.vocab_engine import VocabEngine

        _qapp = QApplication.instance() or QApplication([])
        cfg = self.workspace.create_config({"dictionary": []})
        harness = HeadlessGeminiFlowHarness(cfg)
        gem = GeminiEngine(api_key="")
        dlg = SettingsDialog(cfg, gem, main_app=harness.app)
        harness.app.settings_dialog = dlg
        harness.app.signals.dictionary_learned.connect(harness.app._on_dictionary_learned)

        try:
            # Simulate AutoLearner saving a pair and emitting WorkerSignals.dictionary_learned
            cfg.add_dictionary_pair("srinivas", "Sriniwas")
            VocabEngine.get_instance().add_pair("srinivas", "Sriniwas")
            AutoLearner._last_learned_pair = ("srinivas", "Sriniwas")

            harness.app.signals.dictionary_learned.emit("srinivas", "Sriniwas")
            _qapp.processEvents()
            dict_rows = [
                (
                    dlg.dict_table.item(r, 0).text(),
                    dlg._dict_target_pills[r].text() if hasattr(dlg, "_dict_target_pills") and r in dlg._dict_target_pills else dlg.dict_table.item(r, 1).text(),
                )
                for r in range(dlg.dict_table.rowCount())
            ]
            self.assertIn(("srinivas", "Sriniwas"), dict_rows)
            vocab_terms = [dlg.vocab_table.item(r, 0).text() for r in range(dlg.vocab_table.rowCount())]
            self.assertIn("Sriniwas", vocab_terms)

            # Undo Last Learned button handler reverts both ConfigManager & VocabEngine and refreshes tables
            dlg._undo_last_auto_learned()
            self.assertFalse(any(d["spoken"] == "srinivas" for d in cfg.get_dictionary()))
            self.assertFalse(any(e.canonical_term == "Sriniwas" for e in VocabEngine.get_instance().entries))
            dict_rows_after_undo = [
                (
                    dlg.dict_table.item(r, 0).text(),
                    dlg._dict_target_pills[r].text() if hasattr(dlg, "_dict_target_pills") and r in dlg._dict_target_pills else dlg.dict_table.item(r, 1).text(),
                )
                for r in range(dlg.dict_table.rowCount())
            ]
            self.assertNotIn(("srinivas", "Sriniwas"), dict_rows_after_undo)

            # Re-add and delete via Custom Dictionary UI -> must also remove from VocabEngine
            cfg.add_dictionary_pair("srinivas", "Sriniwas")
            VocabEngine.get_instance().add_pair("srinivas", "Sriniwas")
            dlg.notify_dictionary_changed()
            target_row = next(
                r for r in range(dlg.dict_table.rowCount())
                if dlg.dict_table.item(r, 0).text() == "srinivas"
            )
            dlg.dict_table.setCurrentCell(target_row, 0)
            dlg._delete_dict_entry()

            self.assertFalse(any(d["spoken"] == "srinivas" for d in cfg.get_dictionary()))
            self.assertFalse(any(e.canonical_term == "Sriniwas" for e in VocabEngine.get_instance().entries))
            self.assertEqual(VocabEngine.get_instance().normalize("hello srinivas"), "Hello srinivas")
        finally:
            if hasattr(dlg, "live_sync_timer") and dlg.live_sync_timer:
                dlg.live_sync_timer.stop()
            dlg.close()
            dlg.deleteLater()

    # ------------------------------------------------------------------
    # 6. Iteration 2 Regression Guards (Challenges 1-3 & Reviewer #2)
    # ------------------------------------------------------------------
    def test_partial_suffix_not_preempted_by_similar_prior_word_or_fragment(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.intelligence.caret_context_reader import CaretContext

        # Direct evaluate_correction checks (Challenges 1.3b & 1.3d)
        self.assertEqual(
            AutoLearner.evaluate_correction(["The", "data", "has", "srinivas"], 3, list("was")),
            ("srinivas", "sriniwas"),
        )
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 5, list("niwas")),
            ("srinivas", "sriniwas"),
        )

        # Full start_post_paste_monitor replay for both cases in non-WM_GETTEXT app
        for pasted, bs_count, typed in [
            ("The data has srinivas", 3, "was"),
            ("Hello srinivas", 5, "niwas"),
        ]:
            cfg = self.workspace.create_config({"dictionary": []})
            learned = []
            done = threading.Event()

            def _make_replay(n_bs, text):
                def _replay(on_press, on_release):
                    time.sleep(0.03)
                    for _ in range(n_bs):
                        on_press(Key.backspace)
                    for ch in text:
                        on_press(KeyCode.from_char(ch))
                    on_press(Key.space)
                return _replay

            fake = _FakeKeyListener(_make_replay(bs_count, typed))
            with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
                 unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
                 unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
                AutoLearner.start_post_paste_monitor(
                    pasted,
                    config_manager=cfg,
                    on_learned_callback=lambda s, r: (learned.append((s, r)), done.set()),
                    timeout_seconds=2.0,
                    idle_debounce_seconds=0.15,
                )
                self.assertTrue(done.wait(timeout=2.0), f"Timed out waiting for {pasted} -> {typed}")

            self.assertEqual(learned, [("srinivas", "sriniwas")])
            self.assertTrue(any(d["spoken"] == "srinivas" and d["replacement"] == "sriniwas" for d in cfg.get_dictionary()))

    def test_arrow_navigation_without_snapshot_prevents_midword_corruption(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.intelligence.caret_context_reader import CaretContext

        # Direct evaluate_correction with cursor_moved=True rejects partial suffix & fragment edits
        self.assertIsNone(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 1, list("w"), cursor_moved=True)
        )
        self.assertIsNone(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 5, list("niwas"), cursor_moved=True)
        )
        # Full-word replacement after cursor navigation still succeeds
        self.assertEqual(
            AutoLearner.evaluate_correction(["Hello", "srinivas"], 8, list("Sriniwas"), cursor_moved=True),
            ("srinivas", "Sriniwas"),
        )

        # Monitor replay: Left, Left, Backspace, 'w', Space without WM_GETTEXT snapshot -> learns nothing
        cfg = self.workspace.create_config({"dictionary": []})
        learned = []

        def _replay_midword(on_press, on_release):
            time.sleep(0.03)
            on_press(Key.left)
            on_press(Key.left)
            on_press(Key.backspace)
            on_press(KeyCode.from_char("w"))
            on_press(Key.space)

        fake = _FakeKeyListener(_replay_midword)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
            AutoLearner.start_post_paste_monitor(
                "Hello srinivas",
                config_manager=cfg,
                on_learned_callback=lambda s, r: learned.append((s, r)),
                timeout_seconds=1.0,
                idle_debounce_seconds=0.15,
            )
            if AutoLearner._active_monitor_thread:
                AutoLearner._active_monitor_thread.join(timeout=2.0)

        self.assertEqual(learned, [])
        self.assertFalse(any(d["spoken"].lower() == "srinivas" for d in cfg.get_dictionary()))
        self.assertFalse(any("sriniv" in d["spoken"].lower() or "sriniv" in d["replacement"].lower() for d in cfg.get_dictionary()))

    def test_focus_switch_mid_typing_blocks_cross_window_learning(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.intelligence.caret_context_reader import CaretContext

        cfg = self.workspace.create_config({"dictionary": []})
        learned = []
        fg_state = {"hwnd": 1001}

        def _replay_before_focus_switch(on_press, on_release):
            time.sleep(0.03)
            for _ in range(8):
                on_press(Key.backspace)
            for ch in "Sriniwas":
                on_press(KeyCode.from_char(ch))
            # Focus switches to another window BEFORE Space/boundary_ready
            fg_state["hwnd"] = 2002

        fake = _FakeKeyListener(_replay_before_focus_switch)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
             unittest.mock.patch("app.vocabulary.auto_learner._get_foreground_hwnd", side_effect=lambda: fg_state["hwnd"]), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
            AutoLearner.start_post_paste_monitor(
                "Hello srinivas",
                config_manager=cfg,
                on_learned_callback=lambda s, r: learned.append((s, r)),
                timeout_seconds=2.0,
                idle_debounce_seconds=0.25,
            )
            if AutoLearner._active_monitor_thread:
                AutoLearner._active_monitor_thread.join(timeout=2.0)

        self.assertEqual(learned, [])
        self.assertFalse(any(d["spoken"].lower() == "srinivas" for d in cfg.get_dictionary()))
        self.assertFalse(any("sriniv" in d["spoken"].lower() or "sriniv" in d["replacement"].lower() for d in cfg.get_dictionary()))

    def test_title_prefix_after_ctrl_backspace_and_continuation_preserved(self):
        from pynput.keyboard import Key, KeyCode
        from app.vocabulary.auto_learner import AutoLearner
        from app.intelligence.caret_context_reader import CaretContext

        cfg = self.workspace.create_config({"dictionary": []})
        learned = []
        done = threading.Event()

        def _replay_title_prefix(on_press, on_release):
            time.sleep(0.03)
            on_press(Key.ctrl_l)
            on_press(Key.backspace)
            on_release(Key.ctrl_l)
            for ch in "Mr.":
                on_press(KeyCode.from_char(ch))
            on_press(Key.space)
            for ch in "Sriniwas":
                on_press(KeyCode.from_char(ch))
            on_press(Key.space)

        fake = _FakeKeyListener(_replay_title_prefix)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
            AutoLearner.start_post_paste_monitor(
                "Hello srinivas",
                config_manager=cfg,
                on_learned_callback=lambda s, r: (learned.append((s, r)), done.set()),
                timeout_seconds=2.0,
                idle_debounce_seconds=0.15,
            )
            self.assertTrue(done.wait(timeout=2.0), "AutoLearner did not learn after Mr. Sriniwas")

        self.assertEqual(learned, [("srinivas", "Sriniwas")])

        # Verify normal multi-word continuation ("Sriniwas please review") still learns ("srinivas", "Sriniwas")
        cfg2 = self.workspace.create_config({"dictionary": []})
        learned2 = []
        done2 = threading.Event()

        def _replay_continuation(on_press, on_release):
            time.sleep(0.03)
            for _ in range(8):
                on_press(Key.backspace)
            for ch in "Sriniwas":
                on_press(KeyCode.from_char(ch))
            on_press(Key.space)
            for ch in "please review":
                on_press(KeyCode.from_char(ch))

        fake2 = _FakeKeyListener(_replay_continuation)
        with unittest.mock.patch("app.vocabulary.auto_learner.keyboard.Listener", side_effect=fake2.factory), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=False), \
             unittest.mock.patch("app.intelligence.caret_context_reader.CaretContextReader.get_context", return_value=CaretContext()):
            AutoLearner.start_post_paste_monitor(
                "Hello srinivas",
                config_manager=cfg2,
                on_learned_callback=lambda s, r: (learned2.append((s, r)), done2.set()),
                timeout_seconds=2.0,
                idle_debounce_seconds=0.15,
            )
            self.assertTrue(done2.wait(timeout=2.0), "AutoLearner did not learn on Sriniwas please review")

        self.assertEqual(learned2, [("srinivas", "Sriniwas")])

    def test_settings_dialog_add_dict_entry_deduplicates_spoken_key(self):
        from PyQt6.QtWidgets import QApplication, QDialog
        from app.gemini_engine import GeminiEngine
        from app.ui.settings_dialog import SettingsDialog
        from app.vocabulary.vocab_engine import VocabEngine

        _qapp = QApplication.instance() or QApplication([])
        cfg = self.workspace.create_config({"dictionary": [{"spoken": "srinivas", "replacement": "OldSpelled"}]})
        VocabEngine.get_instance().add_pair("srinivas", "OldSpelled")
        gem = GeminiEngine(api_key="")
        dlg = SettingsDialog(cfg, gem)

        try:
            mock_dialog = unittest.mock.MagicMock()
            mock_dialog.exec.return_value = QDialog.DialogCode.Accepted
            mock_dialog.get_data.return_value = {"spoken": "srinivas", "replacement": "Sriniwas"}

            with unittest.mock.patch("app.ui.settings_dialog.DictEditDialog", return_value=mock_dialog):
                dlg._add_dict_entry()

            entries = [d for d in cfg.get_dictionary() if d["spoken"].lower() == "srinivas"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["replacement"], "Sriniwas")
            raw_list = [d for d in (cfg.get("dictionary") or []) if d.get("spoken", "").lower() == "srinivas"]
            self.assertEqual(len(raw_list), 1)
            self.assertEqual(VocabEngine.get_instance().normalize("hello srinivas"), "Hello Sriniwas")
        finally:
            if hasattr(dlg, "live_sync_timer") and dlg.live_sync_timer:
                dlg.live_sync_timer.stop()
            dlg.close()
            dlg.deleteLater()


if __name__ == "__main__":
    unittest.main(verbosity=2)
