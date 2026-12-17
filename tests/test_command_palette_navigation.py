"""
Verification tests for CommandPaletteDialog arrow-key scrolling (Up/Down/Left/Right),
most recent search term display, and Clear History action.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.ui.luxury_theme import CommandPaletteDialog


class TestCommandPaletteNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        CommandPaletteDialog._session_search_history = []
        self.routed = []
        self.entries = [
            ("Go to API & Routing", "Section 01", lambda: self.routed.append("api")),
            ("Go to Hotkeys Mode", "Section 02", lambda: self.routed.append("hotkeys")),
            ("Go to Cost & Productivity", "Section 03", lambda: self.routed.append("cost")),
            ("Go to Vocabulary Engine", "Section 04", lambda: self.routed.append("vocab")),
            ("Go to Custom Dictionary", "Section 05", lambda: self.routed.append("dict")),
            ("Go to Quick Text", "Section 06", lambda: self.routed.append("quick")),
            ("Go to History", "Section 07", lambda: self.routed.append("history")),
        ]

    def test_arrow_keys_scroll_and_route_to_hotkeys_mode(self):
        dlg = CommandPaletteDialog(self.entries, is_light=False)
        dlg.show()
        self.app.processEvents()

        # Initially row 0 (Go to API & Routing) is selected
        self.assertEqual(dlg.list_widget.currentRow(), 0)

        # Down arrow moves selection from API & Routing -> Go to Hotkeys Mode
        QTest.keyClick(dlg.search, Qt.Key.Key_Down)
        self.assertEqual(dlg.list_widget.currentRow(), 1)
        self.assertIn("Go to Hotkeys Mode", dlg.list_widget.currentItem().text())

        # Right arrow (when search empty) advances down to row 2
        QTest.keyClick(dlg.search, Qt.Key.Key_Right)
        self.assertEqual(dlg.list_widget.currentRow(), 2)

        # Up arrow moves back to row 1 (Hotkeys Mode)
        QTest.keyClick(dlg.search, Qt.Key.Key_Up)
        self.assertEqual(dlg.list_widget.currentRow(), 1)

        # Left arrow (when search empty) moves back to row 0, then wrapping up goes to last row, then Down wraps to 0 and Down to 1
        QTest.keyClick(dlg.search, Qt.Key.Key_Left)
        self.assertEqual(dlg.list_widget.currentRow(), 0)
        QTest.keyClick(dlg.search, Qt.Key.Key_Up)
        self.assertEqual(dlg.list_widget.currentRow(), len(self.entries) - 1)
        QTest.keyClick(dlg.search, Qt.Key.Key_Down)
        self.assertEqual(dlg.list_widget.currentRow(), 0)
        QTest.keyClick(dlg.search, Qt.Key.Key_Down)
        self.assertEqual(dlg.list_widget.currentRow(), 1)

        # Enter triggers the selected Hotkeys Mode route
        QTest.keyClick(dlg.search, Qt.Key.Key_Return)
        self.assertEqual(self.routed, ["hotkeys"])
        dlg.close()

    def test_recent_search_display_reuse_and_clear_history(self):
        store = {"command_palette_search_history": []}
        cfg = MagicMock()
        cfg.get.side_effect = lambda k, d=None: store.get(k, d)
        cfg.set.side_effect = lambda k, v: store.__setitem__(k, v)

        dlg1 = CommandPaletteDialog(self.entries, is_light=False, config_manager=cfg)
        dlg1.show()
        self.app.processEvents()
        self.assertEqual(dlg1.recent_search_btn.text(), "Recent: None")
        self.assertFalse(dlg1.clear_history_btn.isEnabled())

        # Type a search query and trigger entry
        dlg1.search.setText("Hotkeys")
        self.app.processEvents()
        QTest.keyClick(dlg1.search, Qt.Key.Key_Return)
        self.assertEqual(self.routed, ["hotkeys"])
        self.assertEqual(store["command_palette_search_history"], ["Hotkeys"])
        dlg1.close()

        # Re-open dialog -> most recent search term is displayed & clickable
        dlg2 = CommandPaletteDialog(self.entries, is_light=False, config_manager=cfg)
        dlg2.show()
        self.app.processEvents()
        self.assertEqual(dlg2.recent_search_btn.text(), "Recent: Hotkeys")
        self.assertTrue(dlg2.clear_history_btn.isEnabled())

        # Clicking recent term populates search bar and filters
        dlg2.recent_search_btn.click()
        self.app.processEvents()
        self.assertEqual(dlg2.search.text(), "Hotkeys")
        self.assertEqual(dlg2.list_widget.count(), 1)

        # Clicking Clear History wipes stored history and resets UI
        dlg2.clear_history_btn.click()
        self.app.processEvents()
        self.assertEqual(store["command_palette_search_history"], [])
        self.assertEqual(dlg2.recent_search_btn.text(), "Recent: None")
        self.assertFalse(dlg2.clear_history_btn.isEnabled())
        self.assertEqual(dlg2.search.text(), "")
        self.assertEqual(dlg2.list_widget.count(), len(self.entries))
        dlg2.close()


if __name__ == "__main__":
    unittest.main()
