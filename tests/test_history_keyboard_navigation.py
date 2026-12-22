import datetime
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.e2e.e2e_helpers  # noqa: F401
from tests.e2e.e2e_helpers import IsolatedE2ETestCase

from unittest.mock import patch

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QMessageBox, QTextEdit

from app.gemini_engine import GeminiEngine
from app.ui.settings_dialog import HistoryTreeWidget, SettingsDialog


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_entry(
    entry_id: str,
    text: str,
    *,
    days_ago: int = 0,
    minutes_offset: int = 0,
    is_pinned: bool = False,
    is_favorite: bool = False,
    app_name: str = "Antigravity",
    model: str = "groq-whisper",
) -> dict:
    dt = (
        datetime.datetime.now()
        - datetime.timedelta(days=days_ago, minutes=minutes_offset)
    )
    return {
        "id": entry_id,
        "timestamp": dt.isoformat(),
        "time_str": dt.strftime("%H:%M:%S"),
        "text": text,
        "raw_text": text,
        "app_name": app_name,
        "model": model,
        "mode": "Dictate",
        "duration": 1.4,
        "is_pinned": is_pinned,
        "is_favorite": is_favorite,
        "title": "",
    }


def _pump(ms: int = 20) -> None:
    QApplication.processEvents()
    QTest.qWait(ms)
    QApplication.processEvents()


