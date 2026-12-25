"""
Gemini Flow - Production Live UI Showcase Capture
Captures high-resolution, pixel-perfect screenshots of the current running application UI
using an isolated temporary configuration (zero personal data, zero real API keys):
- Compact Liquid Glass Floating HUD (36x36 idle / 156x40 active)
- Obsidian Luxury Top Bar + Ctrl+K Command Palette
- Grouped Left Navigation Sidebar (WORKSPACE / INTELLIGENCE / CAPTURE)
- All 7 Settings Control Center tabs (Cost & Productivity inside API General; Vision-Guided Voice & Context Intelligence + Segmented VU Meter + 101+ Languages inside Audio Device)
"""
import sys
import os
import time
import shutil
import tempfile
import datetime
from pathlib import Path

# 1. Strictly isolate environment BEFORE importing app.config so real %APPDATA% & keys are never read
_TEMP_APPDATA = Path(tempfile.mkdtemp(prefix="gf_showcase_"))
os.environ["APPDATA"] = str(_TEMP_APPDATA)
os.environ["LOCALAPPDATA"] = str(_TEMP_APPDATA)
for _env_k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "DEEPGRAM_API_KEY"):
    os.environ.pop(_env_k, None)

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from PyQt6.QtWidgets import QApplication, QLineEdit
from PyQt6.QtCore import Qt, QRectF, QEvent
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap

from app.config import ConfigManager
from app.ui.settings_dialog import SettingsDialog
from app.ui.floating_hud import FloatingHUD
from app.ui.luxury_theme import CommandPaletteDialog

# Sample technical history records (Zero personal data, pure production showcase)
SHOWCASE_HISTORY = [
    {
        "id": "rec-001",
        "timestamp": datetime.datetime.now().isoformat(),
        "time_str": datetime.datetime.now().strftime("%Y-%m-%d %I:%M:%S %p"),
        "text": "Refactored audio capture pipeline: integrated polyphase resampler (scipy.signal.resample_poly) and continuous PCM16 streaming to achieve zero truncation.",
        "raw_text": "refactored audio capture pipeline integrated polyphase resampler scipy signal resample poly and continuous pcm16 streaming to achieve zero truncation",
        "prompt": "",
        "duration": 4.12,
        "mode": "clean_dictation",
        "model": "groq-whisper-turbo",
        "app_name": "Visual Studio Code",
        "title": "Zero-Truncation Pipeline Refactor",
        "api_key_tag": "GroqLPU",
        "is_pinned": True,
        "is_favorite": True
    },
    {
        "id": "rec-002",
        "timestamp": (datetime.datetime.now() - datetime.timedelta(minutes=45)).isoformat(),
        "time_str": (datetime.datetime.now() - datetime.timedelta(minutes=45)).strftime("%Y-%m-%d %I:%M:%S %p"),
        "text": "System Architecture: implemented seamless fallback between cloud Gemini 2.5 Flash, Groq LPU, and local on-device Faster-Whisper int8 engine.",
        "raw_text": "system architecture implemented seamless fallback between cloud gemini 2.5 flash groq lpu and local on device faster whisper int8 engine",
        "prompt": "",
        "duration": 3.85,
        "mode": "clean_dictation",
        "model": "offline-whisper",
        "app_name": "Slack",
        "title": "Offline Whisper Failover Verification",
        "api_key_tag": "LocalDevice",
        "is_pinned": True,
        "is_favorite": True
    },
    {
        "id": "rec-003",
        "timestamp": (datetime.datetime.now() - datetime.timedelta(hours=2)).isoformat(),
        "time_str": (datetime.datetime.now() - datetime.timedelta(hours=2)).strftime("%Y-%m-%d %I:%M:%S %p"),
        "text": "Universal voice command executed: created GitHub issue with reproduction steps, expected vs actual behavior, and environment metadata.",
        "raw_text": "universal voice command executed created github issue with reproduction steps expected vs actual behavior and environment metadata",
        "prompt": "",
        "duration": 5.20,
        "mode": "clean_dictation",
        "model": "gemini-2.5-flash",
        "app_name": "GitHub Desktop",
        "title": "Command: Create GitHub Issue",
        "api_key_tag": "GoogleAIStudio",
        "is_pinned": False,
        "is_favorite": False
    },
    {
        "id": "rec-004",
        "timestamp": (datetime.datetime.now() - datetime.timedelta(days=1)).isoformat(),
        "time_str": (datetime.datetime.now() - datetime.timedelta(days=1)).strftime("%Y-%m-%d %I:%M:%S %p"),
        "text": "def calculate_token_savings(cached_tokens: int, cost_per_million: float) -> float:\n    return (cached_tokens / 1_000_000.0) * cost_per_million",
        "raw_text": "def calculate token savings cached tokens int cost per million float returns float return cached tokens divided by 1 million times cost per million",
        "prompt": "code_snippet",
        "duration": 6.40,
        "mode": "prompt_enhancement",
        "model": "gemini-2.5-flash",
        "app_name": "PyCharm",
        "title": "Python Helper Implementation",
        "api_key_tag": "GoogleAIStudio",
        "is_pinned": False,
        "is_favorite": False
    }
]


