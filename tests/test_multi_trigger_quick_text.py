"""
Tests for multi-trigger Quick Text snippets retaining a single shared text preview.
Covers ConfigManager consolidation, VoiceTriggerExpander matching, GeminiEngine fallback,
and PyQt6 SnippetEditDialog / SettingsDialog UI behavior.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.e2e.e2e_helpers  # noqa: F401
from tests.e2e.e2e_helpers import IsolatedE2ETestCase
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog

from app.config import (
    DEFAULT_SNIPPETS,
    extract_snippet_triggers,
    merge_snippets_by_content,
)
from app.gemini_engine import GeminiEngine
from app.transcription.universal_pipeline import VoiceTriggerExpander
from app.ui.settings_dialog import SettingsDialog, SnippetEditDialog


PORTFOLIO_URL = "https://sriniwas-awasthi-portfolio.netlify.app/"
PORTFOLIO_TRIGGERS = [
    "My protfolio",
    "my protfolio",
    "My portfolio.",
    "my portfolio.",
    "my profile",
]


class TestMultiTriggerQuickText(IsolatedE2ETestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_extract_and_merge_snippets_by_content_retains_single_preview(self):
        legacy_rows = [
            {"trigger": trig, "content": PORTFOLIO_URL}
            for trig in PORTFOLIO_TRIGGERS
        ]
        legacy_rows.append({"trigger": "my email", "content": "sri@example.com"})

        merged = merge_snippets_by_content(legacy_rows)
        self.assertEqual(len(merged), 2)

        portfolio_entry = merged[0]
        self.assertEqual(portfolio_entry["content"], PORTFOLIO_URL)
        self.assertEqual(portfolio_entry["text"], PORTFOLIO_URL)
        self.assertEqual(portfolio_entry["trigger"], "My protfolio")
        self.assertEqual(portfolio_entry["triggers"], PORTFOLIO_TRIGGERS)

        email_entry = merged[1]
        self.assertEqual(email_entry["triggers"], ["my email"])

    def test_extract_preserves_commas_inside_voice_triggers(self):
        snip = {
            "triggers": [
                "Hey I am Sriniwas LinkedIn GitHub",
                "Hi, I am Sriniwas, LinkedIn GitHub",
                "Hey, I'm Sriniwas, LinkedIn GitHub",
            ],
            "content": "Hey, hello, I am Sriniwas Awasthi.",
        }
        self.assertEqual(
            extract_snippet_triggers(snip),
            [
                "Hey I am Sriniwas LinkedIn GitHub",
                "Hi, I am Sriniwas, LinkedIn GitHub",
                "Hey, I'm Sriniwas, LinkedIn GitHub",
            ],
        )

    def test_config_roundtrip_and_default_deletion_with_multi_triggers(self):
        cfg = self.workspace.create_config({
            "snippets": [
                {"trigger": trig, "content": PORTFOLIO_URL}
                for trig in PORTFOLIO_TRIGGERS
            ] + [
                {
                    "trigger": "my developer bio",
                    "triggers": ["my developer bio", "developer bio", "my bio"],
                    "content": DEFAULT_SNIPPETS[0]["content"],
                }
            ]
        })

        loaded = cfg.get_snippets()
        portfolio = [s for s in loaded if s["content"] == PORTFOLIO_URL]
        self.assertEqual(len(portfolio), 1)
        self.assertEqual(portfolio[0]["triggers"], PORTFOLIO_TRIGGERS)

        # Ensure multi-trigger default snippet isn't marked deleted when persisted
        cfg.set_snippets(loaded)
        self.assertNotIn("my developer bio", cfg.config.get("deleted_default_snippets", []))

        # Reload after removing license header
        remaining = [s for s in loaded if "license header" not in extract_snippet_triggers(s)]
        cfg.set_snippets(remaining)
        reloaded = cfg.get_snippets()
        self.assertFalse(any("license header" in extract_snippet_triggers(s) for s in reloaded))
        self.assertTrue(any("my bio" in extract_snippet_triggers(s) for s in reloaded))

    def test_voice_trigger_expander_expands_all_triggers_for_same_preview(self):
        snippets = [
            {
                "trigger": PORTFOLIO_TRIGGERS[0],
                "triggers": PORTFOLIO_TRIGGERS,
                "content": PORTFOLIO_URL,
            }
        ]
        for spoken in PORTFOLIO_TRIGGERS:
            out = VoiceTriggerExpander.expand_triggers(spoken, snippets)
            self.assertEqual(out, PORTFOLIO_URL, f"Failed expanding trigger: {spoken!r}")

        mixed = VoiceTriggerExpander.expand_triggers(
            "Check out my profile and also my protfolio", snippets
        )
        self.assertEqual(mixed.count(PORTFOLIO_URL), 2)

        # Longest trigger wins over shorter prefix in the same snippet
        prefixed = [
            {
                "triggers": ["my portfolio", "my portfolio link"],
                "content": PORTFOLIO_URL,
            }
        ]
        self.assertEqual(
            VoiceTriggerExpander.expand_triggers("Open my portfolio link", prefixed),
            f"Open. {PORTFOLIO_URL}",
        )

        # Trigger word appearing inside expanded body is not re-expanded
        self_ref = [
            {
                "triggers": ["my profile", "portfolio url"],
                "content": "Visit my profile at https://sriniwas-awasthi-portfolio.netlify.app/",
            }
        ]
        self.assertEqual(
            VoiceTriggerExpander.expand_triggers("portfolio url", self_ref),
            "Visit my profile at https://sriniwas-awasthi-portfolio.netlify.app/",
        )

    def test_shield_and_restore_and_engine_fallback_with_multi_triggers(self):
        snippets = [
            {
                "triggers": PORTFOLIO_TRIGGERS,
                "content": PORTFOLIO_URL,
            }
        ]
        shielded, pairs = VoiceTriggerExpander.shield_snippets("Send my profile please", snippets)
        self.assertEqual(len(pairs), 1)
        self.assertIn("__SNIPPET_PLACEHOLDER_0__", shielded)
        self.assertNotIn(PORTFOLIO_URL, shielded)

        restored = VoiceTriggerExpander.restore_snippets(shielded, pairs)
        self.assertIn(PORTFOLIO_URL, restored)

        with patch.object(VoiceTriggerExpander, "expand_triggers", side_effect=RuntimeError("force fallback")):
            self.assertEqual(GeminiEngine.apply_snippets("my profile", snippets), PORTFOLIO_URL)

    def test_snippet_edit_dialog_multi_trigger_ui(self):
        dlg = SnippetEditDialog()
        dlg.triggers_edit.setPlainText("\n".join(PORTFOLIO_TRIGGERS) + "\nmy profile\n")
        dlg.content_edit.setPlainText(PORTFOLIO_URL)
        self.assertEqual(dlg.trigger_count_pill.text(), "5 triggers")
        dlg._validate_and_accept()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        data = dlg.get_data()
        self.assertEqual(data["trigger"], "My protfolio")
        self.assertEqual(data["triggers"], PORTFOLIO_TRIGGERS)
        self.assertEqual(data["content"], PORTFOLIO_URL)
        dlg.close()

    def test_settings_dialog_quick_text_displays_and_merges_multi_triggers(self):
        cfg = self.workspace.create_config({
            "snippets": [
                {"trigger": trig, "content": PORTFOLIO_URL}
                for trig in PORTFOLIO_TRIGGERS
            ]
        })
        gem = GeminiEngine(api_key="")
        sd = SettingsDialog(cfg, gem)
        try:
            # Consolidated into 1 portfolio row + non-deleted default snippets
            rows_with_url = [
                r for r in range(sd.snippet_table.rowCount())
                if sd.snippet_table.item(r, 1).data(Qt.ItemDataRole.UserRole) == PORTFOLIO_URL
            ]
            self.assertEqual(len(rows_with_url), 1)
            row = rows_with_url[0]
            sd.snippet_table.setCurrentCell(row, 0)
            sd._on_snippet_selected()

            self.assertIn("5 Voice Triggers", sd.snippet_preview_title.text())
            self.assertEqual(sd.snippet_preview_text.toPlainText(), PORTFOLIO_URL)
            self.assertEqual(sd.snippet_triggers_flow.count(), 5)

            # Filter matches any trigger in the list, not just the first one
            sd._filter_snippets("my profile")
            self.assertFalse(sd.snippet_table.isRowHidden(row))
            sd._filter_snippets("")

            # Adding another trigger with the same preview via _add_snippet_entry merges cleanly
            class _FakeAddDlg:
                def __init__(self, parent=None):
                    pass

                def exec(self):
                    return QDialog.DialogCode.Accepted

                def get_data(self):
                    return {
                        "trigger": "my website",
                        "triggers": ["my website", "portfolio link"],
                        "content": PORTFOLIO_URL,
                        "text": PORTFOLIO_URL,
                    }

            with patch("app.ui.settings_dialog.SnippetEditDialog", _FakeAddDlg):
                sd._add_snippet_entry()

            updated = [s for s in cfg.get_snippets() if s["content"] == PORTFOLIO_URL]
            self.assertEqual(len(updated), 1)
            self.assertEqual(updated[0]["triggers"], PORTFOLIO_TRIGGERS + ["my website", "portfolio link"])
        finally:
            sd.close()

    def test_multiline_snippet_and_self_referential_trigger_preserve_exact_formatting(self):
        from app.transcription.universal_pipeline import UniversalPipeline
        from app.main import GeminiFlowApp

        multiline_body = (
            "Analyze my entire project and update my GitHub repository with the latest changes.\n\n\n"
            "Requirements:\n\n"
            "Security & Privacy: Never upload personal documents, sensitive information, API keys, "
            "credentials, .env files, or unnecessary private data.\n\n"
            "README.md: Professionally update the README with all current features.\n\n\n"
            "Goal: Deliver a clean, secure, professional, fully documented, and reproducible GitHub repository."
        )
        social_body = (
            "Hey, I am Sriniwas Awasthi, and this is my Social links\n"
            "LinkedIn: https://www.linkedin.com/in/sriniwas-awasthi/\n"
            "My GitHub: https://github.com/SriniwasAwasthi/"
        )
        snips = [
            {
                "trigger": "Hey, safely update my GitHub.",
                "triggers": ["Hey, safely update my GitHub.", "Safely update my GitHub."],
                "content": multiline_body,
            },
            {
                "trigger": "my social links",
                "triggers": ["my social links"],
                "content": social_body,
            },
            {
                "trigger": "my portfolio",
                "triggers": ["my portfolio"],
                "content": PORTFOLIO_URL,
            },
        ]
        dictionary = [{"spoken": "fast whisper", "replacement": "Faster-Whisper"}]
        pipe = UniversalPipeline()

        # 1. Direct trigger expansion through full dev/IDE pipeline preserves all blank lines, ".env", and "README.md" (never "@README.md")
        out_direct = pipe.process(
            "Safely update my GitHub.",
            snippets=snips,
            dictionary=dictionary,
            app_name="Antigravity",
            app_category="dev",
            auto_routed=True,
            cleanup_level="light",
            writing_style="code",
        )
        self.assertEqual(out_direct, multiline_body)
        self.assertNotIn("@README.md", out_direct)
        self.assertIn("credentials, .env files", out_direct)

        # 2. Already-restored multiline snippet passed back into UniversalPipeline.process() stays 100% verbatim
        sh, pairs = VoiceTriggerExpander.shield_snippets("Safely update my GitHub.", snips)
        restored = VoiceTriggerExpander.restore_snippets(sh, pairs)
        out_restored = pipe.process(
            restored,
            snippets=snips,
            dictionary=dictionary,
            app_name="Antigravity",
            app_category="dev",
            auto_routed=True,
            cleanup_level="medium",
            writing_style="formal",
        )
        self.assertEqual(out_restored, multiline_body)

        # 3. Self-referential trigger phrase ('my social links' inside body) is 100% idempotent (never doubled)
        first_expand = VoiceTriggerExpander.expand_triggers("These are my social links.", snips)
        second_expand = VoiceTriggerExpander.expand_triggers(first_expand, snips)
        self.assertEqual(second_expand, first_expand)
        self.assertEqual(second_expand.count("LinkedIn:"), 1)

        out_social = pipe.process(
            "These are my social links.",
            snippets=snips,
            dictionary=dictionary,
            app_name="Antigravity",
            app_category="dev",
            auto_routed=True,
        )
        self.assertEqual(out_social.count("LinkedIn:"), 1)
        self.assertEqual(out_social.count("My GitHub:"), 1)
        self.assertEqual(pipe.process(out_social, snippets=snips, dictionary=dictionary, app_name="Antigravity", app_category="dev"), out_social)

        # 4. Messaging/formal terminal punctuation styles never strip or add trailing periods onto Quick Text snippets
        out_wa = pipe.process(
            "Safely update my GitHub.",
            snippets=snips,
            app_name="WhatsApp",
            app_category="messaging",
            writing_style="casual",
        )
        self.assertEqual(out_wa, multiline_body)
        out_url = pipe.process(
            "my portfolio",
            snippets=snips,
            app_name="Notepad",
            writing_style="formal",
        )
        self.assertEqual(out_url, PORTFOLIO_URL)

        # 5. Streaming chunk normalization keeps Quick Text trigger unexpanded mid-stream while running VocabEngine
        chunk_norm = GeminiFlowApp._normalize_streaming_chunk_text(
            "Safely update my GitHub and check fast whisper",
            snips,
            app_scope="code",
        )
        self.assertNotIn("\n", chunk_norm)
        self.assertIn("Safely update my GitHub", chunk_norm)
        self.assertIn("Faster-Whisper", chunk_norm)


if __name__ == "__main__":
    unittest.main()