class HistoryKeyboardNavigationTests(IsolatedE2ETestCase):
    """Regression suite for HistoryTreeWidget Up/Down navigation, focus, scrolling, and conflicts."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.app = _get_qapp()

    def _open_history_dialog(self, entries: list) -> SettingsDialog:
        cfg = self.workspace.create_config()
        cfg._save_history(entries)
        engine = GeminiEngine(api_key="")
        sd = SettingsDialog(cfg, engine)
        self.addCleanup(sd.close)
        sd.resize(1120, 720)
        sd.show()
        # History tab index is 5
        sd.nav_buttons[5].click()
        _pump(40)
        return sd

    def _send_key(
        self,
        widget,
        key: Qt.Key,
        modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
        is_auto_repeat: bool = False,
    ) -> None:
        if is_auto_repeat:
            ev_press = QKeyEvent(
                QEvent.Type.KeyPress,
                int(key),
                modifiers,
                "",
                True,
                1,
            )
            QApplication.sendEvent(widget, ev_press)
        else:
            QTest.keyClick(widget, key, modifiers)
        _pump(10)

    def test_01_normal_navigation_skips_headings_and_syncs_detail(self) -> None:
        entries = [
            _make_entry("p1", "Pinned alpha", days_ago=0, minutes_offset=1, is_pinned=True),
            _make_entry("t1", "Today first", days_ago=0, minutes_offset=5),
            _make_entry("t2", "Today second", days_ago=0, minutes_offset=10),
            _make_entry("y1", "Yesterday first", days_ago=1, minutes_offset=5),
        ]
        sd = self._open_history_dialog(entries)
        tree = sd.history_tree
        self.assertIsInstance(tree, HistoryTreeWidget)

        visible = tree.visible_entry_items()
        # Visual order: Pinned (p1), Today (p1, t1, t2), Yesterday (y1)
        expected_texts = [
            "Pinned alpha",
            "Pinned alpha",
            "Today first",
            "Today second",
            "Yesterday first",
        ]
        self.assertEqual(
            [it.data(0, Qt.ItemDataRole.UserRole)["text"] for it in visible],
            expected_texts,
        )

        # Headings exist but are non-selectable
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            self.assertFalse(bool(top.flags() & Qt.ItemFlag.ItemIsSelectable))

        # Initial selection starts at first visible item; Down moves cleanly across group boundaries
        self.assertEqual(tree.currentItem(), visible[0])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Pinned alpha")

        for idx in range(1, len(visible)):
            self._send_key(tree, Qt.Key.Key_Down)
            self.assertEqual(tree.currentItem(), visible[idx])
            self.assertEqual(tree.selectedItems(), [visible[idx]])
            self.assertEqual(sd.history_detail_text.toPlainText(), expected_texts[idx])

        # Reverse with Up back to index 0
        for idx in range(len(visible) - 2, -1, -1):
            self._send_key(tree, Qt.Key.Key_Up)
            self.assertEqual(tree.currentItem(), visible[idx])
            self.assertEqual(tree.selectedItems(), [visible[idx]])
            self.assertEqual(sd.history_detail_text.toPlainText(), expected_texts[idx])

    def test_02_boundary_clamping_and_home_end(self) -> None:
        entries = [
            _make_entry("e1", "Entry one", minutes_offset=1),
            _make_entry("e2", "Entry two", minutes_offset=2),
            _make_entry("e3", "Entry three", minutes_offset=3),
        ]
        sd = self._open_history_dialog(entries)
        tree = sd.history_tree
        visible = tree.visible_entry_items()
        self.assertEqual(len(visible), 3)

        # Pressing Up at first entry stays clamped on index 0
        self.assertEqual(tree.currentItem(), visible[0])
        self._send_key(tree, Qt.Key.Key_Up)
        self.assertEqual(tree.currentItem(), visible[0])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Entry one")

        # End jumps to last entry; extra Down stays clamped on last entry
        self._send_key(tree, Qt.Key.Key_End)
        self.assertEqual(tree.currentItem(), visible[-1])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Entry three")

        self._send_key(tree, Qt.Key.Key_Down)
        self.assertEqual(tree.currentItem(), visible[-1])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Entry three")

        # Home jumps back to first entry
        self._send_key(tree, Qt.Key.Key_Home)
        self.assertEqual(tree.currentItem(), visible[0])

    def test_03_auto_scrolls_minimally_inside_history_list(self) -> None:
        entries = [
            _make_entry(f"id_{i:02d}", f"Dictation entry number {i:02d}", minutes_offset=i)
            for i in range(28)
        ]
        sd = self._open_history_dialog(entries)
        tree = sd.history_tree
        visible = tree.visible_entry_items()
        self.assertEqual(len(visible), 28)

        vbar = tree.verticalScrollBar()
        self.assertGreater(vbar.maximum(), 0, "Expected overflowing history list to require vertical scroll")
        initial_scroll = vbar.value()

        # First arrow down should scroll zero or minimally while already inside viewport
        self._send_key(tree, Qt.Key.Key_Down)
        self.assertLessEqual(abs(vbar.value() - initial_scroll), 80)

        # Arrow down to the bottom; each selected item must be visible within tree.viewport().rect()
        vp_rect = tree.viewport().rect()
        for step in range(2, len(visible)):
            self._send_key(tree, Qt.Key.Key_Down)
            cur = tree.currentItem()
            self.assertEqual(cur, visible[step])
            item_rect = tree.visualItemRect(cur)
            self.assertTrue(item_rect.isValid(), f"Item {step} rect invalid")
            self.assertGreaterEqual(item_rect.top(), vp_rect.top())
            self.assertLessEqual(item_rect.bottom(), vp_rect.bottom() + 2)

        self.assertGreater(vbar.value(), initial_scroll)

        # Now arrow back up all the way to the top and verify viewport follows upward
        for step in range(len(visible) - 2, -1, -1):
            self._send_key(tree, Qt.Key.Key_Up)
            cur = tree.currentItem()
            self.assertEqual(cur, visible[step])
            item_rect = tree.visualItemRect(cur)
            self.assertGreaterEqual(item_rect.top(), vp_rect.top())
            self.assertLessEqual(item_rect.bottom(), vp_rect.bottom() + 2)

    def test_04_empty_and_single_entry_lists(self) -> None:
        # Empty list
        sd_empty = self._open_history_dialog([])
        tree_empty = sd_empty.history_tree
        self.assertEqual(tree_empty.visible_entry_items(), [])
        self.assertIsNone(tree_empty.currentItem())
        self._send_key(tree_empty, Qt.Key.Key_Down)
        self._send_key(tree_empty, Qt.Key.Key_Up)
        self.assertIsNone(tree_empty.currentItem())
        sd_empty.close()

        # Single-entry list
        sd_single = self._open_history_dialog([
            _make_entry("solo", "Only entry here", minutes_offset=1),
        ])
        tree_single = sd_single.history_tree
        visible = tree_single.visible_entry_items()
        self.assertEqual(len(visible), 1)
        self.assertEqual(tree_single.currentItem(), visible[0])
        self._send_key(tree_single, Qt.Key.Key_Down)
        self.assertEqual(tree_single.currentItem(), visible[0])
        self._send_key(tree_single, Qt.Key.Key_Up)
        self.assertEqual(tree_single.currentItem(), visible[0])
        self.assertEqual(sd_single.history_detail_text.toPlainText(), "Only entry here")

    def test_05_focus_behavior_and_tab_reentry_without_clicking_row(self) -> None:
        entries = [
            _make_entry("f1", "First focus entry", minutes_offset=1),
            _make_entry("f2", "Second focus entry", minutes_offset=2),
        ]
        sd = self._open_history_dialog(entries)
        tree = sd.history_tree
        self.assertEqual(tree.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        self.assertTrue(tree.hasFocus(), "Switching to History tab should focus history_tree")

        # Without clicking a row, pressing Down navigates from first to second entry
        focused = QApplication.focusWidget()
        self.assertIs(focused, tree)
        self._send_key(focused, Qt.Key.Key_Down)
        self.assertEqual(sd.history_detail_text.toPlainText(), "Second focus entry")

        # Switch away to another tab and back; focus returns and navigation continues
        sd.nav_buttons[0].click()
        _pump(25)
        sd.nav_buttons[5].click()
        _pump(25)
        self.assertTrue(tree.hasFocus())
        self._send_key(QApplication.focusWidget(), Qt.Key.Key_Up)
        self.assertEqual(sd.history_detail_text.toPlainText(), "First focus entry")

    def test_06_does_not_intercept_search_input_detail_editor_popup_or_modifiers(self) -> None:
        entries = [
            _make_entry("c1", "First row text", minutes_offset=1),
            _make_entry("c2", "Second row text", minutes_offset=2),
        ]
        sd = self._open_history_dialog(entries)
        tree = sd.history_tree
        visible = tree.visible_entry_items()
        self.assertEqual(tree.currentItem(), visible[0])

        # Focus search box and send Up/Down: tree selection must NOT move
        sd.history_search.setFocus()
        _pump(15)
        self.assertTrue(sd.history_search.hasFocus())
        self._send_key(sd.history_search, Qt.Key.Key_Down)
        self._send_key(sd.history_search, Qt.Key.Key_Up)
        self.assertEqual(tree.currentItem(), visible[0])

        # Focus detail viewer: Up/Down must stay in detail viewer, NOT navigate tree
        sd.history_detail_text.setFocus()
        _pump(15)
        self._send_key(sd.history_detail_text, Qt.Key.Key_Down)
        self.assertEqual(tree.currentItem(), visible[0])

        # Focus an editable multiline editor: Up/Down moves text cursor between lines, NOT tree
        editor = QTextEdit(sd)
        editor.setPlainText("Line A\nLine B")
        editor.show()
        editor.setFocus()
        cursor = editor.textCursor()
        cursor.setPosition(0)
        editor.setTextCursor(cursor)
        _pump(15)
        self._send_key(editor, Qt.Key.Key_Down)
        self.assertEqual(tree.currentItem(), visible[0])
        self.assertEqual(editor.textCursor().blockNumber(), 1)
        editor.deleteLater()

        # Open a combo popup while on History page: tree must yield while popup is open
        combo = QComboBox(sd)
        combo.addItems(["Opt 1", "Opt 2", "Opt 3"])
        combo.showPopup()
        _pump(20)
        try:
            self.assertIsNotNone(QApplication.activePopupWidget())
            # Even if sent directly to tree while a popup is active, tree defers
            self._send_key(tree, Qt.Key.Key_Down)
            self.assertEqual(tree.currentItem(), visible[0])
        finally:
            combo.hidePopup()
            _pump(15)

        # Modified Ctrl+Down on tree should not trigger row stepping
        tree.setFocus()
        _pump(10)
        self._send_key(tree, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(tree.currentItem(), visible[0])

    def test_07_stale_selection_after_filter_add_delete_and_collapsed_group(self) -> None:
        entries = [
            _make_entry("n1", "Alpha transcript", days_ago=0, minutes_offset=1),
            _make_entry("n2", "Beta keep target", days_ago=0, minutes_offset=2),
            _make_entry("n3", "Gamma transcript", days_ago=0, minutes_offset=3),
            _make_entry("old1", "Old archived note", days_ago=35, minutes_offset=1),
        ]
        sd = self._open_history_dialog(entries)
        tree = sd.history_tree

        # Notice 'Older' group (>7 days) defaults to collapsed, so old1 is NOT in visible_entry_items()
        visible = tree.visible_entry_items()
        self.assertEqual([it.data(0, Qt.ItemDataRole.UserRole)["id"] for it in visible], ["n1", "n2", "n3"])

        # Navigate down to n2
        self._send_key(tree, Qt.Key.Key_Down)
        self.assertEqual(sd._selected_entry_id, "n2")

        # Refresh / update list: adding another item keeps selection on n2 by stable ID
        entries.insert(0, _make_entry("n0", "Newest prepended", days_ago=0, minutes_offset=0))
        sd.config._save_history(entries)
        sd._refresh_history()
        _pump(20)
        self.assertEqual(sd._selected_entry_id, "n2")
        self.assertEqual(sd.history_detail_text.toPlainText(), "Beta keep target")

        # Up from n2 now moves to n1, and Up again moves to newly added n0
        self._send_key(tree, Qt.Key.Key_Up)
        self.assertEqual(sd._selected_entry_id, "n1")
        self._send_key(tree, Qt.Key.Key_Up)
        self.assertEqual(sd._selected_entry_id, "n0")

        # Search filter narrows list and removes n0; selection recovers cleanly to matching row
        sd.history_search.setText("Gamma")
        _pump(20)
        filtered = tree.visible_entry_items()
        self.assertEqual(len(filtered), 1)
        self.assertEqual(sd._selected_entry_id, "n3")
        tree.setFocus()
        self._send_key(tree, Qt.Key.Key_Down)
        self.assertEqual(sd._selected_entry_id, "n3")

        # Clear search, delete currently selected item, verify stale index recovers without crash
        sd.history_search.clear()
        _pump(20)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            sd._delete_selected_history()
        _pump(20)
        remaining = tree.visible_entry_items()
        self.assertTrue(len(remaining) >= 1)
        self.assertEqual(tree.currentItem(), remaining[0])
        self._send_key(tree, Qt.Key.Key_Down)
        self.assertEqual(tree.currentItem(), remaining[1])

        # Expand collapsed 'Older' heading -> old1 becomes navigable via Down/End
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            if top.data(0, Qt.ItemDataRole.UserRole) == "Older":
                top.setExpanded(True)
                break
        _pump(15)
        self._send_key(tree, Qt.Key.Key_End)
        self.assertEqual(sd._selected_entry_id, "old1")
        self.assertEqual(sd.history_detail_text.toPlainText(), "Old archived note")

    def test_08_key_repeat_and_heading_expand_collapse_preserved(self) -> None:
        entries = [
            _make_entry(f"r{i}", f"Repeat item {i}", minutes_offset=i)
            for i in range(6)
        ]
        sd = self._open_history_dialog(entries)
        tree = sd.history_tree
        visible = tree.visible_entry_items()

        # Simulate OS auto-repeat Key_Down 4 times
        for _ in range(4):
            self._send_key(tree, Qt.Key.Key_Down, is_auto_repeat=True)
        self.assertEqual(tree.currentItem(), visible[4])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Repeat item 4")

        # Simulate OS auto-repeat Key_Up twice
        for _ in range(2):
            self._send_key(tree, Qt.Key.Key_Up, is_auto_repeat=True)
        self.assertEqual(tree.currentItem(), visible[2])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Repeat item 2")

        # Clicking an entry directly selects it and allows keyboard navigation from that row
        target_rect = tree.visualItemRect(visible[2])
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target_rect.center())
        _pump(15)
        self.assertEqual(tree.currentItem(), visible[2])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Repeat item 2")
        self._send_key(tree, Qt.Key.Key_Down)
        self.assertEqual(tree.currentItem(), visible[3])
        self.assertEqual(sd.history_detail_text.toPlainText(), "Repeat item 3")

        # Heading collapse/expand still works with non-selectable header flags
        today_root = tree.topLevelItem(0)
        self.assertTrue(today_root.isExpanded())
        today_root.setExpanded(False)
        _pump(10)
        self.assertFalse(today_root.isExpanded())
        self.assertEqual(tree.visible_entry_items(), [])

    def test_09_vocab_dictionary_and_quick_text_arrow_navigation(self) -> None:
        sd = self._open_history_dialog([_make_entry("h1", "History note 1", minutes_offset=1)])

        # 1. Vocabulary Engine (tab 2)
        sd.nav_buttons[2].click()
        _pump(25)
        vt = sd.vocab_table
        self.assertGreaterEqual(vt.rowCount(), 3)
        self.assertEqual(vt.currentRow(), 0)
        v_row0 = vt.item(0, 0).text()
        v_row1 = vt.item(1, 0).text()
        v_row2 = vt.item(2, 0).text()
        self._send_key(vt, Qt.Key.Key_Down)
        self.assertEqual(vt.currentRow(), 1)
        self.assertEqual(vt.item(vt.currentRow(), 0).text(), v_row1)
        self._send_key(vt, Qt.Key.Key_Down)
        self.assertEqual(vt.currentRow(), 2)
        self.assertEqual(vt.item(vt.currentRow(), 0).text(), v_row2)
        self._send_key(vt, Qt.Key.Key_Up)
        self.assertEqual(vt.currentRow(), 1)
        self.assertEqual(vt.item(vt.currentRow(), 0).text(), v_row1)
        self._send_key(vt, Qt.Key.Key_Up)
        self.assertEqual(vt.currentRow(), 0)
        self.assertEqual(vt.item(vt.currentRow(), 0).text(), v_row0)

        # 2. Custom Dictionary (tab 3): Javascript -> Typescript -> Github -> Typescript
        sd.nav_buttons[3].click()
        _pump(25)
        dt = sd.dict_table
        self.assertGreaterEqual(dt.rowCount(), 3)
        self.assertEqual(dt.currentRow(), 0)
        self.assertEqual(dt.item(0, 0).text(), "Javascript")
        self.assertEqual(dt.item(1, 0).text(), "Typescript")
        self.assertEqual(dt.item(2, 0).text(), "Github")
        self._send_key(dt, Qt.Key.Key_Down)
        self.assertEqual(dt.currentRow(), 1)
        self.assertIn("TypeScript", sd.dict_selection_info.text())
        self._send_key(dt, Qt.Key.Key_Down)
        self.assertEqual(dt.currentRow(), 2)
        self.assertIn("GitHub", sd.dict_selection_info.text())
        self._send_key(dt, Qt.Key.Key_Up)
        self.assertEqual(dt.currentRow(), 1)
        self.assertIn("TypeScript", sd.dict_selection_info.text())

        # 3. Quick Text (tab 4): Down/Up traverses rows and updates right-hand preview
        sd.nav_buttons[4].click()
        _pump(25)
        st = sd.snippet_table
        self.assertGreaterEqual(st.rowCount(), 3)
        self.assertEqual(st.currentRow(), 0)
        s0 = st.item(0, 0).text()
        s1 = st.item(1, 0).text()
        s2 = st.item(2, 0).text()
        self._send_key(st, Qt.Key.Key_Down)
        self.assertEqual(st.currentRow(), 1)
        self.assertIn(s1, sd.snippet_preview_title.text())
        self._send_key(st, Qt.Key.Key_Down)
        self.assertEqual(st.currentRow(), 2)
        self.assertIn(s2, sd.snippet_preview_title.text())
        self._send_key(st, Qt.Key.Key_Up)
        self.assertEqual(st.currentRow(), 1)
        self.assertIn(s1, sd.snippet_preview_title.text())
        self._send_key(st, Qt.Key.Key_Home)
        self.assertEqual(st.currentRow(), 0)
        self.assertIn(s0, sd.snippet_preview_title.text())
        self._send_key(st, Qt.Key.Key_End)
        self.assertEqual(st.currentRow(), st.rowCount() - 1)


if __name__ == "__main__":
    unittest.main()