def capture_all():
    try:
        app = QApplication.instance() or QApplication(sys.argv)

        cfg = ConfigManager()
        cfg.get_history = lambda: SHOWCASE_HISTORY

        out_dir = PROJECT_ROOT / "docs" / "screenshots"
        out_dir.mkdir(parents=True, exist_ok=True)

        # 1. Capture Settings Dialog (Obsidian Dark Mode)
        dlg = SettingsDialog(cfg, None)
        dlg.resize(1520, 920)
        dlg.theme_mode = "dark"
        dlg._apply_theme()

        # Mask credentials securely with mock values
        if hasattr(dlg, "api_key_input") and dlg.api_key_input:
            dlg.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
            dlg.api_key_input.setText("AIzaSy_SHOWCASE_DEMO_MASKED_KEY_0000")
        if hasattr(dlg, "api_status_label") and dlg.api_status_label:
            dlg.api_status_label.setText(
                "Connection verified! Gemini API is active (gemini-2.5-flash, latency: 0.92s) — Key secured in Windows DPAPI"
            )
            dlg.api_status_label.setStyleSheet("color: #10B981; font-weight: 600; border: none; font-size: 12px;")

        if hasattr(dlg, "groq_key_input") and dlg.groq_key_input:
            dlg.groq_key_input.setEchoMode(QLineEdit.EchoMode.Password)
            dlg.groq_key_input.setText("gsk_SHOWCASE_DEMO_MASKED_KEY_0000000")
        if hasattr(dlg, "groq_status_label") and dlg.groq_status_label:
            dlg.groq_status_label.setText(
                "Groq LPU verified! whisper-large-v3-turbo active (< 250ms) — Key secured in Windows DPAPI"
            )
            dlg.groq_status_label.setStyleSheet("color: #10B981; font-weight: 600; border: none; font-size: 12px;")

        if hasattr(dlg, "mic_level_bar") and dlg.mic_level_bar:
            dlg.mic_level_bar.setValue(68)
        if hasattr(dlg, "mic_level_label") and dlg.mic_level_label:
            dlg.mic_level_label.setText("68%")
            dlg.mic_level_label.setStyleSheet(
                "color: #10B981; font-size: 12px; font-weight: 700; min-width: 42px; "
                "font-family: 'Century', 'Times New Roman', serif; border: none; background: transparent;"
            )

        dlg.show()
        for _ in range(15):
            app.processEvents()
            time.sleep(0.02)

        # Map all 7 active tab indices (0..6) to showcase filenames
        tab_mapping = {
            0: "01-main-dashboard.png",
            6: "02-audio-device.png",
            1: "03-hotkeys-mode.png",
            2: "05-vocabulary-engine.png",
            3: "06-custom-dictionary.png",
            4: "07-quick-text.png",
            5: "08-history.png",
        }

        for idx, filename in tab_mapping.items():
            dlg.tabs.setCurrentIndex(idx)
            if hasattr(dlg, "nav_buttons") and idx < len(dlg.nav_buttons):
                for b in dlg.nav_buttons:
                    b.set_active(False)
                dlg.nav_buttons[idx].set_active(True)

            if idx == 4 and hasattr(dlg, "_on_snippet_selected"):
                dlg._on_snippet_selected()
                QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            if idx == 5 and hasattr(dlg, "_refresh_history"):
                dlg._refresh_history()
            if idx == 6 and hasattr(dlg, "_mic_scan_in_flight"):
                deadline = time.time() + 3.0
                while getattr(dlg, "_mic_scan_in_flight", False) and time.time() < deadline:
                    app.processEvents()
                    time.sleep(0.03)

            for _ in range(15):
                app.processEvents()
                time.sleep(0.02)

            if idx == 6:
                if hasattr(dlg, "mic_level_bar") and dlg.mic_level_bar:
                    dlg.mic_level_bar.setValue(68)
                if hasattr(dlg, "mic_level_label") and dlg.mic_level_label:
                    dlg.mic_level_label.setText("68%")
                    dlg.mic_level_label.setStyleSheet(
                        "color: #10B981; font-size: 12px; font-weight: 700; min-width: 42px; "
                        "font-family: 'Century', 'Times New Roman', serif; border: none; background: transparent;"
                    )
                for _ in range(5):
                    app.processEvents()

            save_p = out_dir / filename
            pix = dlg.grab()
            pix.save(str(save_p), "PNG")
            print(f"Captured Tab {idx} -> {save_p.name} [{pix.width()}x{pix.height()}]")

            if idx == 0:
                scroll_w = dlg.tabs.widget(0)
                if hasattr(scroll_w, "verticalScrollBar"):
                    sb = scroll_w.verticalScrollBar()
                    sb.setValue(sb.maximum())
                    for _ in range(10):
                        app.processEvents()
                        time.sleep(0.02)
                    cost_p = out_dir / "01b-api-cost-productivity.png"
                    cost_pix = dlg.grab()
                    cost_pix.save(str(cost_p), "PNG")
                    print(f"Captured Tab {idx} (Cost & Productivity) -> {cost_p.name} [{cost_pix.width()}x{cost_pix.height()}]")
                    sb.setValue(0)

            if idx == 6:
                scroll_w = dlg.tabs.widget(6)
                if hasattr(scroll_w, "verticalScrollBar"):
                    sb = scroll_w.verticalScrollBar()
                    sb.setValue(int(sb.maximum() * 0.45))
                    for _ in range(10):
                        app.processEvents()
                        time.sleep(0.02)
                    dsp_p = out_dir / "02b-audio-dsp-offline.png"
                    dsp_pix = dlg.grab()
                    dsp_pix.save(str(dsp_p), "PNG")
                    print(f"Captured Tab {idx} (DSP & Offline Fallback) -> {dsp_p.name} [{dsp_pix.width()}x{dsp_pix.height()}]")

                    sb.setValue(sb.maximum())
                    for _ in range(10):
                        app.processEvents()
                        time.sleep(0.02)
                    lang_p = out_dir / "02c-audio-languages.png"
                    lang_pix = dlg.grab()
                    lang_pix.save(str(lang_p), "PNG")
                    print(f"Captured Tab {idx} (Languages) -> {lang_p.name} [{lang_pix.width()}x{lang_pix.height()}]")
                    sb.setValue(0)

        # 2. Capture Ctrl+K Command Palette overlay (10-command-palette.png)
        try:
            items = [
                ("Go to API & Routing (Cost & Behavior)", "Section 01", lambda: None),
                ("Go to Hotkeys Mode (35ms PTT)", "Section 02", lambda: None),
                ("Go to Vocabulary Engine", "Section 03", lambda: None),
                ("Go to Custom Dictionary", "Section 04", lambda: None),
                ("Go to Quick Text Macros", "Section 05", lambda: None),
                ("Go to Dictation History", "Section 06", lambda: None),
                ("Go to Audio Device & Vision Context", "Section 07", lambda: None),
            ]
            pal = CommandPaletteDialog(items, is_light=False, parent=dlg)
            pal.show()
            for _ in range(10):
                app.processEvents()
                time.sleep(0.02)
            pal_pix = pal.grab()
            pal_save = out_dir / "10-command-palette.png"
            pal_pix.save(str(pal_save), "PNG")
            pal.close()
            print(f"Captured Command Palette -> {pal_save.name} [{pal_pix.width()}x{pal_pix.height()}]")
        except Exception as e:
            print(f"Command palette capture notice: {e}")

        dlg.close()

        # 3. Capture Floating HUD (00-floating-hud.png) — Idle Drop + Active Listening Pill
        try:
            from PyQt6.QtGui import QFont

            def _settle_hud(widget, duration_s: float = 0.75):
                steps = max(10, int(duration_s / 0.02))
                for _ in range(steps):
                    app.processEvents()
                    time.sleep(0.02)

            hud = FloatingHUD(cfg)
            hud.show()
            _settle_hud(hud, 0.75)
            idle_pix = hud.grab()
            idle_w, idle_h = hud.width(), hud.height()

            hud.show_state(FloatingHUD.STATE_LISTENING)
            hud.update_volume(0.75)
            _settle_hud(hud, 0.75)
            # Keep peak bar levels lively for capture
            hud.update_volume(0.75)
            app.processEvents()
            listen_pix = hud.grab()
            listen_w, listen_h = hud.width(), hud.height()

            hud.close()

            hud_save_p = out_dir / "00-floating-hud.png"
            dpr = max(1.0, float(listen_pix.devicePixelRatio()))
            canvas_w, canvas_h = 820, 220
            canvas = QPixmap(int(canvas_w * dpr), int(canvas_h * dpr))
            canvas.setDevicePixelRatio(dpr)
            canvas.fill(QColor(11, 15, 25))
            p = QPainter(canvas)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

            # Subtle outer border
            p.setPen(QPen(QColor(30, 41, 59), 1))
            p.drawRoundedRect(QRectF(0.5, 0.5, canvas_w - 1, canvas_h - 1), 14, 14)

            # Left card: Idle Drop (36x36) | Right card: Active Dictation Pill (156x40)
            cards = [
                ("IDLE DROP (36x36)", idle_pix, idle_w, idle_h, 40, 240),
                ("ACTIVE LISTENING PILL (156x40 · Ctrl+Space)", listen_pix, listen_w, listen_h, 300, 480),
            ]
            label_font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            p.setFont(label_font)
            for title, pix, lw, lh, card_x, card_w in cards:
                card_rect = QRectF(card_x, 26, card_w, 168)
                card_path = QPainterPath()
                card_path.addRoundedRect(card_rect, 18, 18)
                p.fillPath(card_path, QColor(18, 25, 43))
                p.setPen(QPen(QColor(42, 56, 86), 1))
                p.drawPath(card_path)

                p.setPen(QColor(148, 163, 184))
                p.drawText(QRectF(card_x, 150, card_w, 28), Qt.AlignmentFlag.AlignCenter, title)

                px = card_x + (card_w - lw) / 2.0
                py = 26 + (128 - lh) / 2.0
                p.drawPixmap(QRectF(px, py, lw, lh), pix, QRectF(0, 0, pix.width(), pix.height()))

            p.end()
            canvas.save(str(hud_save_p), "PNG")
            print(f"Captured Floating HUD -> {hud_save_p.name} [{canvas.width()}x{canvas.height()} @ {dpr}x DPR]")
        except Exception as e:
            print(f"HUD capture notice: {e}")

        print("All live UI screenshots successfully captured into docs/screenshots/!")
    finally:
        shutil.rmtree(_TEMP_APPDATA, ignore_errors=True)


if __name__ == "__main__":
    capture_all()
