"""
Regression tests for Vocabulary Engine input capture, category preservation,
SafeComboBox popup/wheel behavior, and Live Normalization Sandbox rendering.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.e2e.e2e_helpers  # noqa: F401
from tests.e2e.e2e_helpers import IsolatedE2ETestCase
from PyQt6.QtCore import Qt, QPointF
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLabel

from app.vocabulary.vocab_engine import (
    VocabEngine,
    VocabularyEngine,
    VocabularyEntry,
    parse_aliases,
    infer_vocab_category,
)
from app.ui.settings_dialog import VocabEditDialog, SafeComboBox, SettingsDialog, FlowLayout


class TestVocabularyDialogAndNormalization(IsolatedE2ETestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        VocabularyEngine._cached_instance = None

    def tearDown(self):
        VocabularyEngine._cached_instance = None
        super().tearDown()

    def test_parse_aliases_handles_period_semicolon_pipe_and_preserves_dots(self):
        self.assertEqual(
            parse_aliases("text tags. test tags, text tag, test tag"),
            ["text tags", "test tags", "text tag", "test tag"],
        )
        self.assertEqual(
            parse_aliases("node.js; next.js | v2.0, Dr. Smith, test tags."),
            ["node.js", "next.js", "v2.0", "Dr. Smith", "test tags"],
        )
        self.assertEqual(
            parse_aliases(["text tags. test tags", "text tag", "TEXT TAG"]),
            ["text tags", "test tags", "text tag"],
        )

    def test_category_inference_avoids_custom_for_technical_and_programming_terms(self):
        self.assertEqual(infer_vocab_category("Tech Stacks", ["text tags"]), "Technical")
        self.assertEqual(infer_vocab_category("FastAPI", ["fast api"]), "Programming")
        self.assertEqual(infer_vocab_category("userId", ["user id"], app_scope="code"), "Programming")

        ve = VocabularyEngine.get_instance()
        e1 = ve.add_entry("Tech Stacks", ["text tags. test tags, text tag, test tag"])
        self.assertIsNotNone(e1)
        self.assertEqual(e1.category, "Technical")
        self.assertEqual(e1.aliases, ["text tags", "test tags", "text tag", "test tag"])

        e2 = ve.add_entry("FastAPI", ["fast api"])
        self.assertIsNotNone(e2)
        self.assertEqual(e2.category, "Programming")

        # Explicit Custom category is still preserved when intentionally chosen
        e3 = ve.add_entry("MyCustomBrand", ["my custom brand"], category="Custom")
        self.assertIsNotNone(e3)
        self.assertEqual(e3.category, "Custom")

        # Missing category in serialized JSON recovers cleanly instead of defaulting to Custom
        loaded = VocabularyEntry.from_dict({"canonical_term": "Docker", "aliases": ["docker container"]})
        self.assertEqual(loaded.category, "Programming")

        # learn_correction_pair works and maps code scope to Programming
        self.assertTrue(ve.learn_correction_pair("my var", "myVar", app_scope="code"))
        learned = next(e for e in ve.entries if e.canonical_term == "myVar")
        self.assertEqual(learned.category, "Programming")

    def test_normalize_handles_split_aliases_symbols_and_update_entry(self):
        ve = VocabularyEngine.get_instance()
        entry = ve.add_entry(
            canonical_term="Tech Stacks",
            aliases=["text tags. test tags", "text tag", "test tag"],
            category="Technical",
            notes="Please provide the text tags to be used in this application.",
        )
        self.assertEqual(
            ve.normalize("Please provide the text tags to be used in this application."),
            "Please provide the Tech Stacks to be used in this application.",
        )
        self.assertEqual(
            ve.normalize("Check test tags and text tag in the repo."),
            "Check Tech Stacks and Tech Stacks in the repo.",
        )

        # Symbol boundary terms like C++, C#, and .NET normalize accurately
        ve.add_entry("C++", ["cpp"], category="Programming")
        ve.add_entry("C#", ["c sharp"], category="Programming")
        ve.add_entry(".NET", ["dot net"], category="Programming")
        self.assertEqual(
            ve.normalize("we build with c++ and dot net and c sharp"),
            "We build with C++ and .NET and C#",
        )

        # update_entry persists category, notes (including clearing), and recomputes phonetic keys
        ok = ve.update_entry(
            entry.id,
            {
                "canonical_term": "TechStack",
                "aliases": "text tags, test tags",
                "category": "Programming",
                "notes": "",
                "enabled": True,
            },
        )
        self.assertTrue(ok)
        reloaded = VocabularyEngine(vocab_file=ve.file_path)
        updated = next(e for e in reloaded.entries if e.id == entry.id)
        self.assertEqual(updated.canonical_term, "TechStack")
        self.assertEqual(updated.category, "Programming")
        self.assertEqual(updated.notes, "")
        self.assertEqual(updated.aliases, ["text tags", "test tags"])
        self.assertTrue(updated.phonetic_keys)

    def test_vocab_edit_dialog_captures_data_and_safe_combobox_prevents_misselection(self):
        dlg = VocabEditDialog(
            canonical="Tech Stacks",
            aliases="text tags. test tags, text tag, test tag",
            category="technical",
            enabled=True,
            notes="Please provide the text tags to be used in this application.",
        )
        data = dlg.get_data()
        self.assertEqual(data["canonical_term"], "Tech Stacks")
        self.assertEqual(data["aliases"], ["text tags", "test tags", "text tag", "test tag"])
        self.assertEqual(data["category"], "Technical")
        self.assertTrue(data["enabled"])
        self.assertEqual(data["notes"], "Please provide the text tags to be used in this application.")
        self.assertIn("&&", dlg.cb_enabled.text())

        # SafeComboBox ignores wheel events while closed so scrolling doesn't shift Technical -> Custom
        combo = dlg.category_combo
        combo.setCurrentText("Technical")
        wheel_ev = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPointF(0, -120).toPoint(),
            QPointF(0, -120).toPoint(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        combo.wheelEvent(wheel_ev)
        self.assertEqual(combo.currentText(), "Technical")

        # SafeComboBox closes immediately when an item is activated (does not trap open over Notes field)
        dlg.show()
        self._app.processEvents()
        combo.showPopup()
        self._app.processEvents()
        self.assertTrue(combo.view().isVisible())
        combo._mark_item_activated(0)
        combo.hidePopup()
        self._app.processEvents()
        self.assertFalse(combo.view().isVisible())
        dlg.close()

        # Add mode auto-categorizes programming terms cleanly while respecting user overrides
        add_dlg = VocabEditDialog()
        add_dlg.canonical_input.setText("TypeScript")
        self.assertEqual(add_dlg.get_data()["category"], "Programming")
        add_dlg._on_category_user_selected(0)
        add_dlg.category_combo.setCurrentText("Technical")
        add_dlg.canonical_input.setText("PyTorch")
        self.assertEqual(add_dlg.get_data()["category"], "Technical")

    def test_sandbox_pills_highlight_only_actual_bounded_terms(self):
        ve = VocabularyEngine.get_instance()
        ve.add_entry(
            canonical_term="Tech Stacks",
            aliases=["text tags. test tags", "text tag", "test tag"],
            category="Technical",
            enabled=True,
        )
        # Simulate an auto-learned lowercase common word that should NOT falsely highlight in raw text
        ve.add_pair("This", "this", category="Technical", auto_learned=True)

        class _FakeHost(SettingsDialog.__bases__[0]):
            pass

        host = _FakeHost()
        host.theme_mode = "dark"
        host.vocab_test_pills_host = host
        host.vocab_test_flow = FlowLayout(host)

        raw = "Please provide the text tags to be used in this application."
        norm = ve.normalize(raw)
        self.assertEqual(norm, "Please provide the Tech Stacks to be used in this application.")

        SettingsDialog._render_vocab_sandbox_pills(host, raw, norm, ve)
        labels = [
            host.vocab_test_flow.itemAt(i).widget()
            for i in range(host.vocab_test_flow.count())
        ]
        pill_texts = [lbl.text() for lbl in labels if isinstance(lbl, QLabel) and "rgba(56, 189, 248" in lbl.styleSheet()]
        self.assertEqual(pill_texts, ["Tech Stacks"])
        self.assertNotIn("this", pill_texts)

    def test_settings_dialog_add_and_edit_vocab_roundtrip(self):
        cfg = self.workspace.create_config()
        from app.gemini_engine import GeminiEngine
        gem = GeminiEngine(api_key="")
        sd = SettingsDialog(cfg, gem)
        try:
            sd._on_vocab_category_clicked("Programming")
            with patch("app.ui.settings_dialog.VocabEditDialog") as MockDlg:
                inst = MockDlg.return_value
                inst.exec.return_value = QDialog.DialogCode.Accepted
                inst.get_data.return_value = {
                    "canonical_term": "Tech Stacks",
                    "aliases": ["text tags", "test tags", "text tag", "test tag"],
                    "category": "Technical",
                    "enabled": True,
                    "notes": "Please provide the text tags to be used in this application.",
                }
                sd._on_add_vocab()
                self.assertEqual(MockDlg.call_args.kwargs["category"], "Programming")

            ve = VocabularyEngine.get_instance()
            saved = next(e for e in ve.entries if e.canonical_term == "Tech Stacks")
            self.assertEqual(saved.category, "Technical")
            self.assertEqual(saved.aliases, ["text tags", "test tags", "text tag", "test tag"])

            sd.vocab_test_input.setText("Please provide the text tags to be used in this application.")
            self.assertEqual(
                sd.vocab_test_output.text(),
                "Please provide the Tech Stacks to be used in this application.",
            )
        finally:
            sd.close()

    def test_custom_dictionary_actions_column_and_buttons_never_clip(self):
        cfg = self.workspace.create_config({"theme_mode": "light"})
        from app.gemini_engine import GeminiEngine
        from PyQt6.QtWidgets import QPushButton
        gem = GeminiEngine(api_key="")
        sd = SettingsDialog(cfg, gem)
        try:
            sd.show()
            sd.resize(1120, 740)
            self._app.processEvents()

            # 1. Custom Dictionary ACTIONS column geometry & non-overlapping Edit/Remove buttons
            sd.nav_buttons[4].click()
            self._app.processEvents()
            QTest.qWait(35)
            self._app.processEvents()
            col_w = sd.dict_table.columnWidth(3)
            self.assertGreaterEqual(col_w, 190)
            self.assertGreater(sd.dict_table.rowCount(), 0)
            act_host = sd.dict_table.cellWidget(0, 3)
            self.assertIsNotNone(act_host)
            buttons = act_host.findChildren(QPushButton)
            self.assertEqual([b.text() for b in buttons], ["Edit", "Remove"])
            btn_ed, btn_rm = buttons
            # Buttons must not overlap, must fit comfortably inside ACTIONS column with right clearance
            self.assertEqual(btn_ed.width(), 56)
            self.assertEqual(btn_rm.width(), 78)
            self.assertLess(btn_ed.geometry().right(), btn_rm.geometry().left())
            self.assertGreaterEqual(btn_rm.geometry().left() - btn_ed.geometry().right(), 8)
            self.assertLessEqual(btn_rm.geometry().right(), act_host.width())
            self.assertGreaterEqual(btn_ed.width(), btn_ed.fontMetrics().horizontalAdvance("Edit") + 16)
            self.assertGreaterEqual(btn_rm.width(), btn_rm.fontMetrics().horizontalAdvance("Remove") + 16)
            self.assertGreaterEqual(btn_rm.height(), 26)
            self.assertLess(btn_ed.width() + btn_rm.width() + 20, col_w)

            # 2. Vocabulary Engine CATEGORY pill + ACTIVE toggle/edit/delete spacing & non-overlap
            sd.nav_buttons[3].click()
            self._app.processEvents()
            QTest.qWait(35)
            self._app.processEvents()
            if sd.vocab_table.rowCount() > 0:
                v_cat_w = sd.vocab_table.columnWidth(2)
                v_act_w = sd.vocab_table.columnWidth(3)
                self.assertGreaterEqual(v_cat_w, 148)
                self.assertGreaterEqual(v_act_w, 168)
                cat_host = sd.vocab_table.cellWidget(0, 2)
                v_act_host = sd.vocab_table.cellWidget(0, 3)
                self.assertIsNotNone(cat_host)
                self.assertIsNotNone(v_act_host)
                cat_lbls = cat_host.findChildren(QLabel)
                self.assertTrue(cat_lbls)
                self.assertLessEqual(cat_lbls[0].geometry().right(), cat_host.width())
                v_btns = v_act_host.findChildren(QPushButton)
                self.assertEqual(len(v_btns), 2)
                v_ed, v_rm = v_btns
                self.assertTrue(28 <= v_ed.width() <= 32)
                self.assertTrue(28 <= v_rm.width() <= 32)
                self.assertLess(v_ed.geometry().right(), v_rm.geometry().left())
                self.assertGreaterEqual(v_rm.geometry().left() - v_ed.geometry().right(), 8)
                self.assertLessEqual(v_rm.geometry().right(), v_act_host.width())

            sd.dict_quick_test_input.setText("")
            self.assertEqual(sd.dict_quick_test_output.text(), "")
        finally:
            sd.close()


if __name__ == "__main__":
    unittest.main()
