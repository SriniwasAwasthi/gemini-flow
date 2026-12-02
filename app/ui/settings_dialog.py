"""
Settings & History Dialog for Gemini Flow (PyQt6)
Features API configuration, interactive hotkey recorder, AI dictation presets, audio device selector,
custom phonetic dictionary, voice snippets manager, direct history copy, and AI prompt transformer.
"""
import os
import sys
import time
import logging
import threading
from typing import Optional, List, Dict, Set, Any, Tuple

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject, QDate, QSize, QEvent, QPoint
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget, QLabel,
    QLineEdit, QPushButton, QComboBox, QRadioButton, QButtonGroup,
    QCheckBox, QTextEdit, QListWidget, QListWidgetItem, QProgressBar,
    QMessageBox, QFrame, QScrollArea, QApplication, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QListView,
    QInputDialog, QDialogButtonBox, QSizePolicy, QTreeWidget,
    QTreeWidgetItem, QMenu, QCalendarWidget, QStyledItemDelegate
)
from PyQt6.QtGui import QFont, QColor, QIcon, QAction, QTextDocument, QPainter, QLinearGradient, QBrush, QPen
from pynput import keyboard

from ..audio_recorder import AudioRecorder
from ..text_injector import TextInjector
from ..router.model_router import MODEL_REGISTRY, ModelRouter
from ..profiles.profile_manager import ProfileManager, BUILTIN_PROFILES
from ..vocabulary.vocab_engine import VocabularyEngine, VocabularyEntry
from ..benchmark.benchmark_engine import MetricsTracker, BenchmarkEngine, BENCHMARK_TEST_SUITE
from ..security.security_manager import SecurityManager
from ..transformation.transform_engine import TransformType, TransformEngine
from ..cost_awareness import (
    CostAwarenessTracker,
    MODEL_PRICING,
    MILESTONES_TABLE,
    MilestoneInfo,
    get_milestone_info,
    format_duration
)
from ..languages import get_all_languages, REGIONS, REGION_ALL, LanguageItem, fuzzy_search_languages, get_language_by_name

from pathlib import Path

logger = logging.getLogger("GeminiFlow.SettingsDialog")

_RESOURCES_DIR = Path(__file__).parent.parent / "resources"
_CHECK_ICON = (_RESOURCES_DIR / "check.png").resolve().as_posix()
_RADIO_ICON = (_RESOURCES_DIR / "radio.png").resolve().as_posix()
_CHEVRON_DOWN = (_RESOURCES_DIR / "chevron-down.svg").resolve().as_posix()
_CHEVRON_DOWN_HOVER = (_RESOURCES_DIR / "chevron-down-hover.svg").resolve().as_posix()
_CHEVRON_DOWN_LIGHT = (_RESOURCES_DIR / "chevron-down-light.svg").resolve().as_posix()


class SafeComboBox(QComboBox):
    """
    Rock-Solid QComboBox subclass for Windows.
    Prevents popup dropdowns from instantly snapping shut on mouse-release.
    Enforces a smooth 200ms debounce protection against premature dismissal.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self._popup_open_time = 0.0

    def showPopup(self):
        import time
        self._popup_open_time = time.time()
        super().showPopup()

    def hidePopup(self):
        import time
        # If user opened the popup within the last 220ms, ignore immediate closing from mouse release
        if time.time() - self._popup_open_time < 0.22:
            return
        super().hidePopup()

DARK_STYLE = """
QDialog {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #080C14, stop:0.5 #0B0F19, stop:1 #080C14);
    color: #F8FAFC;
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
}
QTabWidget::pane {
    border: 1px solid rgba(255, 255, 255, 0.08);
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(17, 24, 39, 0.95), stop:1 rgba(11, 15, 25, 0.98));
    border-radius: 14px;
    padding: 8px;
    top: 0px;
}
QTabBar {
    qproperty-drawBase: 0;
    background: transparent;
    border: none;
    margin-bottom: 8px;
}
QTabBar::tab {
    background: rgba(15, 23, 42, 0.85);
    color: #94A3B8;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 9px;
    padding: 9px 15px;
    margin-right: 4px;
    margin-bottom: 4px;
    font-weight: 600;
    font-size: 12px;
    min-height: 18px;
}
QTabBar::tab:hover {
    background: rgba(30, 41, 59, 0.9);
    color: #F8FAFC;
    border: 1px solid rgba(99, 102, 241, 0.4);
}
QTabBar::tab:selected {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:0.5 #6366F1, stop:1 #7C3AED);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.25);
    font-weight: 700;
}
QLabel {
    color: #E2E8F0;
    font-size: 13px;
}
QLineEdit, QTextEdit {
    background-color: #060913;
    color: #F8FAFC;
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 13px;
}
QLineEdit:hover, QTextEdit:hover {
    border: 1px solid rgba(99, 102, 241, 0.4);
}
QLineEdit:focus, QTextEdit:focus {
    border: 1px solid #6366F1;
    background-color: #0A0F1D;
}
QComboBox {
    background-color: #060913;
    color: #F8FAFC;
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 13px;
    min-height: 24px;
}
QComboBox:hover {
    border: 1px solid rgba(99, 102, 241, 0.4);
}
QComboBox:focus {
    border: 1px solid #6366F1;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border-left: 1px solid rgba(255, 255, 255, 0.08);
    border-top-right-radius: 8px;
    border-bottom-right-radius: 8px;
}
QComboBox::down-arrow {
    image: url({CHEVRON_DOWN});
    width: 14px;
    height: 14px;
}
QComboBox::down-arrow:hover {
    image: url({CHEVRON_DOWN_HOVER});
}
QComboBox QAbstractItemView {
    background-color: #0B0F19;
    color: #F8FAFC;
    selection-background-color: #4F46E5;
    selection-color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 8px;
    padding: 4px;
    outline: none;
}
QComboBox QAbstractItemView::item {
    padding: 8px 12px;
    min-height: 24px;
    border-radius: 6px;
}
QComboBox QAbstractItemView::item:hover {
    background-color: rgba(99, 102, 241, 0.25);
    color: #FFFFFF;
}
QComboBox QAbstractItemView::item:selected {
    background-color: #4F46E5;
    color: #FFFFFF;
}
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:1 #7C3AED);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.18);
    border-radius: 8px;
    padding: 9px 20px;
    font-weight: 700;
    font-size: 13px;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366F1, stop:1 #8B5CF6);
    border: 1px solid rgba(139, 92, 246, 0.6);
}
QPushButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4338CA, stop:1 #6D28D9);
}
QPushButton#secondaryBtn {
    background-color: #1E293B;
    color: #E2E8F0;
    border: 1px solid rgba(255, 255, 255, 0.08);
}
QPushButton#secondaryBtn:hover {
    background-color: #334155;
    border: 1px solid rgba(255, 255, 255, 0.2);
    color: #FFFFFF;
}
QPushButton#refreshBtn {
    background: rgba(56, 189, 248, 0.12);
    color: #38BDF8;
    border: 1px solid rgba(56, 189, 248, 0.35);
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 600;
    font-size: 12px;
}
QPushButton#refreshBtn:hover {
    background: rgba(56, 189, 248, 0.22);
    border: 1px solid #38BDF8;
    color: #FFFFFF;
}
QPushButton#saveBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:0.5 #6366F1, stop:1 #7C3AED);
    color: #FFFFFF;
    font-weight: 700;
    font-size: 13px;
    border: 1px solid rgba(255, 255, 255, 0.25);
    border-radius: 9px;
    padding: 8px 22px;
}
QPushButton#saveBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366F1, stop:0.5 #7C3AED, stop:1 #9333EA);
    border: 1px solid rgba(255, 255, 255, 0.4);
}
QPushButton#successBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #059669, stop:1 #10B981);
    color: white;
    border: 1px solid rgba(16, 185, 129, 0.4);
}
QPushButton#dangerBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #DC2626, stop:1 #991B1B);
    color: white;
    border: 1px solid rgba(239, 68, 68, 0.3);
}
QPushButton#dangerBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #EF4444, stop:1 #B91C1C);
}
QPushButton#recordKeyBtn {
    background-color: #1E293B;
    color: #38BDF8;
    border: 1px dashed #6366F1;
    padding: 10px 16px;
    font-weight: 600;
    text-align: center;
}
QPushButton#recordKeyBtn:hover {
    background-color: #334155;
    border: 1px solid #38BDF8;
}
QPushButton#recordKeyBtnActive {
    background-color: #4338CA;
    color: #FDE047;
    border: 2px solid #F59E0B;
    padding: 10px 16px;
    font-weight: bold;
    text-align: center;
}
QCheckBox {
    color: #F8FAFC;
    spacing: 10px;
    font-size: 13px;
    font-weight: 500;
}
QCheckBox::indicator {
    width: 20px;
    height: 20px;
    border-radius: 5px;
    border: 2px solid #64748B;
    background-color: #0B1120;
}
QCheckBox::indicator:hover {
    border: 2px solid #38BDF8;
    background-color: #1E293B;
}
QCheckBox::indicator:checked {
    border: 2px solid #38BDF8;
    background-color: #0284C7;
    image: url({CHECK_ICON});
}
QCheckBox::indicator:checked:hover {
    border: 2px solid #38BDF8;
    background-color: #0369A1;
    image: url({CHECK_ICON});
}
QRadioButton {
    color: #F8FAFC;
    spacing: 10px;
    font-size: 13px;
    font-weight: 500;
}
QRadioButton::indicator {
    width: 20px;
    height: 20px;
    border-radius: 10px;
    border: 2px solid #64748B;
    background-color: #0B1120;
}
QRadioButton::indicator:hover {
    border: 2px solid #38BDF8;
    background-color: #1E293B;
}
QRadioButton::indicator:checked {
    border: 2px solid #38BDF8;
    background-color: #0284C7;
    image: url({RADIO_ICON});
}
QRadioButton::indicator:checked:hover {
    border: 2px solid #38BDF8;
    background-color: #0369A1;
    image: url({RADIO_ICON});
}
QListWidget, QTableWidget, QTreeWidget {
    background-color: #060913;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    color: #F8FAFC;
    padding: 6px;
    outline: none;
}
QListWidget::item, QTreeWidget::item {
    padding: 8px 12px;
    border-radius: 6px;
    margin-bottom: 2px;
    background-color: transparent;
}
QListWidget::item:hover, QTreeWidget::item:hover {
    background-color: rgba(30, 41, 59, 0.7);
    color: #38BDF8;
}
QListWidget::item:selected, QTreeWidget::item:selected {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4338CA, stop:1 #6366F1);
    color: #FFFFFF;
}
QTableWidget {
    gridline-color: #1E293B;
    font-size: 14px;
}
QTableWidget::item {
    padding: 6px 12px;
    border-bottom: 1px solid #1E293B;
    color: #FFFFFF;
    font-size: 14px;
}
QTableWidget::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
    font-weight: bold;
}
QTableWidget::item:hover {
    background-color: #1E293B;
}
QHeaderView::section {
    background-color: #0F172A;
    color: #38BDF8;
    padding: 8px 12px;
    border: none;
    border-bottom: 2px solid #6366F1;
    font-weight: 700;
    font-size: 12px;
}
QPushButton#historyChip {
    background-color: #1E293B;
    color: #94A3B8;
    border: 1px solid #475569;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 500;
    min-height: 20px;
}
QPushButton#historyChip:hover {
    background-color: #334155;
    color: #38BDF8;
    border: 1px solid #38BDF8;
}
QProgressBar {
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    background: #060913;
    text-align: center;
    color: #FFFFFF;
    font-weight: 700;
    font-size: 11px;
    min-height: 18px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10B981, stop:0.5 #06B6D4, stop:1 #6366F1);
    border-radius: 7px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
    border-radius: 4px;
}
QScrollBar::handle:vertical {
    background: rgba(100, 116, 139, 0.45);
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #6366F1;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    background: none;
    border: none;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 2px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal {
    background: rgba(100, 116, 139, 0.45);
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: #6366F1;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
    background: none;
    border: none;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: none;
}
QMenu {
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 8px;
    padding: 6px;
}
QMenu::item {
    padding: 8px 24px 8px 16px;
    border-radius: 4px;
    font-size: 13px;
}
QMenu::item:selected {
    background-color: #4F46E5;
    color: white;
}
QMenu::separator {
    height: 1px;
    background: rgba(255, 255, 255, 0.08);
    margin: 4px 8px;
}
QCalendarWidget QWidget {
    background-color: #0F172A;
    color: #F8FAFC;
}
QFrame#micCard, QFrame#dspCard, QFrame#offlineCard, QFrame#langCard, QFrame#apiCard, QFrame#secCard, QFrame#showcaseCard, QFrame#milestoneCard {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(22, 31, 50, 0.8), stop:1 rgba(15, 23, 42, 0.9));
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
}
QFrame#leftSidebar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(11, 15, 25, 0.95), stop:1 rgba(8, 12, 20, 0.98));
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 14px;
}
QFrame#sidebarWaveCard {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(15, 23, 42, 0.7), stop:1 rgba(8, 12, 20, 0.95));
    border: 1px solid rgba(56, 189, 248, 0.22);
    border-radius: 12px;
    padding: 8px;
}
QFrame#tabHeroBanner {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(30, 58, 138, 0.45), stop:0.5 rgba(15, 23, 42, 0.92), stop:1 rgba(30, 27, 75, 0.45));
    border: 1px solid rgba(99, 102, 241, 0.35);
    border-radius: 12px;
    padding: 12px 16px;
}
QLabel#heroBannerTitle { color: #FFFFFF; font-size: 16px; font-weight: 800; }
QLabel#heroBannerSubtitle { color: #94A3B8; font-size: 11px; }
QLabel#heroBannerQuote { color: #CBD5E1; font-size: 11px; font-style: italic; }
QTextEdit#historyDetailText, QTextEdit#showcaseOutputEdit {
    background-color: #0B1120;
    color: #F8FAFC;
    border: 1px solid #334155;
    border-radius: 8px;
}
QLabel#blueSectionHeader, QLabel#blueSectionTitle {
    color: #38BDF8;
    font-weight: 700;
    font-size: 15px;
    border: none;
    background: transparent;
}
QLabel#sidebarBrandTitle {
    color: #FFFFFF;
    font-weight: 800;
    font-size: 15px;
}
QLabel#waveSlogan {
    color: #38BDF8;
}
QLabel#descLabel { color: #94A3B8; }
QLabel#blueSectionHeader, QLabel#blueSectionHeader, QLabel#blueSectionTitle { color: #0284C7; font-weight: 700; font-size: 15px; border: none; background: transparent; }
QPushButton#themeToggleBtn {
    background: rgba(56, 189, 248, 0.12);
    color: #38BDF8;
    border: 1px solid rgba(56, 189, 248, 0.35);
    border-radius: 8px;
    padding: 5px 12px;
    font-weight: 700;
    font-size: 11px;
}
QPushButton#themeToggleBtn:hover {
    background: rgba(56, 189, 248, 0.22);
    border-color: #38BDF8;
    color: #FFFFFF;
}
QFrame#micCard, QFrame#dspCard, QFrame#offlineCard, QFrame#langCard, QFrame#apiCard, QFrame#secCard, QFrame#showcaseCard, QFrame#milestoneCard, QFrame#temporalStatCard, QFrame#autoCostCard, QFrame#sandboxCard, QFrame#historyCard, QFrame#sampleCard, QFrame#profileDetailCard, QFrame#promptCard {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(22, 31, 50, 0.8), stop:1 rgba(15, 23, 42, 0.9));
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
}
QFrame#spokenBox, QFrame#statHeroBox {
    background-color: #1E293B;
    border: 1px dashed #6366F1;
    border-radius: 8px;
    padding: 8px;
}
QLabel#sampleBox {
    background-color: #0F172A;
    border: 1px solid #1E293B;
    border-radius: 6px;
    padding: 10px 14px;
    color: #FDE047;
    font-size: 13px;
    font-weight: 600;
    font-family: Consolas, 'Segoe UI';
}
QLabel#showcasePurposeLabel {
    color: #E2E8F0;
    font-size: 12px;
    background: #1E293B;
    border-radius: 6px;
    padding: 8px 10px;
    border: 1px solid #334155;
}
QLabel#showcaseSpokenText {
    color: #CBD5E1;
    font-size: 12px;
    font-style: italic;
    border: none;
    background: transparent;
}
QLabel#milestoneBadge, QLabel#sampleBadge {
    color: #FFFFFF;
    font-weight: bold;
    font-size: 11px;
    background: #0284C7;
    border-radius: 4px;
    padding: 3px 8px;
    border: none;
}
QLabel#showcaseBadge {
    color: #38BDF8;
    font-weight: bold;
    font-size: 11px;
    background: #0369A1;
    border-radius: 4px;
    padding: 3px 8px;
    border: none;
}
QLabel#activePromptBadge, QLabel#autoCostBadge {
    color: #10B981;
    font-weight: bold;
    font-size: 11px;
    background: #064E3B;
    border-radius: 4px;
    padding: 3px 8px;
    border: none;
}
QLabel#statScopeBadge {
    color: #38BDF8;
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#statTimeSavedHero {
    font-size: 16px;
    font-weight: bold;
    color: #38BDF8;
    border: none;
    background: transparent;
}
QLabel#statSpeedupBadge {
    color: #10B981;
    font-weight: bold;
    font-size: 11px;
    background: #064E3B;
    border-radius: 4px;
    padding: 2px 6px;
    border: none;
}
QLabel#statComparisonLabel {
    color: #94A3B8;
    font-size: 11px;
    border: none;
    background: transparent;
}
QLabel#statPromptLabel {
    color: #94A3B8;
    font-size: 12px;
    border: none;
    background: transparent;
}
QLabel#statValWhite {
    color: #F8FAFC;
    font-size: 12px;
    font-weight: bold;
    border: none;
    background: transparent;
}
QLabel#statValMuted {
    color: #CBD5E1;
    font-size: 12px;
    border: none;
    background: transparent;
}
QLabel#statValBlue {
    color: #38BDF8;
    font-size: 12px;
    border: none;
    background: transparent;
}
QLabel#statValGreen {
    color: #10B981;
    font-size: 12px;
    font-weight: bold;
    border: none;
    background: transparent;
}
QLabel#statValGold {
    color: #F59E0B;
    font-size: 12px;
    font-weight: bold;
    border: none;
    background: transparent;
}
QLabel#vocabTestOutput {
    color: #10B981;
    font-weight: 700;
    font-size: 13px;
    border: none;
    background: transparent;
}
QLabel#controlLabel, QLabel#vocabResultLabel {
    color: #E2E8F0;
    font-size: 12px;
    font-weight: 600;
    border: none;
    background: transparent;
}
QLabel#profileDescLabel {
    color: #E2E8F0;
    font-size: 13px;
    font-weight: 500;
    border: none;
    background: transparent;
}
QLabel#profileModelBadge {
    color: #38BDF8;
    font-weight: 700;
    background: #1E293B;
    border: 1px solid #0284C7;
    border-radius: 6px;
    padding: 4px 10px;
}
QLabel#profileVocabTags {
    color: #A78BFA;
    font-weight: 600;
    border: none;
    background: transparent;
}
QFrame#tabSeparator {
    background-color: #334155;
    max-height: 1px;
    margin: 10px 0;
}
QLabel#milestoneDesc {
    color: #E2E8F0;
    font-size: 13px;
    font-weight: 500;
    border: none;
    background: transparent;
}
QPushButton#presetHotkeyBtn {
    background-color: #1E293B;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 6px 14px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#presetHotkeyBtn:hover {
    background-color: #334155;
    color: #38BDF8;
    border-color: #38BDF8;
}
QLabel#escInfoLabel {
    color: #38BDF8;
    font-size: 12px;
    background: #0F172A;
    border: 1px solid #334155;
    padding: 10px 14px;
    border-radius: 6px;
    margin-top: 4px;
}
QTabWidget#historyDetailTabs::pane {
    border: 1px solid #1E293B;
    background-color: #0F172A;
    border-radius: 6px;
}
QTabWidget#historyDetailTabs QTabBar::tab {
    background: #0B1120;
    color: #94A3B8;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 600;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
}
QTabWidget#historyDetailTabs QTabBar::tab:selected {
    background: #1E293B;
    color: #38BDF8;
    border-bottom: 2px solid #38BDF8;
}
QTextEdit#historyDetailText, QTextEdit#historyRawDetailText {
    background-color: #0F172A;
    color: #FFFFFF;
    border: none;
    font-size: 13px;
    line-height: 1.5;
}
QLabel#historyBadge {
    color: #94A3B8;
    background-color: #1E293B;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 11px;
}
QLabel#historyBadgeSafeguard {
    color: #38BDF8;
    background-color: #0C4A6E;
    border: 1px solid #0284C7;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#langStatusBadge {
    font-size: 12px;
    font-weight: 700;
    color: #38BDF8;
    background-color: #1E293B;
    padding: 6px 12px;
    border-radius: 6px;
    border: 1px solid #334155;
}
QPushButton#langRegionBtn {
    font-size: 11px;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 4px;
    background-color: #1E293B;
    color: #94A3B8;
    border: 1px solid #334155;
}
QPushButton#langRegionBtn:checked {
    background-color: #0284C7;
    color: #FFFFFF;
    border: 1px solid #38BDF8;
}
QTableWidget#langTable {
    background-color: #0B1120;
    border: 1px solid #1E293B;
    border-radius: 6px;
    gridline-color: #1E293B;
    selection-background-color: #1E293B;
}
QTableWidget#langTable QHeaderView::section {
    background-color: #1E293B;
    color: #38BDF8;
    font-weight: bold;
    border: 1px solid #0F172A;
    padding: 4px;
}
QFrame#routerStatusCard, QFrame#routerSelectCard, QFrame#routerSpokenCard, QFrame#routerModelCard, QFrame#benchMetricsCard, QFrame#benchSuiteCard {
    background-color: #0F172A;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 12px;
}
QLabel#routerOutputBox {
    background-color: #0B1120;
    border: 1px solid #1E293B;
    border-radius: 6px;
    padding: 8px;
    color: #10B981;
    font-size: 12px;
    font-family: Consolas, 'Segoe UI';
}
QLabel#benchStatPill {
    background: #1E293B;
    padding: 8px 12px;
    border-radius: 6px;
    font-size: 12px;
    border: none;
    color: #F8FAFC;
}
QLabel#routerActiveBadge {
    color: #10B981;
    font-weight: 700;
    font-size: 13px;
    border: none;
}
QFrame#filterTagBar {
    background-color: #1E293B;
    border: 1px solid #0284C7;
    border-radius: 6px;
    padding: 4px 10px;
}
QPushButton#langSuggestionBtn {
    font-size: 11px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 4px;
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid #0284C7;
}
QPushButton#langSuggestionBtn:hover {
    background-color: #0369A1;
    border: 1px solid #38BDF8;
    color: #FFFFFF;
}
"""
DARK_STYLE = DARK_STYLE.replace("{CHECK_ICON}", _CHECK_ICON).replace("{RADIO_ICON}", _RADIO_ICON).replace("{CHEVRON_DOWN}", _CHEVRON_DOWN).replace("{CHEVRON_DOWN_HOVER}", _CHEVRON_DOWN_HOVER)

LIGHT_STYLE = """
QDialog {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #F8FAFC, stop:0.5 #F1F5F9, stop:1 #E2E8F0);
    color: #000000;
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
}
QTabWidget::pane {
    border: 1px solid #CBD5E1;
    background: #FFFFFF;
    border-radius: 14px;
    padding: 8px;
    top: 0px;
}
QTabBar {
    qproperty-drawBase: 0;
    background: transparent;
    border: none;
    margin-bottom: 8px;
}
QTabBar::tab {
    background: #F1F5F9;
    color: #475569;
    border: 1px solid #CBD5E1;
    border-radius: 9px;
    padding: 9px 15px;
    margin-right: 4px;
    margin-bottom: 4px;
    font-weight: 600;
    font-size: 12px;
    min-height: 18px;
}
QTabBar::tab:hover {
    background: #E2E8F0;
    color: #0284C7;
    border: 1px solid #38BDF8;
}
QTabBar::tab:selected {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:0.5 #3B82F6, stop:1 #4F46E5);
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
    font-weight: 700;
}
QLabel {
    color: #000000;
    font-size: 13px;
}
QLabel#descLabel {
    color: #000000;
    font-weight: 500;
}
QLabel#blueSectionHeader, QLabel#blueSectionHeader, QLabel#blueSectionTitle { color: #0284C7; font-weight: 700; font-size: 15px; border: none; background: transparent; }
QLineEdit, QTextEdit {
    background-color: #FFFFFF;
    color: #000000;
    border: 1.5px solid #CBD5E1;
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 13px;
}
QLineEdit:hover, QTextEdit:hover {
    border: 1.5px solid #38BDF8;
}
QLineEdit:focus, QTextEdit:focus {
    border: 2px solid #2563EB;
    background-color: #FFFFFF;
}
QComboBox {
    background-color: #FFFFFF;
    color: #000000;
    border: 1.5px solid #CBD5E1;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 13px;
    min-height: 24px;
}
QComboBox:hover {
    border: 1.5px solid #38BDF8;
}
QComboBox:focus {
    border: 2px solid #2563EB;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border-left: 1px solid #CBD5E1;
    border-top-right-radius: 8px;
    border-bottom-right-radius: 8px;
}
QComboBox::down-arrow {
    image: url({CHEVRON_DOWN});
    width: 14px;
    height: 14px;
}
QComboBox::down-arrow:hover {
    image: url({CHEVRON_DOWN_HOVER});
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #000000;
    selection-background-color: #2563EB;
    selection-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}
QComboBox QAbstractItemView::item {
    padding: 8px 12px;
    min-height: 24px;
    border-radius: 6px;
    color: #000000;
}
QComboBox QAbstractItemView::item:hover {
    background-color: #EFF6FF;
    color: #0284C7;
}
QComboBox QAbstractItemView::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
}
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:1 #4F46E5);
    color: #FFFFFF;
    border: 1px solid rgba(0, 0, 0, 0.1);
    border-radius: 8px;
    padding: 9px 20px;
    font-weight: 700;
    font-size: 13px;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1D4ED8, stop:1 #4338CA);
}
QPushButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1E40AF, stop:1 #3730A3);
}
QPushButton#secondaryBtn {
    background-color: #F1F5F9;
    color: #0F172A;
    border: 1px solid #CBD5E1;
}
QPushButton#secondaryBtn:hover {
    background-color: #E2E8F0;
    border: 1px solid #94A3B8;
    color: #000000;
}
QPushButton#refreshBtn {
    background: #EFF6FF;
    color: #0284C7;
    border: 1px solid #38BDF8;
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 600;
    font-size: 12px;
}
QPushButton#refreshBtn:hover {
    background: #DBEAFE;
    border: 1px solid #0284C7;
    color: #1D4ED8;
}
QPushButton#saveBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:0.5 #3B82F6, stop:1 #4F46E5);
    color: #FFFFFF;
    font-weight: 700;
    font-size: 13px;
    border: 1px solid rgba(0, 0, 0, 0.15);
    border-radius: 9px;
    padding: 8px 22px;
}
QPushButton#saveBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1D4ED8, stop:0.5 #2563EB, stop:1 #4338CA);
}
QPushButton#themeToggleBtn {
    background: #EFF6FF;
    color: #0284C7;
    border: 1.5px solid #38BDF8;
    border-radius: 8px;
    padding: 5px 12px;
    font-weight: 700;
    font-size: 11px;
}
QPushButton#themeToggleBtn:hover {
    background: #DBEAFE;
    color: #1D4ED8;
    border-color: #0284C7;
}
QPushButton#successBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #059669, stop:1 #10B981);
    color: white;
    border: 1px solid rgba(16, 185, 129, 0.4);
}
QPushButton#dangerBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #DC2626, stop:1 #991B1B);
    color: white;
    border: 1px solid rgba(239, 68, 68, 0.3);
}
QPushButton#dangerBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #EF4444, stop:1 #991B1B);
}
QPushButton#recordKeyBtn {
    background-color: #F1F5F9;
    color: #0284C7;
    border: 2px dashed #38BDF8;
    padding: 10px 16px;
    font-weight: 600;
    text-align: center;
}
QPushButton#recordKeyBtn:hover {
    background-color: #E2E8F0;
    border: 2px solid #0284C7;
}
QCheckBox {
    color: #000000;
    spacing: 10px;
    font-size: 13px;
    font-weight: 600;
}
QCheckBox::indicator {
    width: 20px;
    height: 20px;
    border-radius: 5px;
    border: 2px solid #94A3B8;
    background-color: #FFFFFF;
}
QCheckBox::indicator:hover {
    border: 2px solid #0284C7;
    background-color: #F8FAFC;
}
QCheckBox::indicator:checked {
    border: 2px solid #0284C7;
    background-color: #0284C7;
    image: url({CHECK_ICON});
}
QRadioButton {
    color: #000000;
    spacing: 10px;
    font-size: 13px;
    font-weight: 600;
}
QRadioButton::indicator {
    width: 20px;
    height: 20px;
    border-radius: 10px;
    border: 2px solid #94A3B8;
    background-color: #FFFFFF;
}
QRadioButton::indicator:hover {
    border: 2px solid #0284C7;
    background-color: #F8FAFC;
}
QRadioButton::indicator:checked {
    border: 2px solid #0284C7;
    background-color: #0284C7;
    image: url({RADIO_ICON});
}
QListWidget, QTableWidget, QTreeWidget {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
    color: #000000;
    padding: 6px;
    outline: none;
}
QListWidget::item, QTreeWidget::item {
    padding: 8px 12px;
    border-radius: 6px;
    margin-bottom: 2px;
    background-color: transparent;
    color: #000000;
}
QListWidget::item:hover, QTreeWidget::item:hover {
    background-color: #EFF6FF;
    color: #0284C7;
}
QListWidget::item:selected, QTreeWidget::item:selected {
    background: #2563EB;
    color: #FFFFFF;
}
QTableWidget {
    gridline-color: #E2E8F0;
    font-size: 14px;
}
QTableWidget::item {
    padding: 6px 12px;
    border-bottom: 1px solid #E2E8F0;
    color: #000000;
    font-size: 14px;
}
QTableWidget::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
    font-weight: bold;
}
QTableWidget::item:hover {
    background-color: #EFF6FF;
}
QHeaderView::section {
    background-color: #F1F5F9;
    color: #0284C7;
    padding: 8px 12px;
    border: none;
    border-bottom: 2px solid #2563EB;
    font-weight: 700;
    font-size: 12px;
}
QPushButton#historyChip {
    background-color: #F1F5F9;
    color: #334155;
    border: 1px solid #CBD5E1;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 500;
    min-height: 20px;
}
QPushButton#historyChip:hover {
    background-color: #EFF6FF;
    color: #0284C7;
    border: 1px solid #0284C7;
}
QProgressBar {
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    background: #E2E8F0;
    text-align: center;
    color: #000000;
    font-weight: 700;
    font-size: 11px;
    min-height: 18px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10B981, stop:0.5 #0284C7, stop:1 #2563EB);
    border-radius: 7px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
    border-radius: 4px;
}
QScrollBar::handle:vertical {
    background: #CBD5E1;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #0284C7;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    background: none;
    border: none;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}
QMenu {
    background-color: #FFFFFF;
    color: #000000;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 6px;
}
QMenu::item {
    padding: 8px 24px 8px 16px;
    border-radius: 4px;
    font-size: 13px;
    color: #000000;
}
QMenu::item:selected {
    background-color: #2563EB;
    color: white;
}
QMenu::separator {
    height: 1px;
    background: #E2E8F0;
    margin: 4px 8px;
}
QCalendarWidget QWidget {
    background-color: #FFFFFF;
    color: #000000;
}
QFrame#micCard, QFrame#dspCard, QFrame#offlineCard, QFrame#langCard, QFrame#apiCard, QFrame#secCard, QFrame#showcaseCard, QFrame#milestoneCard {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 12px;
}
QFrame#leftSidebar {
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 14px;
}
QFrame#sidebarWaveCard {
    background: #F8FAFC;
    border: 1px solid #93C5FD;
    border-radius: 12px;
    padding: 8px;
}
QFrame#tabHeroBanner {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #EFF6FF, stop:0.5 #F8FAFC, stop:1 #EEF2FF);
    border: 1px solid #93C5FD;
    border-radius: 12px;
    padding: 12px 16px;
}
QTextEdit#historyDetailText, QTextEdit#showcaseOutputEdit {
    background-color: #FFFFFF;
    color: #000000;
    border: 1.5px solid #CBD5E1;
    border-radius: 8px;
}
QLabel#blueSectionHeader, QLabel#blueSectionTitle {
    color: #0284C7;
    font-weight: 700;
    font-size: 15px;
    border: none;
    background: transparent;
}
QLabel#sidebarBrandTitle {
    color: #0284C7;
    font-weight: 800;
    font-size: 15px;
}
QLabel#waveSlogan {
    color: #0284C7;
}
QLabel#heroBannerTitle { color: #000000; font-size: 16px; font-weight: 800; }
QLabel#heroBannerSubtitle { color: #334155; font-size: 11px; }
QLabel#heroBannerQuote { color: #0284C7; font-size: 11px; font-style: italic; }
QFrame#micCard, QFrame#dspCard, QFrame#offlineCard, QFrame#langCard, QFrame#apiCard, QFrame#secCard, QFrame#showcaseCard, QFrame#milestoneCard, QFrame#temporalStatCard, QFrame#autoCostCard, QFrame#sandboxCard, QFrame#historyCard, QFrame#sampleCard, QFrame#profileDetailCard, QFrame#promptCard {
    background-color: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 12px;
}
QFrame#spokenBox, QFrame#statHeroBox {
    background-color: #F8FAFC;
    border: 1.5px dashed #0284C7;
    border-radius: 8px;
    padding: 8px;
}
QLabel#sampleBox {
    background-color: #F8FAFC;
    border: 1.5px solid #CBD5E1;
    border-radius: 6px;
    padding: 10px 14px;
    color: #000000;
    font-size: 13px;
    font-weight: 700;
    font-family: Consolas, 'Segoe UI';
}
QLabel#showcasePurposeLabel {
    color: #000000;
    font-size: 12px;
    font-weight: 500;
    background: #F1F5F9;
    border-radius: 6px;
    padding: 8px 10px;
    border: 1.5px solid #CBD5E1;
}
QLabel#showcaseSpokenText {
    color: #000000;
    font-size: 12px;
    font-weight: 600;
    font-style: italic;
    border: none;
    background: transparent;
}
QLabel#milestoneBadge, QLabel#sampleBadge {
    color: #FFFFFF;
    font-weight: bold;
    font-size: 11px;
    background: #0284C7;
    border-radius: 4px;
    padding: 3px 8px;
    border: none;
}
QLabel#showcaseBadge {
    color: #FFFFFF;
    font-weight: bold;
    font-size: 11px;
    background: #0284C7;
    border-radius: 4px;
    padding: 3px 8px;
    border: none;
}
QLabel#activePromptBadge, QLabel#autoCostBadge {
    color: #065F46;
    font-weight: bold;
    font-size: 11px;
    background: #D1FAE5;
    border: 1px solid #10B981;
    border-radius: 4px;
    padding: 3px 8px;
}
QLabel#statScopeBadge {
    color: #0284C7;
    background-color: #EFF6FF;
    border: 1px solid #93C5FD;
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#statTimeSavedHero {
    font-size: 16px;
    font-weight: bold;
    color: #0284C7;
    border: none;
    background: transparent;
}
QLabel#statSpeedupBadge {
    color: #065F46;
    font-weight: bold;
    font-size: 11px;
    background: #D1FAE5;
    border: 1px solid #10B981;
    border-radius: 4px;
    padding: 2px 6px;
}
QLabel#statComparisonLabel {
    color: #475569;
    font-size: 11px;
    font-weight: 500;
    border: none;
    background: transparent;
}
QLabel#statPromptLabel {
    color: #000000;
    font-size: 12px;
    font-weight: 600;
    border: none;
    background: transparent;
}
QLabel#statValWhite, QLabel#statValMuted {
    color: #000000;
    font-size: 12px;
    font-weight: 700;
    border: none;
    background: transparent;
}
QLabel#statValBlue {
    color: #0284C7;
    font-size: 12px;
    font-weight: 700;
    border: none;
    background: transparent;
}
QLabel#statValGreen {
    color: #059669;
    font-size: 12px;
    font-weight: 700;
    border: none;
    background: transparent;
}
QLabel#statValGold {
    color: #D97706;
    font-size: 12px;
    font-weight: 700;
    border: none;
    background: transparent;
}
QLabel#vocabTestOutput {
    color: #059669;
    font-weight: 700;
    font-size: 13px;
    border: none;
    background: transparent;
}
QLabel#controlLabel, QLabel#vocabResultLabel {
    color: #000000;
    font-size: 12px;
    font-weight: 600;
    border: none;
    background: transparent;
}
QLabel#profileDescLabel {
    color: #000000;
    font-size: 13px;
    font-weight: 600;
    border: none;
    background: transparent;
}
QLabel#profileModelBadge {
    color: #0284C7;
    font-weight: 700;
    background: #EFF6FF;
    border: 1.5px solid #38BDF8;
    border-radius: 6px;
    padding: 4px 10px;
}
QLabel#profileVocabTags {
    color: #7C3AED;
    font-weight: 700;
    border: none;
    background: transparent;
}
QFrame#tabSeparator {
    background-color: #CBD5E1;
    max-height: 1px;
    margin: 10px 0;
}
QLabel#milestoneDesc {
    color: #000000;
    font-size: 13px;
    font-weight: 600;
    border: none;
    background: transparent;
}
QPushButton#presetHotkeyBtn {
    background-color: #FFFFFF;
    color: #000000;
    border: 1.5px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 14px;
    font-size: 13px;
    font-weight: 700;
}
QPushButton#presetHotkeyBtn:hover {
    background-color: #EFF6FF;
    color: #0284C7;
    border-color: #0284C7;
}
QLabel#escInfoLabel {
    color: #0284C7;
    font-size: 12px;
    font-weight: 600;
    background: #EFF6FF;
    border: 1.5px solid #93C5FD;
    padding: 10px 14px;
    border-radius: 6px;
    margin-top: 4px;
}
QTabWidget#historyDetailTabs::pane {
    border: 1.5px solid #CBD5E1;
    background-color: #FFFFFF;
    border-radius: 6px;
}
QTabWidget#historyDetailTabs QTabBar::tab {
    background: #F1F5F9;
    color: #475569;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 600;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
}
QTabWidget#historyDetailTabs QTabBar::tab:selected {
    background: #FFFFFF;
    color: #0284C7;
    border-bottom: 2px solid #0284C7;
}
QTextEdit#historyDetailText, QTextEdit#historyRawDetailText {
    background-color: #FFFFFF;
    color: #000000;
    border: none;
    font-size: 13px;
    font-weight: 600;
    line-height: 1.5;
}
QLabel#historyBadge {
    color: #000000;
    background-color: #F1F5F9;
    border: 1px solid #CBD5E1;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#historyBadgeSafeguard {
    color: #0284C7;
    background-color: #EFF6FF;
    border: 1px solid #38BDF8;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#langStatusBadge {
    font-size: 12px;
    font-weight: 700;
    color: #0284C7;
    background-color: #EFF6FF;
    padding: 6px 12px;
    border-radius: 6px;
    border: 1.5px solid #38BDF8;
}
QPushButton#langRegionBtn {
    font-size: 11px;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 4px;
    background-color: #F1F5F9;
    color: #334155;
    border: 1px solid #CBD5E1;
}
QPushButton#langRegionBtn:checked {
    background-color: #0284C7;
    color: #FFFFFF;
    border: 1px solid #0284C7;
}
QTableWidget#langTable {
    background-color: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 6px;
    gridline-color: #E2E8F0;
    selection-background-color: #EFF6FF;
    color: #000000;
}
QTableWidget#langTable QHeaderView::section {
    background-color: #F1F5F9;
    color: #0284C7;
    font-weight: bold;
    border: 1px solid #CBD5E1;
    padding: 4px;
}
QTableWidget#langTable QTableWidgetItem {
    color: #000000;
}
QFrame#routerStatusCard, QFrame#routerSelectCard, QFrame#routerSpokenCard, QFrame#routerModelCard, QFrame#benchMetricsCard, QFrame#benchSuiteCard {
    background-color: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 8px;
    padding: 12px;
}
QLabel#routerOutputBox {
    background-color: #F8FAFC;
    border: 1.5px solid #CBD5E1;
    border-radius: 6px;
    padding: 8px;
    color: #065F46;
    font-size: 12px;
    font-weight: 600;
    font-family: Consolas, 'Segoe UI';
}
QLabel#benchStatPill {
    background: #F1F5F9;
    padding: 8px 12px;
    border-radius: 6px;
    font-size: 12px;
    border: 1px solid #CBD5E1;
    color: #000000;
    font-weight: 600;
}
QLabel#routerActiveBadge {
    color: #065F46;
    font-weight: 700;
    font-size: 13px;
    border: none;
}
QFrame#filterTagBar {
    background-color: #EFF6FF;
    border: 1.5px solid #38BDF8;
    border-radius: 6px;
    padding: 4px 10px;
}
QPushButton#langSuggestionBtn {
    font-size: 11px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 4px;
    background-color: #F8FAFC;
    color: #0284C7;
    border: 1.5px solid #38BDF8;
}
QPushButton#langSuggestionBtn:hover {
    background-color: #EFF6FF;
    border-color: #0284C7;
    color: #0369A1;
}
"""
LIGHT_STYLE = LIGHT_STYLE.replace("{CHECK_ICON}", _CHECK_ICON).replace("{RADIO_ICON}", _RADIO_ICON).replace("{CHEVRON_DOWN}", _CHEVRON_DOWN_LIGHT).replace("{CHEVRON_DOWN_HOVER}", _CHEVRON_DOWN_HOVER)


WINDOWS_RESERVED_COMBOS = {
    "Win",
    "Win + 1", "Win + 2", "Win + 3", "Win + 4", "Win + 5",
    "Win + 6", "Win + 7", "Win + 8", "Win + 9", "Win + 0",
    "Win + A", "Win + B", "Win + C", "Win + D", "Win + E", "Win + F",
    "Win + G", "Win + H", "Win + I", "Win + J", "Win + K", "Win + L",
    "Win + M", "Win + N", "Win + P", "Win + Q", "Win + R", "Win + S",
    "Win + T", "Win + U", "Win + V", "Win + W", "Win + X", "Win + Y", "Win + Z",
    "Win + Space", "Win + Tab", "Win + Enter", "Win + Esc", "Win + Pause",
    "Win + Shift + S", "Win + Shift + M", "Win + Shift + Left", "Win + Shift + Right",
    "Win + Ctrl + Shift + B", "Win + Ctrl + D", "Win + Ctrl + F4",
    "Alt + F4", "Alt + Tab", "Ctrl + Alt + Del", "Ctrl + Shift + Esc", "Ctrl + Esc", "Alt + Esc"
}


class HotkeyCaptureSignals(QObject):
    key_combo_updated = pyqtSignal(str, str)  # display_str, internal_str


class HotkeyCaptureButton(QPushButton):
    """
    Interactive button that listens to physical keyboard presses in real-time
    (e.g., Shift, Control, Windows, Alt, Space, F-keys) and formats them cleanly.
    """
    def __init__(self, default_display: str = "Ctrl + Win", default_internal: str = "<ctrl>+<cmd>", parent=None):
        super().__init__(parent)
        self.display_str = default_display
        self.internal_str = default_internal
        self.is_recording = False
        self.is_light = False
        self._is_current_reserved = False
        self.signals = HotkeyCaptureSignals()
        self.signals.key_combo_updated.connect(self._on_combo_updated)

        self._listener: Optional[keyboard.Listener] = None
        self._pressed_keys: Set[Any] = set()

        self.setMinimumHeight(48)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        font = QFont("Segoe UI", 11)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)

        self._update_button_text()
        self.clicked.connect(self._toggle_recording)

    def set_theme(self, is_light: bool):
        self.is_light = is_light
        self._update_button_text()

    def set_hotkey(self, display_str: str, internal_str: str):
        self.display_str = display_str
        self.internal_str = internal_str
        self._update_button_text()

    def _update_button_text(self):
        if self.is_recording:
            self.setText("🔴 Recording Shortcut... Press Keys on Keyboard (e.g. Ctrl, Alt, Shift, Keys)")
            if self.is_light:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: #FEF3C7;
                        color: #92400E;
                        border: 2px solid #D97706;
                        border-radius: 8px;
                        padding: 8px 16px;
                        font-size: 13px;
                        font-weight: bold;
                        text-align: center;
                    }
                """)
            else:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: #312E81;
                        color: #FDE047;
                        border: 2px solid #F59E0B;
                        border-radius: 8px;
                        padding: 8px 16px;
                        font-size: 13px;
                        font-weight: bold;
                        text-align: center;
                    }
                """)
        else:
            self.setText(f"⌨️  {self.display_str}   (Click to Record Shortcut)")
            if self.is_light:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: #FFFFFF;
                        color: #0284C7;
                        border: 2px dashed #0284C7;
                        border-radius: 8px;
                        padding: 8px 16px;
                        font-size: 14px;
                        font-weight: bold;
                        text-align: center;
                    }
                    QPushButton:hover {
                        background-color: #EFF6FF;
                        border-color: #2563EB;
                        color: #1D4ED8;
                    }
                """)
            else:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: #1E293B;
                        color: #38BDF8;
                        border: 2px dashed #6366F1;
                        border-radius: 8px;
                        padding: 8px 16px;
                        font-size: 14px;
                        font-weight: bold;
                        text-align: center;
                    }
                    QPushButton:hover {
                        background-color: #334155;
                        border-color: #38BDF8;
                        color: #FFFFFF;
                    }
                """)

    def _toggle_recording(self):
        if not self.is_recording:
            self.start_recording()
        else:
            self.stop_recording()

    def start_recording(self):
        self.is_recording = True
        self._is_current_reserved = False
        self._pressed_keys.clear()
        self._max_combo_disp = ""
        self._max_combo_inter = ""
        self._update_button_text()

        # Start pynput keyboard listener to reliably capture Windows/Cmd, Ctrl, Shift, Alt
        self._listener = keyboard.Listener(
            on_press=self._on_pynput_press,
            on_release=self._on_pynput_release
        )
        self._listener.daemon = True
        self._listener.start()

    def stop_recording(self):
        self.is_recording = False
        if self._listener:
            self._listener.stop()
            self._listener = None
        if getattr(self, "_is_current_reserved", False):
            # Reserved windows key detected: show warning and preserve previous valid key
            self.setText(f"⚠️ default windows key — Kept ({self.display_str})")
            self._is_current_reserved = False
            self.setStyleSheet("""
                QPushButton {
                    background-color: #7F1D1D;
                    color: #FCA5A5;
                    border: 2px solid #EF4444;
                    border-radius: 8px;
                    padding: 8px 16px;
                    font-size: 13px;
                    font-weight: bold;
                    text-align: center;
                }
            """)
            QTimer.singleShot(2200, self._update_button_text)
            return

        if getattr(self, "_max_combo_disp", "") and getattr(self, "_max_combo_inter", ""):
            self.display_str = self._max_combo_disp
            self.internal_str = self._max_combo_inter
        self._update_button_text()

    def _on_pynput_press(self, key):
        if not self.is_recording:
            return
        self._pressed_keys.add(key)
        self._process_pressed_keys(is_release=False)

    def _on_pynput_release(self, key):
        if not self.is_recording:
            return
        # When all keys are released, automatically finalize recording
        if key in self._pressed_keys:
            self._pressed_keys.discard(key)
        if not self._pressed_keys:
            QTimer.singleShot(150, self.stop_recording)

    def _process_pressed_keys(self, is_release: bool = False):
        display_parts = []
        internal_parts = []

        # Check standard modifiers in clean order: Ctrl -> Shift -> Alt -> Win -> Other Keys
        has_ctrl = any(k in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r) for k in self._pressed_keys)
        has_shift = any(k in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r) for k in self._pressed_keys)
        has_alt = any(k in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr) for k in self._pressed_keys)
        has_win = any(k in (keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r) for k in self._pressed_keys)

        if has_ctrl:
            display_parts.append("Ctrl")
            internal_parts.append("<ctrl>")
        if has_shift:
            display_parts.append("Shift")
            internal_parts.append("<shift>")
        if has_alt:
            display_parts.append("Alt")
            internal_parts.append("<alt>")
        if has_win:
            display_parts.append("Win")
            internal_parts.append("<cmd>")

        # Check other keys (Space, Tab, F-keys, Alphanumerics)
        for k in self._pressed_keys:
            if k == keyboard.Key.space:
                display_parts.append("Space")
                internal_parts.append("<space>")
            elif k == keyboard.Key.tab:
                display_parts.append("Tab")
                internal_parts.append("<tab>")
            elif hasattr(k, "name") and k.name and k.name.startswith("f") and k.name[1:].isdigit():
                display_parts.append(k.name.upper())
                internal_parts.append(k.name.lower())
            elif isinstance(k, keyboard.KeyCode):
                char_str = ""
                if k.char:
                    if ord(k.char) < 32:
                        char_str = chr(ord(k.char) + 64).upper()
                    else:
                        char_str = k.char.upper()
                elif hasattr(k, "vk") and k.vk:
                    if 65 <= k.vk <= 90:
                        char_str = chr(k.vk).upper()
                    elif 48 <= k.vk <= 57:
                        char_str = chr(k.vk)
                    elif 96 <= k.vk <= 105:
                        char_str = str(k.vk - 96)
                if char_str and char_str not in display_parts:
                    display_parts.append(char_str)
                    internal_parts.append(char_str.lower())

        if display_parts:
            disp = " + ".join(display_parts)
            inter = "+".join(internal_parts)

            is_reserved = disp in WINDOWS_RESERVED_COMBOS or (len(display_parts) == 1 and display_parts[0] == "Win")
            self._is_current_reserved = is_reserved

            if is_reserved:
                self.signals.key_combo_updated.emit(f"default windows key: {disp}", "")
            else:
                if len(display_parts) >= len(getattr(self, "_max_combo_disp", "").split(" + ")):
                    self._max_combo_disp = disp
                    self._max_combo_inter = inter
                    self.signals.key_combo_updated.emit(disp, inter)

    def _on_combo_updated(self, disp: str, inter: str):
        if not inter:  # Reserved warning
            self.setText(f"⚠️ {disp} (Reserved Windows Key)")
            self.setStyleSheet("""
                QPushButton {
                    background-color: #7F1D1D;
                    color: #FCA5A5;
                    border: 2px solid #EF4444;
                    border-radius: 8px;
                    padding: 8px 16px;
                    font-size: 13px;
                    font-weight: bold;
                    text-align: center;
                }
            """)
        else:
            self.display_str = disp
            self.internal_str = inter
            self.setText(f"🔴 {disp} (Release keys to confirm)")


class DictEditDialog(QDialog):
    """Modal dialog for creating or editing a phonetic dictionary entry."""
    def __init__(self, spoken: str = "", replacement: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Dictionary Entry" if spoken else "Add Dictionary Entry")
        self.setMinimumSize(480, 240)
        self.setStyleSheet(DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        desc = QLabel("Teach Gemini Flow how you want specific names, acronyms, or misheard words to be spelled.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 12px;")
        layout.addWidget(desc)

        layout.addWidget(QLabel("Spoken / Misheard Phrase (What speech-to-text might hear):"))
        self.spoken_input = QLineEdit(self)
        self.spoken_input.setPlaceholderText("e.g. Srinivas Avasthi, antiquee, Wisper...")
        self.spoken_input.setText(spoken)
        self.spoken_input.setStyleSheet("font-size: 14px; font-weight: 600; color: #FFFFFF; padding: 8px 10px;")
        layout.addWidget(self.spoken_input)

        layout.addWidget(QLabel("Target Replacement Spelling (What you actually want typed):"))
        self.replacement_input = QLineEdit(self)
        self.replacement_input.setPlaceholderText("e.g. Sri Srinivas Awasthi, antiqui, Wispr...")
        self.replacement_input.setText(replacement)
        self.replacement_input.setStyleSheet("font-size: 14px; font-weight: 600; color: #38BDF8; padding: 8px 10px;")
        layout.addWidget(self.replacement_input)

        btn_box = QHBoxLayout()
        btn_box.addStretch()
        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setObjectName("secondaryBtn")
        self.btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Save Word Pair", self)
        self.btn_save.clicked.connect(self._validate_and_accept)
        btn_box.addWidget(self.btn_save)
        layout.addLayout(btn_box)

    def _validate_and_accept(self):
        if not self.spoken_input.text().strip():
            QMessageBox.warning(self, "Missing Phrase", "Please enter the spoken or misheard phrase.")
            return
        if not self.replacement_input.text().strip():
            QMessageBox.warning(self, "Missing Replacement", "Please enter the replacement spelling.")
            return
        self.accept()

    def get_data(self) -> Dict[str, str]:
        return {
            "spoken": self.spoken_input.text().strip(),
            "replacement": self.replacement_input.text().strip()
        }


class SnippetEditDialog(QDialog):
    """Modal dialog for creating or editing a voice quick text expansion."""
    def __init__(self, trigger: str = "", content: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Quick Text" if trigger else "Add Quick Text")
        self.setMinimumSize(500, 340)
        self.setStyleSheet(DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        layout.addWidget(QLabel("Voice Trigger Phrase (What you speak):"))
        self.trigger_input = QLineEdit(self)
        self.trigger_input.setPlaceholderText("e.g. Hey I am Srinivas LinkedIn GitHub Instagram")
        self.trigger_input.setText(trigger)
        layout.addWidget(self.trigger_input)

        layout.addWidget(QLabel("Expanded Text (What gets pasted):"))
        self.content_edit = QTextEdit(self)
        self.content_edit.setPlaceholderText("Enter the full text, profile, template, or links to expand...")
        self.content_edit.setPlainText(content)
        layout.addWidget(self.content_edit)

        btn_box = QHBoxLayout()
        btn_box.addStretch()
        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setObjectName("secondaryBtn")
        self.btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Save Quick Text", self)
        self.btn_save.clicked.connect(self._validate_and_accept)
        btn_box.addWidget(self.btn_save)
        layout.addLayout(btn_box)

    def _validate_and_accept(self):
        if not self.trigger_input.text().strip():
            QMessageBox.warning(self, "Missing Trigger", "Please enter a voice trigger phrase.")
            return
        if not self.content_edit.toPlainText().strip():
            QMessageBox.warning(self, "Missing Content", "Please enter the expanded text.")
            return
        self.accept()

    def get_data(self) -> Dict[str, str]:
        return {
            "trigger": self.trigger_input.text().strip(),
            "content": self.content_edit.toPlainText().strip()
        }


class VocabEditDialog(QDialog):
    """Modal dialog for creating or editing a Personal AI Vocabulary entry."""
    def __init__(self, canonical: str = "", aliases: str = "", category: str = "Technical", enabled: bool = True, notes: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Vocabulary Term" if canonical else "Add Vocabulary Term")
        self.setMinimumSize(500, 380)
        self.setStyleSheet(DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        desc = QLabel("Define canonical terms, technical acronyms, or proper names with their spoken phonetic variants.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 12px;")
        layout.addWidget(desc)

        layout.addWidget(QLabel("Canonical Term (Exact spelling to output):"))
        self.canonical_input = QLineEdit(self)
        self.canonical_input.setPlaceholderText("e.g. TypeScript, PyTorch, LeetCode, Srinivas Awasthi...")
        self.canonical_input.setText(canonical)
        self.canonical_input.setStyleSheet("font-size: 14px; font-weight: 600; color: #38BDF8; padding: 8px 10px;")
        layout.addWidget(self.canonical_input)

        layout.addWidget(QLabel("Spoken Aliases / Phonetic Variants (comma separated):"))
        self.aliases_input = QLineEdit(self)
        self.aliases_input.setPlaceholderText("e.g. types script, type script, ts")
        self.aliases_input.setText(aliases)
        layout.addWidget(self.aliases_input)

        layout.addWidget(QLabel("Category:"))
        self.category_combo = SafeComboBox(self)
        # self.category_combo uses native view
        self.category_combo.addItems(["Technical", "Programming", "Personal", "Project", "Academic", "Business", "Custom"])
        idx = self.category_combo.findText(category)
        if idx >= 0:
            self.category_combo.setCurrentIndex(idx)
        layout.addWidget(self.category_combo)

        layout.addWidget(QLabel("Notes / Context (Optional):"))
        self.notes_input = QLineEdit(self)
        self.notes_input.setPlaceholderText("e.g. Senior dev tech stack, founder name...")
        self.notes_input.setText(notes)
        layout.addWidget(self.notes_input)

        self.cb_enabled = QCheckBox("Enabled (Active in prompt priming & auto-normalization)")
        self.cb_enabled.setChecked(enabled)
        layout.addWidget(self.cb_enabled)

        btn_box = QHBoxLayout()
        btn_box.addStretch()
        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setObjectName("secondaryBtn")
        self.btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Save Vocabulary Term", self)
        self.btn_save.clicked.connect(self._validate_and_accept)
        btn_box.addWidget(self.btn_save)
        layout.addLayout(btn_box)

    def _validate_and_accept(self):
        if not self.canonical_input.text().strip():
            QMessageBox.warning(self, "Missing Term", "Please enter the canonical term.")
            return
        self.accept()

    def get_data(self) -> Dict[str, Any]:
        raw_aliases = [a.strip() for a in self.aliases_input.text().split(",") if a.strip()]
        return {
            "canonical_term": self.canonical_input.text().strip(),
            "aliases": raw_aliases,
            "category": self.category_combo.currentText(),
            "enabled": self.cb_enabled.isChecked(),
            "notes": self.notes_input.text().strip()
        }


class PromptResultDialog(QDialog):
    """Spacious modal dialog that displays the generated AI prompt with easy copy."""
    def __init__(self, prompt_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("✨ Generated AI Prompt")
        self.setMinimumSize(640, 480)
        self.setStyleSheet(DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        header = QLabel("✨ Your Optimized AI Prompt is Ready!", self)
        header.setStyleSheet("font-size: 16px; font-weight: bold; color: #38BDF8;")
        layout.addWidget(header)

        sub = QLabel("Formatted for ChatGPT, Claude, Gemini, or IDEs. Automatically copied to clipboard.", self)
        sub.setObjectName("descLabel")
        sub.setStyleSheet("font-size: 12px;")
        layout.addWidget(sub)

        self.prompt_view = QTextEdit(self)
        self.prompt_view.setReadOnly(True)
        self.prompt_view.setPlainText(prompt_text)
        self.prompt_view.setStyleSheet("""
            background-color: #0B1120;
            color: #F8FAFC;
            border: 1px solid #334155;
            border-radius: 8px;
            padding: 12px;
            font-size: 13px;
            font-family: 'Consolas', 'Segoe UI', monospace;
        """)
        layout.addWidget(self.prompt_view)

        btn_box = QHBoxLayout()
        btn_box.addStretch()

        self.btn_copy = QPushButton("📋 Copy Prompt Again", self)
        self.btn_copy.setObjectName("secondaryBtn")
        self.btn_copy.clicked.connect(self._copy_prompt)
        btn_box.addWidget(self.btn_copy)

        self.btn_done = QPushButton("Done", self)
        self.btn_done.clicked.connect(self.accept)
        btn_box.addWidget(self.btn_done)

        layout.addLayout(btn_box)

    def _copy_prompt(self):
        import pyperclip
        pyperclip.copy(self.prompt_view.toPlainText())
        self.btn_copy.setText("✓ Copied!")
        self.btn_copy.setStyleSheet("background-color: #10B981; color: white;")
        QTimer.singleShot(1400, lambda: [
            self.btn_copy.setText("📋 Copy Prompt Again"),
            self.btn_copy.setStyleSheet("")
        ])


class RenameTranscriptDialog(QDialog):
    """Clean popup modal to rename a past transcript with a custom memorable title."""
    def __init__(self, current_title: str = "", preview_text: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("✏️ Rename Transcript")
        self.setFixedWidth(460)
        self.setStyleSheet(DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        title = QLabel("✏️ Set Custom Transcript Title", self)
        title.setStyleSheet("font-size: 15px; font-weight: bold; color: #38BDF8;")
        layout.addWidget(title)

        sub = QLabel("Give this transcript a memorable name (e.g. 'Project Planning', 'Email to Team', 'Bug Report').", self)
        sub.setObjectName("descLabel")
        sub.setStyleSheet("font-size: 12px;")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        if preview_text:
            preview_lbl = QLabel(f"Preview: \"{preview_text[:70]}...\"", self)
            preview_lbl.setStyleSheet("color: #64748B; font-size: 11px; font-style: italic;")
            layout.addWidget(preview_lbl)

        self.title_input = QLineEdit(self)
        self.title_input.setText(current_title)
        self.title_input.setPlaceholderText("Enter custom title...")
        self.title_input.setStyleSheet("font-size: 14px; font-weight: 600; color: #FFFFFF; padding: 8px 10px;")
        layout.addWidget(self.title_input)

        btn_box = QHBoxLayout()
        btn_box.addStretch()

        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setObjectName("secondaryBtn")
        self.btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Save Title", self)
        self.btn_save.clicked.connect(self.accept)
        btn_box.addWidget(self.btn_save)

        layout.addLayout(btn_box)

    def get_title(self) -> str:
        return self.title_input.text().strip()


class CalendarFilterDialog(QDialog):
    """Calendar date-picker modal for filtering transcripts by specific date."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("📅 Filter Transcripts by Date")
        self.setFixedSize(400, 360)
        self.setStyleSheet(DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        header = QLabel("📅 Select Date to Filter", self)
        header.setStyleSheet("font-size: 15px; font-weight: bold; color: #38BDF8;")
        layout.addWidget(header)

        self.calendar = QCalendarWidget(self)
        self.calendar.setGridVisible(True)
        layout.addWidget(self.calendar)

        btn_box = QHBoxLayout()
        btn_box.addStretch()

        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setObjectName("secondaryBtn")
        self.btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(self.btn_cancel)

        self.btn_apply = QPushButton("Apply Date Filter", self)
        self.btn_apply.clicked.connect(self.accept)
        btn_box.addWidget(self.btn_apply)

        layout.addLayout(btn_box)

    def get_selected_date_str(self) -> str:
        qdate = self.calendar.selectedDate()
        return qdate.toString("yyyy-MM-dd")


def format_history_preview(text: str, max_chars: int = 240, max_lines: int = 3) -> str:
    """
    Format a multi-line transcript preview showing up to 3 lines (around 240 characters)
    with clean word-boundary truncation and ellipsis if longer.
    """
    cleaned = text.strip()
    if not cleaned:
        return ""
    lines = [l.strip() for l in cleaned.splitlines() if l.strip()]
    if len(lines) > max_lines:
        truncated_block = "\n".join(lines[:max_lines])
        if len(truncated_block) > max_chars:
            truncated_block = truncated_block[:max_chars].rsplit(" ", 1)[0]
        return truncated_block + "..."

    if len(lines) > 1:
        combined = "\n".join(lines)
    else:
        combined = " ".join(cleaned.split())
    if len(combined) > max_chars:
        return combined[:max_chars].rsplit(" ", 1)[0] + "..."
    return combined


class HistoryTranscriptDelegate(QStyledItemDelegate):
    """
    Delegate for multi-line transcript rendering in the History QTreeWidget.
    Dynamically computes height to show up to 3 lines with clean text wrapping.
    """
    def sizeHint(self, option, index):
        if index.column() == 0 and index.parent().isValid():
            text = index.data(Qt.ItemDataRole.DisplayRole) or ""
            col_w = option.widget.columnWidth(0) if option.widget else 500
            doc = QTextDocument()
            doc.setDefaultFont(option.font)
            doc.setTextWidth(max(150, col_w - 36))
            doc.setPlainText(text)

            line_height = option.fontMetrics.lineSpacing()
            needed_h = int(doc.size().height())
            return QSize(int(doc.idealWidth()), max(line_height + 14, needed_h + 14))
        return super().sizeHint(option, index)
COMBINATION_SHOWCASE_DATA = [
    {
        "id": "combo_exec",
        "title": "👔 Combination A: Executive & Structured (Bullet Points & Spacing)",
        "badge": "Executive Leadership",
        "profile_id": "professional",
        "profile_name": "👔 Professional & Executive",
        "prompt_id": "smart_polish_custom",
        "prompt_name": "Smart Executive Polish",
        "model_id": "gemini-2.5-flash",
        "model_name": "gemini-2.5-flash (Dedicated Speech & Multimodal — Ultra Fast — Recommended)",
        "purpose": "Best for executive memos, client updates, structured meeting minutes, and Slack/Teams updates where clear bullet points, bold category headers, and clean line-break spacing are required without conversational fluff.",
        "spoken_input": (
            "\"Uh hey basically we need to refactor the user authentication flow in our system means first we have to add JWT token verification with refresh token rotation semicolon second we need to implement Redis caching to check if the session is revoked semicolon third please update the database schema for user table and add two fields created_at and last_login and finally send an email notification to the security team on suspicious login attempts.\""
        ),
        "formatted_output": (
            "We need to refactor the user authentication flow across our system with the following strategic priorities:\n\n"
            "• JWT Authentication: Implement JWT token verification with refresh token rotation;\n"
            "• Session Revocation: Deploy Redis caching to validate active session statuses in real time;\n"
            "• Schema Migration: Update the database user schema to include `created_at` and `last_login` tracking attributes;\n"
            "• Security Alerting: Dispatch automated email notifications to the security operations team upon detecting suspicious login attempts."
        )
    },
    {
        "id": "combo_dev",
        "title": "💻 Combination B: Developer Code & Technical (Numbered Steps & Syntax)",
        "badge": "Engineering & Development",
        "profile_id": "coding",
        "profile_name": "💻 Coding & Development",
        "prompt_id": "code_dev_custom",
        "prompt_name": "Developer Code & Technical Assistant",
        "model_id": "gemini-3.6-flash",
        "model_name": "gemini-3.6-flash (Fast Advanced Reasoning)",
        "purpose": "Best for Pull Request (PR) descriptions, code reviews, technical architecture specifications, Jira/Linear task tickets, and database migration notes with code identifiers in backticks and statement semicolons.",
        "spoken_input": (
            "\"Uh hey basically we need to refactor the user authentication flow in our system means first we have to add JWT token verification with refresh token rotation semicolon second we need to implement Redis caching to check if the session is revoked semicolon third please update the database schema for user table and add two fields created_at and last_login and finally send an email notification to the security team on suspicious login attempts.\""
        ),
        "formatted_output": (
            "We need to refactor the user authentication flow across our system:\n\n"
            "1. JWT Verification: Add JWT token verification with refresh token rotation;\n"
            "2. Session Management: Implement Redis caching to check if the session is revoked;\n"
            "3. Database Migration: Update the `user` table schema by adding two new fields: `created_at` and `last_login`;\n"
            "4. Incident Alerting: Send an automated email notification to the security team upon detecting suspicious login attempts."
        )
    },
    {
        "id": "combo_casual",
        "title": "☕ Combination C: Casual & Everyday Speech (Natural Fluent Prose)",
        "badge": "Everyday Messaging",
        "profile_id": "casual",
        "profile_name": "☕ Casual & Everyday Dictation",
        "prompt_id": "clean_dictation_custom",
        "prompt_name": "Clean Speech & Grammar Enhancement",
        "model_id": "gemini-3.5-flash-lite",
        "model_name": "gemini-3.5-flash-lite (Lowest Latency < 1.0s)",
        "purpose": "Best for rapid day-to-day messaging on Slack, Teams, WhatsApp, casual emails, quick scratchpad notes, and brainstorms. Eliminates 'uh', 'um', and 'means' while preserving a natural, authentic conversational tone.",
        "spoken_input": (
            "\"Uh hey basically we need to refactor the user authentication flow in our system means first we have to add JWT token verification with refresh token rotation semicolon second we need to implement Redis caching to check if the session is revoked semicolon third please update the database schema for user table and add two fields created_at and last_login and finally send an email notification to the security team on suspicious login attempts.\""
        ),
        "formatted_output": (
            "We need to refactor the user authentication flow in our system. First, we have to add JWT token verification with refresh token rotation; second, we need to implement Redis caching to check if the session is revoked; third, please update the database schema for the user table and add two fields, created_at and last_login; and finally, send an email notification to the security team on suspicious login attempts."
        )
    },
    {
        "id": "combo_academic",
        "title": "🎓 Combination D: Academic & Research Rigor (Methodological Definitions)",
        "badge": "Research & Scholarly",
        "profile_id": "academic",
        "profile_name": "🎓 Academic & Research",
        "prompt_id": "clean_dictation_custom",
        "prompt_name": "Clean Speech & Grammar Enhancement",
        "model_id": "gemini-3.6-flash",
        "model_name": "gemini-3.6-flash (Deep Reasoning & Analysis)",
        "purpose": "Best for scientific literature, research papers, dissertation chapters, grant proposals, and system analysis where scholarly vocabulary, disciplined sequencing, and formal terminology are paramount.",
        "spoken_input": (
            "\"Uh hey basically we need to refactor the user authentication flow in our system means first we have to add JWT token verification with refresh token rotation semicolon second we need to implement Redis caching to check if the session is revoked semicolon third please update the database schema for user table and add two fields created_at and last_login and finally send an email notification to the security team on suspicious login attempts.\""
        ),
        "formatted_output": (
            "The user authentication pipeline requires architectural refactoring according to the following protocol:\n\n"
            "1. Verification Architecture: Implementation of JSON Web Token (JWT) verification coupled with refresh token rotation;\n"
            "2. State Validation: Integration of Redis caching mechanisms to evaluate session revocation states;\n"
            "3. Schema Normalization: Extension of the user relation schema with temporal attributes (created_at and last_login);\n"
            "4. Anomaly Notification: Automated transmission of security alerts to the administration team upon detection of anomalous login events."
        )
    },
    {
        "id": "combo_arch",
        "title": "🏗️ Combination E: Engineering Architecture (System Specs & Trade-offs)",
        "badge": "Principal Systems Design",
        "profile_id": "engineering",
        "profile_name": "🏗️ Engineering & Architecture",
        "prompt_id": "code_dev_custom",
        "prompt_name": "Developer Code & Technical Assistant",
        "model_id": "gemini-3.7-flash",
        "model_name": "gemini-3.7-flash (Advanced Reasoning)",
        "purpose": "Best for High-Level Design (HLD), cloud architecture trade-off discussions, schema design, and microservice SLA definitions with section headers and tiered architectural bullets.",
        "spoken_input": (
            "\"Uh hey basically we need to refactor the user authentication flow in our system means first we have to add JWT token verification with refresh token rotation semicolon second we need to implement Redis caching to check if the session is revoked semicolon third please update the database schema for user table and add two fields created_at and last_login and finally send an email notification to the security team on suspicious login attempts.\""
        ),
        "formatted_output": (
            "### Architectural Specification: User Authentication Refactor\n\n"
            "**1. Authentication Tier:**\n"
            "- Deploy stateless JWT verification with automated refresh token rotation to minimize token replay vulnerabilities.\n\n"
            "**2. Session State Tier:**\n"
            "- Integrate distributed Redis cluster cache for O(1) revocation verification during high-throughput token introspection.\n\n"
            "**3. Persistence Tier:**\n"
            "- Apply schema migration on `user` entity:\n"
            "  * `created_at`: TIMESTAMPTZ NOT NULL DEFAULT NOW()\n"
            "  * `last_login`: TIMESTAMPTZ NULL\n\n"
            "**4. Security Operations & Telemetry:**\n"
            "- Publish anomalous login events to Pub/Sub queue triggering immediate security incident alerts."
        )
    },
    {
        "id": "combo_prompt",
        "title": "🤖 Combination F: AI Prompt Engineer (Structured Prompt Architecture)",
        "badge": "GenAI Prompt Crafter",
        "profile_id": "ai_dictations",
        "profile_name": "🤖 AI Dictations & Voice Commands",
        "prompt_id": "prompt_enhancer",
        "prompt_name": "AI Prompt Enhancer",
        "model_id": "gemini-3.6-flash",
        "model_name": "gemini-3.6-flash (Fast Advanced Reasoning)",
        "purpose": "Best for dictating instructions intended for Claude, Antigravity, ChatGPT, or Gemini. Structures spoken requests into structured Role, Context, Steps, and Acceptance Criteria prompts.",
        "spoken_input": (
            "\"Uh hey basically we need to refactor the user authentication flow in our system means first we have to add JWT token verification with refresh token rotation semicolon second we need to implement Redis caching to check if the session is revoked semicolon third please update the database schema for user table and add two fields created_at and last_login and finally send an email notification to the security team on suspicious login attempts.\""
        ),
        "formatted_output": (
            "**Role & Objective:**\n"
            "Act as a Senior Backend Security Engineer refactoring the user authentication pipeline.\n\n"
            "**Context & Requirements:**\n"
            "- Implement robust JWT authentication with refresh token rotation.\n"
            "- Integrate Redis session revocation checking.\n"
            "- Add `created_at` and `last_login` timestamps to the user table schema.\n"
            "- Trigger automated security notifications on anomalous login behavior.\n\n"
            "**Step-by-Step Implementation:**\n"
            "1. Configure JWT signing middleware and refresh token rotation handlers.\n"
            "2. Set up Redis key-value revocation checks with TTL.\n"
            "3. Run database migrations for the user model.\n"
            "4. Bind security alerting hooks to the authentication middleware."
        )
    }
]


class NeonWaveCanvas(QWidget):
    """Paints a multi-bar glowing neon soundwave in purple & cyan gradient."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(34)
        self.setFixedWidth(130)
        self.phase = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(50)

    def _tick(self):
        self.phase += 0.12
        self.update()

    def paintEvent(self, event):
        import math
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = float(self.width())
        h = float(self.height())
        mid_y = h / 2.0

        num_bars = 13
        bar_w = 4.0
        spacing = (w - (num_bars * bar_w)) / (num_bars + 1)

        for i in range(num_bars):
            x = spacing + i * (bar_w + spacing)
            dist_from_center = abs(i - (num_bars - 1) / 2.0)
            envelope = math.exp(-0.14 * (dist_from_center ** 2))
            wave = (math.sin(self.phase + i * 0.5) * 0.4 + 0.6) * envelope
            bar_h = max(4.0, wave * (h - 4.0))

            rect_y = mid_y - bar_h / 2.0
            grad = QLinearGradient(x, rect_y, x, rect_y + bar_h)
            grad.setColorAt(0.0, QColor("#38BDF8"))
            grad.setColorAt(0.5, QColor("#818CF8"))
            grad.setColorAt(1.0, QColor("#C084FC"))

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawRoundedRect(int(x), int(rect_y), int(bar_w), int(bar_h), 2, 2)


class SidebarWaveCard(QFrame):
    """Luxury Neon Soundwave Card with brand motto at bottom of sidebar."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebarWaveCard")
        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(6, 10, 6, 10)
        vbox.setSpacing(6)
        vbox.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.wave_canvas = NeonWaveCanvas(self)
        vbox.addWidget(self.wave_canvas)

        self.slogan = QLabel("SPEAK • TRANSCRIBE • CREATE\nWITH GEMINI FLOW", self)
        self.slogan.setObjectName("waveSlogan")
        self.slogan.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.slogan.setStyleSheet("""
            font-size: 8px;
            font-weight: 800;
            letter-spacing: 0.8px;
            border: none;
            background: transparent;
        """)
        vbox.addWidget(self.slogan)


class SidebarNavButton(QPushButton):
    """Custom navigation pill button for the left sidebar."""
    def __init__(self, icon_str: str, label_str: str, index: int, parent=None):
        super().__init__(f"  {icon_str}  {label_str}", parent)
        self.index = index
        self.setFixedHeight(38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        self.is_active_state = False
        self.is_light_mode = False
        self.set_active(False)

    def set_theme(self, is_light: bool):
        self.is_light_mode = is_light
        self.set_active(self.is_active_state)

    def set_active(self, active: bool):
        self.is_active_state = active
        if active:
            self.setStyleSheet("""
                QPushButton {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:0.5 #3B82F6, stop:1 #4F46E5);
                    color: #FFFFFF;
                    border: 1px solid rgba(255, 255, 255, 0.25);
                    border-radius: 8px;
                    text-align: left;
                    padding-left: 10px;
                    font-weight: 700;
                    font-size: 12px;
                }
            """)
        else:
            if self.is_light_mode:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: transparent;
                        color: #000000;
                        border: 1px solid transparent;
                        border-radius: 8px;
                        text-align: left;
                        padding-left: 10px;
                        font-weight: 700;
                        font-size: 12px;
                    }
                    QPushButton:hover {
                        background-color: #EFF6FF;
                        color: #0284C7;
                        border: 1px solid #93C5FD;
                    }
                """)
            else:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: transparent;
                        color: #94A3B8;
                        border: 1px solid transparent;
                        border-radius: 8px;
                        text-align: left;
                        padding-left: 10px;
                        font-weight: 600;
                        font-size: 12px;
                    }
                    QPushButton:hover {
                        background-color: rgba(30, 41, 59, 0.7);
                        color: #F8FAFC;
                        border: 1px solid rgba(255, 255, 255, 0.08);
                    }
                """)


class SettingsDialog(QDialog):
    settings_applied = pyqtSignal()
    api_test_finished = pyqtSignal(bool, str, str)  # (ok, msg, key)
    groq_api_test_finished = pyqtSignal(bool, str, str)  # (ok, msg, key)
    command_test_finished = pyqtSignal(bool, str, str, object)  # (ok, out_or_err, inp, cmd)
    benchmark_step = pyqtSignal(object, int)  # (result, step)
    benchmark_done = pyqtSignal(str)  # (model)

    def __init__(self, config_manager, gemini_engine, text_injector=None, main_app=None, parent=None):
        super().__init__(parent)
        self.config = config_manager
        self.gemini = gemini_engine
        self.text_injector = text_injector or TextInjector()
        self.main_app = main_app
        self.test_recorder = None
        self.mic_test_timer = None

        # Connect background worker signals
        self.api_test_finished.connect(self._on_api_test_result)
        self.groq_api_test_finished.connect(self._on_groq_api_test_result)
        self.command_test_finished.connect(self._on_interactive_command_test_result)
        self.benchmark_step.connect(self._on_benchmark_step)
        self.benchmark_done.connect(self._on_benchmark_done)

        # Advanced History Filter & Selection State
        self._history_search_query = ""
        self._history_filter_favorites = False
        self._history_filter_category = None  # "date", "model", "app", "transformation"
        self._history_filter_value = None
        self._selected_entry_id = None

        # Live background sync state & timer (every 2.5 seconds)
        self._last_history_mtime = 0.0
        self._last_config_mtime = 0.0
        self._last_history_len = len(self.config.get_history())
        self._last_top_id = ""

        self.live_sync_timer = QTimer(self)
        self.live_sync_timer.setInterval(2500)
        self.live_sync_timer.timeout.connect(self._poll_live_updates)
        self.live_sync_timer.start()

        self.setWindowTitle("Gemini Flow - Voice AI Settings & Dashboard")
        self.setWindowFlags(
            Qt.WindowType.Window |
            Qt.WindowType.WindowMinMaxButtonsHint |
            Qt.WindowType.WindowCloseButtonHint
        )
        self.setMinimumSize(1080, 680)
        self.theme_mode = self.config.get("theme_mode", "dark")
        self.setStyleSheet(LIGHT_STYLE if self.theme_mode == "light" else DARK_STYLE)

        # Debounce timer for geometry persistence (250ms)
        self._debounce_save_timer = QTimer(self)
        self._debounce_save_timer.setSingleShot(True)
        self._debounce_save_timer.setInterval(250)
        self._debounce_save_timer.timeout.connect(self._save_window_state)
        self._restore_window_state()

        self._init_ui()
        self._load_values()
        self._initial_load_done = True

    def _restore_window_state(self):
        try:
            ws = self.config.get("settings_window_state", {})
            w = ws.get("width", 1240)
            h = ws.get("height", 780)
            x = ws.get("x")
            y = ws.get("y")

            primary_screen = QApplication.primaryScreen()
            if primary_screen:
                screen_geom = primary_screen.availableGeometry()
                w = min(max(w, 1080), screen_geom.width() - 40)
                h = min(max(h, 680), screen_geom.height() - 60)

            self.resize(w, h)

            needs_centering = True
            if x is not None and y is not None and x > 10 and y > 30 and primary_screen:
                screen_geom = primary_screen.availableGeometry()
                if (screen_geom.left() <= x <= screen_geom.right() - 200) and (screen_geom.top() <= y <= screen_geom.bottom() - 200):
                    self.move(x, y)
                    needs_centering = False

            if needs_centering and primary_screen:
                screen_geom = primary_screen.availableGeometry()
                cx = screen_geom.left() + (screen_geom.width() - w) // 2
                cy = screen_geom.top() + (screen_geom.height() - h) // 2
                self.move(max(20, cx), max(20, cy))
        except Exception as e:
            logger.warning(f"Could not restore window geometry: {e}")

    def _save_window_state(self):
        try:
            geom = self.geometry()
            ws = {
                "x": geom.x(),
                "y": geom.y(),
                "width": geom.width(),
                "height": geom.height(),
                "is_maximized": self.isMaximized()
            }
            self.config.set("settings_window_state", ws)
        except Exception as e:
            logger.warning(f"Could not save window geometry: {e}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_debounce_save_timer') and self._debounce_save_timer:
            self._debounce_save_timer.start()

    def moveEvent(self, event):
        super().moveEvent(event)
        if hasattr(self, '_debounce_save_timer') and self._debounce_save_timer:
            self._debounce_save_timer.start()

    def _create_hero_banner(self, icon: str, title: str, subtitle: str, quote: str = "", quote_icon: str = "✦") -> QFrame:
        banner = QFrame(self)
        banner.setObjectName("tabHeroBanner")
        b_layout = QHBoxLayout(banner)
        b_layout.setContentsMargins(12, 10, 12, 10)
        b_layout.setSpacing(14)

        icon_container = QLabel(icon, banner)
        icon_container.setFixedSize(46, 46)
        icon_container.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_container.setStyleSheet("""
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #2563EB, stop:1 #4F46E5);
            color: #FFFFFF;
            font-size: 22px;
            border-radius: 23px;
            border: 2px solid rgba(255, 255, 255, 0.22);
        """)
        b_layout.addWidget(icon_container)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        t_lbl = QLabel(title, banner)
        t_lbl.setObjectName("heroBannerTitle")
        t_lbl.setStyleSheet("font-family: 'Segoe UI', system-ui; border: none; background: transparent;")
        text_box.addWidget(t_lbl)

        s_lbl = QLabel(subtitle, banner)
        s_lbl.setObjectName("heroBannerSubtitle")
        s_lbl.setWordWrap(True)
        s_lbl.setStyleSheet("border: none; background: transparent; line-height: 1.3;")
        text_box.addWidget(s_lbl)
        b_layout.addLayout(text_box, stretch=1)

        if quote:
            q_box = QHBoxLayout()
            q_box.setSpacing(6)
            if quote_icon:
                qi = QLabel(quote_icon, banner)
                qi.setStyleSheet("color: #0284C7; font-size: 15px; border: none; background: transparent;")
                q_box.addWidget(qi)
            ql = QLabel(f'"{quote}"', banner)
            ql.setObjectName("heroBannerQuote")
            ql.setStyleSheet("border: none; background: transparent;")
            ql.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            q_box.addWidget(ql)
            b_layout.addLayout(q_box)

        return banner

    def _toggle_theme(self):
        self.theme_mode = "light" if self.theme_mode == "dark" else "dark"
        try:
            self.config.set("theme_mode", self.theme_mode)
        except Exception as e:
            logger.debug(f"Could not persist theme_mode: {e}")
        self._apply_theme()
        if self.main_app and hasattr(self.main_app, "hud") and self.main_app.hud:
            if hasattr(self.main_app.hud, "set_theme"):
                self.main_app.hud.set_theme(self.theme_mode)

    def _apply_theme(self):
        is_light = (self.theme_mode == "light")
        self.setStyleSheet(LIGHT_STYLE if is_light else DARK_STYLE)
        btn_text = "🌙 Dark Mode" if is_light else "☀️ Light Mode"
        if hasattr(self, "btn_theme_toggle"):
            self.btn_theme_toggle.setText(btn_text)
        for btn in getattr(self, "nav_buttons", []):
            if hasattr(btn, "set_theme"):
                btn.set_theme(is_light)
        # Propagate theme to hotkey buttons
        for hk_name in ["hotkey_btn", "prompt_hotkey_btn", "transform_hotkey_btn", "recover_hotkey_btn"]:
            if hasattr(self, hk_name) and hasattr(getattr(self, hk_name), "set_theme"):
                getattr(self, hk_name).set_theme(is_light)

    def _on_tab_changed(self, idx: int):
        for i, btn in enumerate(getattr(self, "nav_buttons", [])):
            btn.set_active(i == idx)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)

        # Main Body: Left Sidebar + Right Tabbed Stack
        main_body_layout = QHBoxLayout()
        main_body_layout.setSpacing(14)
        main_body_layout.setContentsMargins(0, 0, 0, 0)

        # 1. Left Vertical Navigation Sidebar
        self.sidebar_frame = QFrame(self)
        self.sidebar_frame.setObjectName("leftSidebar")
        self.sidebar_frame.setFixedWidth(220)
        sidebar_layout = QVBoxLayout(self.sidebar_frame)
        sidebar_layout.setContentsMargins(10, 12, 10, 10)
        sidebar_layout.setSpacing(3)

        # Sidebar Header Branding
        sb_brand = QHBoxLayout()
        sb_brand.setSpacing(8)
        sb_brand.setContentsMargins(6, 4, 6, 8)
        sb_icon = QLabel("♾️", self.sidebar_frame)
        sb_icon.setStyleSheet("font-size: 18px; color: #0284C7; border: none; background: transparent;")
        sb_brand.addWidget(sb_icon)
        sb_title = QLabel("Gemini Flow", self.sidebar_frame)
        sb_title.setObjectName("sidebarBrandTitle")
        sb_title.setStyleSheet("font-size: 15px; font-weight: 800; font-family: 'Segoe UI', system-ui; border: none; background: transparent;")
        sb_brand.addWidget(sb_title)
        sb_brand.addStretch()

        sidebar_layout.addLayout(sb_brand)

        # Nav Buttons (10 sections)
        self.nav_buttons = []
        nav_items = [
            ("🔑", "API General"),
            ("⌨️", "Hotkeys Mode"),
            ("📊", "Cost Productivity"),
            ("📖", "Vocabulary Engine"),
            ("📁", "Custom Dictionary"),
            ("⚡", "Quick Text"),
            ("🕒", "History"),
            ("👤", "Profiles"),
            ("🎙️", "AI Dictation"),
            ("🔊", "Audio Device")
        ]

        for idx, (icon_str, title_str) in enumerate(nav_items):
            btn = SidebarNavButton(icon_str, title_str, idx, self.sidebar_frame)
            btn.clicked.connect(lambda checked=False, i=idx: self.tabs.setCurrentIndex(i))
            self.nav_buttons.append(btn)
            sidebar_layout.addWidget(btn)

        sidebar_layout.addStretch()

        # Bottom Sidebar Neon Waveform Box
        self.sidebar_wave_card = SidebarWaveCard(self.sidebar_frame)
        sidebar_layout.addWidget(self.sidebar_wave_card)

        main_body_layout.addWidget(self.sidebar_frame)

        # 2. Right Content Panel (QTabWidget with invisible tab bar)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("contentTabs")
        self.tabs.tabBar().setVisible(False)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.tabs.addTab(self._create_general_tab(), "🔑 API_General")
        self.tabs.addTab(self._create_hotkeys_tab(), "⌨️ Hotkeys_Mode")
        self.tabs.addTab(self._create_cost_tab(), "💰 Cost_Productivity")
        self.tabs.addTab(self._create_vocabulary_tab(), "📁 Vocabulary Engine")
        self.tabs.addTab(self._create_dictionary_tab(), "📖 Custom Dictionary")
        self.tabs.addTab(self._create_snippets_tab(), "⚡ Quick Text")
        self.tabs.addTab(self._create_history_tab(), "📜 History")
        self.tabs.addTab(self._create_profiles_tab(), "⚡ Profiles")
        self.tabs.addTab(self._create_ai_tab(), "🧠 AI Dictation")
        self.tabs.addTab(self._create_audio_tab(), "🎙️ Audio Device")

        if self.nav_buttons:
            self.nav_buttons[0].set_active(True)

        main_body_layout.addWidget(self.tabs, stretch=1)
        layout.addLayout(main_body_layout)

        # Bottom Action Buttons
        btn_box = QHBoxLayout()
        self.btn_theme_toggle = QPushButton("☀️ Light Mode" if self.theme_mode == "dark" else "🌙 Dark Mode", self)
        self.btn_theme_toggle.setObjectName("secondaryBtn")
        self.btn_theme_toggle.setMinimumHeight(38)
        self.btn_theme_toggle.setToolTip("Toggle between Dark Mode and Light Mode")
        self.btn_theme_toggle.clicked.connect(self._toggle_theme)
        btn_box.addWidget(self.btn_theme_toggle)

        self.save_status_label = QLabel("", self)
        self.save_status_label.setStyleSheet("color: #10B981; font-weight: 600; font-size: 13px; padding-left: 8px;")
        btn_box.addWidget(self.save_status_label)
        btn_box.addStretch()

        self.btn_save = QPushButton("💾 Save Apply Changes", self)
        self.btn_save.setObjectName("saveBtn")
        self.btn_save.setMinimumHeight(38)
        self.btn_save.clicked.connect(self._save_settings)
        btn_box.addWidget(self.btn_save)

        self.btn_restart = QPushButton("🔄 Restart App", self)
        self.btn_restart.setObjectName("secondaryBtn")
        self.btn_restart.setMinimumHeight(38)
        self.btn_restart.setToolTip("Saves changes and cleanly reloads Gemini Flow without rebooting Windows")
        self.btn_restart.clicked.connect(self._restart_app)
        btn_box.addWidget(self.btn_restart)

        self.btn_close = QPushButton("✖ Close", self)
        self.btn_close.setObjectName("secondaryBtn")
        self.btn_close.setMinimumHeight(38)
        self.btn_close.clicked.connect(self.close)
        btn_box.addWidget(self.btn_close)

        layout.addLayout(btn_box)
        self._apply_theme()

    def _create_general_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#generalScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("generalScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        # Top Hero Banner Card
        layout.addWidget(self._create_hero_banner(
            icon="🔑",
            title="Google Gemini AI & Cloud Inference Engine",
            subtitle="Configure your Gemini API credentials, default inference model, and automated payload routing.",
            quote="Speech recognition redefined. Zero latency, infinite scale."
        ))

        # API Key Section Card
        api_card = QFrame(self)
        api_card.setObjectName("apiCard")
        api_card_layout = QVBoxLayout(api_card)
        api_card_layout.setSpacing(10)

        api_header_layout = QHBoxLayout()
        api_label = QLabel("🔑 Google Gemini API Key:", api_card)
        api_label.setObjectName("blueSectionHeader")
        api_header_layout.addWidget(api_label)
        api_header_layout.addStretch()

        self.btn_get_api_key = QPushButton("🔗 Get Free API Key (AI Studio) ↗", api_card)
        self.btn_get_api_key.setObjectName("secondaryBtn")
        self.btn_get_api_key.setToolTip("Opens Google AI Studio (aistudio.google.com) in browser to generate a free Gemini API key")
        self.btn_get_api_key.clicked.connect(self._open_ai_studio_link)
        api_header_layout.addWidget(self.btn_get_api_key)
        api_card_layout.addLayout(api_header_layout)

        key_box = QHBoxLayout()
        key_box.setSpacing(8)
        self.api_key_input = QLineEdit(api_card)
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.setPlaceholderText("Paste your Gemini API key here (starts with AIzaSy... or AQ....)")
        self.api_key_input.returnPressed.connect(self._test_api)
        self.api_key_input.textChanged.connect(self._on_api_key_text_changed)
        self.api_key_input.editingFinished.connect(self._on_api_key_editing_finished)
        key_box.addWidget(self.api_key_input, stretch=4)

        self.btn_toggle_key = QPushButton("👁️ Show", api_card)
        self.btn_toggle_key.setObjectName("secondaryBtn")
        self.btn_toggle_key.clicked.connect(self._toggle_key_echo)
        key_box.addWidget(self.btn_toggle_key)

        self.btn_paste_key = QPushButton("📋 Paste & Test", api_card)
        self.btn_paste_key.setObjectName("secondaryBtn")
        self.btn_paste_key.setToolTip("Paste API key from clipboard, sanitize, and test automatically")
        self.btn_paste_key.clicked.connect(self._paste_api_key)
        key_box.addWidget(self.btn_paste_key)

        self.btn_clear_key = QPushButton("✖ Clear", api_card)
        self.btn_clear_key.setObjectName("secondaryBtn")
        self.btn_clear_key.setToolTip("Clear API key")
        self.btn_clear_key.clicked.connect(self._clear_api_key)
        key_box.addWidget(self.btn_clear_key)

        self.btn_test_api = QPushButton("⚡ Test & Save", api_card)
        self.btn_test_api.setStyleSheet("background-color: #0284C7; color: white; font-weight: 700; border-radius: 6px; padding: 6px 14px;")
        self.btn_test_api.setToolTip("Validates connection to Gemini API and automatically activates the key")
        self.btn_test_api.clicked.connect(self._test_api)
        key_box.addWidget(self.btn_test_api)
        api_card_layout.addLayout(key_box)

        self.api_status_label = QLabel("", api_card)
        self.api_status_label.setStyleSheet("border: none; font-size: 12px;")
        self.api_status_label.setWordWrap(True)
        api_card_layout.addWidget(self.api_status_label)

        # Groq LPU Whisper API Key Section
        api_card_layout.addSpacing(6)
        groq_header_layout = QHBoxLayout()
        groq_label = QLabel("⚡ Groq API Key (for Groq Whisper Large V3 Turbo — Sub-250ms LPU):", api_card)
        groq_label.setObjectName("blueSectionHeader")
        groq_header_layout.addWidget(groq_label)
        groq_header_layout.addStretch()

        self.btn_get_groq_key = QPushButton("🔗 Get Free Groq Key (console.groq.com) ↗", api_card)
        self.btn_get_groq_key.setObjectName("secondaryBtn")
        self.btn_get_groq_key.setToolTip("Opens Groq Console (console.groq.com/keys) in browser to generate a free Groq API key")
        self.btn_get_groq_key.clicked.connect(self._open_groq_console_link)
        groq_header_layout.addWidget(self.btn_get_groq_key)
        api_card_layout.addLayout(groq_header_layout)

        groq_key_box = QHBoxLayout()
        groq_key_box.setSpacing(8)
        self.groq_key_input = QLineEdit(api_card)
        self.groq_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.groq_key_input.setPlaceholderText("Paste your Groq API key here (starts with gsk_...)")
        self.groq_key_input.returnPressed.connect(self._test_groq_api)
        self.groq_key_input.textChanged.connect(self._on_groq_key_text_changed)
        groq_key_box.addWidget(self.groq_key_input, stretch=4)

        self.btn_toggle_groq_key = QPushButton("👁️ Show", api_card)
        self.btn_toggle_groq_key.setObjectName("secondaryBtn")
        self.btn_toggle_groq_key.clicked.connect(self._toggle_groq_key_echo)
        groq_key_box.addWidget(self.btn_toggle_groq_key)

        self.btn_paste_groq_key = QPushButton("📋 Paste & Test", api_card)
        self.btn_paste_groq_key.setObjectName("secondaryBtn")
        self.btn_paste_groq_key.setToolTip("Paste Groq API key from clipboard, sanitize, and test automatically")
        self.btn_paste_groq_key.clicked.connect(self._paste_groq_key)
        groq_key_box.addWidget(self.btn_paste_groq_key)

        self.btn_clear_groq_key = QPushButton("✖ Clear", api_card)
        self.btn_clear_groq_key.setObjectName("secondaryBtn")
        self.btn_clear_groq_key.setToolTip("Clear Groq API key")
        self.btn_clear_groq_key.clicked.connect(self._clear_groq_key)
        groq_key_box.addWidget(self.btn_clear_groq_key)

        self.btn_test_groq_api = QPushButton("⚡ Test & Save", api_card)
        self.btn_test_groq_api.setStyleSheet("background-color: #0284C7; color: white; font-weight: 700; border-radius: 6px; padding: 6px 14px;")
        self.btn_test_groq_api.setToolTip("Validates connection to Groq API and automatically activates the key")
        self.btn_test_groq_api.clicked.connect(self._test_groq_api)
        groq_key_box.addWidget(self.btn_test_groq_api)
        api_card_layout.addLayout(groq_key_box)

        self.groq_status_label = QLabel("", api_card)
        self.groq_status_label.setStyleSheet("border: none; font-size: 12px;")
        self.groq_status_label.setWordWrap(True)
        api_card_layout.addWidget(self.groq_status_label)

        layout.addWidget(api_card)

        # Model Selection (Intelligent Router + Models)
        model_label = QLabel("Gemini AI Model / Routing Mode:")
        layout.addWidget(model_label)
        self.model_combo = SafeComboBox(self)
        mv = self.model_combo.view()
        mv.setTextElideMode(Qt.TextElideMode.ElideRight)
        mv.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        mv.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # configured native view
        self.model_combo.setMaxVisibleItems(10)
        for text, data in [
            ("Offline Whisper AI (Faster-Whisper int8 — Sub-300ms — Default Recommended)", "offline-whisper"),
            ("Groq Whisper Large V3 Turbo (Ultra-Low Latency < 0.25s — Groq LPU)", "groq-whisper-turbo"),
            ("Moonshine ONNX (Useful-Sensors Edge Speech — Sub-100ms CPU)", "moonshine-onnx"),
            ("gemini-2.5-flash (Dedicated Speech & Multimodal — Ultra Fast < 1.5s)", "gemini-2.5-flash"),
            ("gemini-3.5-flash-lite (Lowest Latency < 1.0s)", "gemini-3.5-flash-lite"),
            ("ollama-qwen2.5 (Ollama Qwen 2.5 3B — 100% Local GPU Offline Brain)", "ollama-qwen2.5")
        ]:
            self.model_combo.addItem(text, data)
        _diag_tips = {
            "offline-whisper": "Offline Whisper AI (Faster-Whisper INT8 CPU).\n- Status: Built-in local offline engine with small.en/base.en/tiny.en weights.\n- Recommendation: Reliable offline dictation without internet.",
            "groq-whisper-turbo": "Groq Whisper Large V3 Turbo (Ultra-Low Latency < 0.25s).\n- Status: Cloud LPU inference via Groq API (whisper-large-v3-turbo).\n- Setup: Requires GROQ_API_KEY in environment or Settings.",
            "moonshine-onnx": "Moonshine ONNX (Useful-Sensors Moonshine edge speech engine).\n- Status: Ultra-fast sub-100ms on-device ASR without GPU.\n- Setup: Supports models/moonshine/ local weights (rescues via Offline Whisper AI if weights are not found).",
            "gemini-2.5-flash": "Gemini 2.5 Flash (Multimodal Cloud Speech).\n- Status: High accuracy and natural formatting (< 1.5s).\n- Setup: Requires Google Gemini API key.",
            "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (Lowest Latency Cloud Speech).\n- Status: Fast sub-second transcription (< 1.0s).\n- Setup: Requires Google Gemini API key.",
            "ollama-qwen2.5": "Ollama Qwen 2.5 3B (100% Local GPU Offline Brain).\n- Status: Local LLM text correction via Ollama.\n- Setup: Requires Ollama server running on http://localhost:11434."
        }
        for _i in range(self.model_combo.count()):
            _d = self.model_combo.itemData(_i)
            if _d in _diag_tips:
                self.model_combo.setItemData(_i, _diag_tips[_d], Qt.ItemDataRole.ToolTipRole)

        self.model_combo.currentIndexChanged.connect(self._on_general_model_combo_changed)
        layout.addWidget(self.model_combo)

        # Offline Whisper Engine Model Selection
        whisper_box = QHBoxLayout()
        whisper_lbl = QLabel("Offline Whisper Engine Model:")
        whisper_lbl.setStyleSheet("font-size: 13px; font-weight: 600;")
        whisper_box.addWidget(whisper_lbl)
        self.whisper_model_combo = SafeComboBox(self)
        # self.whisper_model_combo uses native view
        self.whisper_model_combo.addItems([
            "small.en (Recommended — 2.8x Real-Time, Highest Accuracy)",
            "base.en (Fast — Standard Accuracy)",
            "tiny.en (Ultra-Fast — Lightweight)"
        ])
        whisper_box.addWidget(self.whisper_model_combo, stretch=2)
        layout.addLayout(whisper_box)

        # Auto-paste & Sound options
        self.cb_auto_paste = QCheckBox("Automatically paste transcribed text into active cursor position")
        layout.addWidget(self.cb_auto_paste)

        self.cb_sounds = QCheckBox("Play subtle sound cues on start, stop, and cancellation")
        layout.addWidget(self.cb_sounds)

        self.cb_auto_prompt = QCheckBox("✨ Automatically convert voice to structured AI Prompts in AI Coding Agents (Antigravity, VS Code, Windsurf, Cursor)")
        self.cb_auto_prompt.setToolTip("When checked: Converts voice to formatted AI Prompts in IDEs and keeps verbatim speech in clipboard.\nWhen unchecked: Outputs 100% pure, clean, natural speech dictation with perfect grammar & punctuation everywhere.")
        layout.addWidget(self.cb_auto_prompt)

        self.cb_start_with_windows = QCheckBox("Start Gemini Flow automatically when Windows starts (Recommended)")
        layout.addWidget(self.cb_start_with_windows)

        # Privacy, History Retention & Governance Card
        sec_card = QFrame(self)
        sec_card.setObjectName("secCard")
        sec_layout = QVBoxLayout(sec_card)
        sec_layout.setSpacing(10)

        sec_header = QLabel("🔒 Privacy & History Retention Governance", sec_card)
        sec_header.setObjectName("blueSectionHeader")
        sec_layout.addWidget(sec_header)

        ret_box = QHBoxLayout()
        ret_lbl = QLabel("History Auto-Retention:", sec_card)
        ret_lbl.setStyleSheet("font-size: 13px; border: none; font-weight: 600;")
        ret_box.addWidget(ret_lbl)
        self.retention_combo = SafeComboBox(sec_card)
        # self.retention_combo uses native view
        self.retention_combo.addItem("7 Days", 7)
        self.retention_combo.addItem("14 Days", 14)
        self.retention_combo.addItem("30 Days (Recommended)", 30)
        self.retention_combo.addItem("90 Days", 90)
        self.retention_combo.addItem("Keep Forever (0 Days)", 0)
        ret_box.addWidget(self.retention_combo, stretch=2)

        self.btn_purge_history = QPushButton("🗑️ Purge Expired Now", sec_card)
        self.btn_purge_history.setObjectName("secondaryBtn")
        self.btn_purge_history.clicked.connect(self._purge_expired_history)
        ret_box.addWidget(self.btn_purge_history)
        sec_layout.addLayout(ret_box)

        self.cb_log_redaction = QCheckBox("Redact sensitive keys and personal entities in application logs", sec_card)
        sec_layout.addWidget(self.cb_log_redaction)

        layout.addWidget(sec_card)

        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _create_hotkeys_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#hotkeyScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("hotkeyScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)


        mode_label = QLabel("Speech Dictation Mode:")
        mode_label.setStyleSheet("font-size: 14px; font-weight: 600;")
        layout.addWidget(mode_label)

        self.radio_toggle = QRadioButton("Toggle Mode (Press hotkey once to start recording, press again to stop)")
        self.radio_ptt = QRadioButton("Push-to-Talk Mode (Hold hotkey to record, release to transcribe & paste)")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.radio_toggle)
        self.mode_group.addButton(self.radio_ptt)
        layout.addWidget(self.radio_toggle)
        layout.addWidget(self.radio_ptt)

        # Dictation Hotkey Section with Interactive Key-Capture
        hk_label = QLabel("🎙️ Voice Dictation Shortcut Key:")
        hk_label.setObjectName("blueSectionHeader")
        layout.addWidget(hk_label)

        self.hotkey_btn = HotkeyCaptureButton("Ctrl + Win", "<ctrl>+<cmd>", self)
        layout.addWidget(self.hotkey_btn)

        # Quick preset buttons for main hotkey
        preset_box = QHBoxLayout()
        preset_box.setSpacing(8)
        presets = [
            ("Ctrl + Win", "Ctrl + Win", "<ctrl>+<cmd>"),
            ("Ctrl + Space", "Ctrl + Space", "<ctrl>+<space>"),
            ("F8", "F8", "f8"),
            ("Alt + Space", "Alt + Space", "<alt>+<space>"),
            ("Ctrl + Shift + V", "Ctrl + Shift + V", "<ctrl>+<shift>+v")
        ]
        for title, disp, inter in presets:
            btn = QPushButton(title, self)
            btn.setObjectName("presetHotkeyBtn")
            btn.setMinimumHeight(36)
            btn.clicked.connect(lambda _, d=disp, i=inter: self.hotkey_btn.set_hotkey(d, i))
            preset_box.addWidget(btn)
        preset_box.addStretch()
        layout.addLayout(preset_box)

        # Prompt Enhancer Shortcut Key
        prompt_hk_label = QLabel("✨ AI Prompt Transformation Shortcut (Turns thoughts into AI Prompts):")
        prompt_hk_label.setStyleSheet("font-size: 14px; font-weight: 600; color: #FDE047; margin-top: 6px;")
        layout.addWidget(prompt_hk_label)

        self.prompt_hotkey_btn = HotkeyCaptureButton("Ctrl + Shift + P", "<ctrl>+<shift>+p", self)
        layout.addWidget(self.prompt_hotkey_btn)

        # Quick preset suggestions for prompt hotkey
        prompt_preset_box = QHBoxLayout()
        prompt_preset_box.setSpacing(8)
        prompt_presets = [
            ("Ctrl + Shift + P", "Ctrl + Shift + P", "<ctrl>+<shift>+p"),
            ("Ctrl + Shift + L", "Ctrl + Shift + L", "<ctrl>+<shift>+l"),
            ("Ctrl + Alt + P", "Ctrl + Alt + P", "<ctrl>+<alt>+p"),
            ("Alt + P", "Alt + P", "<alt>+p"),
            ("F9", "F9", "f9")
        ]
        for title, disp, inter in prompt_presets:
            btn = QPushButton(title, self)
            btn.setObjectName("presetHotkeyBtn")
            btn.setMinimumHeight(36)
            btn.clicked.connect(lambda _, d=disp, i=inter: self.prompt_hotkey_btn.set_hotkey(d, i))
            prompt_preset_box.addWidget(btn)
        prompt_preset_box.addStretch()
        layout.addLayout(prompt_preset_box)

        # Universal Text Transformation Shortcut
        trans_hk_label = QLabel("⚡ Universal Text Transformation Shortcut (Transforms selected text anywhere):")
        trans_hk_label.setStyleSheet("font-size: 14px; font-weight: 600; color: #A78BFA; margin-top: 6px;")
        layout.addWidget(trans_hk_label)

        self.transform_hotkey_btn = HotkeyCaptureButton("Ctrl + Shift + T", "<ctrl>+<shift>+t", self)
        layout.addWidget(self.transform_hotkey_btn)

        trans_preset_box = QHBoxLayout()
        trans_preset_box.setSpacing(8)
        trans_presets = [
            ("Ctrl + Shift + T", "Ctrl + Shift + T", "<ctrl>+<shift>+t"),
            ("Ctrl + Alt + T", "Ctrl + Alt + T", "<ctrl>+<alt>+t"),
            ("Alt + T", "Alt + T", "<alt>+t"),
            ("F10", "F10", "f10")
        ]
        for title, disp, inter in trans_presets:
            btn = QPushButton(title, self)
            btn.setObjectName("presetHotkeyBtn")
            btn.setMinimumHeight(36)
            btn.clicked.connect(lambda _, d=disp, i=inter: self.transform_hotkey_btn.set_hotkey(d, i))
            trans_preset_box.addWidget(btn)
        trans_preset_box.addStretch()
        layout.addLayout(trans_preset_box)

        # Paste Last Transcript / Recovery Shortcut
        recover_hk_label = QLabel("📋 Paste Last Transcript / Recovery Shortcut (Re-pastes your most recent dictation):")
        recover_hk_label.setStyleSheet("font-size: 14px; font-weight: 600; color: #34D399; margin-top: 10px;")
        layout.addWidget(recover_hk_label)

        self.recover_hotkey_btn = HotkeyCaptureButton("Shift + Alt + Z", "<shift>+<alt>+z", self)
        layout.addWidget(self.recover_hotkey_btn)

        recover_preset_box = QHBoxLayout()
        recover_preset_box.setSpacing(8)
        recover_presets = [
            ("Shift + Alt + Z (Recommended)", "Shift + Alt + Z", "<shift>+<alt>+z"),
            ("Ctrl + Alt + Z", "Ctrl + Alt + Z", "<ctrl>+<alt>+z"),
            ("Ctrl + Shift + V", "Ctrl + Shift + V", "<ctrl>+<shift>+v"),
            ("Alt + Shift + V", "Alt + Shift + V", "<alt>+<shift>+v")
        ]
        for title, disp, inter in recover_presets:
            btn = QPushButton(title, self)
            btn.setObjectName("presetHotkeyBtn")
            btn.setMinimumHeight(36)
            btn.clicked.connect(lambda _, d=disp, i=inter: self.recover_hotkey_btn.set_hotkey(d, i))
            recover_preset_box.addWidget(btn)
        recover_preset_box.addStretch()
        layout.addLayout(recover_preset_box)

        # Escape info alert
        esc_info = QLabel("ℹ️ Note: Pressing Escape (Esc) during recording will instantly cancel and discard that speech.")
        esc_info.setObjectName("escInfoLabel")
        esc_info.setWordWrap(True)
        layout.addWidget(esc_info)

        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _toggle_key_echo(self):
        if self.api_key_input.echoMode() == QLineEdit.EchoMode.Password:
            self.api_key_input.setEchoMode(QLineEdit.EchoMode.Normal)
            self.btn_toggle_key.setText("🙈 Hide")
        else:
            self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.btn_toggle_key.setText("👁️ Show")

    def _open_ai_studio_link(self):
        from PyQt6.QtGui import QDesktopServices
        from PyQt6.QtCore import QUrl
        QDesktopServices.openUrl(QUrl("https://aistudio.google.com/app/apikey"))

    def _on_api_key_text_changed(self, text: str):
        cleaned = text.strip()
        if not cleaned:
            self.api_status_label.setText("⚠️ Gemini API key not configured. Click '📋 Paste & Test' or paste your key above.")
            self.api_status_label.setStyleSheet("color: #F59E0B; border: none;")
        elif len(cleaned) >= 20:
            self.api_status_label.setText("💡 Key entered. Click '⚡ Test & Save' or press Enter to verify and activate.")
            self.api_status_label.setStyleSheet("color: #38BDF8; border: none;")

    def _on_api_key_editing_finished(self):
        from ..config import sanitize_api_key
        key = sanitize_api_key(self.api_key_input.text())
        if key and key != self.config.get_api_key():
            self.config.set_api_key(key)
            self.gemini.set_api_key(key)
            self.gemini.warm_connection()
            logger.info("Gemini API key automatically persisted on input finish.")

    def _paste_api_key(self):
        from ..config import sanitize_api_key
        text = QApplication.clipboard().text().strip()
        cleaned = sanitize_api_key(text)
        if not cleaned:
            self.api_status_label.setText("⚠️ Clipboard is empty or contains invalid text.")
            self.api_status_label.setStyleSheet("color: #F59E0B; border: none;")
            return
        self.api_key_input.setText(cleaned)
        self.config.set_api_key(cleaned)
        self.gemini.set_api_key(cleaned)
        self.api_status_label.setText("📋 Key pasted from clipboard. Verifying & activating...")
        self.api_status_label.setStyleSheet("color: #38BDF8; border: none;")
        self._test_api()

    def _clear_api_key(self):
        self.api_key_input.clear()
        self.config.set_api_key("")
        self.gemini.set_api_key("")
        self.api_status_label.setText("API key cleared. Paste your key and click '⚡ Test & Save'.")
        self.api_status_label.setStyleSheet("color: #94A3B8; border: none;")
        self.api_key_input.setFocus()

    def _open_groq_console_link(self):
        import webbrowser
        webbrowser.open("https://console.groq.com/keys")

    def _toggle_groq_key_echo(self):
        if self.groq_key_input.echoMode() == QLineEdit.EchoMode.Password:
            self.groq_key_input.setEchoMode(QLineEdit.EchoMode.Normal)
            self.btn_toggle_groq_key.setText("🔒 Hide")
        else:
            self.groq_key_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.btn_toggle_groq_key.setText("👁️ Show")

    def _on_groq_key_text_changed(self, text: str):
        if not text.strip():
            self.groq_status_label.setText("⚠️ Groq API key not configured. Click '📋 Paste & Test' or paste your key above.")
            self.groq_status_label.setStyleSheet("color: #F59E0B; border: none;")

    def _paste_groq_key(self):
        from ..config import sanitize_api_key
        text = QApplication.clipboard().text().strip()
        cleaned = sanitize_api_key(text)
        if not cleaned:
            self.groq_status_label.setText("⚠️ Groq API key not configured. Click '📋 Paste & Test' or paste your key above.")
            self.groq_status_label.setStyleSheet("color: #F59E0B; border: none;")
            return
        self.groq_key_input.setText(cleaned)
        self._test_groq_api()

    def _clear_groq_key(self):
        self.groq_key_input.clear()
        self.config.set("groq_api_key", "")
        if "GROQ_API_KEY" in os.environ:
            del os.environ["GROQ_API_KEY"]
        self.groq_status_label.setText("⚠️ Groq API key not configured. Click '📋 Paste & Test' or paste your key above.")
        self.groq_status_label.setStyleSheet("color: #F59E0B; border: none;")
        self.groq_key_input.setFocus()

    def _test_groq_api(self):
        from ..config import sanitize_api_key
        key = sanitize_api_key(self.groq_key_input.text())
        if not key:
            self.groq_status_label.setText("⚠️ Groq API key not configured. Click '📋 Paste & Test' or paste your key above.")
            self.groq_status_label.setStyleSheet("color: #F59E0B; border: none;")
            return

        self.groq_key_input.setText(key)
        if hasattr(self, 'btn_test_groq_api'):
            self.btn_test_groq_api.setEnabled(False)
            self.btn_test_groq_api.setText("⏳ Testing...")
        self.groq_status_label.setText("⏳ Testing connection to Groq API (verifying whisper-large-v3-turbo LPU latency)...")
        self.groq_status_label.setStyleSheet("color: #38BDF8; border: none;")

        def _bg_test():
            ok, msg = self._verify_groq_key_connection(key)
            self.groq_api_test_finished.emit(ok, msg, key)

        threading.Thread(target=_bg_test, daemon=True, name="SettingsGroqApiTest").start()

    def _verify_groq_key_connection(self, key: str) -> Tuple[bool, str]:
        import time
        import requests
        t0 = time.time()
        try:
            resp = requests.get(
                "https://api.groq.com/openai/v1/models",
                headers={"Authorization": f"Bearer {key}"},
                timeout=(3.0, 5.0)
            )
            elapsed = time.time() - t0
            if resp.status_code == 200:
                return True, f"Connection successful! Groq API is active (whisper-large-v3-turbo, latency: {elapsed:.2f}s)."
            elif resp.status_code == 401 or resp.status_code == 400:
                err_detail = "API key not valid. Please pass a valid API key."
                try:
                    data = resp.json()
                    if "error" in data and "message" in data["error"]:
                        err_detail = data["error"]["message"]
                except Exception:
                    pass
                return False, f"Invalid API Key ({resp.status_code}): {err_detail}\nTip: Ensure your key is active at https://console.groq.com/keys"
            else:
                return False, f"Groq API returned HTTP {resp.status_code}: {resp.text[:120]}\nTip: Ensure your key is active at https://console.groq.com/keys"
        except requests.exceptions.Timeout:
            return False, "Connection timeout connecting to api.groq.com. Please check your internet connection."
        except Exception as e:
            return False, f"Network error testing Groq API key: {str(e)}"

    def _on_groq_api_test_result(self, ok: bool, msg: str, key: str):
        if hasattr(self, 'btn_test_groq_api'):
            self.btn_test_groq_api.setEnabled(True)
            self.btn_test_groq_api.setText("⚡ Test & Save")
        if ok:
            self.config.set("groq_api_key", key)
            os.environ["GROQ_API_KEY"] = key
            self.groq_status_label.setText(f"✅ {msg} — Key automatically saved & activated!")
            self.groq_status_label.setStyleSheet("color: #10B981; font-weight: 600; border: none;")
            self.settings_applied.emit()
        else:
            self.groq_status_label.setText(f"❌ {msg}")
            self.groq_status_label.setStyleSheet("color: #EF4444; border: none;")

    def _purge_expired_history(self):
        sec_cfg = self.config.get("security", {})
        days = self.retention_combo.currentData() if hasattr(self, 'retention_combo') and self.retention_combo else sec_cfg.get("history_retention_days", 30)
        if days == 0:
            QMessageBox.information(self, "Retention", "Retention is set to 'Keep Forever'. No entries purged.")
            return
        from ..security.security_manager import SecurityManager
        from ..config import APP_DIR
        sec = SecurityManager(APP_DIR)
        history = self.config.get_history()
        retained, purged = sec.enforce_history_retention(history, days)
        if purged > 0:
            self.config._save_history(retained)
        self._refresh_history()
        QMessageBox.information(self, "Purge Complete", f"Successfully purged {purged} expired entries older than {days} days.")

    def _create_router_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#routerScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("routerScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        header = QLabel("🎯 AI Model Selection & Performance Matrix")
        header.setStyleSheet("font-size: 16px; font-weight: bold; color: #38BDF8;")
        layout.addWidget(header)

        desc = QLabel(
            "Gemini Flow dynamically analyzes the utterance, active foreground window, and developer profile "
            "to automatically pick the fastest and most capable model with zero configuration."
        )
        desc.setWordWrap(True)
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 12px;")
        layout.addWidget(desc)

        # Active status frame
        status_frame = QFrame(self)
        status_frame.setObjectName("routerStatusCard")
        sf_layout = QVBoxLayout(status_frame)
        sf_layout.setSpacing(6)

        self.router_active_badge = QLabel("🟢 Active AI Model: Gemini 2.5 Flash (Ultra Fast & Recommended)", self)
        self.router_active_badge.setObjectName("routerActiveBadge")
        sf_layout.addWidget(self.router_active_badge)

        self.router_rule_info = QLabel(
            "• Short Speech / Chat apps ➔ Gemini 3.5 Flash-Lite (<1.5s latency)\n"
            "• VS Code / Terminal / Code ➔ Gemini 3.7 Flash (High Reasoning & Syntax)\n"
            "• Long Dictations / Summaries ➔ Gemini 2.5 Pro (Deep Thought & Outlines)\n"
            "• Formal Writing / Academic ➔ Gemini 3.5 Flash (Rich Textbook Clauses)",
            self
        )
        self.router_rule_info.setObjectName("descLabel")
        sf_layout.addWidget(self.router_rule_info)
        layout.addWidget(status_frame)

        # Direct Model Selection Card on Router Tab
        sel_card = QFrame(self)
        sel_card.setObjectName("routerSelectCard")
        sel_layout = QVBoxLayout(sel_card)
        sel_layout.setSpacing(6)

        sel_title = QLabel("🎯 Select Active AI Model:", sel_card)
        sel_title.setObjectName("blueSectionHeader")
        sel_layout.addWidget(sel_title)

        self.router_model_combo = SafeComboBox(sel_card)
        rmv = self.router_model_combo.view()
        rmv.setTextElideMode(Qt.TextElideMode.ElideRight)
        rmv.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        rmv.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # configured native view
        self.router_model_combo.setMaxVisibleItems(10)
        for text, data in [
            ("Offline Whisper AI (Faster-Whisper int8 — Sub-300ms — Default Recommended)", "offline-whisper"),
            ("Groq Whisper Large V3 Turbo (Ultra-Low Latency < 0.25s — Groq LPU)", "groq-whisper-turbo"),
            ("gemini-2.5-flash (Dedicated Speech & Multimodal — Ultra Fast < 1.5s)", "gemini-2.5-flash"),
            ("gemini-3.5-flash-lite (Lowest Latency < 1.0s)", "gemini-3.5-flash-lite"),
            ("ollama-qwen2.5 (Ollama Qwen 2.5 3B — 100% Local GPU Offline Brain)", "ollama-qwen2.5")
        ]:
            self.router_model_combo.addItem(text, data)
        for _i in range(self.router_model_combo.count()):
            _d = self.router_model_combo.itemData(_i)
            if _d in _diag_tips:
                self.router_model_combo.setItemData(_i, _diag_tips[_d], Qt.ItemDataRole.ToolTipRole)

        self.router_model_combo.currentIndexChanged.connect(self._on_router_model_combo_changed)
        sel_layout.addWidget(self.router_model_combo)
        layout.addWidget(sel_card)

        # Registry table
        mat_label = QLabel("Model Matrix & Capabilities:")
        mat_label.setStyleSheet("font-weight: 600; font-size: 13px; margin-top: 6px;")
        layout.addWidget(mat_label)

        self.router_table = QTableWidget(self)
        self.router_table.setColumnCount(5)
        self.router_table.setHorizontalHeaderLabels(["Model", "Speed", "Latency", "Reasoning", "Recommended Workflows"])
        self.router_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.router_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.router_table.setColumnWidth(0, 175)
        self.router_table.setColumnWidth(1, 90)
        self.router_table.setColumnWidth(2, 90)
        self.router_table.setColumnWidth(3, 100)
        self.router_table.verticalHeader().setVisible(False)
        self.router_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.router_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.router_table.setMinimumHeight(240)

        row = 0
        for m_id, m_meta in MODEL_REGISTRY.items():
            self.router_table.insertRow(row)
            self.router_table.setRowHeight(row, 40)
            self.router_table.setItem(row, 0, QTableWidgetItem(m_id))
            speed_stars = "⚡" * m_meta.speed_rating
            self.router_table.setItem(row, 1, QTableWidgetItem(speed_stars))
            self.router_table.setItem(row, 2, QTableWidgetItem(m_meta.typical_latency))
            self.router_table.setItem(row, 3, QTableWidgetItem(m_meta.reasoning_capability.capitalize()))
            self.router_table.setItem(row, 4, QTableWidgetItem(", ".join(m_meta.recommended_tasks)))
            row += 1

        layout.addWidget(self.router_table)

        # Universal Spoken Example Section
        example_header = QLabel("🎙️ Universal Spoken Example: How Each Model Responds", self)
        example_header.setStyleSheet("font-weight: 700; font-size: 15px; color: #38BDF8; margin-top: 16px;")
        layout.addWidget(example_header)

        example_intro = QLabel(
            "To demonstrate how each of the 6 models behaves, here is one single spoken audio test with filler words, contractions, a run-on sentence, and contrasting clauses:",
            self
        )
        example_intro.setWordWrap(True)
        example_intro.setStyleSheet("color: #94A3B8; font-size: 12px;")
        layout.addWidget(example_intro)

        # What you spoke card
        spoken_card = QFrame(self)
        spoken_card.setObjectName("routerSpokenCard")
        sc_layout = QVBoxLayout(spoken_card)
        sc_title = QLabel("🗣️ What You Spoke into the Microphone (Raw Spoken Audio with Fillers & Hesitations):", self)
        sc_title.setObjectName("blueSectionHeader")
        sc_layout.addWidget(sc_title)

        sc_text = QLabel(
            "\"hey uh can you just say me how can i use this AI dictation because uh we havent finished the api backend yet but the frontend ui is almost done however uh i have given two datas can you just analyze and say me whether both datas are same or not and also remember to revert back to the team today thanks\"",
            self
        )
        sc_text.setObjectName("showcaseSpokenText")
        sc_text.setWordWrap(True)
        sc_layout.addWidget(sc_text)
        layout.addWidget(spoken_card)

        # Model comparison items
        models_examples = [
            (
                "1. gemini-3.5-transcribe (Dedicated Speech Model — Ultra Fast < 1.5s — Recommended)",
                "⚡ ~0.9s – 1.4s (Acoustic Precision)",
                "Direct neural speech-to-text. Flawless punctuation, accurate capitalization, handles technical and casual vocabulary natively.",
                "Hey, could you explain how to use this AI dictation tool? We haven't finished the API backend yet, but the frontend UI is almost done. However, I have provided two datasets; could you please analyze them and let me know if they are identical? Also, remember to reply to the team today. Thanks!",
                "Voice dictation across Windows, coding IDEs, chat messengers, technical notes, and emails."
            ),
            (
                "2. gemini-3.5-flash-lite (Lowest Latency < 1.0s)",
                "⚡ ~0.7s – 1.0s (Blazing Fast)",
                "100% filler removal ('uh', 'ah'), Indian English normalization, and crisp punctuation with lightning-fast cloud turnaround.",
                "Hey, can you tell me how to use this AI dictation tool? We haven't finished the API backend yet, but the frontend UI is almost done. However, I have provided two datasets; could you analyze them and let me know if they are identical? Also, remember to reply to the team today. Thanks!",
                "Instant quick dictation, text transformations, and daily typing where sub-second latency is essential."
            ),
            (
                "3. offline-whisper (Offline Whisper AI — 100% Local On-Device / No Internet)",
                "🛡️ ~0.3s – 1.4s (Zero Cloud / Maximum Privacy)",
                "100% on-device speech acoustics via Faster-Whisper + instant local AI Polish Brain (0.12ms). Works on airplanes or zero-internet environments.",
                "Hey, can you tell me how to use this AI dictation tool? We haven't finished the API backend yet, but the frontend UI is almost done. However, I have provided two datasets; please analyze them and let me know if they are identical. Also, remember to reply to the team today. Thanks!",
                "Zero-internet offline dictation, confidential documents, travel mode, and private offline typing."
            ),
            (
                "4. ollama-qwen2.5 (Ollama Qwen 2.5 3B — 100% Local GPU Offline Brain)",
                "🧠 ~0.5s – 1.8s (Local LLM Refinement)",
                "Coupled with Faster-Whisper, sends transcripts to local Qwen 2.5 3B (or on-device AI Polish Brain with 0ms delay if daemon is offline) for deep restructuring.",
                "Hey, could you explain how to use this AI dictation tool?\n\nStatus:\n• API Backend: In progress\n• Frontend UI: Almost done\n• Datasets: Provided two sets for comparison\n\nAction: Please analyze both and reply to the team today. Thanks!",
                "Local AI structuring, converting spoken thoughts into clean bullet points with zero API usage."
            ),
        ]

        for m_name, speed, style, output, best_for in models_examples:
            m_card = QFrame(self)
            m_card.setObjectName("routerModelCard")
            mc_layout = QVBoxLayout(m_card)
            mc_layout.setSpacing(6)

            m_title = QLabel(m_name, self)
            m_title.setObjectName("blueSectionHeader")
            mc_layout.addWidget(m_title)

            meta_lbl = QLabel(f"<b>Speed:</b> {speed} | <b>Grammar Style:</b> {style}", self)
            meta_lbl.setObjectName("descLabel")
            meta_lbl.setWordWrap(True)
            mc_layout.addWidget(meta_lbl)

            out_box = QLabel(f"<b>Output:</b>\n{output}", self)
            out_box.setObjectName("routerOutputBox")
            out_box.setWordWrap(True)
            mc_layout.addWidget(out_box)

            best_lbl = QLabel(f"<b>Best Used For:</b> {best_for}", self)
            best_lbl.setObjectName("descLabel")
            best_lbl.setWordWrap(True)
            mc_layout.addWidget(best_lbl)

            layout.addWidget(m_card)

        # Quick Recommendation Guide Table
        guide_header = QLabel("📋 Quick Recommendation Guide", self)
        guide_header.setStyleSheet("font-weight: 700; font-size: 14px; color: #F59E0B; margin-top: 10px;")
        layout.addWidget(guide_header)

        guide_table = QTableWidget(self)
        guide_table.setColumnCount(3)
        guide_table.setHorizontalHeaderLabels(["If your priority is...", "Choose this Model in Settings", "Expected Latency"])
        guide_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        guide_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        guide_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        guide_table.setColumnWidth(1, 260)
        guide_table.setColumnWidth(2, 130)
        guide_table.verticalHeader().setVisible(False)
        guide_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        guide_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        guide_table.setMinimumHeight(240)

        guide_rows = [
            ("⚡ Ultra-Fast Speed (<1.0s) for WhatsApp, ChatGPT & Instant Dictation", "gemini-3.5-flash-lite (Active Default)", "~0.7s – 1.0s"),
            ("🚀 Executive Polish & Professional Business Proposal Quality", "gemini-3.6-flash", "~1.1s – 1.6s"),
            ("✨ Balanced Everyday Flow, Emails & Pull Request Notes", "gemini-3.5-flash", "~1.2s – 1.8s"),
            ("💻 Coding, Technical Architecture & Programming Prompts", "gemini-3.7-flash", "~1.8s – 2.5s"),
            ("📖 Formal Textbook Grammar & Academic Correspondence", "gemini-3.5-flash", "~2.0s – 3.0s"),
            ("📝 Long Recordings, Meeting Action Items & Structured Bullet Points", "gemini-2.5-pro", "~4.0s – 6.0s"),
        ]
        for r_idx, (prio, mdl, wait) in enumerate(guide_rows):
            guide_table.insertRow(r_idx)
            guide_table.setRowHeight(r_idx, 36)
            guide_table.setItem(r_idx, 0, QTableWidgetItem(prio))
            guide_table.setItem(r_idx, 1, QTableWidgetItem(mdl))
            guide_table.setItem(r_idx, 2, QTableWidgetItem(wait))

        layout.addWidget(guide_table)
        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _create_profiles_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#profileScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("profileScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(16)


        # =========================================================================
        # SECTION 1: COMPLETE LIST OF SPEAKING COMMANDS (ALL 16 CATEGORIES)
        # =========================================================================
        cmd_header = QLabel("🎙️ Complete List of Voice Commands & Intent Categories (All 16 Built-in Modes)")
        cmd_header.setObjectName("blueSectionHeader")
        layout.addWidget(cmd_header)

        cmd_desc = QLabel(
            "Speak any trigger command phrase at the <b>START</b> of your dictation (e.g. <i>\"Make this professional: ...\"</i>), "
            "or highlight text on your screen, press the hotkey, and speak only the command trigger."
        )
        cmd_desc.setStyleSheet("color: #94A3B8; font-size: 12px;")
        cmd_desc.setWordWrap(True)
        layout.addWidget(cmd_desc)

        # Unified Example Hero Card
        sample_card = QFrame(self)
        sample_card.setObjectName("sampleCard")
        sc_layout = QVBoxLayout(sample_card)
        sc_layout.setContentsMargins(14, 12, 14, 12)
        sc_layout.setSpacing(8)

        sc_top = QHBoxLayout()
        sc_title = QLabel("📌 Unified Spoken Sample Dictation (Raw Speech Input):", sample_card)
        sc_title.setObjectName("blueSectionHeader")
        sc_top.addWidget(sc_title)
        sc_top.addStretch()

        sc_badge = QLabel("⚡ Live Output Transformation Showcase", sample_card)
        sc_badge.setObjectName("sampleBadge")
        sc_top.addWidget(sc_badge)
        sc_layout.addLayout(sc_top)

        sample_box = QLabel(
            "\"hey team we gotta delay the launch to friday cause database test failed also Srinivas will prepare the slides and keep budget under five grand\"",
            sample_card
        )
        sample_box.setObjectName("sampleBox")
        sample_box.setWordWrap(True)
        sc_layout.addWidget(sample_box)

        sc_note = QLabel("💡 See in the table below how prefixing this single speech sample with different command triggers produces 16 completely different, high-value outputs:", sample_card)
        sc_note.setObjectName("descLabel")
        sc_layout.addWidget(sc_note)

        layout.addWidget(sample_card)

        # 16-Category Table Widget
        cmd_table = QTableWidget(self)
        cmd_table.setColumnCount(5)
        cmd_table.setHorizontalHeaderLabels([
            "#",
            "Command Category",
            "Spoken Triggers (Say at start)",
            "Purpose & Transformation Effect",
            "Example Transformed Output (From Sample Above)"
        ])
        cmd_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        cmd_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        cmd_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        cmd_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        cmd_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)

        cmd_table.setColumnWidth(0, 36)
        cmd_table.setColumnWidth(1, 150)
        cmd_table.setColumnWidth(2, 230)
        cmd_table.setColumnWidth(3, 260)
        cmd_table.verticalHeader().setVisible(False)
        cmd_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        cmd_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        cmd_table.setWordWrap(True)
        cmd_table.setMinimumHeight(440)

        commands_data = [
            (
                "1",
                "👔 Professionalize",
                "Make this professional:\nMake it formal:\nFormalize this:",
                "Converts informal speech into executive, articulate business prose. Preserves exact names & details.",
                "Dear Team,\n\nWe need to postpone our project launch to Friday due to unresolved database test failures. Srinivas will prepare the presentation slides, and we will ensure the overall budget remains strictly under $5,000."
            ),
            (
                "2",
                "✍️ Fix Grammar",
                "Fix the grammar:\nFix grammar:\nCorrect grammar:\nProofread this:",
                "Zero hallucination. Strictly fixes spelling, typos, punctuation & phrasing.",
                "Hey team, we've got to delay the launch to Friday because database tests failed. Also, Srinivas will prepare the slides and keep the budget under five grand."
            ),
            (
                "3",
                "💻 Generate Code",
                "Generate code in Python:\nWrite a python script to:\nWrite code in [Lang]:",
                "Generates clean, runnable code with proper syntax, variables & comments.",
                "def handle_launch_update(db_test_passed: bool, budget: float, slide_assignee: str):\n    if not db_test_passed:\n        print('Database test failed. Rescheduling launch to Friday.')\n    print(f'Assigning presentation slides to: {slide_assignee}')\n    MAX_BUDGET = 5000.00\n    if budget < MAX_BUDGET:\n        print(f'Budget approved: ${budget:,.2f} is under cap.')\n\nhandle_launch_update(db_test_passed=False, budget=4500.00, slide_assignee='Srinivas')"
            ),
            (
                "4",
                "📋 Summarize / TLDR",
                "Summarize this:\nGive me a summary:\nTLDR:\nBrief summary of:",
                "Extracts key decisions, deliverables & bulleted action items.",
                "• Launch Status: Postponed to Friday due to database test failure.\n• Presentation: Srinivas assigned to prepare presentation slides.\n• Budget Limit: Strictly capped under $5,000 total expenditure."
            ),
            (
                "5",
                "✨ Create AI Prompt",
                "Turn this into a prompt:\nCreate a prompt from this:\nPrompt enhancer:",
                "Formats raw ideas into structured prompts with Role, Objective & Steps.",
                "Role: Technical Project Lead\nObjective: Coordinate launch postponement and stakeholder update.\nContext: Database test failure identified prior to release.\nInstructions:\n1. Update deployment schedule to Friday.\n2. Request slide deck from Srinivas.\n3. Audit project burn to ensure it remains <= $5,000."
            ),
            (
                "6",
                "💬 Make Casual",
                "Make this casual:\nMake it friendly:\nFriendly tone:",
                "Friendly, conversational tone for chats, Slack & social messaging.",
                "Hey everyone! Looks like we need to push the launch back to Friday since the database test ran into some snags. Srinivas is on slides, and we'll keep everything under $5k!"
            ),
            (
                "7",
                "✂️ Shorten / Concise",
                "Make this shorter:\nShorten this:\nMake it concise:\nTrim this:",
                "Cuts word count into punchy brevity while keeping core facts.",
                "Launch delayed to Friday: database test failed. Srinivas: prepare slides. Budget: under $5,000."
            ),
            (
                "8",
                "📖 Expand / Elaborate",
                "Expand this:\nElaborate on this:\nAdd more detail to:",
                "Adds explanatory depth, strategic context, and thorough prose.",
                "Team Update: Following comprehensive database test runs, critical regressions were identified that necessitate shifting our target deployment date to Friday. Srinivas will oversee slide preparations for executive review. Fiscal oversight remains active to ensure total burn stays well below the $5,000 ceiling."
            ),
            (
                "9",
                "💡 Explain Concept",
                "Explain this:\nWhat does this mean:\nBreak down this:",
                "Step-by-step educational explanations and operational breakdowns.",
                "This project update contains three operational components:\n1. Release Delay: Moving the target date to Friday allows engineering to stabilize failing database tests.\n2. Ownership: Srinivas is designated to build the deck for team alignment.\n3. Cost Control: A strict $5k spending limit is maintained."
            ),
            (
                "10",
                "🌐 Translate",
                "Translate this to Spanish:\nTranslate to German:\nTranslate to French:",
                "Accurate, natural translation into the requested target language.",
                "[Spanish Translation]:\nHola equipo, tenemos que retrasar el lanzamiento para el viernes porque la prueba de la base de datos falló. Además, Srinivas preparará las diapositivas y mantendrá el presupuesto por debajo de cinco mil dólares."
            ),
            (
                "11",
                "📧 Draft Email",
                "Create an email:\nDraft an email to team about:\nWrite an email:",
                "Complete email with Subject line, greeting, body, and sign-off.",
                "Subject: Project Launch Update & Friday Timeline\n\nHi Team,\n\nPlease be advised that our project launch is rescheduled to Friday due to database testing delays. Srinivas will lead the presentation prep, and all operations remain within our $5,000 budget cap.\n\nBest regards,\nProject Lead"
            ),
            (
                "12",
                "🐛 GitHub Issue",
                "Create a GitHub issue:\nNew GitHub issue:\nBug report for:",
                "Structured Markdown issue with Title, Description & Tasks.",
                "## [BUG] Database Test Failures Blocking Release\n\n### Summary\nLaunch postponed to Friday to resolve database test failures.\n\n### Tasks\n- [ ] Fix failing database tests\n- [ ] Srinivas: Finalize presentation deck\n- [ ] Confirm total project costs remain < $5,000"
            ),
            (
                "13",
                "🚀 GitHub PR",
                "Create a pull request:\nCreate PR:\nPR description for:",
                "Summary of Changes, Motivation & Testing Verification checklist.",
                "### Summary of Changes\n- Addresses database test blockers ahead of Friday release.\n- Added stakeholder slide assets by Srinivas.\n- Confirmed budget compliance (< $5,000)."
            ),
            (
                "14",
                "☑️ Task List",
                "Create task list:\nCreate action items:\nGenerate todo list:",
                "Extracts actionable checklist with check-boxes [ ].",
                "- [ ] Resolve failing database test suites\n- [ ] Reschedule release deployment to Friday\n- [ ] Srinivas: Prepare presentation slides\n- [ ] Verify budget remains below $5,000"
            ),
            (
                "15",
                "📊 Format Table",
                "Format this into a table:\nFormat as a markdown table:\nFormat into table:",
                "Converts unstructured points into clean Markdown tables.",
                "| Milestone / Task | Detail | Owner | Status |\n|---|---|---|---|\n| Launch Date | Delayed to Friday | Team | Rescheduled |\n| Database Tests | Fix Failures | Dev Team | In Progress |\n| Presentation | Prepare Slides | Srinivas | In Progress |\n| Budget | Under $5,000 | Finance | Active |"
            ),
            (
                "16",
                "🔄 Rewrite / Polish",
                "Rewrite this:\nRephrase this:\nPolish this:",
                "Polishes sentence flow and vocabulary while preserving the exact meaning.",
                "Hey team, we must postpone the launch until Friday following recent database test failures. Srinivas will prepare the presentation slides, and we will ensure the overall budget stays strictly below $5,000."
            ),
        ]

        for r_idx, (num, cat, trigs, purp, ex_out) in enumerate(commands_data):
            cmd_table.insertRow(r_idx)
            cmd_table.setRowHeight(r_idx, 80)

            item_num = QTableWidgetItem(num)
            item_num.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item_num.setForeground(QColor("#38BDF8"))
            item_num.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            cmd_table.setItem(r_idx, 0, item_num)

            item_cat = QTableWidgetItem(cat)
            item_cat.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            item_cat.setForeground(QColor("#F8FAFC"))
            cmd_table.setItem(r_idx, 1, item_cat)

            item_trigs = QTableWidgetItem(trigs)
            item_trigs.setForeground(QColor("#FDE047"))
            item_trigs.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
            cmd_table.setItem(r_idx, 2, item_trigs)

            item_purp = QTableWidgetItem(purp)
            item_purp.setForeground(QColor("#CBD5E1"))
            cmd_table.setItem(r_idx, 3, item_purp)

            item_out = QTableWidgetItem(ex_out)
            item_out.setForeground(QColor("#10B981"))
            item_out.setFont(QFont("Consolas", 9))
            cmd_table.setItem(r_idx, 4, item_out)

        layout.addWidget(cmd_table)

        # =========================================================================
        # INTERACTIVE COMMAND TEST & DIFF INSPECTOR
        # =========================================================================
        test_cmd_card = QFrame(self)
        test_cmd_card.setObjectName("sampleCard")
        tc_layout = QVBoxLayout(test_cmd_card)
        tc_layout.setContentsMargins(14, 12, 14, 12)
        tc_layout.setSpacing(8)

        tc_top = QHBoxLayout()
        tc_header = QLabel("🧪 Interactive Command Preview & Diff Inspector", test_cmd_card)
        tc_header.setObjectName("blueSectionHeader")
        tc_top.addWidget(tc_header)
        tc_top.addStretch()

        self.lbl_cmd_validation_status = QLabel("Ready to test", test_cmd_card)
        self.lbl_cmd_validation_status.setObjectName("descLabel")
        tc_top.addWidget(self.lbl_cmd_validation_status)
        tc_layout.addLayout(tc_top)

        tc_desc = QLabel(
            "Select any command, inspect its prompt and input/output contracts, enter a test sentence, "
            "and run an interactive preview verified by the command validator.",
            test_cmd_card
        )
        tc_desc.setWordWrap(True)
        tc_desc.setStyleSheet("color: #94A3B8; font-size: 12px;")
        tc_layout.addWidget(tc_desc)

        tc_controls = QHBoxLayout()
        from app.commands import COMMAND_REGISTRY
        self.cmd_test_combo = SafeComboBox(test_cmd_card)
        # self.cmd_test_combo uses native view
        for c in COMMAND_REGISTRY:
            self.cmd_test_combo.addItem(f"{c.name}", c.id)
        self.cmd_test_combo.currentIndexChanged.connect(self._on_test_cmd_changed)
        tc_controls.addWidget(self.cmd_test_combo, stretch=2)

        self.btn_run_test_cmd = QPushButton("⚡ Test Selected Command", test_cmd_card)
        self.btn_run_test_cmd.setObjectName("primaryBtn")
        self.btn_run_test_cmd.clicked.connect(self._run_interactive_command_test)
        tc_controls.addWidget(self.btn_run_test_cmd)
        tc_layout.addLayout(tc_controls)

        diff_layout = QHBoxLayout()
        v_in = QVBoxLayout()
        v_in.addWidget(QLabel("Sample Spoken Input:", test_cmd_card))
        self.txt_test_cmd_input = QTextEdit(test_cmd_card)
        self.txt_test_cmd_input.setMaximumHeight(85)
        v_in.addWidget(self.txt_test_cmd_input)
        diff_layout.addLayout(v_in)

        v_out = QVBoxLayout()
        v_out.addWidget(QLabel("Transformed & Validated Output:", test_cmd_card))
        self.txt_test_cmd_output = QTextEdit(test_cmd_card)
        self.txt_test_cmd_output.setReadOnly(True)
        self.txt_test_cmd_output.setMaximumHeight(85)
        v_out.addWidget(self.txt_test_cmd_output)
        diff_layout.addLayout(v_out)

        tc_layout.addLayout(diff_layout)
        layout.addWidget(test_cmd_card)

        # =========================================================================
        # SECTION 2: DEVELOPER PRODUCTIVITY PROFILES
        # =========================================================================
        prof_separator = QFrame(self)
        prof_separator.setFrameShape(QFrame.Shape.HLine)
        prof_separator.setStyleSheet("background-color: #334155; margin: 10px 0;")
        layout.addWidget(prof_separator)

        header = QLabel("⚡ Developer Productivity Profiles")
        header.setStyleSheet("font-size: 16px; font-weight: bold; color: #F59E0B;")
        layout.addWidget(header)

        desc = QLabel("Select domain-specific tuning to align model parameters, system prompts, and vocabulary priorities.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 12px;")
        layout.addWidget(desc)

        # Profile combo
        sel_box = QHBoxLayout()
        sel_box.addWidget(QLabel("Active Profile:"))
        self.profile_combo = SafeComboBox(self)
        # self.profile_combo uses native view
        for p in BUILTIN_PROFILES.values():
            self.profile_combo.addItem(f"{p.icon}  {p.name}", p.id)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_combo_changed)
        sel_box.addWidget(self.profile_combo, stretch=2)
        layout.addLayout(sel_box)

        # Profile Details Card
        detail_frame = QFrame(self)
        detail_frame.setObjectName("profileDetailCard")
        df_layout = QVBoxLayout(detail_frame)
        df_layout.setSpacing(10)

        self.profile_desc_label = QLabel("", self)
        self.profile_desc_label.setWordWrap(True)
        self.profile_desc_label.setObjectName("profileDescLabel")
        df_layout.addWidget(self.profile_desc_label)

        mod_box = QHBoxLayout()
        mod_lbl = QLabel("Preferred AI Model:", self)
        mod_lbl.setObjectName("controlLabel")
        mod_box.addWidget(mod_lbl)
        self.profile_model_badge = QLabel("", self)
        self.profile_model_badge.setObjectName("profileModelBadge")
        mod_box.addWidget(self.profile_model_badge)
        mod_box.addStretch()
        df_layout.addLayout(mod_box)

        directives_lbl = QLabel("Profile System Directives (Injected into Gemini system instructions):", self)
        directives_lbl.setObjectName("controlLabel")
        df_layout.addWidget(directives_lbl)
        self.profile_prompt_edit = QTextEdit(self)
        self.profile_prompt_edit.setReadOnly(True)
        self.profile_prompt_edit.setMinimumHeight(100)
        self.profile_prompt_edit.setPlaceholderText("Profile directives...")
        df_layout.addWidget(self.profile_prompt_edit)

        vocab_p_box = QHBoxLayout()
        vocab_lbl = QLabel("Priority Vocabulary Domains:", self)
        vocab_lbl.setObjectName("controlLabel")
        vocab_p_box.addWidget(vocab_lbl)
        self.profile_vocab_tags = QLabel("", self)
        self.profile_vocab_tags.setObjectName("profileVocabTags")
        vocab_p_box.addWidget(self.profile_vocab_tags)
        vocab_p_box.addStretch()
        df_layout.addLayout(vocab_p_box)

        layout.addWidget(detail_frame)
        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _on_profile_combo_changed(self):
        prof_id = self.profile_combo.currentData()
        if prof_id in BUILTIN_PROFILES:
            p = BUILTIN_PROFILES[prof_id]
            self.profile_desc_label.setText(p.description)
            self.profile_model_badge.setText(f"💎 {p.preferred_model}")
            self.profile_prompt_edit.setPlainText(p.system_prompt_addition)
            self.profile_vocab_tags.setText(", ".join(p.vocabulary_categories) if p.vocabulary_categories else "General")

    def sync_active_profile(self, profile_id: str):
        """Thread-safe UI method to sync the active productivity profile from the active window context."""
        if not hasattr(self, "profile_combo") or not self.profile_combo:
            return
        idx = self.profile_combo.findData(profile_id)
        if idx >= 0 and self.profile_combo.currentIndex() != idx:
            self.profile_combo.blockSignals(True)
            self.profile_combo.setCurrentIndex(idx)
            self.profile_combo.blockSignals(False)
            self._on_profile_combo_changed()

    def _create_vocabulary_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)


        header = QLabel("🗂️ Personal AI Vocabulary Engine")
        header.setObjectName("blueSectionHeader")
        layout.addWidget(header)

        desc = QLabel("Teaches Gemini your specific company terminology, project codenames, technical APIs, and phonetic name spellings.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 12px;")
        layout.addWidget(desc)

        # Search bar & actions
        top_box = QHBoxLayout()
        self.vocab_search = QLineEdit(self)
        self.vocab_search.setPlaceholderText("🔍 Search terms, spoken aliases, categories...")
        self.vocab_search.textChanged.connect(self._filter_vocab_table)
        top_box.addWidget(self.vocab_search, stretch=3)

        self.btn_add_vocab = QPushButton("➕ Add Term", self)
        self.btn_add_vocab.clicked.connect(self._on_add_vocab)
        top_box.addWidget(self.btn_add_vocab)

        self.btn_edit_vocab = QPushButton("✏️ Edit", self)
        self.btn_edit_vocab.setObjectName("secondaryBtn")
        self.btn_edit_vocab.clicked.connect(self._on_edit_vocab)
        top_box.addWidget(self.btn_edit_vocab)

        self.btn_delete_vocab = QPushButton("🗑️ Delete", self)
        self.btn_delete_vocab.setObjectName("dangerBtn")
        self.btn_delete_vocab.clicked.connect(self._on_delete_vocab)
        top_box.addWidget(self.btn_delete_vocab)

        layout.addLayout(top_box)

        # Vocab table
        self.vocab_table = QTableWidget(self)
        self.vocab_table.setColumnCount(4)
        self.vocab_table.setHorizontalHeaderLabels(["Canonical Term", "Spoken Aliases / Variants", "Category", "Status"])
        self.vocab_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.vocab_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.vocab_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.vocab_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.vocab_table.verticalHeader().setVisible(False)
        self.vocab_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vocab_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vocab_table.doubleClicked.connect(self._on_edit_vocab)
        layout.addWidget(self.vocab_table)

        # Normalization Sandbox
        sandbox_frame = QFrame(self)
        sandbox_frame.setObjectName("sandboxCard")
        sb_layout = QVBoxLayout(sandbox_frame)
        sb_layout.setSpacing(6)

        sb_title = QLabel("🧪 Live Normalization Sandbox (Test your vocabulary in real-time):", self)
        sb_title.setObjectName("blueSectionHeader")
        sb_layout.addWidget(sb_title)

        self.vocab_test_input = QLineEdit("dr sriniwas awasti deployed type script and pytorch on git hub", self)
        self.vocab_test_input.setPlaceholderText("Type spoken text with aliases...")
        self.vocab_test_input.textChanged.connect(self._on_vocab_test_changed)
        sb_layout.addWidget(self.vocab_test_input)

        out_box = QHBoxLayout()
        res_lbl = QLabel("Normalized Result:", self)
        res_lbl.setObjectName("controlLabel")
        out_box.addWidget(res_lbl)
        self.vocab_test_output = QLabel("", self)
        self.vocab_test_output.setObjectName("vocabTestOutput")
        out_box.addWidget(self.vocab_test_output, stretch=1)
        sb_layout.addLayout(out_box)

        layout.addWidget(sandbox_frame)
        return tab

    def _refresh_vocab_table(self):
        self.vocab_table.setRowCount(0)
        try:
            ve = VocabularyEngine.get_instance()
            entries = ve.entries
            for row, e in enumerate(entries):
                self.vocab_table.insertRow(row)
                self.vocab_table.setRowHeight(row, 38)
                self.vocab_table.setItem(row, 0, QTableWidgetItem(e.canonical_term))
                self.vocab_table.setItem(row, 1, QTableWidgetItem(", ".join(e.aliases)))
                self.vocab_table.setItem(row, 2, QTableWidgetItem(e.category))
                self.vocab_table.setItem(row, 3, QTableWidgetItem("✅ Active" if e.enabled else "⏸️ Disabled"))
        except Exception as ex:
            logger.error(f"Error refreshing vocab table: {ex}")

    def _filter_vocab_table(self, query: str):
        q = (query or "").lower().strip()
        for r in range(self.vocab_table.rowCount()):
            c_term = self.vocab_table.item(r, 0).text().lower() if self.vocab_table.item(r, 0) else ""
            aliases = self.vocab_table.item(r, 1).text().lower() if self.vocab_table.item(r, 1) else ""
            cat = self.vocab_table.item(r, 2).text().lower() if self.vocab_table.item(r, 2) else ""
            match = (q in c_term) or (q in aliases) or (q in cat)
            self.vocab_table.setRowHidden(r, not match)

    def _on_add_vocab(self):
        dlg = VocabEditDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.get_data()
            ve = VocabularyEngine.get_instance()
            ve.add_entry(
                canonical_term=data["canonical_term"],
                aliases=data["aliases"],
                category=data["category"],
                enabled=data["enabled"],
                notes=data["notes"]
            )
            self._refresh_vocab_table()
            self._on_vocab_test_changed(self.vocab_test_input.text())

    def _on_edit_vocab(self):
        row = self.vocab_table.currentRow()
        if row < 0:
            return
        item = self.vocab_table.item(row, 0)
        if not item:
            return
        c_term = item.text()
        ve = VocabularyEngine.get_instance()
        entry = next((e for e in ve.entries if e.canonical_term.lower() == c_term.lower()), None)
        if not entry:
            return
        dlg = VocabEditDialog(
            canonical=entry.canonical_term,
            aliases=", ".join(entry.aliases),
            category=entry.category,
            enabled=entry.enabled,
            notes=entry.notes,
            parent=self
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.get_data()
            entry.canonical_term = data["canonical_term"]
            entry.aliases = data["aliases"]
            entry.category = data["category"]
            entry.enabled = data["enabled"]
            entry.notes = data["notes"]
            ve.save_vocabulary()
            self._refresh_vocab_table()
            self._on_vocab_test_changed(self.vocab_test_input.text())

    def _on_delete_vocab(self):
        row = self.vocab_table.currentRow()
        if row < 0:
            return
        item = self.vocab_table.item(row, 0)
        if not item:
            return
        c_term = item.text()
        res = QMessageBox.question(self, "Delete Term", f"Delete '{c_term}' from your vocabulary engine?")
        if res == QMessageBox.StandardButton.Yes:
            ve = VocabularyEngine.get_instance()
            ve.delete_entry(c_term)
            self._refresh_vocab_table()
            self._on_vocab_test_changed(self.vocab_test_input.text())

    def _on_vocab_test_changed(self, text: str):
        try:
            ve = VocabularyEngine.get_instance()
            norm = ve.normalize(text)
            self.vocab_test_output.setText(norm)
        except Exception:
            self.vocab_test_output.setText(text)

    def _create_benchmark_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#benchScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("benchScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        header = QLabel("📊 AI Performance & Benchmark Dashboard")
        header.setStyleSheet("font-size: 16px; font-weight: bold; color: #38BDF8;")
        layout.addWidget(header)

        # Telemetry Stats Cards Grid
        metrics_frame = QFrame(self)
        metrics_frame.setObjectName("benchMetricsCard")
        mf_layout = QVBoxLayout(metrics_frame)
        mf_layout.setSpacing(8)

        mf_title = QLabel("📈 Live Operation Telemetry (P50, P95, Fallbacks & Utilization)", self)
        mf_title.setObjectName("blueSectionHeader")
        mf_layout.addWidget(mf_title)

        grid = QHBoxLayout()
        self.bench_stat_reqs = QLabel("Total Requests: 0\nWords Dictated: 0", self)
        self.bench_stat_reqs.setObjectName("benchStatPill")
        grid.addWidget(self.bench_stat_reqs)

        self.bench_stat_lat = QLabel("Avg Latency: 0.0s\nP50: 0.0s | P95: 0.0s", self)
        self.bench_stat_lat.setObjectName("benchStatPill")
        grid.addWidget(self.bench_stat_lat)

        self.bench_stat_rate = QLabel("Success Rate: 100.0%\nFallbacks Triggered: 0", self)
        self.bench_stat_rate.setObjectName("benchStatPill")
        grid.addWidget(self.bench_stat_rate)
        mf_layout.addLayout(grid)
        layout.addWidget(metrics_frame)

        # 6-Model Benchmark Suite
        suite_frame = QFrame(self)
        suite_frame.setObjectName("benchSuiteCard")
        sf_layout = QVBoxLayout(suite_frame)
        sf_layout.setSpacing(10)

        sf_title = QLabel("🚀 6-Model Benchmark Suite (Per Gemini_Flow_AI_Models_Guide.md)", self)
        sf_title.setObjectName("blueSectionHeader")
        sf_layout.addWidget(sf_title)

        runner_box = QHBoxLayout()
        runner_box.addWidget(QLabel("Target Model:", self))
        self.bench_target_combo = SafeComboBox(self)
        # self.bench_target_combo uses native view
        for m in MODEL_REGISTRY.keys():
            self.bench_target_combo.addItem(m, m)
        runner_box.addWidget(self.bench_target_combo, stretch=2)

        self.btn_run_suite = QPushButton("🚀 Run 6-Test Suite", self)
        self.btn_run_suite.clicked.connect(self._run_benchmark_suite)
        runner_box.addWidget(self.btn_run_suite)

        self.btn_reset_telemetry = QPushButton("Reset Stats", self)
        self.btn_reset_telemetry.setObjectName("secondaryBtn")
        self.btn_reset_telemetry.clicked.connect(self._reset_telemetry)
        runner_box.addWidget(self.btn_reset_telemetry)
        sf_layout.addLayout(runner_box)

        self.bench_progress_bar = QProgressBar(self)
        self.bench_progress_bar.setVisible(False)
        self.bench_progress_bar.setRange(0, len(BENCHMARK_TEST_SUITE))
        sf_layout.addWidget(self.bench_progress_bar)

        self.bench_status_label = QLabel("", self)
        self.bench_status_label.setStyleSheet("color: #38BDF8; font-size: 12px; border: none;")
        sf_layout.addWidget(self.bench_status_label)

        # Benchmark results table
        self.bench_table = QTableWidget(self)
        self.bench_table.setColumnCount(5)
        self.bench_table.setHorizontalHeaderLabels(["Test Category", "Model", "Latency (s)", "Quality Score", "Output Preview"])
        self.bench_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.bench_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.bench_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.bench_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.bench_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.bench_table.verticalHeader().setVisible(False)
        self.bench_table.setMinimumHeight(200)
        sf_layout.addWidget(self.bench_table)

        layout.addWidget(suite_frame)
        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _refresh_benchmark_stats(self):
        try:
            mt = MetricsTracker()
            sum_data = mt.get_summary()
            self.bench_stat_reqs.setText(f"Total Requests: {sum_data['total_requests']}\nWords Dictated: {sum_data['total_words']:,}")
            self.bench_stat_lat.setText(f"Avg Latency: {sum_data['avg_latency_sec']}s\nP50: {sum_data['p50_latency_sec']}s | P95: {sum_data['p95_latency_sec']}s")
            self.bench_stat_rate.setText(f"Success Rate: {sum_data['success_rate_pct']}%\nFallbacks: {sum_data['fallbacks_triggered']}")
        except Exception as ex:
            logger.debug(f"Error refreshing benchmark stats: {ex}")

    def _reset_telemetry(self):
        res = QMessageBox.question(self, "Reset Metrics", "Reset all latency, usage, and request counters?")
        if res == QMessageBox.StandardButton.Yes:
            mt = MetricsTracker()
            mt.clear_metrics()
            self._refresh_benchmark_stats()

    def _run_benchmark_suite(self):
        model = self.bench_target_combo.currentText()
        key = self.api_key_input.text().strip() or self.config.get_api_key()
        if not key:
            QMessageBox.warning(self, "Missing API Key", "Please configure your Gemini API Key in Settings first.")
            return

        self.btn_run_suite.setEnabled(False)
        self.bench_progress_bar.setVisible(True)
        self.bench_progress_bar.setValue(0)
        self.bench_status_label.setText(f"Running 6-category benchmark suite on {model}...")
        self.bench_table.setRowCount(0)

        def worker():
            from ..benchmark.benchmark_engine import BenchmarkEngine, BENCHMARK_TEST_SUITE
            results = []
            for i, tc in enumerate(BENCHMARK_TEST_SUITE):
                res = BenchmarkEngine.run_single_test(model, tc, key)
                results.append(res)
                self.benchmark_step.emit(res, i + 1)
                time.sleep(0.1)

            self.benchmark_done.emit(model)

        threading.Thread(target=worker, daemon=True).start()

    def _on_benchmark_step(self, result, step: int):
        self.bench_progress_bar.setValue(step)
        row = self.bench_table.rowCount()
        self.bench_table.insertRow(row)
        self.bench_table.setItem(row, 0, QTableWidgetItem(result.category))
        self.bench_table.setItem(row, 1, QTableWidgetItem(result.model_name))
        self.bench_table.setItem(row, 2, QTableWidgetItem(f"{result.latency_seconds:.2f}s"))
        score_text = f"{result.accuracy_score}/100" if result.success else "Failed"
        self.bench_table.setItem(row, 3, QTableWidgetItem(score_text))
        preview = result.output_text if result.success else result.error
        self.bench_table.setItem(row, 4, QTableWidgetItem(preview[:100]))

    def _on_benchmark_done(self, model: str):
        self.btn_run_suite.setEnabled(True)
        self.bench_progress_bar.setVisible(False)
        self.bench_status_label.setText(f"✅ Benchmark suite completed for {model}!")
        self._refresh_benchmark_stats()

    def _create_ai_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#aiScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("aiScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)


        # Header & Intro
        ai_header = QLabel("🧠 AI Dictation & Custom Prompts Library", self)
        ai_header.setObjectName("blueSectionHeader")
        layout.addWidget(ai_header)

        ai_desc = QLabel(
            "Configure your default dictation style, customize technical vocabulary, "
            "or manage your personal library of custom AI system prompts with instant live updating.",
            self
        )
        ai_desc.setStyleSheet("color: #94A3B8; font-size: 12px;")
        ai_desc.setWordWrap(True)
        layout.addWidget(ai_desc)

        # 0. Wisper Flow Auto Cleanup & Writing Style Card
        cleanup_card = QFrame(tab)
        cleanup_card.setObjectName("promptCard")
        cc_layout = QVBoxLayout(cleanup_card)
        cc_layout.setContentsMargins(16, 14, 16, 14)
        cc_layout.setSpacing(10)

        cc_header = QHBoxLayout()
        cc_title = QLabel("🧹 Auto Cleanup Level (Wisper Flow Standard):", cleanup_card)
        cc_title.setObjectName("blueSectionHeader")
        cc_header.addWidget(cc_title)
        cc_header.addStretch()
        cleanup_card_badge = QLabel("Intelligent Editing Control", cleanup_card)
        cleanup_card_badge.setStyleSheet("font-size: 11px; font-weight: 600; color: #38BDF8; background: rgba(56, 189, 248, 0.12); border: 1px solid rgba(56, 189, 248, 0.3); border-radius: 6px; padding: 3px 8px;")
        cc_header.addWidget(cleanup_card_badge)
        cc_layout.addLayout(cc_header)

        # Row 1: Cleanup Level
        cc_row = QHBoxLayout()
        cc_lbl = QLabel("Auto Cleanup Intensity:", cleanup_card)
        cc_lbl.setStyleSheet("font-weight: 600; min-width: 160px;")
        cc_row.addWidget(cc_lbl)

        self.cleanup_level_combo = SafeComboBox(cleanup_card)
        self.cleanup_level_combo.addItem("None (100% Verbatim Raw Speech — Bypass AI Rewriting)", "none")
        self.cleanup_level_combo.addItem("Light (Recommended — Fix Fillers, Backtracks & 12 Tenses)", "light")
        self.cleanup_level_combo.addItem("Medium (Executive Polish — Clean, Crisp & Concise)", "medium")
        cc_row.addWidget(self.cleanup_level_combo, stretch=2)
        cc_layout.addLayout(cc_row)

        # Row 2: Writing Style
        ws_row = QHBoxLayout()
        ws_lbl = QLabel("App-Aware Writing Style:", cleanup_card)
        ws_lbl.setStyleSheet("font-weight: 600; min-width: 160px;")
        ws_row.addWidget(ws_lbl)

        self.writing_style_combo = SafeComboBox(cleanup_card)
        self.writing_style_combo.addItem("Auto (Adaptive: Casual in Slack/WhatsApp, Formal in Docs/Email)", "auto")
        self.writing_style_combo.addItem("Formal (Always keep terminal period and strict capitalization)", "formal")
        self.writing_style_combo.addItem("Casual (Strip trailing period on short messages)", "casual")
        self.writing_style_combo.addItem("Developer / Code (Bypass prose rewrites in VS Code & Terminals)", "code")
        ws_row.addWidget(self.writing_style_combo, stretch=2)
        cc_layout.addLayout(ws_row)

        layout.addWidget(cleanup_card)

        # 0b. Vision-Guided Voice & Context Intelligence Card
        context_card = QFrame(tab)
        context_card.setObjectName("contextIntelligenceCard")
        cx_layout = QVBoxLayout(context_card)
        cx_layout.setContentsMargins(16, 14, 16, 14)
        cx_layout.setSpacing(10)

        cx_header = QHBoxLayout()
        cx_title = QLabel("👁️ Vision-Guided Voice & Context Intelligence:", context_card)
        cx_title.setObjectName("blueSectionHeader")
        cx_header.addWidget(cx_title)
        cx_header.addStretch()
        cx_badge = QLabel("Multimodal & Screen Aware", context_card)
        cx_badge.setStyleSheet("font-size: 11px; font-weight: 600; color: #10B981; background: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 6px; padding: 3px 8px;")
        cx_header.addWidget(cx_badge)
        cx_layout.addLayout(cx_header)

        # 1. Vision-Guided Voice Checkbox
        self.cb_vision_guided = QCheckBox("👁️ Enable Vision-Guided Voice (Multimodal Active Window Context)", context_card)
        self.cb_vision_guided.setStyleSheet("font-weight: 600; font-size: 13px; color: #38BDF8;")
        cx_layout.addWidget(self.cb_vision_guided)

        vg_desc = QLabel("   Captures a lightweight active window screenshot at dictation start so Gemini 2.5 Flash can visually inspect open code, charts, emails, and forms to write context-aware replies.", context_card)
        vg_desc.setObjectName("descLabel")
        vg_desc.setStyleSheet("font-size: 11px; margin-bottom: 4px;")
        vg_desc.setWordWrap(True)
        cx_layout.addWidget(vg_desc)

        # 2. Caret Context & Password Guard Checkbox
        self.cb_caret_context = QCheckBox("🎯 Windows Caret Context & Password Field Guard", context_card)
        self.cb_caret_context.setStyleSheet("font-weight: 600; font-size: 13px; color: #F59E0B;")
        cx_layout.addWidget(self.cb_caret_context)

        caret_desc = QLabel("   Inspects active cursor context to intelligently format leading spaces and quotation capitalization, while blocking dictation over password fields.", context_card)
        caret_desc.setObjectName("descLabel")
        caret_desc.setStyleSheet("font-size: 11px; margin-bottom: 4px;")
        caret_desc.setWordWrap(True)
        cx_layout.addWidget(caret_desc)

        # 3. Auto-Learning Dictionary Checkbox
        self.cb_auto_learner = QCheckBox("💡 Passive Auto-Learning Dictionary (Smart Correction Monitor)", context_card)
        self.cb_auto_learner.setStyleSheet("font-weight: 600; font-size: 13px; color: #A855F7;")
        cx_layout.addWidget(self.cb_auto_learner)

        al_desc = QLabel("   Passively detects manual word corrections (backspaces, selection overwrites, or edits) immediately after pasting and registers them into your Custom Dictionary & Vocabulary Engine.", context_card)
        al_desc.setObjectName("descLabel")
        al_desc.setStyleSheet("font-size: 11px; margin-bottom: 4px;")
        al_desc.setWordWrap(True)
        cx_layout.addWidget(al_desc)

        layout.addWidget(context_card)

        # 1. Unified Dictation Styles & Prompts Card
        prompt_card = QFrame(self)
        prompt_card.setObjectName("promptCard")
        pc_layout = QVBoxLayout(prompt_card)
        pc_layout.setSpacing(10)

        # Header with active badge
        pc_header = QHBoxLayout()
        pc_title = QLabel("📚 Active Dictation Style & System Prompt", prompt_card)
        pc_title.setObjectName("blueSectionHeader")
        pc_header.addWidget(pc_title)
        pc_header.addStretch()

        self.active_prompt_badge = QLabel("Active: Clean Speech & Grammar Enhancement", prompt_card)
        self.active_prompt_badge.setObjectName("activePromptBadge")
        pc_header.addWidget(self.active_prompt_badge)
        pc_layout.addLayout(pc_header)

        # Selector Row
        sel_row = QHBoxLayout()
        sel_lbl = QLabel("Choose Dictation Style / Prompt:", prompt_card)
        sel_lbl.setStyleSheet("font-weight: 600;")
        sel_row.addWidget(sel_lbl)
        self.saved_prompts_combo = SafeComboBox(prompt_card)
        # self.saved_prompts_combo uses native view
        self.saved_prompts_combo.currentIndexChanged.connect(self._on_saved_prompt_selected)
        sel_row.addWidget(self.saved_prompts_combo, stretch=2)
        pc_layout.addLayout(sel_row)

        # Action Buttons Row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_new_prompt = QPushButton("➕ New Prompt", prompt_card)
        self.btn_new_prompt.setObjectName("secondaryBtn")
        self.btn_new_prompt.clicked.connect(self._on_new_saved_prompt)
        btn_row.addWidget(self.btn_new_prompt)

        self.btn_save_prompt = QPushButton("💾 Save / Update Prompt", prompt_card)
        self.btn_save_prompt.clicked.connect(self._on_save_custom_prompt)
        btn_row.addWidget(self.btn_save_prompt)

        self.btn_apply_prompt = QPushButton("⚡ Set as Active Prompt", prompt_card)
        self.btn_apply_prompt.setObjectName("secondaryBtn")
        self.btn_apply_prompt.clicked.connect(self._on_activate_saved_prompt)
        btn_row.addWidget(self.btn_apply_prompt)

        self.btn_delete_prompt = QPushButton("🗑️ Delete", prompt_card)
        self.btn_delete_prompt.setObjectName("dangerBtn")
        self.btn_delete_prompt.clicked.connect(self._on_delete_saved_prompt)
        btn_row.addWidget(self.btn_delete_prompt)

        btn_row.addStretch()
        pc_layout.addLayout(btn_row)

        # Prompt Title Input
        pc_layout.addWidget(QLabel("Prompt Title / Name:", prompt_card))
        self.prompt_title_input = QLineEdit(prompt_card)
        self.prompt_title_input.setPlaceholderText("e.g. Executive Email Polish, Technical Architecture, Python Docstrings...")
        self.prompt_title_input.setStyleSheet("font-size: 13px; font-weight: 600; padding: 6px 10px;")
        pc_layout.addWidget(self.prompt_title_input)

        # Prompt Text Instructions
        pc_layout.addWidget(QLabel("Prompt System Instructions (Passed to Gemini AI):", prompt_card))
        self.custom_prompt_edit = QTextEdit(prompt_card)
        self.custom_prompt_edit.setPlaceholderText("Enter detailed system instructions for Gemini Flow...")
        self.custom_prompt_edit.setMinimumHeight(100)
        self.custom_prompt_edit.setMaximumHeight(140)
        pc_layout.addWidget(self.custom_prompt_edit)

        # Status feedback label
        self.prompt_status_label = QLabel("", prompt_card)
        self.prompt_status_label.setStyleSheet("color: #38BDF8; font-size: 12px; font-weight: 600; border: none;")
        pc_layout.addWidget(self.prompt_status_label)

        layout.addWidget(prompt_card)

        # 2. Hidden legacy input for backwards compatibility
        self.vocab_input = QLineEdit(self)
        self.vocab_input.setVisible(False)

        # 3. Interactive Profile & Dictation Style Combination Showcase
        showcase_card = QFrame(self)
        showcase_card.setObjectName("showcaseCard")
        sc_layout = QVBoxLayout(showcase_card)
        sc_layout.setSpacing(12)

        # Header
        sc_header = QHBoxLayout()
        sc_title = QLabel("💡 Profile & Dictation Style Combination Showcase", showcase_card)
        sc_title.setObjectName("blueSectionHeader")
        sc_header.addWidget(sc_title)
        sc_header.addStretch()

        sc_badge = QLabel("Interactive Output Guide", showcase_card)
        sc_badge.setObjectName("showcaseBadge")
        sc_header.addWidget(sc_badge)
        sc_layout.addLayout(sc_header)

        sc_desc = QLabel(
            "See how different Developer Productivity Profiles and Dictation Styles transform the exact same spoken words "
            "into specialized, structured outputs (bullet points, numbered lists, spacing, code syntax, or clean conversational text). "
            "Select any combination below to preview its formatted output and apply it with one click.",
            showcase_card
        )
        sc_desc.setObjectName("descLabel")
        sc_desc.setWordWrap(True)
        sc_layout.addWidget(sc_desc)

        # Raw Spoken Input Box
        spoken_box = QFrame(showcase_card)
        spoken_box.setObjectName("spokenBox")
        sb_layout = QVBoxLayout(spoken_box)
        sb_layout.setSpacing(4)
        sb_layout.setContentsMargins(10, 10, 10, 10)

        sb_lbl = QLabel("🎙️ Raw Spoken Input (What you dictate into the microphone):", spoken_box)
        sb_lbl.setObjectName("blueSectionHeader")
        sb_layout.addWidget(sb_lbl)

        self.showcase_spoken_text = QLabel(
            "\"Uh hey basically we need to refactor the user authentication flow in our system means first we have to add JWT token verification with refresh token rotation semicolon second we need to implement Redis caching to check if the session is revoked semicolon third please update the database schema for user table and add two fields created_at and last_login and finally send an email notification to the security team on suspicious login attempts.\"",
            spoken_box
        )
        self.showcase_spoken_text.setObjectName("showcaseSpokenText")
        self.showcase_spoken_text.setWordWrap(True)
        sb_layout.addWidget(self.showcase_spoken_text)
        sc_layout.addWidget(spoken_box)

        # Combination Selector Row
        sel_combo_row = QHBoxLayout()
        sel_combo_lbl = QLabel("Choose Combination to Preview:", showcase_card)
        sel_combo_lbl.setStyleSheet("font-weight: 600; font-size: 13px; border: none;")
        sel_combo_row.addWidget(sel_combo_lbl)

        self.showcase_combo = SafeComboBox(showcase_card)
        # self.showcase_combo uses native view
        for idx, item in enumerate(COMBINATION_SHOWCASE_DATA):
            self.showcase_combo.addItem(item["title"], idx)
        self.showcase_combo.currentIndexChanged.connect(self._on_showcase_combo_changed)
        sel_combo_row.addWidget(self.showcase_combo, stretch=2)
        sc_layout.addLayout(sel_combo_row)

        # Metadata Badges Row (Profile, Prompt, Recommended Model)
        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)

        self.showcase_profile_badge = QLabel("", showcase_card)
        self.showcase_profile_badge.setStyleSheet("color: #FBBF24; font-weight: 600; font-size: 11px; background: #78350F; border-radius: 4px; padding: 4px 8px; border: none;")
        meta_row.addWidget(self.showcase_profile_badge)

        self.showcase_prompt_badge = QLabel("", showcase_card)
        self.showcase_prompt_badge.setStyleSheet("color: #34D399; font-weight: 600; font-size: 11px; background: #064E3B; border-radius: 4px; padding: 4px 8px; border: none;")
        meta_row.addWidget(self.showcase_prompt_badge)

        self.showcase_model_badge = QLabel("", showcase_card)
        self.showcase_model_badge.setStyleSheet("color: #38BDF8; font-weight: 600; font-size: 11px; background: #0C4A6E; border-radius: 4px; padding: 4px 8px; border: none;")
        meta_row.addWidget(self.showcase_model_badge)

        meta_row.addStretch()
        sc_layout.addLayout(meta_row)

        # Purpose Description Box
        self.showcase_purpose_label = QLabel("", showcase_card)
        self.showcase_purpose_label.setObjectName("showcasePurposeLabel")
        self.showcase_purpose_label.setWordWrap(True)
        sc_layout.addWidget(self.showcase_purpose_label)

        # Output Preview Header & Text Area
        out_lbl = QLabel("📋 Resulting Formatted Output (What appears on screen & pastes automatically):", showcase_card)
        out_lbl.setObjectName("blueSectionHeader")
        sc_layout.addWidget(out_lbl)

        self.showcase_output_edit = QTextEdit(showcase_card)
        self.showcase_output_edit.setObjectName("showcaseOutputEdit")
        self.showcase_output_edit.setReadOnly(True)
        self.showcase_output_edit.setMinimumHeight(130)
        self.showcase_output_edit.setMaximumHeight(160)
        sc_layout.addWidget(self.showcase_output_edit)

        # Apply Button & Feedback Row
        action_row = QHBoxLayout()
        self.btn_apply_showcase = QPushButton("⚡ Apply This Combination Now", showcase_card)
        self.btn_apply_showcase.setStyleSheet("background-color: #0284C7; color: white; font-weight: bold; padding: 8px 16px; border-radius: 6px; font-size: 12px;")
        self.btn_apply_showcase.clicked.connect(self._on_apply_showcase_combination)
        action_row.addWidget(self.btn_apply_showcase)

        self.showcase_status_label = QLabel("", showcase_card)
        self.showcase_status_label.setStyleSheet("color: #10B981; font-size: 12px; font-weight: 600; border: none;")
        action_row.addWidget(self.showcase_status_label)
        action_row.addStretch()
        sc_layout.addLayout(action_row)

        layout.addWidget(showcase_card)

        # Determine initial showcase index matching current config
        init_idx = 0
        curr_prof = self.config.get("active_profile", "")
        curr_p = self.config.get_active_saved_prompt()
        curr_pid = curr_p.get("id", "") if curr_p else ""
        for idx, item in enumerate(COMBINATION_SHOWCASE_DATA):
            if item["profile_id"] == curr_prof and item["prompt_id"] == curr_pid:
                init_idx = idx
                break
        self.showcase_combo.blockSignals(True)
        self.showcase_combo.setCurrentIndex(init_idx)
        self.showcase_combo.blockSignals(False)
        self._update_showcase_preview_display(init_idx)

        layout.addStretch()

        scroll.setWidget(tab)
        return scroll

    def _create_dictionary_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)


        desc = QLabel("📖 Custom Phonetic Dictionary: Teach Gemini Flow how you want specific names, jargon, or misheard words to be spelled.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 13px;")
        layout.addWidget(desc)

        top_box = QHBoxLayout()
        self.dict_search = QLineEdit(self)
        self.dict_search.setPlaceholderText("🔍 Filter dictionary words...")
        self.dict_search.textChanged.connect(self._filter_dictionary)
        top_box.addWidget(self.dict_search)

        self.btn_add_dict = QPushButton("➕ Add Word Pair", self)
        self.btn_add_dict.clicked.connect(self._add_dict_entry)
        top_box.addWidget(self.btn_add_dict)
        layout.addLayout(top_box)

        # Dictionary Table with natural width and high letter readability
        self.dict_table = QTableWidget(self)
        self.dict_table.setColumnCount(2)
        self.dict_table.setHorizontalHeaderLabels(["🗣️ Spoken / Heard Phrase", "✍️ Target Replacement Spelling"])
        self.dict_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.dict_table.horizontalHeader().setFixedHeight(36)
        self.dict_table.verticalHeader().setDefaultSectionSize(46)
        self.dict_table.verticalHeader().setVisible(False)
        self.dict_table.setShowGrid(True)
        self.dict_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.dict_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.dict_table.itemClicked.connect(self._on_dict_row_selected)
        self.dict_table.itemDoubleClicked.connect(self._edit_dict_entry)
        layout.addWidget(self.dict_table)

        # Bottom action buttons (Previous layout: Edit Selected, Delete Selected, and status)
        action_box = QHBoxLayout()
        self.btn_edit_dict = QPushButton("✏️ Edit Selected", self)
        self.btn_edit_dict.setObjectName("secondaryBtn")
        self.btn_edit_dict.clicked.connect(self._edit_dict_entry)
        action_box.addWidget(self.btn_edit_dict)

        self.btn_delete_dict = QPushButton("🗑️ Delete Selected", self)
        self.btn_delete_dict.setObjectName("dangerBtn")
        self.btn_delete_dict.clicked.connect(self._delete_dict_entry)
        action_box.addWidget(self.btn_delete_dict)

        self.btn_undo_auto_learn = QPushButton("↩️ Undo Last Learned", self)
        self.btn_undo_auto_learn.setObjectName("secondaryBtn")
        self.btn_undo_auto_learn.setToolTip("Revert the most recent word automatically learned after dictation")
        self.btn_undo_auto_learn.clicked.connect(self._undo_last_auto_learned)
        action_box.addWidget(self.btn_undo_auto_learn)

        self.dict_selection_info = QLabel("", self)
        self.dict_selection_info.setStyleSheet("color: #38BDF8; font-weight: 600; font-size: 13px; padding-left: 8px;")
        action_box.addWidget(self.dict_selection_info)

        action_box.addStretch()
        layout.addLayout(action_box)

        return tab

    def _create_snippets_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)


        desc = QLabel("⚡ Quick Text: Speak a trigger phrase (e.g. 'Hey I am Srinivas LinkedIn GitHub Instagram') to paste multi-line templates or links.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 13px;")
        layout.addWidget(desc)

        top_box = QHBoxLayout()
        self.snippet_search = QLineEdit(self)
        self.snippet_search.setPlaceholderText("🔍 Filter quick text...")
        self.snippet_search.textChanged.connect(self._filter_snippets)
        top_box.addWidget(self.snippet_search)

        self.btn_add_snippet = QPushButton("➕ Add Quick Text", self)
        self.btn_add_snippet.clicked.connect(self._add_snippet_entry)
        top_box.addWidget(self.btn_add_snippet)
        layout.addLayout(top_box)

        # Quick Text Table
        self.snippet_table = QTableWidget(self)
        self.snippet_table.setColumnCount(2)
        self.snippet_table.setHorizontalHeaderLabels(["🗣️ Voice Trigger Phrase", "📄 Expanded Text Content"])
        self.snippet_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.snippet_table.horizontalHeader().setFixedHeight(36)
        self.snippet_table.verticalHeader().setDefaultSectionSize(46)
        self.snippet_table.verticalHeader().setVisible(False)
        self.snippet_table.setShowGrid(True)
        self.snippet_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.snippet_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.snippet_table.doubleClicked.connect(self._edit_snippet_entry)
        layout.addWidget(self.snippet_table)

        # Bottom table buttons
        action_box = QHBoxLayout()
        self.btn_edit_snippet = QPushButton("✏️ Edit Selected", self)
        self.btn_edit_snippet.setObjectName("secondaryBtn")
        self.btn_edit_snippet.clicked.connect(self._edit_snippet_entry)
        action_box.addWidget(self.btn_edit_snippet)

        self.btn_delete_snippet = QPushButton("🗑️ Delete Selected", self)
        self.btn_delete_snippet.setObjectName("dangerBtn")
        self.btn_delete_snippet.clicked.connect(self._delete_snippet_entry)
        action_box.addWidget(self.btn_delete_snippet)

        action_box.addStretch()
        layout.addLayout(action_box)

        return tab

    def _create_audio_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#audioScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("audioScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)


        # 1. Microphone Hardware Input Card
        mic_card = QFrame(tab)
        mic_card.setObjectName("micCard")
        mic_card_layout = QVBoxLayout(mic_card)
        mic_card_layout.setContentsMargins(16, 16, 16, 16)
        mic_card_layout.setSpacing(12)

        mic_header_box = QHBoxLayout()
        mic_header_label = QLabel("🎙️ Primary Audio Input Microphone:", mic_card)
        mic_header_label.setObjectName("blueSectionHeader")
        mic_header_box.addWidget(mic_header_label)
        mic_header_box.addStretch()

        mic_badge = QLabel("Wired 3.5mm Headset • USB • Array Mic Supported", mic_card)
        mic_badge.setStyleSheet("font-size: 11px; font-weight: 600; color: #10B981; background: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 6px; padding: 3px 8px;")
        mic_header_box.addWidget(mic_badge)
        mic_card_layout.addLayout(mic_header_box)

        mic_desc = QLabel(
            "Select your active voice input device below. When using a wired microphone or headset wire, connect it to your PC's 3.5mm audio jack or USB port. "
            "Windows will recognize it as 'Headset Microphone (Realtek(R) Audio)' or 'Default System Microphone'. Click 'Test Microphone' to verify real-time voice capture on the live audio meter.",
            mic_card
        )
        mic_desc.setWordWrap(True)
        mic_desc.setObjectName("descLabel")
        mic_desc.setStyleSheet("font-size: 12px; line-height: 1.4;")
        mic_card_layout.addWidget(mic_desc)

        # Device selector row with refresh button
        mic_row = QHBoxLayout()
        mic_row.setSpacing(10)
        self.mic_combo = SafeComboBox(mic_card)
        # self.mic_combo uses native view
        self._populate_mics()
        mic_row.addWidget(self.mic_combo, stretch=4)

        self.btn_refresh_mics = QPushButton("🔄 Refresh Devices", mic_card)
        self.btn_refresh_mics.setObjectName("refreshBtn")
        self.btn_refresh_mics.setToolTip("Rescan connected audio devices (e.g. after plugging in a wired headset)")
        self.btn_refresh_mics.clicked.connect(self._populate_mics)
        mic_row.addWidget(self.btn_refresh_mics, stretch=1)
        mic_card_layout.addLayout(mic_row)

        # Live Test VU Meter Row
        test_box = QHBoxLayout()
        test_box.setSpacing(10)
        self.btn_test_mic = QPushButton("🎙️ Test Microphone", mic_card)
        self.btn_test_mic.setObjectName("secondaryBtn")
        self.btn_test_mic.setToolTip("Click and speak into your microphone to verify audio signal capture")
        self.btn_test_mic.clicked.connect(self._toggle_mic_test)
        test_box.addWidget(self.btn_test_mic)

        self.mic_level_bar = QProgressBar(mic_card)
        self.mic_level_bar.setRange(0, 100)
        self.mic_level_bar.setValue(0)
        self.mic_level_bar.setTextVisible(False)
        self.mic_level_bar.setFixedHeight(22)
        test_box.addWidget(self.mic_level_bar, stretch=1)

        self.mic_level_label = QLabel("0%", mic_card)
        self.mic_level_label.setStyleSheet("color: #94A3B8; font-size: 12px; font-weight: bold; min-width: 36px;")
        test_box.addWidget(self.mic_level_label)
        mic_card_layout.addLayout(test_box)

        layout.addWidget(mic_card)

        # 2. DSP Noise Gate & Fan Rumble Suppression Card
        dsp_card = QFrame(tab)
        dsp_card.setObjectName("dspCard")
        dsp_card_layout = QVBoxLayout(dsp_card)
        dsp_card_layout.setContentsMargins(16, 16, 16, 16)
        dsp_card_layout.setSpacing(10)

        dsp_header_box = QHBoxLayout()
        dsp_header = QLabel("🌀 Acoustic DSP Noise Suppression & Motor Rumble Filters:", dsp_card)
        dsp_header.setObjectName("blueSectionHeader")
        dsp_header_box.addWidget(dsp_header)
        dsp_header_box.addStretch()
        dsp_pill = QLabel("Sub-5ms Real-Time Filtering", dsp_card)
        dsp_pill.setStyleSheet("font-size: 11px; font-weight: 600; color: #818CF8; background: rgba(99, 102, 241, 0.15); border: 1px solid rgba(99, 102, 241, 0.35); border-radius: 6px; padding: 3px 8px;")
        dsp_header_box.addWidget(dsp_pill)
        dsp_card_layout.addLayout(dsp_header_box)

        self.cb_dsp_fan_filter = QCheckBox("🌀 Real-Time Ceiling Fan & AC Motor Rumble Filter (85 Hz Butterworth High-Pass)", dsp_card)
        self.cb_dsp_fan_filter.setStyleSheet("font-weight: 600; font-size: 13px;")
        dsp_card_layout.addWidget(self.cb_dsp_fan_filter)

        fan_desc = QLabel("   Attenuates 50/60 Hz electrical hums and 20–75 Hz ceiling fan blade motor rumble without voice distortion.", dsp_card)
        fan_desc.setObjectName("descLabel")
        fan_desc.setStyleSheet("font-size: 11px; margin-bottom: 4px;")
        dsp_card_layout.addWidget(fan_desc)

        self.cb_dsp_noise_gate = QCheckBox("🔇 Dynamic RMS Audio Noise Gate (Mutes background hiss, breath & room noise)", dsp_card)
        self.cb_dsp_noise_gate.setStyleSheet("font-weight: 600; font-size: 13px;")
        dsp_card_layout.addWidget(self.cb_dsp_noise_gate)

        gate_desc = QLabel("   Automatically suppresses background room echo, air hiss, and quiet breaths during speech pauses with sub-5ms silence interception.", dsp_card)
        gate_desc.setObjectName("descLabel")
        gate_desc.setStyleSheet("font-size: 11px; margin-bottom: 4px;")
        dsp_card_layout.addWidget(gate_desc)

        self.cb_whisper_mode = QCheckBox("🤫 Whisper Mode (Boost Quiet & Subvocalized Speech +12dB with Soft Limiter)", dsp_card)
        self.cb_whisper_mode.setStyleSheet("font-weight: 600; font-size: 13px; color: #38BDF8;")
        dsp_card_layout.addWidget(self.cb_whisper_mode)

        whisper_desc = QLabel("   Applies a +9dB to +12dB soft-saturating tanh limiter gain. Perfect for quiet/whispered dictation in offices, libraries, or late at night.", dsp_card)
        whisper_desc.setObjectName("descLabel")
        whisper_desc.setStyleSheet("font-size: 11px; margin-bottom: 4px;")
        dsp_card_layout.addWidget(whisper_desc)

        layout.addWidget(dsp_card)

        # 3. Offline Speech Recognition Fallback Card
        offline_card = QFrame(tab)
        offline_card.setObjectName("offlineCard")
        offline_card_layout = QVBoxLayout(offline_card)
        offline_card_layout.setContentsMargins(16, 16, 16, 16)
        offline_card_layout.setSpacing(10)

        offline_header_box = QHBoxLayout()
        offline_header = QLabel("📡 Local On-Device Offline Speech Fallback:", offline_card)
        offline_header.setObjectName("blueSectionHeader")
        offline_header_box.addWidget(offline_header)
        offline_header_box.addStretch()
        offline_pill = QLabel("100% On-Device • Zero Internet Required", offline_card)
        offline_pill.setStyleSheet("font-size: 11px; font-weight: 600; color: #F59E0B; background: rgba(245, 158, 11, 0.15); border: 1px solid rgba(245, 158, 11, 0.35); border-radius: 6px; padding: 3px 8px;")
        offline_header_box.addWidget(offline_pill)
        offline_card_layout.addLayout(offline_header_box)

        self.cb_offline_fallback = QCheckBox("🎙️ Embedded Local Faster-Whisper AI Fallback (100% Private Offline Speech)", offline_card)
        self.cb_offline_fallback.setStyleSheet("font-weight: 600; font-size: 13px;")
        offline_card_layout.addWidget(self.cb_offline_fallback)

        offline_desc = QLabel("   Seamlessly transcribes speech locally on CPU cores with OpenAI Faster-Whisper when Wi-Fi disconnects, internet drops, or API quotas expire.", offline_card)
        offline_desc.setObjectName("descLabel")
        offline_desc.setStyleSheet("font-size: 11px;")
        offline_card_layout.addWidget(offline_desc)

        layout.addWidget(offline_card)

        # =========================================================================
        # Language Selection & Multilingual Recognition Section (200+ Global Languages)
        # =========================================================================
        sep_lang = QFrame()
        sep_lang.setFrameShape(QFrame.Shape.HLine)
        sep_lang.setFrameShadow(QFrame.Shadow.Sunken)
        sep_lang.setStyleSheet("background-color: #334155; max-height: 1px; margin: 10px 0;")
        layout.addWidget(sep_lang)

        lang_header = QLabel("🌐 Spoken Language Selection & Multilingual Recognition (200+ Languages):")
        lang_header.setObjectName("blueSectionHeader")
        layout.addWidget(lang_header)

        lang_desc = QLabel(
            "   Filter and select your preferred spoken languages. When specific languages are selected (e.g., select only 5 languages, "
            "or English only by default), Gemini Flow strictly conditions recognition to those languages, guaranteeing authentic "
            "native script and preventing language confusion."
        )
        lang_desc.setWordWrap(True)
        lang_desc.setObjectName("descLabel")
        lang_desc.setStyleSheet("font-size: 11px; margin-bottom: 6px;")
        layout.addWidget(lang_desc)

        # Language Control Card
        lang_card = QFrame()
        lang_card.setObjectName("langCard")
        lang_card_layout = QVBoxLayout(lang_card)
        lang_card_layout.setSpacing(10)
        lang_card_layout.setContentsMargins(10, 10, 10, 10)

        # 1. Active Selection Status Banner & Action Buttons
        top_lang_bar = QHBoxLayout()
        self.lang_status_badge = QLabel("🎯 Active: English Only (Default)")
        self.lang_status_badge.setObjectName("langStatusBadge")
        top_lang_bar.addWidget(self.lang_status_badge, stretch=1)

        self.btn_lang_default_en = QPushButton("⚡ English Only (Default)")
        self.btn_lang_default_en.setObjectName("secondaryBtn")
        self.btn_lang_default_en.setToolTip("Reset to English only (0 other languages selected)")
        self.btn_lang_default_en.clicked.connect(self._select_english_only)
        top_lang_bar.addWidget(self.btn_lang_default_en)

        self.btn_lang_select_all = QPushButton("🌐 Select All (200+)")
        self.btn_lang_select_all.setObjectName("secondaryBtn")
        self.btn_lang_select_all.setToolTip("Select all 200+ languages for universal auto-detection")
        self.btn_lang_select_all.clicked.connect(self._select_all_languages)
        top_lang_bar.addWidget(self.btn_lang_select_all)

        self.btn_lang_clear = QPushButton("🧹 Clear All")
        self.btn_lang_clear.setObjectName("secondaryBtn")
        self.btn_lang_clear.setToolTip("Clear all selections (reverting to English default)")
        self.btn_lang_clear.clicked.connect(self._clear_all_languages)
        top_lang_bar.addWidget(self.btn_lang_clear)

        lang_card_layout.addLayout(top_lang_bar)

        # 2. Live Search Bar
        search_box = QHBoxLayout()
        self.lang_search = QLineEdit()
        self.lang_search.setPlaceholderText("🔍 Search 200+ languages by name, native script, country, code (e.g. Marathi, हिन्दी, Español, mr, fr)...")
        self.lang_search.setStyleSheet("font-size: 13px; padding: 7px 12px;")
        self.lang_search.textChanged.connect(self._filter_languages_table)
        search_box.addWidget(self.lang_search)
        lang_card_layout.addLayout(search_box)

        # 2b. Smart Typo-Tolerant Suggestion Chips ("Did you mean: ...")
        self.lang_suggestion_widget = QWidget()
        self.lang_suggestion_layout = QHBoxLayout(self.lang_suggestion_widget)
        self.lang_suggestion_layout.setContentsMargins(2, 2, 2, 4)
        self.lang_suggestion_layout.setSpacing(6)
        self.lang_suggestion_widget.setVisible(False)
        lang_card_layout.addWidget(self.lang_suggestion_widget)

        # 3. Category Filter Pills
        category_box = QHBoxLayout()
        category_box.setSpacing(6)
        self.lang_region_buttons = {}
        for r_name in REGIONS:
            btn = QPushButton(r_name)
            btn.setCheckable(True)
            btn.setObjectName("langRegionBtn")
            if r_name == REGION_ALL:
                btn.setChecked(True)
            btn.clicked.connect(lambda checked, r=r_name: self._on_lang_region_clicked(r))
            self.lang_region_buttons[r_name] = btn
            category_box.addWidget(btn)

        # Add "⭐ Selected Only" pill
        btn_sel = QPushButton("⭐ Selected Only")
        btn_sel.setCheckable(True)
        btn_sel.setObjectName("langRegionBtn")
        btn_sel.clicked.connect(lambda checked: self._on_lang_region_clicked("Selected Only"))
        self.lang_region_buttons["Selected Only"] = btn_sel
        category_box.addWidget(btn_sel)

        category_box.addStretch()
        lang_card_layout.addLayout(category_box)

        # 4. Languages Table (211 Languages)
        self.lang_table = QTableWidget()
        self.lang_table.setObjectName("langTable")
        self.lang_table.setColumnCount(4)
        self.lang_table.setHorizontalHeaderLabels(["Select", "🌐 Language (English)", "✍️ Native Script", "🏷️ Region & Code"])
        self.lang_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.lang_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.lang_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.lang_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.lang_table.horizontalHeader().setFixedHeight(32)
        self.lang_table.verticalHeader().setVisible(False)
        self.lang_table.setShowGrid(True)
        self.lang_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.lang_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.lang_table.setMinimumHeight(280)
        self.lang_table.setMaximumHeight(360)
        self.lang_table.cellClicked.connect(self._on_lang_cell_clicked)
        lang_card_layout.addWidget(self.lang_table)

        layout.addWidget(lang_card)

        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _create_history_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)


        # 1. Top Toolbar (Search, Favorites Toggle, Filter By Menu, Clear History)
        top_box = QHBoxLayout()
        top_box.setSpacing(8)

        self.history_search = QLineEdit(self)
        self.history_search.setPlaceholderText("🔍 Search transcripts, custom titles, apps, models...")
        self.history_search.textChanged.connect(self._on_search_text_changed)
        top_box.addWidget(self.history_search, stretch=3)

        self.btn_filter_favorites = QPushButton("⭐ Favorites", self)
        self.btn_filter_favorites.setCheckable(True)
        self.btn_filter_favorites.setObjectName("secondaryBtn")
        self.btn_filter_favorites.setMinimumHeight(36)
        self.btn_filter_favorites.setToolTip("Show only favorited transcripts")
        self.btn_filter_favorites.clicked.connect(self._toggle_favorite_filter)
        top_box.addWidget(self.btn_filter_favorites)

        self.btn_filter_by = QPushButton("🔽 Filter By", self)
        self.btn_filter_by.setObjectName("secondaryBtn")
        self.btn_filter_by.setMinimumHeight(36)
        self.btn_filter_by.clicked.connect(self._show_filter_menu)
        top_box.addWidget(self.btn_filter_by)

        self.btn_history_retention = QPushButton("🔒 Retention & Purge", self)
        self.btn_history_retention.setObjectName("secondaryBtn")
        self.btn_history_retention.setMinimumHeight(36)
        self.btn_history_retention.setToolTip("Configure auto-retention days and purge expired history records")
        self.btn_history_retention.clicked.connect(self._show_retention_dialog)
        top_box.addWidget(self.btn_history_retention)

        self.btn_retranscribe_last = QPushButton("🎙️ Re-transcribe Last", self)
        self.btn_retranscribe_last.setObjectName("secondaryBtn")
        self.btn_retranscribe_last.setMinimumHeight(36)
        self.btn_retranscribe_last.setToolTip("Re-transcribe the most recently recorded WAV audio with the active engine")
        self.btn_retranscribe_last.clicked.connect(self._retranscribe_last_recording)
        top_box.addWidget(self.btn_retranscribe_last)

        self.btn_clear_history = QPushButton("🗑️ Clear History", self)
        self.btn_clear_history.setObjectName("dangerBtn")
        self.btn_clear_history.setMinimumHeight(36)
        self.btn_clear_history.setToolTip("Clear unpinned history (📌 pinned items are strictly preserved)")
        self.btn_clear_history.clicked.connect(self._clear_all_history)
        top_box.addWidget(self.btn_clear_history)

        layout.addLayout(top_box)

        # 2. Active Filter Tag Bar
        self.filter_tag_bar = QFrame(self)
        self.filter_tag_bar.setObjectName("filterTagBar")
        tag_layout = QHBoxLayout(self.filter_tag_bar)
        tag_layout.setContentsMargins(8, 4, 8, 4)
        tag_layout.setSpacing(8)

        self.filter_tag_label = QLabel("Active Filter:", self.filter_tag_bar)
        self.filter_tag_label.setStyleSheet("color: #38BDF8; font-weight: 600; font-size: 12px;")
        tag_layout.addWidget(self.filter_tag_label)
        tag_layout.addStretch()

        self.btn_clear_filter = QPushButton("✖ Reset Filter", self.filter_tag_bar)
        self.btn_clear_filter.setObjectName("secondaryBtn")
        self.btn_clear_filter.setStyleSheet("padding: 2px 10px; font-size: 11px; height: 24px;")
        self.btn_clear_filter.clicked.connect(self._reset_all_filters)
        tag_layout.addWidget(self.btn_clear_filter)

        self.filter_tag_bar.setVisible(False)
        layout.addWidget(self.filter_tag_bar)

        # 3. Main Hierarchical Tree Widget (QTreeWidget)
        self.history_tree = QTreeWidget(self)
        self.history_tree.setHeaderLabels(["Transcript / Title", "Application", "Model", "Time"])
        self.history_tree.setWordWrap(True)
        self.history_tree.setItemDelegateForColumn(0, HistoryTranscriptDelegate(self.history_tree))

        # Excel-like interactive column resizing
        header = self.history_tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        header.sectionHandleDoubleClicked.connect(self.history_tree.resizeColumnToContents)
        header.sectionResized.connect(lambda idx, o, n: self.history_tree.scheduleDelayedItemsLayout())

        self.history_tree.setColumnWidth(0, 460)
        self.history_tree.setColumnWidth(1, 130)
        self.history_tree.setColumnWidth(2, 140)
        self.history_tree.setColumnWidth(3, 110)
        self.history_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history_tree.customContextMenuRequested.connect(self._show_history_context_menu)
        self.history_tree.itemSelectionChanged.connect(self._on_history_tree_selection_changed)
        self.history_tree.itemDoubleClicked.connect(lambda item, col: self._copy_selected_history())
        layout.addWidget(self.history_tree, stretch=3)

        # 4. Dedicated Selected Transcription Detail Card (Dual AI Prompt & Spoken Safeguard Inspector)
        self.history_card = QFrame(self)
        self.history_card.setObjectName("historyCard")
        card_layout = QVBoxLayout(self.history_card)
        card_layout.setContentsMargins(10, 10, 10, 10)
        card_layout.setSpacing(8)

        # Detail Header & Badges
        card_header = QHBoxLayout()
        self.history_detail_title = QLabel("📄 Full Transcription Details:", self.history_card)
        self.history_detail_title.setObjectName("blueSectionHeader")
        card_header.addWidget(self.history_detail_title)
        card_header.addStretch()

        self.history_badge_app = QLabel("", self.history_card)
        self.history_badge_app.setObjectName("historyBadge")
        card_header.addWidget(self.history_badge_app)

        self.history_badge_model = QLabel("", self.history_card)
        self.history_badge_model.setObjectName("historyBadge")
        card_header.addWidget(self.history_badge_model)

        self.history_badge_safeguard = QLabel("", self.history_card)
        self.history_badge_safeguard.setObjectName("historyBadgeSafeguard")
        self.history_badge_safeguard.setVisible(False)
        card_header.addWidget(self.history_badge_safeguard)

        card_layout.addLayout(card_header)

        # Multi-tab wrapped text preview for dual inspection (AI Prompt vs Normal Speech Safeguard)
        self.history_detail_tabs = QTabWidget(self.history_card)
        self.history_detail_tabs.setObjectName("historyDetailTabs")

        # Tab 1: AI Prompt / Primary Text
        tab_prompt = QWidget()
        p_lay = QVBoxLayout(tab_prompt)
        p_lay.setContentsMargins(4, 4, 4, 4)
        self.history_detail_text = QTextEdit(tab_prompt)
        self.history_detail_text.setObjectName("historyDetailText")
        self.history_detail_text.setReadOnly(True)
        self.history_detail_text.setPlaceholderText("Select any transcript in the tree above to inspect and manage...")
        p_lay.addWidget(self.history_detail_text)
        self.history_detail_tabs.addTab(tab_prompt, "✨ Converted AI Prompt")

        # Tab 2: Normal Spoken Dictation (Safeguard Backup)
        tab_raw = QWidget()
        r_lay = QVBoxLayout(tab_raw)
        r_lay.setContentsMargins(4, 4, 4, 4)
        self.history_raw_detail_text = QTextEdit(tab_raw)
        self.history_raw_detail_text.setObjectName("historyRawDetailText")
        self.history_raw_detail_text.setReadOnly(True)
        self.history_raw_detail_text.setPlaceholderText("Exact normal spoken speech (safeguard recovery)...")
        r_lay.addWidget(self.history_raw_detail_text)
        self.history_detail_tabs.addTab(tab_raw, "🗣️ Normal Spoken Speech (Safeguard Backup)")

        self.history_detail_tabs.setMaximumHeight(130)
        card_layout.addWidget(self.history_detail_tabs)

        # Action Buttons Row (Pin, Favorite, Rename, Copy Prompt, Copy Speech, Reinsert Prompt, Reinsert Speech, Delete)
        action_row = QHBoxLayout()
        action_row.setSpacing(6)

        self.btn_pin_selected = QPushButton("📌 Pin", self.history_card)
        self.btn_pin_selected.setObjectName("secondaryBtn")
        self.btn_pin_selected.clicked.connect(self._toggle_pin_selected)
        self.btn_pin_selected.setEnabled(False)
        action_row.addWidget(self.btn_pin_selected)

        self.btn_fav_selected = QPushButton("⭐ Favorite", self.history_card)
        self.btn_fav_selected.setObjectName("secondaryBtn")
        self.btn_fav_selected.clicked.connect(self._toggle_fav_selected)
        self.btn_fav_selected.setEnabled(False)
        action_row.addWidget(self.btn_fav_selected)

        self.btn_rename_selected = QPushButton("✏️ Rename", self.history_card)
        self.btn_rename_selected.setObjectName("secondaryBtn")
        self.btn_rename_selected.clicked.connect(self._rename_selected_history)
        self.btn_rename_selected.setEnabled(False)
        action_row.addWidget(self.btn_rename_selected)

        self.btn_copy_selected = QPushButton("✨ Copy AI Prompt", self.history_card)
        self.btn_copy_selected.setObjectName("secondaryBtn")
        self.btn_copy_selected.clicked.connect(self._copy_selected_history)
        self.btn_copy_selected.setEnabled(False)
        action_row.addWidget(self.btn_copy_selected)

        self.btn_copy_raw_selected = QPushButton("🗣️ Copy Normal Speech", self.history_card)
        self.btn_copy_raw_selected.setObjectName("secondaryBtn")
        self.btn_copy_raw_selected.setObjectName("secondaryBtn")
        self.btn_copy_raw_selected.clicked.connect(self._copy_raw_selected_history)
        self.btn_copy_raw_selected.setVisible(False)
        self.btn_copy_raw_selected.setEnabled(False)
        action_row.addWidget(self.btn_copy_raw_selected)

        self.btn_reinsert_selected = QPushButton("🚀 Paste AI Prompt", self.history_card)
        self.btn_reinsert_selected.setStyleSheet("background-color: #0284C7; color: white; font-weight: 600; padding: 6px 14px;")
        self.btn_reinsert_selected.clicked.connect(self._reinsert_selected_history)
        self.btn_reinsert_selected.setEnabled(False)
        action_row.addWidget(self.btn_reinsert_selected)

        self.btn_reinsert_raw_selected = QPushButton("🗣️ Paste Normal Speech", self.history_card)
        self.btn_reinsert_raw_selected.setObjectName("secondaryBtn")
        self.btn_reinsert_raw_selected.clicked.connect(self._reinsert_raw_selected_history)
        self.btn_reinsert_raw_selected.setVisible(False)
        self.btn_reinsert_raw_selected.setEnabled(False)
        action_row.addWidget(self.btn_reinsert_raw_selected)

        action_row.addStretch()

        self.btn_delete_selected = QPushButton("🗑️ Delete", self.history_card)
        self.btn_delete_selected.setObjectName("dangerBtn")
        self.btn_delete_selected.clicked.connect(self._delete_selected_history)
        self.btn_delete_selected.setEnabled(False)
        action_row.addWidget(self.btn_delete_selected)

        card_layout.addLayout(action_row)

        layout.addWidget(self.history_card, stretch=2)
        return tab

    def _create_cost_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#costScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("costScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)


        # 1. Top Hero Card: 🏆 Writing Publication Milestones & Total Words (Clean & Clutter-Free)
        milestone_card = QFrame(self)
        milestone_card.setObjectName("milestoneCard")
        m_layout = QVBoxLayout(milestone_card)
        m_layout.setContentsMargins(16, 14, 16, 14)
        m_layout.setSpacing(10)

        m_top = QHBoxLayout()
        m_title = QLabel("🏆 Total Spoken Words & Writing Publication Milestone", milestone_card)
        m_title.setObjectName("blueSectionHeader")
        m_top.addWidget(m_title)
        m_top.addStretch()

        self.lbl_milestone_badge = QLabel("🎙️ Voice Novice", milestone_card)
        self.lbl_milestone_badge.setObjectName("milestoneBadge")
        m_top.addWidget(self.lbl_milestone_badge)
        m_layout.addLayout(m_top)

        self.lbl_milestone_desc = QLabel("Start dictating to unlock voice writing milestones!", milestone_card)
        self.lbl_milestone_desc.setWordWrap(True)
        self.lbl_milestone_desc.setObjectName("milestoneDesc")
        m_layout.addWidget(self.lbl_milestone_desc)

        # Progress bar to next milestone
        self.milestone_progress_bar = QProgressBar(milestone_card)
        self.milestone_progress_bar.setRange(0, 100)
        self.milestone_progress_bar.setValue(0)
        self.milestone_progress_bar.setTextVisible(True)
        m_layout.addWidget(self.milestone_progress_bar)

        layout.addWidget(milestone_card)

        # 2. Temporal Usage & Productivity Cards (Today, This Week, All-Time)
        temporal_title = QLabel("📊 Temporal Usage & Time Saved Summary")
        temporal_title.setStyleSheet("font-size: 15px; font-weight: bold; margin-top: 4px;")
        layout.addWidget(temporal_title)

        cards_layout = QHBoxLayout()
        cards_layout.setSpacing(12)

        def create_stat_card(card_title: str, title_color: str, border_color: str = "#334155"):
            card = QFrame(self)
            card.setObjectName("temporalStatCard")
            c_layout = QVBoxLayout(card)
            c_layout.setContentsMargins(14, 12, 14, 12)
            c_layout.setSpacing(10)

            labels: Dict[str, QLabel] = {}

            # Header row
            header_row = QHBoxLayout()
            t_lbl = QLabel(card_title, card)
            t_lbl.setObjectName("blueSectionHeader")
            header_row.addWidget(t_lbl)
            header_row.addStretch()

            # Scope Badge
            m_badge = QLabel("🎙️ Voice Initiate", card)
            m_badge.setObjectName("statScopeBadge")
            header_row.addWidget(m_badge)
            labels["milestone_scope"] = m_badge
            c_layout.addLayout(header_row)

            # Hero Stat Highlight Box (Net Time Saved)
            hero_box = QFrame(card)
            hero_box.setObjectName("statHeroBox")
            hb_layout = QVBoxLayout(hero_box)
            hb_layout.setContentsMargins(10, 8, 10, 8)
            hb_layout.setSpacing(4)

            hb_top = QHBoxLayout()
            time_saved_lbl = QLabel("⚡ +0s Saved", hero_box)
            time_saved_lbl.setObjectName("statTimeSavedHero")
            hb_top.addWidget(time_saved_lbl)
            hb_top.addStretch()

            speedup_lbl = QLabel("🚀 0.0x Faster", hero_box)
            speedup_lbl.setObjectName("statSpeedupBadge")
            hb_top.addWidget(speedup_lbl)
            hb_layout.addLayout(hb_top)

            comparison_lbl = QLabel("⏱️ 0s speaking vs 0s typing", hero_box)
            comparison_lbl.setObjectName("statComparisonLabel")
            hb_layout.addWidget(comparison_lbl)

            c_layout.addWidget(hero_box)

            labels["time_saved_hero"] = time_saved_lbl
            labels["speedup_badge"] = speedup_lbl
            labels["time_comparison"] = comparison_lbl
            labels["time_saved"] = time_saved_lbl
            labels["speaking_time"] = comparison_lbl

            # Metric Details Grid
            grid_frame = QFrame(card)
            grid_frame.setStyleSheet("background: transparent; border: none;")
            grid_layout = QVBoxLayout(grid_frame)
            grid_layout.setContentsMargins(0, 0, 0, 0)
            grid_layout.setSpacing(6)

            metric_rows = [
                ("words", "📝 Spoken Words:", "0 words", "statValWhite", True),
                ("dictations", "🎙️ Dictations:", "0 dictations", "statValMuted", False),
                ("transforms", "✨ AI Prompts:", "0 transforms", "statValMuted", False),
                ("tokens_used", "📊 Tokens Used:", "0 tokens", "statValBlue", False),
                ("tokens_left", "🟢 Tokens Remaining:", "1,000,000 (100% Left)", "statValGreen", True),
                ("cost", "💲 Est. API Cost:", "$0.0000 USD", "statValGold", True),
            ]

            for key, prompt_txt, def_val, obj_name, is_bold in metric_rows:
                r_box = QHBoxLayout()
                p_lbl = QLabel(prompt_txt, grid_frame)
                p_lbl.setObjectName("statPromptLabel")
                r_box.addWidget(p_lbl)
                r_box.addStretch()

                v_lbl = QLabel(def_val, grid_frame)
                v_lbl.setObjectName(obj_name)
                r_box.addWidget(v_lbl)
                grid_layout.addLayout(r_box)
                labels[key] = v_lbl

            c_layout.addWidget(grid_frame)
            return card, labels

        self.today_card, self.today_labels = create_stat_card("📅 Today", "#38BDF8", "#0284C7")
        self.week_card, self.week_labels = create_stat_card("🗓️ This Week", "#A78BFA", "#6366F1")
        self.all_card, self.all_labels = create_stat_card("🏆 All-Time", "#F59E0B", "#D97706")

        cards_layout.addWidget(self.today_card)
        cards_layout.addWidget(self.week_card)
        cards_layout.addWidget(self.all_card)
        layout.addLayout(cards_layout)

        # 3. Auto Cost Mode Economizer Card
        auto_cost_card = QFrame(self)
        auto_cost_card.setObjectName("autoCostCard")
        ac_layout = QVBoxLayout(auto_cost_card)
        ac_layout.setContentsMargins(12, 12, 12, 12)
        ac_layout.setSpacing(8)

        ac_header = QHBoxLayout()
        ac_title = QLabel("⚡ Auto Cost Mode (Smart Economizer)", auto_cost_card)
        ac_title.setObjectName("blueSectionHeader")
        ac_header.addWidget(ac_title)
        ac_header.addStretch()

        self.auto_cost_badge = QLabel("🟢 Auto Cost Optimization: ACTIVE", auto_cost_card)
        self.auto_cost_badge.setObjectName("autoCostBadge")
        ac_header.addWidget(self.auto_cost_badge)
        ac_layout.addLayout(ac_header)

        ac_desc = QLabel(
            "Dynamically routes everyday speech to ultra-low-cost gemini-3.5-flash-lite (<1.5s latency, ~85% cheaper) "
            "while automatically reserving heavier models (gemini-3.7-flash and gemini-2.5-pro) for long transformations and code.",
            auto_cost_card
        )
        ac_desc.setWordWrap(True)
        ac_desc.setObjectName("descLabel")
        ac_layout.addWidget(ac_desc)

        self.cb_auto_cost_mode = QCheckBox("Enable Auto Cost Mode (Recommended for maximum speed and lowest API costs)", auto_cost_card)
        self.cb_auto_cost_mode.setChecked(True)
        self.cb_auto_cost_mode.toggled.connect(self._on_auto_cost_toggled)
        ac_layout.addWidget(self.cb_auto_cost_mode)

        layout.addWidget(auto_cost_card)
        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _update_cost_prediction(self, *args):
        """No-op stub (interactive voice cost predictor and pricing matrix cards removed)."""
        pass

    def _on_auto_cost_toggled(self, checked: bool):
        if hasattr(self, 'auto_cost_badge') and self.auto_cost_badge:
            is_light = (self.theme_mode == "light")
            if checked:
                self.auto_cost_badge.setText("🟢 Auto Cost Optimization: ACTIVE")
                if is_light:
                    self.auto_cost_badge.setStyleSheet("color: #065F46; font-weight: bold; font-size: 11px; background: #D1FAE5; border: 1px solid #10B981; border-radius: 4px; padding: 3px 8px;")
                else:
                    self.auto_cost_badge.setStyleSheet("color: #10B981; font-weight: bold; font-size: 11px; background: #064E3B; border-radius: 4px; padding: 3px 8px; border: none;")
            else:
                self.auto_cost_badge.setText("⚪ Auto Cost Optimization: OFF")
                if is_light:
                    self.auto_cost_badge.setStyleSheet("color: #64748B; font-weight: 500; font-size: 11px; background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 4px; padding: 3px 8px;")
                else:
                    self.auto_cost_badge.setStyleSheet("color: #94A3B8; font-weight: 500; font-size: 11px; background: #1E293B; border-radius: 4px; padding: 3px 8px; border: none;")
        self.config.set("auto_cost_mode", checked)

    def _refresh_cost_stats(self):
        """Calculates and refreshes the live Cost & Productivity metrics across Today, This Week, and All-Time."""
        if not hasattr(self, 'today_labels') or not self.today_labels:
            return
        try:
            history = self.config.get_history()
            stats = CostAwarenessTracker.get_aggregated_stats(history, current_api_key=self.config.get_api_key())

            def _update_card_labels(labels: Dict[str, QLabel], data: Dict[str, Any]):
                if "milestone_scope" in labels:
                    m_title = data.get("milestone_title", "Voice Initiate")
                    short_title = m_title.split("(")[0].strip()
                    labels["milestone_scope"].setText(short_title)
                if "time_saved_hero" in labels:
                    labels["time_saved_hero"].setText(f"⚡ +{data['time_saved_str']} Saved")
                if "speedup_badge" in labels:
                    labels["speedup_badge"].setText(f"🚀 {data['speedup_multiplier']} Faster")
                if "time_comparison" in labels:
                    labels["time_comparison"].setText(f"⏱️ {data['speaking_time_str']} speaking vs ~{data['typing_time_str']} typing")
                if "words" in labels:
                    labels["words"].setText(f"{data['total_words']:,} words")
                if "dictations" in labels:
                    labels["dictations"].setText(f"{data['dictations']} dictation{'s' if data['dictations'] != 1 else ''}")
                if "transforms" in labels:
                    labels["transforms"].setText(f"{data['transformations']} transform{'s' if data['transformations'] != 1 else ''}")
                if "tokens_used" in labels:
                    labels["tokens_used"].setText(data.get("tokens_used_str", "0 tokens"))
                if "tokens_left" in labels:
                    labels["tokens_left"].setText(data.get("tokens_left_str", "1,000,000 (100% Left)"))
                if "cost" in labels:
                    labels["cost"].setText(data["cost_formatted"])

            _update_card_labels(self.today_labels, stats["today"])
            _update_card_labels(self.week_labels, stats["this_week"])
            _update_card_labels(self.all_labels, stats["all_time"])

            # Update Gamified Milestones Hero Card (Clean & Clutter-Free)
            milestone: MilestoneInfo = stats["milestone"]
            self.lbl_milestone_badge.setText(milestone.rank_title)
            self.lbl_milestone_desc.setText(
                f"🎉 You have dictated {milestone.current_words:,} total words so far! {milestone.description}"
            )
            self.milestone_progress_bar.setValue(int(milestone.progress_pct))
            next_short = milestone.next_milestone_title.split('(')[0].strip()
            self.milestone_progress_bar.setFormat(
                f"{milestone.current_words:,} / {milestone.next_milestone_words:,} words ({milestone.progress_pct:.1f}% to {next_short})"
            )
        except Exception as e:
            logger.error(f"Error refreshing cost statistics: {e}", exc_info=True)

    # --- Multilingual Recognition & Language Selection (200+ Languages) ---
    def _populate_languages_table(self):
        if not hasattr(self, 'lang_table') or not self.lang_table:
            return

        from ..languages import get_all_languages, REGION_ALL
        all_langs = get_all_languages()
        selected_langs = self.config.get_selected_languages() if hasattr(self.config, 'get_selected_languages') else self.config.get("selected_languages", ["English"])
        if not selected_langs:
            selected_langs = ["English"]
        selected_set = {s.strip().lower() for s in selected_langs}

        self.lang_table.blockSignals(True)
        if self.lang_table.rowCount() == len(all_langs):
            for row in range(len(all_langs)):
                chk = self.lang_table.item(row, 0)
                if chk:
                    lang_name = str(chk.data(Qt.ItemDataRole.UserRole) or "")
                    is_checked = (
                        lang_name.lower() in selected_set
                        or "all" in selected_set
                    )
                    chk.setCheckState(Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked)
            self.lang_table.blockSignals(False)
            return

        self.lang_table.setRowCount(len(all_langs))

        for row, lang in enumerate(all_langs):
            is_checked = (
                lang.name.lower() in selected_set
                or lang.code.lower() in selected_set
                or "all" in selected_set
            )

            # Col 0: Checkbox + Flag
            chk_item = QTableWidgetItem(f"{lang.flag} ")
            chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk_item.setCheckState(Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked)
            chk_item.setData(Qt.ItemDataRole.UserRole, lang.name)
            chk_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lang_table.setItem(row, 0, chk_item)

            # Col 1: Language Name (English)
            name_item = QTableWidgetItem(lang.name)
            name_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            name_item.setData(Qt.ItemDataRole.UserRole, lang.name)
            name_font = QFont()
            name_font.setBold(True)
            name_item.setFont(name_font)
            name_item.setForeground(QColor("#FFFFFF"))
            self.lang_table.setItem(row, 1, name_item)

            # Col 2: Native Script
            native_item = QTableWidgetItem(lang.native_name)
            native_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            native_item.setForeground(QColor("#38BDF8"))
            self.lang_table.setItem(row, 2, native_item)

            # Col 3: Region & Code Badge
            region_str = f"[{lang.code}] • {lang.region}"
            reg_item = QTableWidgetItem(region_str)
            reg_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            reg_item.setForeground(QColor("#94A3B8"))
            reg_item.setData(Qt.ItemDataRole.UserRole, lang.region)
            self.lang_table.setItem(row, 3, reg_item)

        self.lang_table.blockSignals(False)
        self._update_lang_status_badge()

    def _on_lang_cell_clicked(self, row: int, col: int):
        chk_item = self.lang_table.item(row, 0)
        if not chk_item:
            return
        curr_state = chk_item.checkState()
        new_state = Qt.CheckState.Unchecked if curr_state == Qt.CheckState.Checked else Qt.CheckState.Checked
        chk_item.setCheckState(new_state)
        self._on_lang_checkbox_toggled()

    def _on_lang_checkbox_toggled(self):
        checked_langs = []
        for r in range(self.lang_table.rowCount()):
            item = self.lang_table.item(r, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                name = item.data(Qt.ItemDataRole.UserRole)
                if name:
                    checked_langs.append(name)

        if not checked_langs:
            # 0 languages selected = default to English only
            self.config.set_selected_languages(["English"])
        else:
            self.config.set_selected_languages(checked_langs)

        self._update_lang_status_badge(checked_langs)

    def _update_lang_status_badge(self, checked_langs: Optional[List[str]] = None):
        if not hasattr(self, 'lang_status_badge') or not self.lang_status_badge:
            return
        if checked_langs is None:
            checked_langs = []
            for r in range(self.lang_table.rowCount()):
                item = self.lang_table.item(r, 0)
                if item and item.checkState() == Qt.CheckState.Checked:
                    name = item.data(Qt.ItemDataRole.UserRole)
                    if name:
                        checked_langs.append(name)

        total_rows = self.lang_table.rowCount()
        count = len(checked_langs)

        is_light = (self.theme_mode == "light")
        if count == 0:
            self.lang_status_badge.setText("🎯 Active: English Only (Default)")
            if is_light:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #0284C7; background-color: #EFF6FF; padding: 6px 12px; border-radius: 6px; border: 1.5px solid #38BDF8;")
            else:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #38BDF8; background-color: #1E293B; padding: 6px 12px; border-radius: 6px; border: 1px solid #334155;")
        elif count == total_rows or "All" in checked_langs:
            self.lang_status_badge.setText(f"🌐 Active: Universal Multilingual (All {total_rows} Languages)")
            if is_light:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #065F46; background-color: #D1FAE5; padding: 6px 12px; border-radius: 6px; border: 1.5px solid #10B981;")
            else:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #10B981; background-color: #064E3B; padding: 6px 12px; border-radius: 6px; border: 1px solid #059669;")
        elif count == 1 and checked_langs[0].lower() == "english":
            self.lang_status_badge.setText("🎯 Active: English Only (Default)")
            if is_light:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #0284C7; background-color: #EFF6FF; padding: 6px 12px; border-radius: 6px; border: 1.5px solid #38BDF8;")
            else:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #38BDF8; background-color: #1E293B; padding: 6px 12px; border-radius: 6px; border: 1px solid #334155;")
        elif count <= 4:
            names_str = ", ".join(checked_langs)
            self.lang_status_badge.setText(f"🎯 Active: {count} Selected ({names_str})")
            if is_light:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #92400E; background-color: #FEF3C7; padding: 6px 12px; border-radius: 6px; border: 1.5px solid #F59E0B;")
            else:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #F59E0B; background-color: #78350F; padding: 6px 12px; border-radius: 6px; border: 1px solid #D97706;")
        else:
            sample_str = ", ".join(checked_langs[:3]) + f" +{count - 3} more"
            self.lang_status_badge.setText(f"🎯 Active: {count} Selected ({sample_str})")
            if is_light:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #92400E; background-color: #FEF3C7; padding: 6px 12px; border-radius: 6px; border: 1.5px solid #F59E0B;")
            else:
                self.lang_status_badge.setStyleSheet("font-size: 12px; font-weight: 700; color: #F59E0B; background-color: #78350F; padding: 6px 12px; border-radius: 6px; border: 1px solid #D97706;")

    def _filter_languages_table(self):
        if not hasattr(self, 'lang_table') or not self.lang_table:
            return

        query = self.lang_search.text().strip() if hasattr(self, 'lang_search') else ""
        active_region = getattr(self, '_active_lang_region', REGION_ALL)

        # 1. Compute Fuzzy & Typo Matches across 200+ languages
        matched_items, suggestions = fuzzy_search_languages(query, active_region)
        matched_names_set = {item.name.lower() for item in matched_items}
        matched_natives_set = {item.native_name.lower() for item in matched_items}

        # 2. Render Smart Interactive Suggestion Chips
        if hasattr(self, 'lang_suggestion_widget') and hasattr(self, 'lang_suggestion_layout'):
            while self.lang_suggestion_layout.count():
                child = self.lang_suggestion_layout.takeAt(0)
                if child.widget():
                    child.widget().deleteLater()

            if query and suggestions:
                lbl = QLabel("💡 Did you mean / Suggested:")
                lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #38BDF8; margin-right: 4px;")
                self.lang_suggestion_layout.addWidget(lbl)

                for s_name in suggestions[:4]:
                    s_obj = get_language_by_name(s_name)
                    s_flag = s_obj.flag if s_obj else "🌐"
                    btn = QPushButton(f"{s_flag} {s_name}")
                    btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn.setToolTip(f"Click to search and select {s_name}")
                    btn.setStyleSheet("""
                        QPushButton {
                            font-size: 11px;
                            font-weight: 600;
                            padding: 3px 8px;
                            border-radius: 4px;
                            background-color: #0F172A;
                            color: #F8FAFC;
                            border: 1px solid #0284C7;
                        }
                        QPushButton:hover {
                            background-color: #0369A1;
                            border: 1px solid #38BDF8;
                            color: #FFFFFF;
                        }
                    """)
                    btn.clicked.connect(lambda checked, n=s_name: self._apply_language_suggestion(n))
                    self.lang_suggestion_layout.addWidget(btn)

                self.lang_suggestion_layout.addStretch()
                self.lang_suggestion_widget.setVisible(True)
            else:
                self.lang_suggestion_widget.setVisible(False)

        # 3. Filter Table Rows
        q_lower = query.lower()
        self.lang_table.setUpdatesEnabled(False)
        for row in range(self.lang_table.rowCount()):
            chk_item = self.lang_table.item(row, 0)
            name_item = self.lang_table.item(row, 1)
            native_item = self.lang_table.item(row, 2)
            reg_item = self.lang_table.item(row, 3)

            is_checked = (chk_item and chk_item.checkState() == Qt.CheckState.Checked)
            name_text = name_item.text().lower() if name_item else ""
            native_text = native_item.text().lower() if native_item else ""
            reg_badge = reg_item.text().lower() if reg_item else ""
            region_name = reg_item.data(Qt.ItemDataRole.UserRole) if reg_item else ""

            if active_region == "Selected Only":
                if not is_checked:
                    self.lang_table.setRowHidden(row, True)
                    continue
            elif active_region != REGION_ALL and region_name != active_region:
                self.lang_table.setRowHidden(row, True)
                continue

            if not query:
                self.lang_table.setRowHidden(row, False)
                continue

            matches = (
                name_text in matched_names_set
                or native_text in matched_natives_set
                or q_lower in name_text
                or q_lower in native_text
                or q_lower in reg_badge
                or (region_name and q_lower in str(region_name).lower())
            )
            self.lang_table.setRowHidden(row, not matches)

        self.lang_table.setUpdatesEnabled(True)

    def _apply_language_suggestion(self, lang_name: str):
        """Applies a suggested language: updates search box, focuses row, and checks selection."""
        if hasattr(self, 'lang_search'):
            self.lang_search.blockSignals(True)
            self.lang_search.setText(lang_name)
            self.lang_search.blockSignals(False)

        if hasattr(self, 'lang_suggestion_widget'):
            self.lang_suggestion_widget.setVisible(False)

        self._filter_languages_table()

        # Scroll to item in table, highlight, and check it
        for r in range(self.lang_table.rowCount()):
            item = self.lang_table.item(r, 1)
            if item and item.text().lower() == lang_name.lower():
                self.lang_table.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
                self.lang_table.selectRow(r)
                chk_item = self.lang_table.item(r, 0)
                if chk_item and chk_item.checkState() != Qt.CheckState.Checked:
                    chk_item.setCheckState(Qt.CheckState.Checked)
                    self._on_lang_checkbox_toggled()
                break

    def _on_lang_region_clicked(self, r_name: str):
        self._active_lang_region = r_name
        for name, btn in getattr(self, 'lang_region_buttons', {}).items():
            btn.blockSignals(True)
            btn.setChecked(name == r_name)
            btn.blockSignals(False)
        self._filter_languages_table()

    def _select_english_only(self):
        self.lang_table.blockSignals(True)
        for r in range(self.lang_table.rowCount()):
            chk = self.lang_table.item(r, 0)
            name_item = self.lang_table.item(r, 1)
            if chk and name_item:
                is_en = (name_item.text().strip().lower() == "english")
                chk.setCheckState(Qt.CheckState.Checked if is_en else Qt.CheckState.Unchecked)
        self.lang_table.blockSignals(False)
        self.config.set_selected_languages(["English"])
        self._update_lang_status_badge(["English"])
        self._filter_languages_table()

    def _select_all_languages(self):
        self.lang_table.blockSignals(True)
        all_names = []
        for r in range(self.lang_table.rowCount()):
            chk = self.lang_table.item(r, 0)
            name_item = self.lang_table.item(r, 1)
            if chk and name_item:
                chk.setCheckState(Qt.CheckState.Checked)
                all_names.append(name_item.text())
        self.lang_table.blockSignals(False)
        self.config.set_selected_languages(all_names)
        self._update_lang_status_badge(all_names)
        self._filter_languages_table()

    def _clear_all_languages(self):
        self.lang_table.blockSignals(True)
        for r in range(self.lang_table.rowCount()):
            chk = self.lang_table.item(r, 0)
            if chk:
                chk.setCheckState(Qt.CheckState.Unchecked)
        self.lang_table.blockSignals(False)
        self.config.set_selected_languages(["English"])
        self._update_lang_status_badge([])
        self._filter_languages_table()

    def _populate_mics(self):
        curr_data = self.mic_combo.currentData() if hasattr(self, 'mic_combo') and self.mic_combo.count() > 0 else None
        self.mic_combo.clear()
        self.mic_combo.addItem("Default System Microphone", None)
        devices = AudioRecorder.get_input_devices()
        selected_idx = 0
        for i, dev in enumerate(devices):
            self.mic_combo.addItem(f"{dev['name']} (ID: {dev['index']})", dev['index'])
            if curr_data is not None and dev['index'] == curr_data:
                selected_idx = i + 1
        self.mic_combo.setCurrentIndex(selected_idx)

    def _load_values(self):
        # API Key
        current_k = self.config.get_api_key()
        self.api_key_input.setText(current_k)
        if not current_k:
            self.api_status_label.setText("⚠️ Gemini API key not configured. Click '📋 Paste & Test' or paste your key above.")
            self.api_status_label.setStyleSheet("color: #F59E0B; border: none;")
        else:
            self.api_status_label.setText("🔑 Key loaded. Click '⚡ Test & Save' or press Enter to verify connection anytime.")
            self.api_status_label.setStyleSheet("color: #94A3B8; border: none;")

        # Groq API Key
        if hasattr(self, 'groq_key_input'):
            groq_k = self.config.get("groq_api_key", "") or os.environ.get("GROQ_API_KEY", "")
            self.groq_key_input.setText(groq_k)
            if groq_k:
                self.groq_status_label.setText("⚡ Groq API key loaded. Ultra-low latency LPU ready.")
                self.groq_status_label.setStyleSheet("color: #10B981; border: none;")
            else:
                self.groq_status_label.setText("⚠️ Groq API key not configured. Click '📋 Paste & Test' or paste your key above.")
                self.groq_status_label.setStyleSheet("color: #F59E0B; border: none;")

        # Model Selection (4 Production Models)
        model_name = self.config.get("model_name", "gemini-2.5-flash")
        if not model_name or model_name == "auto":
            model_name = "gemini-2.5-flash"
        found = False
        for i in range(self.model_combo.count()):
            m_data = self.model_combo.itemData(i)
            m_text = self.model_combo.itemText(i)
            if (m_data and m_data == model_name) or m_text.startswith(model_name):
                self.model_combo.setCurrentIndex(i)
                found = True
                break
        if not found:
            self.model_combo.setCurrentIndex(0)

        if hasattr(self, 'whisper_model_combo'):
            wm = self.config.get("whisper_model", "small.en")
            if "tiny" in wm:
                self.whisper_model_combo.setCurrentIndex(2)
            elif "base" in wm:
                self.whisper_model_combo.setCurrentIndex(1)
            else:
                self.whisper_model_combo.setCurrentIndex(0)

        if hasattr(self, 'router_model_combo'):
            self.router_model_combo.blockSignals(True)
            self.router_model_combo.setCurrentIndex(self.model_combo.currentIndex())
            self.router_model_combo.blockSignals(False)
        active_code = self.model_combo.itemData(self.model_combo.currentIndex()) or "gemini-2.5-flash"
        self._update_active_model_status_display(active_code)

        # Modes
        mode = self.config.get("hotkey_mode", "toggle")
        if mode == "push_to_talk":
            self.radio_ptt.setChecked(True)
        else:
            self.radio_toggle.setChecked(True)

        hotkey_disp = self.config.get("hotkey_display", "Ctrl + Win")
        hotkey_inter = self.config.get("hotkey", "<ctrl>+<cmd>")
        self.hotkey_btn.set_hotkey(hotkey_disp, hotkey_inter)

        prompt_disp = self.config.get("prompt_hotkey_display", "Alt + P")
        prompt_inter = self.config.get("prompt_hotkey", "<alt>+p")
        self.prompt_hotkey_btn.set_hotkey(prompt_disp, prompt_inter)

        trans_disp = self.config.get("transform_hotkey_display", "Alt + T")
        trans_inter = self.config.get("transform_hotkey", "<alt>+t")
        self.transform_hotkey_btn.set_hotkey(trans_disp, trans_inter)

        recover_disp = self.config.get("recover_hotkey_display", "Shift + Alt + Z")
        recover_inter = self.config.get("recover_hotkey", "<shift>+<alt>+z")
        if hasattr(self, "recover_hotkey_btn"):
            self.recover_hotkey_btn.set_hotkey(recover_disp, recover_inter)

        # Profiles
        active_prof = self.config.get("active_profile", "coding")
        idx = self.profile_combo.findData(active_prof)
        if idx >= 0:
            self.profile_combo.setCurrentIndex(idx)
        self._on_profile_combo_changed()

        # Security & Retention (enforced automatically in background)
        sec_cfg = self.config.get("security", {})
        if hasattr(self, 'cb_log_redaction') and self.cb_log_redaction:
            self.cb_log_redaction.setChecked(sec_cfg.get("log_redaction", True))
        if hasattr(self, 'retention_combo') and self.retention_combo:
            ret_days = sec_cfg.get("history_retention_days", 30)
            ret_idx = self.retention_combo.findData(ret_days)
            if ret_idx >= 0:
                self.retention_combo.setCurrentIndex(ret_idx)

        self.cb_auto_paste.setChecked(self.config.get("auto_paste", True))
        self.cb_sounds.setChecked(self.config.get("play_sounds", True))
        self.cb_auto_prompt.setChecked(self.config.get("auto_prompt_conversion", False))
        self.cb_start_with_windows.setChecked(self.config.get("start_with_windows", True))

        # Preset Mode
        preset = self.config.get("mode_preset", "clean_dictation")

        vocab = self.config.get("custom_vocabulary", [])
        self.vocab_input.setText(", ".join(vocab))

        # Audio Device & DSP / Offline Options
        dev_idx = self.config.get("input_device_index")
        if dev_idx is not None:
            for i in range(self.mic_combo.count()):
                if self.mic_combo.itemData(i) == dev_idx:
                    self.mic_combo.setCurrentIndex(i)
                    break

        if hasattr(self, 'cb_dsp_fan_filter') and self.cb_dsp_fan_filter:
            self.cb_dsp_fan_filter.setChecked(self.config.get("dsp_fan_filter_enabled", True))
        if hasattr(self, 'cb_dsp_noise_gate') and self.cb_dsp_noise_gate:
            self.cb_dsp_noise_gate.setChecked(self.config.get("dsp_noise_gate_enabled", False))
        if hasattr(self, 'cb_offline_fallback') and self.cb_offline_fallback:
            self.cb_offline_fallback.setChecked(self.config.get("offline_fallback_enabled", True))
        if hasattr(self, 'cb_whisper_mode') and self.cb_whisper_mode:
            self.cb_whisper_mode.setChecked(bool(self.config.get("whisper_mode", False)))
        if hasattr(self, 'cb_vision_guided') and self.cb_vision_guided:
            self.cb_vision_guided.setChecked(bool(self.config.get("vision_guided_enabled", False)))
        if hasattr(self, 'cb_caret_context') and self.cb_caret_context:
            self.cb_caret_context.setChecked(bool(self.config.get("caret_context_enabled", True)))
        if hasattr(self, 'cb_auto_learner') and self.cb_auto_learner:
            self.cb_auto_learner.setChecked(bool(self.config.get("auto_learn_enabled", True)))
        if hasattr(self, 'cleanup_level_combo') and self.cleanup_level_combo:
            c_lvl = str(self.config.get("cleanup_level", "light")).lower()
            idx = self.cleanup_level_combo.findData(c_lvl)
            if idx >= 0:
                self.cleanup_level_combo.setCurrentIndex(idx)
        if hasattr(self, 'writing_style_combo') and self.writing_style_combo:
            w_style = str(self.config.get("writing_style", "auto")).lower()
            idx = self.writing_style_combo.findData(w_style)
            if idx >= 0:
                self.writing_style_combo.setCurrentIndex(idx)

        self._populate_languages_table()

        # Auto Cost Mode
        if hasattr(self, 'cb_auto_cost_mode') and self.cb_auto_cost_mode:
            auto_cost = self.config.get("auto_cost_mode", True)
            self.cb_auto_cost_mode.setChecked(auto_cost)
            self._on_auto_cost_toggled(auto_cost)

        self._refresh_saved_prompts()
        self._refresh_dictionary()
        self._refresh_snippets()
        self._refresh_vocab_table()
        self._on_vocab_test_changed(self.vocab_test_input.text())
        self._refresh_history()
        self._refresh_cost_stats()

    # --- Custom Prompts Library Management ---
    def _refresh_saved_prompts(self, select_id: Optional[str] = None):
        if not hasattr(self, 'saved_prompts_combo'):
            return
        self.saved_prompts_combo.blockSignals(True)
        self.saved_prompts_combo.clear()
        prompts = self.config.get_saved_prompts()
        target_idx = 0
        for idx, p in enumerate(prompts):
            p_id = p.get("id", "")
            title = p.get("title", "Custom Prompt")
            is_act = p.get("is_active", False)
            disp = f"{'📌 ' if is_act else ''}{title}{' (Active)' if is_act else ''}"
            self.saved_prompts_combo.addItem(disp, p_id)
            if select_id and p_id == select_id:
                target_idx = idx
            elif not select_id and is_act:
                target_idx = idx

        if self.saved_prompts_combo.count() > 0:
            self.saved_prompts_combo.setCurrentIndex(target_idx)
        self.saved_prompts_combo.blockSignals(False)
        self._on_saved_prompt_selected()

    def _on_saved_prompt_selected(self, index: int = -1):
        if not hasattr(self, 'saved_prompts_combo'):
            return
        p_id = self.saved_prompts_combo.currentData()
        if not p_id:
            return
        self._editing_prompt_id = p_id
        prompts = self.config.get_saved_prompts()
        matched = next((p for p in prompts if p.get("id") == p_id), None)
        if matched:
            self.prompt_title_input.setText(matched.get("title", ""))
            self.custom_prompt_edit.setPlainText(matched.get("prompt", ""))
            self._original_editing_title = matched.get("title", "")

            # Map prompt id to preset mode
            id_to_preset = {
                "clean_dictation_custom": "clean_dictation",
                "smart_polish_custom": "smart_polish",
                "code_dev_custom": "code_assistant"
            }
            matched_preset = id_to_preset.get(p_id, "clean_dictation")
            
            is_active = matched.get("is_active", False)
            if is_active:
                self.active_prompt_badge.setText(f"Active: {matched.get('title')}")
                self.active_prompt_badge.setStyleSheet("color: #10B981; font-weight: bold; font-size: 11px; background: #064E3B; border-radius: 4px; padding: 3px 8px; border: none;")
                self.btn_apply_prompt.setEnabled(False)
                self.btn_apply_prompt.setText("✓ Currently Active")
            else:
                self.active_prompt_badge.setText("Status: Inactive")
                self.active_prompt_badge.setStyleSheet("color: #94A3B8; font-weight: bold; font-size: 11px; background: #334155; border-radius: 4px; padding: 3px 8px; border: none;")
                self.btn_apply_prompt.setEnabled(True)
                self.btn_apply_prompt.setText("⚡ Set as Active Prompt")
            self.btn_delete_prompt.setEnabled(len(prompts) > 1)

    def _on_new_saved_prompt(self):
        self._editing_prompt_id = None
        self._original_editing_title = ""
        self.saved_prompts_combo.blockSignals(True)
        self.saved_prompts_combo.setCurrentIndex(-1)
        self.saved_prompts_combo.blockSignals(False)
        self.prompt_title_input.clear()
        self.prompt_title_input.setPlaceholderText("Enter a memorable prompt title...")
        self.custom_prompt_edit.clear()
        self.prompt_title_input.setFocus()
        self.active_prompt_badge.setText("Status: Drafting New Prompt")
        self.active_prompt_badge.setStyleSheet("color: #F59E0B; font-weight: bold; font-size: 11px; background: #78350F; border-radius: 4px; padding: 3px 8px; border: none;")
        self.btn_apply_prompt.setEnabled(False)
        self.btn_apply_prompt.setText("⚡ Set as Active Prompt")
        self.prompt_status_label.setText("💡 Enter a title and system prompt instructions, then click 'Save / Update Prompt'.")
        self.prompt_status_label.setStyleSheet("color: #38BDF8; font-size: 12px; font-weight: 600; border: none;")

    def _on_save_custom_prompt(self):
        title = self.prompt_title_input.text().strip()
        prompt_text = self.custom_prompt_edit.toPlainText().strip()
        if not title:
            QMessageBox.warning(self, "Missing Title", "Please give your custom prompt a title.")
            return
        if not prompt_text:
            QMessageBox.warning(self, "Missing Instructions", "Please enter the system prompt instructions.")
            return

        target_id = getattr(self, '_editing_prompt_id', None)
        saved_id = self.config.save_custom_prompt(title, prompt_text, prompt_id=target_id, set_active=True)
        self._editing_prompt_id = saved_id
        self._original_editing_title = title
        self._refresh_saved_prompts(select_id=saved_id)
        self.prompt_status_label.setText(f"✓ Saved '{title}' successfully and set as active!")
        self.prompt_status_label.setStyleSheet("color: #10B981; font-weight: bold; font-size: 12px; border: none;")
        self.settings_applied.emit()
        QTimer.singleShot(3000, lambda: self.prompt_status_label.setText(""))

    def _on_delete_saved_prompt(self):
        curr_id = self.saved_prompts_combo.currentData()
        if not curr_id:
            return
        title = self.prompt_title_input.text().strip()
        res = QMessageBox.question(
            self,
            "Delete Prompt",
            f"Are you sure you want to delete '{title}' from your saved prompts library?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if res == QMessageBox.StandardButton.Yes:
            self.config.delete_saved_prompt(curr_id)
            self._refresh_saved_prompts()
            self.prompt_status_label.setText(f"🗑️ Deleted '{title}'.")
            self.prompt_status_label.setStyleSheet("color: #EF4444; font-size: 12px; font-weight: 600; border: none;")
            self.settings_applied.emit()
            QTimer.singleShot(3000, lambda: self.prompt_status_label.setText(""))

    def _on_activate_saved_prompt(self):
        curr_id = self.saved_prompts_combo.currentData()
        if not curr_id:
            return
        title = self.prompt_title_input.text().strip()
        self.config.set_active_saved_prompt(curr_id)
        self._refresh_saved_prompts(select_id=curr_id)
        self.prompt_status_label.setText(f"✓ '{title}' is now your active dictation system prompt!")
        self.prompt_status_label.setStyleSheet("color: #10B981; font-weight: bold; font-size: 12px; border: none;")
        self.settings_applied.emit()

    def _update_showcase_preview_display(self, idx: int = 0):
        if idx < 0 or idx >= len(COMBINATION_SHOWCASE_DATA):
            idx = 0
        item = COMBINATION_SHOWCASE_DATA[idx]
        if hasattr(self, "showcase_profile_badge"):
            self.showcase_profile_badge.setText(f"⚡ Profile: {item['profile_name']}")
        if hasattr(self, "showcase_prompt_badge"):
            self.showcase_prompt_badge.setText(f"📚 Style: {item['prompt_name']}")
        if hasattr(self, "showcase_model_badge"):
            self.showcase_model_badge.setText(f"🤖 Model: {item['model_id']}")
        if hasattr(self, "showcase_purpose_label"):
            self.showcase_purpose_label.setText(f"🎯 Recommended For: {item['purpose']}")
        if hasattr(self, "showcase_output_edit"):
            self.showcase_output_edit.setPlainText(item["formatted_output"])

    def _on_showcase_combo_changed(self, index: int = 0):
        if not hasattr(self, "showcase_combo") or not self.showcase_combo:
            return
        idx = self.showcase_combo.currentIndex()
        if idx < 0 or idx >= len(COMBINATION_SHOWCASE_DATA):
            idx = 0
        item = COMBINATION_SHOWCASE_DATA[idx]

        # 1. Update showcase preview badges and sample output
        self._update_showcase_preview_display(idx)

        # 2. Automatically select Profile in Profiles tab
        prof_id = item["profile_id"]
        if hasattr(self, "profile_combo") and self.profile_combo:
            c_idx = self.profile_combo.findData(prof_id)
            if c_idx >= 0 and self.profile_combo.currentIndex() != c_idx:
                self.profile_combo.blockSignals(True)
                self.profile_combo.setCurrentIndex(c_idx)
                self.profile_combo.blockSignals(False)
                self._on_profile_combo_changed()

        # 3. Automatically select Prompt / Dictation Style in AI Dictation tab
        prompt_id = item["prompt_id"]
        if hasattr(self, "saved_prompts_combo") and self.saved_prompts_combo:
            p_idx = self.saved_prompts_combo.findData(prompt_id)
            if p_idx >= 0 and self.saved_prompts_combo.currentIndex() != p_idx:
                self.saved_prompts_combo.blockSignals(True)
                self.saved_prompts_combo.setCurrentIndex(p_idx)
                self.saved_prompts_combo.blockSignals(False)
                self._on_saved_prompt_selected()

        # 4. Automatically select Model if specified
        model_id = item.get("model_id")
        if model_id and hasattr(self, "model_combo") and self.model_combo:
            m_idx = self.model_combo.findData(model_id)
            if m_idx >= 0 and self.model_combo.currentIndex() != m_idx:
                self.model_combo.blockSignals(True)
                self.model_combo.setCurrentIndex(m_idx)
                self.model_combo.blockSignals(False)

        if hasattr(self, "showcase_status_label"):
            combo_letter = item["title"].split(":")[0].strip()
            self.showcase_status_label.setText(f"✓ Automatically selected {combo_letter}! Click 'Save & Apply Changes' or 'Apply This Combination Now'.")
            self.showcase_status_label.setStyleSheet("color: #38BDF8; font-size: 12px; font-weight: 600; border: none;")

    def _on_apply_showcase_combination(self):
        if not hasattr(self, "showcase_combo") or not self.showcase_combo:
            return
        idx = self.showcase_combo.currentIndex()
        if idx < 0 or idx >= len(COMBINATION_SHOWCASE_DATA):
            return
        item = COMBINATION_SHOWCASE_DATA[idx]

        # 1. Update and activate Profile
        prof_id = item["profile_id"]
        self.config.set("active_profile", prof_id)
        if hasattr(self, "profile_combo") and self.profile_combo:
            c_idx = self.profile_combo.findData(prof_id)
            if c_idx >= 0:
                self.profile_combo.blockSignals(True)
                self.profile_combo.setCurrentIndex(c_idx)
                self.profile_combo.blockSignals(False)
                self._on_profile_combo_changed()

        # 2. Update and activate Prompt / Dictation Style
        prompt_id = item["prompt_id"]
        if prompt_id != "prompt_enhancer":
            self.config.set_active_saved_prompt(prompt_id)
        id_to_preset = {
            "clean_dictation_custom": "clean_dictation",
            "smart_polish_custom": "smart_polish",
            "code_dev_custom": "code_assistant",
            "prompt_enhancer": "clean_dictation"
        }
        if prompt_id in id_to_preset:
            self.config.set("mode_preset", id_to_preset[prompt_id])

        if hasattr(self, "saved_prompts_combo") and self.saved_prompts_combo:
            p_idx = self.saved_prompts_combo.findData(prompt_id)
            if p_idx >= 0:
                self.saved_prompts_combo.blockSignals(True)
                self.saved_prompts_combo.setCurrentIndex(p_idx)
                self.saved_prompts_combo.blockSignals(False)
                self._on_saved_prompt_selected()

        # 3. Update Model if specified
        model_id = item.get("model_id")
        if model_id and model_id != "auto":
            self.config.set("model_name", model_id)
            if hasattr(self, "model_combo") and self.model_combo:
                m_idx = self.model_combo.findData(model_id)
                if m_idx >= 0:
                    self.model_combo.setCurrentIndex(m_idx)
            if hasattr(self, "router_model_combo") and self.router_model_combo:
                rm_idx = self.router_model_combo.findData(model_id)
                if rm_idx >= 0:
                    self.router_model_combo.setCurrentIndex(rm_idx)

        # 4. Perform full settings save and live broadcast
        self._save_settings()

        if hasattr(self, "showcase_status_label"):
            self.showcase_status_label.setText(f"✓ Applied! Active Profile set to '{item['profile_name']}' & Style set to '{item['prompt_name']}'.")
            self.showcase_status_label.setStyleSheet("color: #10B981; font-weight: bold; font-size: 12px; border: none;")
            QTimer.singleShot(4000, lambda: self.showcase_status_label.setText("") if hasattr(self, "showcase_status_label") else None)

    def _update_active_model_status_display(self, model_code: str):
        """Updates active model badge and status indicators dynamically to reflect current engine execution."""
        display_names = {
            "offline-whisper": "Offline Whisper AI (Faster-Whisper INT8 CPU — Default)",
            "groq-whisper-turbo": "Groq Whisper Large V3 Turbo (< 0.25s LPU — Ultra-Fast)",
            "gemini-2.5-flash": "Gemini 2.5 Flash (Flagship Speech & AI Grammar Polish)",
            "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (Lowest Latency Cloud Speech)",
            "ollama-qwen2.5": "Ollama Qwen 2.5 3B (100% Local GPU Offline Brain)"
        }
        name = display_names.get(model_code, model_code)
        if hasattr(self, "router_active_badge") and self.router_active_badge:
            self.router_active_badge.setText(f"🟢 Active AI Model: {name}")

    def _on_general_model_combo_changed(self, index: int):
        if hasattr(self, 'router_model_combo') and self.router_model_combo.currentIndex() != index:
            self.router_model_combo.blockSignals(True)
            self.router_model_combo.setCurrentIndex(index)
            self.router_model_combo.blockSignals(False)
        model_code = self.model_combo.itemData(index) or (self.model_combo.itemText(index).split()[0] if self.model_combo.itemText(index) else "auto")
        if model_code == "auto":
            self.config.set("model_mode", "auto")
            self.config.set("model_name", "gemini-3.5-flash-lite")
        else:
            self.config.set("model_mode", model_code)
            self.config.set("model_name", model_code)
        if hasattr(self, 'gemini') and self.gemini:
            self.gemini.set_model(model_code)
        self._update_active_model_status_display(model_code)

    def _on_router_model_combo_changed(self, index: int):
        if hasattr(self, 'model_combo') and self.model_combo.currentIndex() != index:
            self.model_combo.blockSignals(True)
            self.model_combo.setCurrentIndex(index)
            self.model_combo.blockSignals(False)
        model_code = self.router_model_combo.itemData(index) or (self.router_model_combo.itemText(index).split()[0] if self.router_model_combo.itemText(index) else "auto")
        if model_code == "auto":
            self.config.set("model_mode", "auto")
            self.config.set("model_name", "gemini-3.5-flash-lite")
        else:
            self.config.set("model_mode", model_code)
            self.config.set("model_name", model_code)
        if hasattr(self, 'gemini') and self.gemini:
            self.gemini.set_model(model_code)
        self._update_active_model_status_display(model_code)

    def notify_history_changed(self):
        """Called live by main coordinator when new transcription or prompt finishes."""
        self._refresh_history()
        self._refresh_cost_stats()

    def notify_dictionary_changed(self):
        """Called live on the Qt UI thread when AutoLearner adds or reverts a correction pair."""
        try:
            if hasattr(self, "dict_table") and self.dict_table is not None:
                self._refresh_dictionary()
                if hasattr(self, "dict_search") and self.dict_search and self.dict_search.text():
                    self._filter_dictionary(self.dict_search.text())
        except Exception as e:
            logger.debug(f"Notify dictionary refresh error: {e}")
        try:
            if hasattr(self, "vocab_table") and self.vocab_table is not None:
                self._refresh_vocab_table()
                if hasattr(self, "vocab_search") and self.vocab_search and self.vocab_search.text():
                    self._filter_vocab_table(self.vocab_search.text())
            if hasattr(self, "vocab_test_input") and self.vocab_test_input is not None:
                self._on_vocab_test_changed(self.vocab_test_input.text())
        except Exception as e:
            logger.debug(f"Notify vocab refresh error: {e}")

    def _poll_live_updates(self):
        """Polls for background file changes every 2.5s to update UI automatically without restart."""
        from ..config import HISTORY_FILE, CONFIG_FILE
        try:
            # Check history file
            if HISTORY_FILE.exists():
                mtime = HISTORY_FILE.stat().st_mtime
                if mtime != self._last_history_mtime:
                    self._last_history_mtime = mtime
                    curr_history = self.config.get_history()
                    top_id = curr_history[0].get('id') if curr_history else ""
                    if len(curr_history) != self._last_history_len or top_id != self._last_top_id:
                        self._last_history_len = len(curr_history)
                        self._last_top_id = top_id
                        self._refresh_history()
                        self._refresh_cost_stats()

            # Intentionally do not overwrite in-memory state from disk while user is configuring settings
            pass
        except Exception as e:
            logger.debug(f"Live poll note: {e}")

    # --- Dictionary Management ---
    def _on_dict_row_selected(self, item=None):
        row = self.dict_table.currentRow()
        if row >= 0:
            spoken_item = self.dict_table.item(row, 0)
            rep_item = self.dict_table.item(row, 1)
            spoken = spoken_item.text() if spoken_item else ""
            rep = rep_item.text() if rep_item else ""
            self.dict_selection_info.setText(f"Selected: \"{spoken}\"  ➔  \"{rep}\"")
            self.btn_edit_dict.setEnabled(True)
            self.btn_delete_dict.setEnabled(True)
        else:
            self.dict_selection_info.setText("")
            self.btn_edit_dict.setEnabled(False)
            self.btn_delete_dict.setEnabled(False)

    def _refresh_dictionary(self):
        self.dict_table.setRowCount(0)
        dictionary = self.config.get_dictionary()
        item_font = QFont("Segoe UI", 11)
        item_font.setWeight(QFont.Weight.DemiBold)

        for row, entry in enumerate(dictionary):
            self.dict_table.insertRow(row)
            self.dict_table.setRowHeight(row, 46)
            item_spoken = QTableWidgetItem(entry.get("spoken", ""))
            item_spoken.setData(Qt.ItemDataRole.UserRole, row)
            item_spoken.setFont(item_font)
            item_spoken.setForeground(QColor("#FFFFFF"))
            item_spoken.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            item_rep = QTableWidgetItem(entry.get("replacement", ""))
            item_rep.setFont(item_font)
            item_rep.setForeground(QColor("#FFFFFF"))
            item_rep.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            self.dict_table.setItem(row, 0, item_spoken)
            self.dict_table.setItem(row, 1, item_rep)

        if self.dict_table.rowCount() > 0:
            self.dict_table.setCurrentCell(0, 0)
            self._on_dict_row_selected()
        else:
            self._on_dict_row_selected()

    def _filter_dictionary(self, query: str):
        query = query.lower()
        for row in range(self.dict_table.rowCount()):
            spoken = (self.dict_table.item(row, 0).text() if self.dict_table.item(row, 0) else "").lower()
            rep = (self.dict_table.item(row, 1).text() if self.dict_table.item(row, 1) else "").lower()
            self.dict_table.setRowHidden(row, query not in spoken and query not in rep)

    def _add_dict_entry(self):
        dlg = DictEditDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.get_data()
            sp = (data.get("spoken") or "").strip()
            rep = (data.get("replacement") or "").strip()
            if sp and rep:
                old_rep = next(
                    (
                        (d.get("replacement") or "").strip()
                        for d in (self.config.get_dictionary() or [])
                        if isinstance(d, dict) and (d.get("spoken") or "").strip().lower() == sp.lower()
                    ),
                    "",
                )
                self.config.add_dictionary_pair(sp, rep)
                try:
                    ve = VocabularyEngine.get_instance()
                    if old_rep and old_rep.lower() != rep.lower():
                        ve.remove_pair(sp, old_rep)
                    ve.add_pair(sp, rep)
                except Exception:
                    pass
                self.notify_dictionary_changed()

    def _edit_dict_entry(self):
        row = self.dict_table.currentRow()
        if row < 0:
            return
        item = self.dict_table.item(row, 0)
        actual_idx = item.data(Qt.ItemDataRole.UserRole) if item else row
        if actual_idx is None:
            actual_idx = row
        dictionary = self.config.get_dictionary()
        if actual_idx >= len(dictionary):
            return
        entry = dictionary[actual_idx]
        old_sp = (entry.get("spoken") or "").strip() if isinstance(entry, dict) else ""
        old_rep = (entry.get("replacement") or "").strip() if isinstance(entry, dict) else ""
        dlg = DictEditDialog(spoken=old_sp, replacement=old_rep, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_data = dlg.get_data()
            dictionary[actual_idx] = new_data
            self.config.set_dictionary(dictionary)
            try:
                ve = VocabularyEngine.get_instance()
                new_sp = (new_data.get("spoken") or "").strip()
                new_rep = (new_data.get("replacement") or "").strip()
                if old_sp and old_rep and (old_sp.lower() != new_sp.lower() or old_rep.lower() != new_rep.lower()):
                    ve.remove_pair(old_sp, old_rep)
                if new_sp and new_rep:
                    ve.add_pair(new_sp, new_rep)
            except Exception:
                pass
            self.notify_dictionary_changed()

    def _delete_dict_entry(self):
        row = self.dict_table.currentRow()
        if row < 0:
            return
        item = self.dict_table.item(row, 0)
        actual_idx = item.data(Qt.ItemDataRole.UserRole) if item else row
        if actual_idx is None:
            actual_idx = row
        dictionary = self.config.get_dictionary()
        if actual_idx < len(dictionary):
            removed_entry = dictionary.pop(actual_idx)
            self.config.set_dictionary(dictionary)
            if isinstance(removed_entry, dict):
                sp = (removed_entry.get("spoken") or "").strip()
                rep = (removed_entry.get("replacement") or "").strip()
                if sp and rep:
                    try:
                        VocabularyEngine.get_instance().remove_pair(sp, rep)
                    except Exception:
                        pass
            self.notify_dictionary_changed()

    def _undo_last_auto_learned(self):
        try:
            from ..vocabulary.auto_learner import AutoLearner
            pair = getattr(AutoLearner, "_last_learned_pair", None)
            if AutoLearner.undo_last_learned(self.config):
                self.notify_dictionary_changed()
                if hasattr(self, "dict_selection_info") and self.dict_selection_info and pair:
                    self.dict_selection_info.setText(f"Reverted auto-learned: \"{pair[0]}\" ➔ \"{pair[1]}\"")
            else:
                if hasattr(self, "dict_selection_info") and self.dict_selection_info:
                    self.dict_selection_info.setText("No recent auto-learned word to undo.")
        except Exception as e:
            logger.debug(f"Undo last auto-learned note: {e}")

    # --- Quick Text (Snippets) Management ---
    def _refresh_snippets(self):
        self.snippet_table.setRowCount(0)
        snippets = self.config.get_snippets()
        item_font = QFont("Segoe UI", 10)
        item_font.setWeight(QFont.Weight.DemiBold)
        for row, snip in enumerate(snippets):
            self.snippet_table.insertRow(row)
            self.snippet_table.setRowHeight(row, 46)
            item_trig = QTableWidgetItem(snip.get("trigger", ""))
            item_trig.setData(Qt.ItemDataRole.UserRole, row)
            item_trig.setFont(item_font)
            item_trig.setForeground(QColor("#FFFFFF"))
            item_trig.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            content_preview = snip.get("content", "").replace("\n", "  ↵  ")
            item_content = QTableWidgetItem(content_preview)
            item_content.setFont(item_font)
            item_content.setForeground(QColor("#FFFFFF"))
            item_content.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            self.snippet_table.setItem(row, 0, item_trig)
            self.snippet_table.setItem(row, 1, item_content)

    def _filter_snippets(self, query: str):
        query = query.lower()
        for row in range(self.snippet_table.rowCount()):
            trigger = (self.snippet_table.item(row, 0).text() if self.snippet_table.item(row, 0) else "").lower()
            content = (self.snippet_table.item(row, 1).text() if self.snippet_table.item(row, 1) else "").lower()
            self.snippet_table.setRowHidden(row, query not in trigger and query not in content)

    def _add_snippet_entry(self):
        dlg = SnippetEditDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.get_data()
            snippets = self.config.get_snippets()
            snippets.append(data)
            self.config.set_snippets(snippets)
            self._refresh_snippets()

    def _edit_snippet_entry(self):
        row = self.snippet_table.currentRow()
        if row < 0:
            return
        item = self.snippet_table.item(row, 0)
        actual_idx = item.data(Qt.ItemDataRole.UserRole) if item else row
        if actual_idx is None:
            actual_idx = row
        snippets = self.config.get_snippets()
        if actual_idx >= len(snippets):
            return
        entry = snippets[actual_idx]
        dlg = SnippetEditDialog(trigger=entry.get("trigger", ""), content=entry.get("content", ""), parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            snippets[actual_idx] = dlg.get_data()
            self.config.set_snippets(snippets)
            self._refresh_snippets()

    def _delete_snippet_entry(self):
        row = self.snippet_table.currentRow()
        if row < 0:
            return
        item = self.snippet_table.item(row, 0)
        actual_idx = item.data(Qt.ItemDataRole.UserRole) if item else row
        if actual_idx is None:
            actual_idx = row
        snippets = self.config.get_snippets()
        if actual_idx < len(snippets):
            snippets.pop(actual_idx)
            self.config.set_snippets(snippets)
            self._refresh_snippets()

    # --- History Management & Hierarchical Filtering ---
    def _on_search_text_changed(self, text: str):
        self._history_search_query = text.strip().lower()
        self._refresh_history()

    def _toggle_favorite_filter(self):
        self._history_filter_favorites = self.btn_filter_favorites.isChecked()
        if self._history_filter_favorites:
            self.btn_filter_favorites.setText("⭐ Favorites (Active)")
            self.btn_filter_favorites.setStyleSheet("background-color: #D97706; color: white; font-weight: bold; border: 1px solid #F59E0B;")
        else:
            self.btn_filter_favorites.setText("⭐ Favorites")
            self.btn_filter_favorites.setStyleSheet("")
        self._update_filter_tag_bar()
        self._refresh_history()

    def _show_filter_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet(DARK_STYLE)

        act_all = menu.addAction("🔄 All Transcripts (Reset Filters)")
        act_all.triggered.connect(self._reset_all_filters)
        menu.addSeparator()

        # 1. Filter by Date Submenu
        date_menu = menu.addMenu("📅 Filter by Date")
        date_menu.addAction("Today", lambda: self._set_filter("date", "today", "Date: Today"))
        date_menu.addAction("Yesterday", lambda: self._set_filter("date", "yesterday", "Date: Yesterday"))
        date_menu.addAction("Past 7 Days (Within Week)", lambda: self._set_filter("date", "week", "Date: Past 7 Days"))
        date_menu.addAction("Past 30 Days (Within Month)", lambda: self._set_filter("date", "month", "Date: Past 30 Days"))
        date_menu.addSeparator()
        date_menu.addAction("Pick Calendar Date...", self._pick_custom_date_filter)

        # 2. Filter by Model Submenu (Strict Production Models Only)
        model_menu = menu.addMenu("🤖 Filter by Model")
        valid_models = [
            "offline-whisper",
            "groq-whisper-turbo",
            "moonshine-onnx",
            "gemini-2.5-flash",
            "gemini-3.5-flash-lite",
            "ollama-qwen2.5"
        ]
        for m in valid_models:
            model_menu.addAction(m, lambda checked=False, val=m: self._set_filter("model", val, f"Model: {val}"))

        # 3. Filter by Application Submenu
        app_menu = menu.addMenu("💻 Filter by Application")
        apps_found = set(["Antigravity", "VS Code", "Windsurf", "Cursor", "Cline AI", "ChatGPT", "Claude AI", "WhatsApp", "Google Chrome", "Microsoft Edge", "Terminal", "Notepad", "General"])
        for h in self.config.get_history():
            app = h.get("app_name")
            if app:
                apps_found.add(app)
        for app_name in sorted(apps_found):
            app_menu.addAction(app_name, lambda checked=False, val=app_name: self._set_filter("app", val, f"App: {val}"))

        # 4. Filter by Transformation Submenu
        trans_menu = menu.addMenu("⚡ Filter by Mode / Transformation")
        trans_map = [
            ("✨ AI Prompt (with Speech Safeguard)", "prompt_generation"),
            ("🗣️ Clean Voice Dictation", "clean_dictation"),
            ("✨ AI Prompt Enhancer (Ctrl+Shift+P)", "prompt_enhancer"),
            ("Smart Polish", "smart_polish"),
            ("Code Assistant", "code_assistant"),
            ("Verbatim", "verbatim"),
        ]
        for label, val in trans_map:
            trans_menu.addAction(label, lambda checked=False, v=val, lbl=label: self._set_filter("transformation", v, f"Mode: {lbl}"))

        menu.exec(self.btn_filter_by.mapToGlobal(self.btn_filter_by.rect().bottomLeft()))

    def _set_filter(self, category: str, value: Any, label: str):
        self._history_filter_category = category
        self._history_filter_value = value
        self._update_filter_tag_bar(label)
        self._refresh_history()

    def _pick_custom_date_filter(self):
        dlg = CalendarFilterDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            date_str = dlg.get_selected_date_str()
            self._set_filter("date", f"date:{date_str}", f"Date: {date_str}")

    def _reset_all_filters(self):
        self._history_search_query = ""
        self.history_search.clear()
        self._history_filter_favorites = False
        self.btn_filter_favorites.setChecked(False)
        self.btn_filter_favorites.setText("⭐ Favorites")
        self.btn_filter_favorites.setStyleSheet("")
        self._history_filter_category = None
        self._history_filter_value = None
        self.filter_tag_bar.setVisible(False)
        self._refresh_history()

    def _update_filter_tag_bar(self, extra_label: str = ""):
        parts = []
        if self._history_filter_favorites:
            parts.append("⭐ Favorites Only")
        if self._history_filter_category and self._history_filter_value:
            parts.append(extra_label or f"{self._history_filter_category}: {self._history_filter_value}")
        if self._history_search_query:
            parts.append(f"Query: \"{self._history_search_query}\"")

        if parts:
            self.filter_tag_label.setText("Active Filter: " + " | ".join(parts))
            self.filter_tag_bar.setVisible(True)
        else:
            self.filter_tag_bar.setVisible(False)

    def _filter_matches_entry(self, entry: Dict[str, Any]) -> bool:
        # Search query matching both prompt text and raw spoken text
        if self._history_search_query:
            q = self._history_search_query.lower()
            text = entry.get("text", "").lower()
            raw_text = entry.get("raw_text", "").lower()
            prompt = entry.get("prompt", "").lower()
            title = entry.get("title", "").lower()
            app = entry.get("app_name", "").lower()
            model = entry.get("model", "").lower()
            if q not in text and q not in raw_text and q not in prompt and q not in title and q not in app and q not in model:
                return False

        # Favorites
        if self._history_filter_favorites and not entry.get("is_favorite", False):
            return False

        # Category filters
        cat = self._history_filter_category
        val = self._history_filter_value
        if cat and val:
            if cat == "model":
                if entry.get("model") != val:
                    return False
            elif cat == "app":
                if entry.get("app_name") != val:
                    return False
            elif cat == "transformation":
                mode = entry.get("mode", "")
                raw_t = entry.get("raw_text", "")
                txt_t = entry.get("text", "")
                is_prompt = (mode in ("prompt_generation", "prompt_enhancer") or bool(entry.get("prompt")) or (bool(raw_t) and raw_t.strip() != txt_t.strip()))
                if val == "prompt_generation":
                    if not is_prompt:
                        return False
                elif val == "clean_dictation":
                    if is_prompt and mode != "clean_dictation":
                        return False
                elif mode != val:
                    return False
            elif cat == "date":
                import datetime
                try:
                    ts = entry.get("timestamp", "")
                    entry_dt = datetime.datetime.fromisoformat(ts).date()
                    today = datetime.date.today()
                    delta = (today - entry_dt).days
                    if val == "today" and delta != 0:
                        return False
                    elif val == "yesterday" and delta != 1:
                        return False
                    elif val == "week" and delta > 7:
                        return False
                    elif val == "month" and delta > 30:
                        return False
                    elif str(val).startswith("date:"):
                        target_d = str(val).split("date:")[1]
                        if entry_dt.strftime("%Y-%m-%d") != target_d:
                            return False
                except Exception:
                    pass

        return True

    def _refresh_history(self):
        self.history_tree.clear()
        history = self.config.get_history()

        filtered_entries = [e for e in history if self._filter_matches_entry(e)]

        import datetime
        today = datetime.date.today()

        pinned_entries = []
        buckets = {
            "Today": [],
            "Yesterday": [],
            "Earlier this Week": [],
            "Earlier this Month": [],
            "Older": []
        }

        for entry in filtered_entries:
            if entry.get("is_pinned", False):
                pinned_entries.append(entry)

            try:
                ts = entry.get("timestamp", "")
                entry_dt = datetime.datetime.fromisoformat(ts).date()
                delta = (today - entry_dt).days
                if delta == 0:
                    buckets["Today"].append(entry)
                elif delta == 1:
                    buckets["Yesterday"].append(entry)
                elif delta < 7:
                    buckets["Earlier this Week"].append(entry)
                elif delta < 30:
                    buckets["Earlier this Month"].append(entry)
                else:
                    buckets["Older"].append(entry)
            except Exception:
                buckets["Older"].append(entry)

        # 1. Pinned Group (at top if any pinned entries match filter)
        if pinned_entries:
            pinned_root = QTreeWidgetItem(self.history_tree)
            pinned_root.setText(0, f"📌 Pinned Transcripts ({len(pinned_entries)})")
            pinned_root.setForeground(0, QColor("#F59E0B"))
            pinned_font = pinned_root.font(0)
            pinned_font.setBold(True)
            pinned_root.setFont(0, pinned_font)
            pinned_root.setExpanded(True)
            for entry in pinned_entries:
                self._add_tree_item(pinned_root, entry)

        # 2. Date Groups
        icons = {
            "Today": "📅 Today",
            "Yesterday": "📅 Yesterday",
            "Earlier this Week": "🗓️ Earlier this Week",
            "Earlier this Month": "🗓️ Earlier this Month",
            "Older": "📁 Older Transcripts"
        }
        for b_name, b_list in buckets.items():
            if not b_list:
                continue
            b_root = QTreeWidgetItem(self.history_tree)
            b_root.setText(0, f"{icons.get(b_name, b_name)} ({len(b_list)})")
            b_root.setForeground(0, QColor("#38BDF8"))
            b_font = b_root.font(0)
            b_font.setBold(True)
            b_root.setFont(0, b_font)
            if b_name in ("Today", "Yesterday", "Earlier this Week"):
                b_root.setExpanded(True)
            else:
                b_root.setExpanded(False)

            for entry in b_list:
                self._add_tree_item(b_root, entry)

        self._restore_tree_selection()

    def _add_tree_item(self, parent_node: QTreeWidgetItem, entry: Dict[str, Any]):
        item = QTreeWidgetItem(parent_node)
        pin_mark = "📌 " if entry.get("is_pinned") else ""
        fav_mark = "⭐ " if entry.get("is_favorite") else ""
        custom_title = entry.get("title", "").strip()
        text = entry.get("text", "").strip()
        raw_text = entry.get("raw_text", "").strip()
        mode = entry.get("mode", "")

        is_prompt = (mode in ("prompt_generation", "prompt_enhancer") or (raw_text and raw_text != text) or bool(entry.get("prompt")))

        if is_prompt and raw_text and raw_text != text:
            # Multi-line preview showing both AI Prompt and Spoken Dictation
            prompt_preview = format_history_preview(text, max_chars=140, max_lines=2)
            raw_preview = format_history_preview(raw_text, max_chars=100, max_lines=1)
            if custom_title:
                col0_text = f"{pin_mark}{fav_mark}✨ {custom_title} — [Prompt: \"{prompt_preview}\" | 🗣️ Spoken: \"{raw_preview}\"]"
            else:
                col0_text = f"{pin_mark}{fav_mark}✨ Prompt: \"{prompt_preview}\"\n   🗣️ Spoken: \"{raw_preview}\""
        else:
            max_chars = max(120, 240 - len(custom_title)) if custom_title else 240
            text_preview = format_history_preview(text or raw_text, max_chars=max_chars, max_lines=3)
            if custom_title and text_preview:
                col0_text = f"{pin_mark}{fav_mark}{custom_title} — \"{text_preview}\""
            elif custom_title:
                col0_text = f"{pin_mark}{fav_mark}{custom_title}"
            elif text_preview:
                col0_text = f"{pin_mark}{fav_mark}\"{text_preview}\""
            else:
                col0_text = f"{pin_mark}{fav_mark}(Empty transcription)"

        item.setText(0, col0_text)

        # Column 1: Application
        app_name = entry.get("app_name", "General")
        app_icons = {
            "Antigravity": "🚀",
            "VS Code": "💻",
            "Cursor": "⚡",
            "Windsurf": "🏄",
            "Cline AI": "🤖",
            "Continue AI": "⏩",
            "Zed": "⚡",
            "ChatGPT": "🤖",
            "Claude AI": "🧠",
            "Perplexity": "🔍",
            "Google Chrome": "🌐",
            "Microsoft Edge": "🌐",
            "Firefox": "🌐",
            "WhatsApp": "💬",
            "Telegram": "💬",
            "Slack": "💬",
            "Discord": "💬",
            "Notepad": "📝",
            "Microsoft Word": "📄",
            "Terminal": "⚡",
            "General": "🖥️"
        }
        app_icon = app_icons.get(app_name, "💻" if "code" in app_name.lower() else "📱")
        item.setText(1, f"{app_icon} {app_name}")
        item.setForeground(1, QColor("#94A3B8"))

        # Column 2: Model
        model_name = entry.get("model", "gemini-3.5-flash")
        short_model = model_name.replace("gemini-", "")
        item.setText(2, f"🤖 {short_model}")
        item.setForeground(2, QColor("#64748B"))

        # Column 3: Time
        time_str = entry.get("time_str", "")
        if " " in time_str:
            time_only = time_str.split(" ", 1)[1]
        else:
            time_only = time_str
        item.setText(3, f"🕒 {time_only}")
        item.setForeground(3, QColor("#64748B"))

        item.setData(0, Qt.ItemDataRole.UserRole, entry)

    def _restore_tree_selection(self):
        if self._selected_entry_id:
            root = self.history_tree.invisibleRootItem()
            for i in range(root.childCount()):
                cat_node = root.child(i)
                for j in range(cat_node.childCount()):
                    leaf = cat_node.child(j)
                    entry = leaf.data(0, Qt.ItemDataRole.UserRole)
                    if entry and entry.get("id") == self._selected_entry_id:
                        self.history_tree.setCurrentItem(leaf)
                        return

        root = self.history_tree.invisibleRootItem()
        if root.childCount() > 0:
            first_cat = root.child(0)
            if first_cat.childCount() > 0:
                self.history_tree.setCurrentItem(first_cat.child(0))
            else:
                self._set_detail_empty()
        else:
            self._set_detail_empty()

    def _on_history_tree_selection_changed(self):
        items = self.history_tree.selectedItems()
        if not items:
            self._set_detail_empty()
            return
        item = items[0]
        entry = item.data(0, Qt.ItemDataRole.UserRole)
        if not entry:
            self._set_detail_empty()
            return

        self._selected_entry_id = entry.get("id")
        text = entry.get("text", "")
        raw_text = entry.get("raw_text", "")
        prompt = entry.get("prompt", "")
        words = len(text.split())
        chars = len(text)
        title = entry.get("title", "")
        duration = entry.get("duration", 0)
        app_name = entry.get("app_name", "General")
        model = entry.get("model", "gemini-3.5-flash")
        mode = entry.get("mode", "")
        is_pinned = entry.get("is_pinned", False)
        is_fav = entry.get("is_favorite", False)

        is_prompt_entry = (mode in ("prompt_generation", "prompt_enhancer") or bool(prompt) or (raw_text and raw_text.strip() != text.strip()))

        if is_prompt_entry:
            header_str = f"✨ AI Prompt ({words} words, {chars} chars, ⏱️ {duration}s)"
            if title:
                header_str = f"✨ {title} — AI Prompt ({words} words, {chars} chars, ⏱️ {duration}s)"
            self.history_detail_title.setText(header_str)
            self.history_detail_tabs.setTabText(0, "✨ Converted AI Prompt")
            self.history_detail_tabs.setTabText(1, "🗣️ Normal Spoken Speech (Safeguard Backup)")
            self.history_detail_tabs.setTabVisible(1, True)

            self.btn_copy_selected.setText("✨ Copy AI Prompt")
            self.btn_copy_raw_selected.setVisible(True)
            self.btn_copy_raw_selected.setEnabled(bool(raw_text))
            self.btn_copy_raw_selected.setText("🗣️ Copy Normal Speech")

            self.btn_reinsert_selected.setText("🚀 Paste AI Prompt")
            self.btn_reinsert_raw_selected.setVisible(True)
            self.btn_reinsert_raw_selected.setEnabled(bool(raw_text))

            self.history_badge_safeguard.setText("🛡️ Speech Safeguard on Clipboard")
            self.history_badge_safeguard.setVisible(True)
        else:
            header_str = f"📄 {title if title else 'Full Transcription'} ({words} words, {chars} chars, ⏱️ {duration}s)"
            self.history_detail_title.setText(header_str)
            self.history_detail_tabs.setTabText(0, "📄 Full Transcription")
            self.history_detail_tabs.setTabVisible(1, False)

            self.btn_copy_selected.setText("📋 Copy Text")
            self.btn_copy_raw_selected.setVisible(False)
            self.btn_copy_raw_selected.setEnabled(False)

            self.btn_reinsert_selected.setText("🚀 Reinsert (Paste)")
            self.btn_reinsert_raw_selected.setVisible(False)
            self.btn_reinsert_raw_selected.setEnabled(False)

            self.history_badge_safeguard.setVisible(False)

        self.history_badge_app.setText(f"App: {app_name}")
        self.history_badge_model.setText(f"Model: {model}")
        self.history_detail_text.setPlainText(text)
        self.history_raw_detail_text.setPlainText(raw_text or text)

        self.btn_pin_selected.setEnabled(True)
        self.btn_pin_selected.setText("📍 Unpin" if is_pinned else "📌 Pin")
        self.btn_fav_selected.setEnabled(True)
        self.btn_fav_selected.setText("★ Favorited" if is_fav else "⭐ Favorite")
        self.btn_rename_selected.setEnabled(True)
        self.btn_copy_selected.setEnabled(bool(text))
        self.btn_reinsert_selected.setEnabled(bool(text))
        self.btn_delete_selected.setEnabled(True)

    def _set_detail_empty(self):
        self._selected_entry_id = None
        self.history_detail_title.setText("📄 Full Transcription Details (No selection)")
        self.history_badge_app.setText("")
        self.history_badge_model.setText("")
        self.history_badge_safeguard.setVisible(False)
        self.history_detail_text.clear()
        self.history_raw_detail_text.clear()
        self.history_detail_tabs.setTabText(0, "✨ Converted AI Prompt")
        self.history_detail_tabs.setTabVisible(1, True)
        self.btn_pin_selected.setEnabled(False)
        self.btn_pin_selected.setText("📌 Pin")
        self.btn_fav_selected.setEnabled(False)
        self.btn_fav_selected.setText("⭐ Favorite")
        self.btn_rename_selected.setEnabled(False)
        self.btn_copy_selected.setText("📋 Copy Text")
        self.btn_copy_selected.setEnabled(False)
        self.btn_copy_raw_selected.setVisible(False)
        self.btn_copy_raw_selected.setEnabled(False)
        self.btn_reinsert_selected.setEnabled(False)
        self.btn_reinsert_raw_selected.setVisible(False)
        self.btn_reinsert_raw_selected.setEnabled(False)
        self.btn_delete_selected.setEnabled(False)

    def _get_selected_history_entry(self) -> Optional[Dict[str, Any]]:
        items = self.history_tree.selectedItems()
        if items:
            return items[0].data(0, Qt.ItemDataRole.UserRole)
        return None

    def _show_history_context_menu(self, pos):
        item = self.history_tree.itemAt(pos)
        if not item:
            return
        entry = item.data(0, Qt.ItemDataRole.UserRole)
        if not entry:
            return

        self.history_tree.setCurrentItem(item)
        is_pinned = entry.get("is_pinned", False)
        is_fav = entry.get("is_favorite", False)

        menu = QMenu(self)
        menu.setStyleSheet(DARK_STYLE)

        act_pin = menu.addAction("📍 Unpin Transcript" if is_pinned else "📌 Pin Transcript")
        act_pin.triggered.connect(self._toggle_pin_selected)

        act_fav = menu.addAction("★ Remove from Favorites" if is_fav else "⭐ Mark as Favorite")
        act_fav.triggered.connect(self._toggle_fav_selected)

        act_rename = menu.addAction("✏️ Rename Title...")
        act_rename.triggered.connect(self._rename_selected_history)

        menu.addSeparator()

        is_prompt = (entry.get("mode") in ("prompt_generation", "prompt_enhancer") or (entry.get("raw_text") and entry.get("raw_text").strip() != entry.get("text", "").strip()))
        act_copy = menu.addAction("✨ Copy AI Prompt" if is_prompt else "📋 Copy Text")
        act_copy.triggered.connect(self._copy_selected_history)

        if entry.get("raw_text") and entry.get("raw_text").strip() != entry.get("text", "").strip():
            act_copy_raw = menu.addAction("🗣️ Copy Normal Spoken Text (Safeguard Backup)")
            act_copy_raw.triggered.connect(self._copy_raw_selected_history)

        act_reinsert = menu.addAction("🚀 Paste AI Prompt to Cursor" if is_prompt else "🚀 Reinsert (Paste to Cursor)")
        act_reinsert.triggered.connect(self._reinsert_selected_history)

        if entry.get("raw_text") and entry.get("raw_text").strip() != entry.get("text", "").strip():
            act_reinsert_raw = menu.addAction("🗣️ Paste Normal Spoken Speech to Cursor")
            act_reinsert_raw.triggered.connect(self._reinsert_raw_selected_history)
            act_undo_ai = menu.addAction("↩️ Undo AI Edit (Swap with Raw Speech)")
            act_undo_ai.triggered.connect(self._undo_ai_edit_selected_history)

        menu.addSeparator()

        act_delete = menu.addAction("🗑️ Delete This Transcript")
        act_delete.triggered.connect(self._delete_selected_history)

        menu.exec(self.history_tree.mapToGlobal(pos))

    def _toggle_pin_selected(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        entry_id = entry.get("id")
        new_pinned = not entry.get("is_pinned", False)
        self.config.update_history_entry(entry_id, {"is_pinned": new_pinned})
        self._refresh_history()

    def _toggle_fav_selected(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        entry_id = entry.get("id")
        new_fav = not entry.get("is_favorite", False)
        self.config.update_history_entry(entry_id, {"is_favorite": new_fav})
        self._refresh_history()

    def _rename_selected_history(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        entry_id = entry.get("id")
        current_title = entry.get("title", "")
        text = entry.get("text", "")
        dlg = RenameTranscriptDialog(current_title, text, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_title = dlg.get_title()
            self.config.update_history_entry(entry_id, {"title": new_title})
            self._refresh_history()

    def _copy_selected_history(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        text = entry.get("text", "")
        if text:
            import pyperclip
            pyperclip.copy(text)
            is_prompt = (entry.get("mode") in ("prompt_generation", "prompt_enhancer") or (entry.get("raw_text") and entry.get("raw_text").strip() != text.strip()))
            default_text = "✨ Copy AI Prompt" if is_prompt else "📋 Copy Text"
            self.btn_copy_selected.setText("✓ Copied!")
            self.btn_copy_selected.setStyleSheet("background-color: #10B981; color: white;")
            QTimer.singleShot(1400, lambda: [
                self.btn_copy_selected.setText(default_text),
                self.btn_copy_selected.setStyleSheet("")
            ])

    def _copy_raw_selected_history(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        raw_text = entry.get("raw_text", "") or entry.get("text", "")
        if raw_text:
            import pyperclip
            pyperclip.copy(raw_text)
            self.btn_copy_raw_selected.setText("✓ Normal Speech Copied!")
            self.btn_copy_raw_selected.setStyleSheet("background-color: #10B981; color: white;")
            QTimer.singleShot(1400, lambda: [
                self.btn_copy_raw_selected.setText("🗣️ Copy Normal Speech"),
                self.btn_copy_raw_selected.setObjectName("secondaryBtn")
            ])

    def _reinsert_selected_history(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        text = entry.get("text", "")
        if not text:
            return

        self.btn_reinsert_selected.setText("🚀 Pasting...")
        QApplication.processEvents()

        self.showMinimized()
        time.sleep(0.2)

        paste_ok = self.text_injector.paste_text(text)
        if not paste_ok:
            import pyperclip
            pyperclip.copy(text)

        is_prompt = (entry.get("mode") in ("prompt_generation", "prompt_enhancer") or (entry.get("raw_text") and entry.get("raw_text").strip() != text.strip()))
        default_lbl = "🚀 Paste AI Prompt" if is_prompt else "🚀 Reinsert (Paste)"
        QTimer.singleShot(1500, lambda: self.btn_reinsert_selected.setText(default_lbl))

    def _reinsert_raw_selected_history(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        raw_text = entry.get("raw_text", "") or entry.get("text", "")
        if not raw_text:
            return

        self.btn_reinsert_raw_selected.setText("🚀 Pasting Speech...")
        QApplication.processEvents()

        self.showMinimized()
        time.sleep(0.2)

        paste_ok = self.text_injector.paste_text(raw_text)
        if not paste_ok:
            import pyperclip
            pyperclip.copy(raw_text)

        QTimer.singleShot(1500, lambda: self.btn_reinsert_raw_selected.setText("🗣️ Paste Normal Speech"))

    def _undo_ai_edit_selected_history(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        entry_id = entry.get("id")
        raw_val = entry.get("raw_text")
        curr_text = entry.get("text", "")
        if not entry_id or not raw_val or raw_val == curr_text:
            return
        history = self.config.get_history()
        for h in history:
            if h.get("id") == entry_id:
                h["text"] = raw_val
                h["raw_text"] = curr_text
                break
        self.config.set_history(history)
        self._populate_history()

    def _delete_selected_history(self):
        entry = self._get_selected_history_entry()
        if not entry:
            return
        entry_id = entry.get("id")
        preview = entry.get("text", "")[:50]
        reply = QMessageBox.question(
            self,
            "Delete Transcript",
            f"Are you sure you want to delete this specific transcript?\n\n\"{preview}...\"\n\nThis action cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.config.delete_history_entry(entry_id)
            self._refresh_history()

    def _clear_all_history(self):
        history = self.config.get_history()
        if not history:
            QMessageBox.information(self, "History Empty", "Your dictation history is already empty.")
            return

        pinned_count = sum(1 for e in history if e.get("is_pinned", False))
        unpinned_count = len(history) - pinned_count

        if unpinned_count == 0 and pinned_count > 0:
            QMessageBox.information(
                self,
                "All Items Pinned",
                f"All {pinned_count} transcript(s) in your history are currently 📌 Pinned.\n\n"
                "Pinned items are protected and will never be deleted by Clear History.\n"
                "To remove an item, unpin it first or use the individual 🗑️ Delete button."
            )
            return

        msg = (
            f"Are you sure you want to clear your dictation history?\n\n"
            f"📌 {pinned_count} pinned item(s) will be strictly PRESERVED.\n"
            f"🗑️ {unpinned_count} unpinned item(s) will be deleted."
        )
        reply = QMessageBox.question(
            self,
            "Clear History (Pin Protected)",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            cleared, preserved = self.config.clear_history(clear_pinned=False)
            self._refresh_history()
            QMessageBox.information(
                self,
                "History Cleared",
                f"✓ Successfully cleared {cleared} unpinned transcript(s).\n📌 {preserved} pinned item(s) were preserved."
            )

    def _purge_expired_history(self):
        ret_days = self.retention_combo.currentData() if hasattr(self, 'retention_combo') else 30
        if ret_days == 0:
            QMessageBox.information(
                self,
                "Retention Setting",
                "History Auto-Retention is set to 'Keep Forever (0 Days)'.\nNo records will be purged."
            )
            return

        from ..security.security_manager import SecurityManager
        sec = SecurityManager(Path(__file__).parent.parent)
        history = self.config.get_history()
        retained, purged = sec.enforce_history_retention(history, ret_days)
        if purged > 0:
            self.config._save_history(retained)
            self._refresh_history()
            QMessageBox.information(
                self,
                "Purge Complete",
                f"✓ Successfully purged {purged} expired unpinned history record(s) older than {ret_days} days.\n"
                f"📌 All pinned and recent records were preserved."
            )
        else:
            QMessageBox.information(
                self,
                "Purge Complete",
                f"No unpinned records older than {ret_days} days found.\nYour history is already up to date!"
            )

    def _show_retention_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("🔒 Privacy & History Retention Governance")
        dlg.setFixedSize(480, 260)
        dlg.setStyleSheet(DARK_STYLE)

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(14)

        header = QLabel("🔒 Privacy & History Retention Governance", dlg)
        header.setStyleSheet("font-size: 15px; font-weight: bold; color: #38BDF8;")
        lay.addWidget(header)

        sub = QLabel("Configure automatic history pruning and data privacy protection.", dlg)
        sub.setObjectName("descLabel")
        sub.setStyleSheet("font-size: 12px;")
        lay.addWidget(sub)

        ret_box = QHBoxLayout()
        ret_lbl = QLabel("History Auto-Retention:", dlg)
        ret_lbl.setStyleSheet("font-size: 13px; font-weight: 600;")
        ret_box.addWidget(ret_lbl)

        ret_combo = SafeComboBox(dlg)
        # ret_combo uses native view
        ret_combo.addItem("7 Days", 7)
        ret_combo.addItem("14 Days", 14)
        ret_combo.addItem("30 Days (Recommended)", 30)
        ret_combo.addItem("90 Days", 90)
        ret_combo.addItem("Keep Forever (0 Days)", 0)

        sec_cfg = self.config.get("security", {})
        cur_days = sec_cfg.get("history_retention_days", 30)
        idx = ret_combo.findData(cur_days)
        if idx >= 0:
            ret_combo.setCurrentIndex(idx)
        ret_box.addWidget(ret_combo, stretch=2)
        lay.addLayout(ret_box)

        cb_redact = QCheckBox("Redact sensitive keys and personal entities in application logs", dlg)
        cb_redact.setChecked(sec_cfg.get("log_redaction", True))
        lay.addWidget(cb_redact)

        btn_box = QHBoxLayout()
        btn_purge = QPushButton("🗑️ Purge Expired Now", dlg)
        btn_purge.setObjectName("secondaryBtn")
        btn_box.addWidget(btn_purge)

        btn_box.addStretch()
        btn_save = QPushButton("Save & Apply", dlg)
        btn_box.addWidget(btn_save)
        lay.addLayout(btn_box)

        def _do_purge():
            days = ret_combo.currentData()
            if days == 0:
                QMessageBox.information(dlg, "Retention Setting", "Retention is set to 'Keep Forever (0 Days)'. No records will be purged.")
                return
            from ..security.security_manager import SecurityManager
            sec = SecurityManager(Path(__file__).parent.parent)
            history = self.config.get_history()
            retained, purged = sec.enforce_history_retention(history, days)
            if purged > 0:
                self.config._save_history(retained)
                self._refresh_history()
                QMessageBox.information(dlg, "Purge Complete", f"✓ Successfully purged {purged} expired unpinned record(s) older than {days} days.")
            else:
                QMessageBox.information(dlg, "Purge Complete", f"No unpinned records older than {days} days found.")

        def _do_save():
            new_days = ret_combo.currentData()
            new_redact = cb_redact.isChecked()
            self.config.set("security", {
                "encrypt_keys": True,
                "history_retention_days": new_days,
                "telemetry_enabled": True,
                "log_redaction": new_redact
            })
            if hasattr(self, 'retention_combo'):
                r_idx = self.retention_combo.findData(new_days)
                if r_idx >= 0:
                    self.retention_combo.setCurrentIndex(r_idx)
            if hasattr(self, 'cb_log_redaction'):
                self.cb_log_redaction.setChecked(new_redact)
            self.config.enforce_retention()
            self._refresh_history()
            dlg.accept()

        btn_purge.clicked.connect(_do_purge)
        btn_save.clicked.connect(_do_save)
        dlg.exec()

    def _test_api(self):
        from ..config import sanitize_api_key
        key = sanitize_api_key(self.api_key_input.text())
        if not key:
            self.api_status_label.setText("❌ Please enter or paste your Gemini API key first.")
            self.api_status_label.setStyleSheet("color: #EF4444; border: none;")
            return

        self.api_key_input.setText(key)
        self.btn_test_api.setEnabled(False)
        self.btn_test_api.setText("⏳ Testing...")
        self.api_status_label.setText("⏳ Testing connection to Google Gemini API (verifying models & latency)...")
        self.api_status_label.setStyleSheet("color: #38BDF8; border: none;")

        model_code = self.model_combo.itemData(self.model_combo.currentIndex()) or self.model_combo.currentText().split()[0]
        gemini_test_model = model_code if str(model_code).startswith("gemini-") else "gemini-2.5-flash"
        self.gemini.set_model(gemini_test_model)

        def _bg_test():
            ok, msg = self.gemini.test_connection(key)
            self.api_test_finished.emit(ok, msg, key)

        threading.Thread(target=_bg_test, daemon=True, name="SettingsApiTest").start()

    def _on_api_test_result(self, ok: bool, msg: str, key: str):
        self.btn_test_api.setEnabled(True)
        self.btn_test_api.setText("⚡ Test & Save")
        if ok:
            # Automatically persist and activate valid key immediately!
            self.config.set_api_key(key)
            self.gemini.set_api_key(key)
            self.gemini.warm_connection()
            self.api_status_label.setText(f"✅ {msg} — Key automatically saved & activated!")
            self.api_status_label.setStyleSheet("color: #10B981; font-weight: 600; border: none;")
            self.settings_applied.emit()
        else:
            self.api_status_label.setText(f"❌ {msg}")
            self.api_status_label.setStyleSheet("color: #EF4444; border: none;")

    def _toggle_mic_test(self):
        if self.test_recorder and self.test_recorder.is_recording:
            self._stop_mic_test()
        else:
            self._start_mic_test()

    def _start_mic_test(self):
        dev_idx = self.mic_combo.currentData()
        self.test_recorder = AudioRecorder(on_amplitude=self._on_test_amplitude)
        self.test_recorder.set_device(dev_idx)
        if self.test_recorder.start_recording():
            self.btn_test_mic.setText("Stop Test")
        else:
            QMessageBox.warning(self, "Mic Error", "Could not start microphone stream.")

    def _on_test_amplitude(self, amp: float):
        val = int(amp * 100)
        self.mic_level_bar.setValue(val)
        if hasattr(self, 'mic_level_label') and self.mic_level_label:
            self.mic_level_label.setText(f"{val}%")
            if val > 15:
                self.mic_level_label.setStyleSheet("color: #10B981; font-weight: bold; font-size: 12px;")
            else:
                self.mic_level_label.setStyleSheet("color: #94A3B8; font-size: 12px;")

    def _stop_mic_test(self):
        if self.test_recorder:
            self.test_recorder.stop_recording()
            self.test_recorder = None
        self.btn_test_mic.setText("🎙️ Test Microphone")
        self.mic_level_bar.setValue(0)
        if hasattr(self, 'mic_level_label') and self.mic_level_label:
            self.mic_level_label.setText("0%")
            self.mic_level_label.setStyleSheet("color: #94A3B8; font-size: 12px;")

    def save_settings(self):
        """Public alias for _save_settings to support programmatic saves and automated testing."""
        return self._save_settings()

    def _save_settings(self):
        self._stop_mic_test()

        # Invalidate cached authentication status on key changes
        try:
            from ..transformation.gemini_transform_service import GeminiTransformService
            GeminiTransformService.invalidate_auth_cache()
            from ..transcription.engine import UnifiedTranscriptionEngine
            UnifiedTranscriptionEngine.invalidate_auth_cache()
        except Exception:
            pass

        # Save to config
        from ..config import sanitize_api_key
        key = sanitize_api_key(self.api_key_input.text())
        self.api_key_input.setText(key)
        model_code = self.model_combo.itemData(self.model_combo.currentIndex()) or self.model_combo.currentText().split()[0]
        if not model_code or model_code == "auto":
            model_code = "gemini-2.5-flash"
        mode = "push_to_talk" if self.radio_ptt.isChecked() else "toggle"
        hotkey_disp = self.hotkey_btn.display_str
        hotkey_inter = self.hotkey_btn.internal_str
        prompt_disp = self.prompt_hotkey_btn.display_str
        prompt_inter = self.prompt_hotkey_btn.internal_str
        trans_disp = self.transform_hotkey_btn.display_str
        trans_inter = self.transform_hotkey_btn.internal_str
        recover_disp = getattr(self, "recover_hotkey_btn", None).display_str if hasattr(self, "recover_hotkey_btn") else "Shift + Alt + Z"
        recover_inter = getattr(self, "recover_hotkey_btn", None).internal_str if hasattr(self, "recover_hotkey_btn") else "<shift>+<alt>+z"

        # Hotkey conflict detection across all configured shortcuts
        assigned_hotkeys = [
            ("Main Dictation", hotkey_inter, hotkey_disp),
            ("AI Prompt Transformation", prompt_inter, prompt_disp),
            ("Universal Text Transformation", trans_inter, trans_disp),
            ("Paste Last Transcript", recover_inter, recover_disp),
        ]
        seen_hk: Dict[str, str] = {}
        for label, hk_int, hk_dsp in assigned_hotkeys:
            norm_hk = (hk_int or "").strip().lower()
            if not norm_hk:
                continue
            if norm_hk in seen_hk:
                QMessageBox.warning(
                    self,
                    "Hotkey Conflict Detected",
                    f"Shortcut '{hk_dsp}' is assigned to both '{seen_hk[norm_hk]}' and '{label}'.\n"
                    "Please choose distinct shortcuts before saving."
                )
                return
            seen_hk[norm_hk] = label

        preset = self.config.get("mode_preset", "clean_dictation")
        custom_prompt = self.custom_prompt_edit.toPlainText().strip()

        vocab_raw = self.vocab_input.text()
        vocab = [v.strip() for v in vocab_raw.split(",") if v.strip()]

        dev_idx = self.mic_combo.currentData()
        dev_name = self.mic_combo.currentText()

        # Batch all configuration updates to avoid redundant disk I/O and OneDrive file locking
        updates: Dict[str, Any] = {}

        # Secure key persistence (Windows DPAPI)
        self.config.set_api_key(key)
        if key.startswith("gsk_"):
            updates["groq_api_key"] = key
            os.environ["GROQ_API_KEY"] = key
        if hasattr(self, 'groq_key_input'):
            g_key = sanitize_api_key(self.groq_key_input.text())
            updates["groq_api_key"] = g_key
            if g_key:
                os.environ["GROQ_API_KEY"] = g_key
            elif "GROQ_API_KEY" in os.environ:
                del os.environ["GROQ_API_KEY"]
        self.gemini.set_api_key(key)
        self.gemini.warm_connection()

        # Model / Router
        if model_code == "auto":
            updates["model_mode"] = "auto"
            updates["model_name"] = "gemini-3.5-flash"
        else:
            updates["model_mode"] = model_code
            updates["model_name"] = model_code
        self._update_active_model_status_display(model_code)

        if hasattr(self, 'whisper_model_combo'):
            wm_idx = self.whisper_model_combo.currentIndex()
            if wm_idx == 2:
                updates["whisper_model"] = "tiny.en"
            elif wm_idx == 1:
                updates["whisper_model"] = "base.en"
            else:
                updates["whisper_model"] = "small.en"

        # Hotkeys
        updates["hotkey_mode"] = mode
        updates["hotkey_display"] = hotkey_disp
        updates["hotkey"] = hotkey_inter
        updates["prompt_hotkey_display"] = prompt_disp
        updates["prompt_hotkey"] = prompt_inter
        updates["transform_hotkey_display"] = trans_disp
        updates["transform_hotkey"] = trans_inter
        updates["recover_hotkey_display"] = recover_disp
        updates["recover_hotkey"] = recover_inter

        # Add to shortcut histories in-memory
        for h_key, disp, inter in (
            ("voice_hotkey_history", hotkey_disp, hotkey_inter),
            ("prompt_hotkey_history", prompt_disp, prompt_inter),
            ("transform_hotkey_history", trans_disp, trans_inter)
        ):
            cur_hist = self.config.get(h_key, [])
            cur_hist = [h for h in cur_hist if h.get("internal") != inter]
            cur_hist.insert(0, {"display": disp, "internal": inter})
            updates[h_key] = cur_hist[:8]

        # Active Profile
        active_prof = self.profile_combo.currentData()
        updates["active_profile"] = active_prof

        # Security & Privacy Settings (runs seamlessly in background)
        sec_cfg = self.config.get("security", {})
        ret_days = self.retention_combo.currentData() if (hasattr(self, 'retention_combo') and self.retention_combo) else sec_cfg.get("history_retention_days", 30)
        log_red = self.cb_log_redaction.isChecked() if (hasattr(self, 'cb_log_redaction') and self.cb_log_redaction) else sec_cfg.get("log_redaction", True)
        updates["security"] = {
            "encrypt_keys": True,
            "history_retention_days": ret_days,
            "telemetry_enabled": True,
            "log_redaction": log_red
        }

        # Custom Prompt & Saved Prompts
        target_p_id = getattr(self, '_editing_prompt_id', None)
        if hasattr(self, 'saved_prompts_combo') and self.saved_prompts_combo:
            c_data = self.saved_prompts_combo.currentData()
            if c_data:
                target_p_id = c_data
                self.config.set_active_saved_prompt(c_data)
                id_to_preset = {
                    "clean_dictation_custom": "clean_dictation",
                    "smart_polish_custom": "smart_polish",
                    "code_dev_custom": "code_assistant",
                    "prompt_enhancer": "clean_dictation"
                }
                preset = id_to_preset.get(c_data, "clean_dictation")
            else:
                preset = "clean_dictation"
        else:
            preset = "clean_dictation"

        p_title = self.prompt_title_input.text().strip()
        custom_prompt = self.custom_prompt_edit.toPlainText().strip()
        if p_title and custom_prompt and getattr(self, '_editing_prompt_id', None):
            # Only save edits to the custom prompt being actively created/edited
            saved_id = self.config.save_custom_prompt(p_title, custom_prompt, prompt_id=self._editing_prompt_id, set_active=False)
            self._editing_prompt_id = saved_id

        if preset == "prompt_enhancer":
            preset = "clean_dictation"
        updates["mode_preset"] = preset
        if custom_prompt:
            updates["custom_prompt"] = custom_prompt
        elif target_p_id:
            active_p = self.config.get_active_saved_prompt()
            if active_p and active_p.get("prompt"):
                updates["custom_prompt"] = active_p["prompt"]
        updates["custom_vocabulary"] = vocab
        updates["auto_paste"] = self.cb_auto_paste.isChecked()
        updates["play_sounds"] = self.cb_sounds.isChecked()
        updates["auto_prompt_conversion"] = self.cb_auto_prompt.isChecked()
        start_win = self.cb_start_with_windows.isChecked()
        updates["start_with_windows"] = start_win
        try:
            from ..config import setup_windows_startup
            setup_windows_startup(start_win)
        except Exception as e:
            logger.warning(f"Could not update Windows startup: {e}")
        updates["input_device_index"] = dev_idx
        updates["input_device_name"] = dev_name

        if hasattr(self, 'cb_dsp_fan_filter') and self.cb_dsp_fan_filter:
            updates["dsp_fan_filter_enabled"] = self.cb_dsp_fan_filter.isChecked()
        if hasattr(self, 'cb_dsp_noise_gate') and self.cb_dsp_noise_gate:
            updates["dsp_noise_gate_enabled"] = self.cb_dsp_noise_gate.isChecked()
        if hasattr(self, 'cb_offline_fallback') and self.cb_offline_fallback:
            updates["offline_fallback_enabled"] = self.cb_offline_fallback.isChecked()
        if hasattr(self, 'cb_whisper_mode') and self.cb_whisper_mode:
            wm = self.cb_whisper_mode.isChecked()
            updates["whisper_mode"] = wm
            if hasattr(self.main_app, 'recorder') and self.main_app.recorder:
                self.main_app.recorder.whisper_mode = wm
        if hasattr(self, 'cb_vision_guided') and self.cb_vision_guided:
            vg = self.cb_vision_guided.isChecked()
            updates["vision_guided_enabled"] = vg
            try:
                from app.intelligence.vision_engine import VisionEngine
                VisionEngine.set_enabled(vg)
                VisionEngine.set_vision_mode(vg)
            except Exception:
                pass
        if hasattr(self, 'cb_caret_context') and self.cb_caret_context:
            updates["caret_context_enabled"] = self.cb_caret_context.isChecked()
        if hasattr(self, 'cb_auto_learner') and self.cb_auto_learner:
            updates["auto_learn_enabled"] = self.cb_auto_learner.isChecked()
        if hasattr(self, 'cleanup_level_combo') and self.cleanup_level_combo:
            updates["cleanup_level"] = self.cleanup_level_combo.currentData() or "light"
        if hasattr(self, 'writing_style_combo') and self.writing_style_combo:
            updates["writing_style"] = self.writing_style_combo.currentData() or "auto"

        if hasattr(self, 'lang_table') and self.lang_table:
            checked_langs = []
            for r in range(self.lang_table.rowCount()):
                item = self.lang_table.item(r, 0)
                if item and item.checkState() == Qt.CheckState.Checked:
                    name = item.data(Qt.ItemDataRole.UserRole)
                    if name:
                        checked_langs.append(name)
            if not checked_langs:
                checked_langs = ["English"]
            updates["selected_languages"] = checked_langs

        if hasattr(self, 'cb_auto_cost_mode') and self.cb_auto_cost_mode:
            updates["auto_cost_mode"] = self.cb_auto_cost_mode.isChecked()

        # Single atomic disk commit for all updates (prevents OneDrive lock storms and GUI freeze)
        self.config.update_many(updates)
        self.config.enforce_retention()

        self.gemini.set_api_key(key)
        self.gemini.set_model(model_code)

        # Allow GUI events to process so UI never freezes or shows white screen
        QApplication.processEvents()

        # Refresh all views immediately so changes appear instantly without closing or restart
        self._refresh_saved_prompts()
        self._refresh_history()
        self._refresh_cost_stats()
        self._refresh_dictionary()
        self._refresh_snippets()
        self._refresh_vocab_table()
        self._on_profile_combo_changed()
        self._on_vocab_test_changed(self.vocab_test_input.text())
        self._populate_languages_table()

        # Emit live settings applied signal to main coordinator
        self.settings_applied.emit()
        QApplication.processEvents()

        # Provide immediate visual confirmation without closing window
        self.btn_save.setText("✓ Settings Saved & Applied!")
        self.btn_save.setStyleSheet("background-color: #10B981; color: white; font-weight: bold;")
        self.save_status_label.setText(f"✅ Active: {hotkey_disp} ({mode})")

        QTimer.singleShot(2500, lambda: [
            self.btn_save.setText("💾 Save & Apply Changes"),
            self.btn_save.setStyleSheet("")
        ])
        self.btn_save.setStyleSheet("background-color: #10B981; color: white; font-weight: bold;")
        self.save_status_label.setText(f"✅ Active: {hotkey_disp} ({mode})")

        QTimer.singleShot(2500, lambda: [
            self.btn_save.setText("💾 Save & Apply Changes"),
            self.btn_save.setStyleSheet("")
        ])

    def _restart_app(self):
        """Saves current settings and immediately restarts Gemini Flow cleanly without rebooting."""
        self._save_settings()
        self.save_status_label.setText("🔄 Restarting Gemini Flow...")
        self.save_status_label.setStyleSheet("color: #38BDF8; font-weight: 600; font-size: 13px;")
        QApplication.processEvents()

        if hasattr(self, 'main_app') and self.main_app and hasattr(self.main_app, 'restart_app'):
            self.main_app.restart_app()
        else:
            # Standalone launcher fallback
            try:
                import subprocess, sys
                launcher = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "main_standalone.py")
                DETACHED_PROCESS = 0x00000008
                CREATE_NO_WINDOW = 0x08000000
                subprocess.Popen([sys.executable, launcher], creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW, close_fds=True)
            except Exception as e:
                logger.error(f"Fallback restart spawn failed: {e}")
            self.close()

    def showEvent(self, event):
        if hasattr(self, 'live_sync_timer') and self.live_sync_timer and not self.live_sync_timer.isActive():
            self.live_sync_timer.start(2500)
        if not getattr(self, '_initial_load_done', False):
            self._load_values()
            self._initial_load_done = True
        super().showEvent(event)

    def _restore_window_state(self):
        """Restores window geometry, dimensions, and maximized state with display bounds validation."""
        try:
            state = self.config.get("settings_window_state", {})
            if not state:
                self.resize(780, 720)
                return

            x = state.get("x")
            y = state.get("y")
            w = state.get("width", 780)
            h = state.get("height", 720)
            is_max = bool(state.get("is_maximized", False))

            w = max(720, int(w))
            h = max(620, int(h))

            # Multi-monitor bounds validation: verify coordinates intersect visible screen
            coords_valid = False
            if x is not None and y is not None:
                pt = QPoint(int(x), int(y))
                for screen in QApplication.screens():
                    if screen.availableGeometry().contains(pt):
                        coords_valid = True
                        break

            if coords_valid:
                self.setGeometry(int(x), int(y), w, h)
            else:
                # Center on primary screen if coordinates are invalid or monitor disconnected
                primary = QApplication.primaryScreen()
                if primary:
                    geo = primary.availableGeometry()
                    cx = geo.x() + (geo.width() - w) // 2
                    cy = geo.y() + (geo.height() - h) // 2
                    self.setGeometry(cx, cy, w, h)
                else:
                    self.resize(w, h)

            if is_max:
                QTimer.singleShot(0, self.showMaximized)
        except Exception as ex:
            logger.error(f"Error restoring window state: {ex}")
            self.resize(780, 720)

    def _save_window_state(self):
        """Serializes current window geometry and maximized state to configuration."""
        try:
            is_max = self.isMaximized()
            state = {
                "is_maximized": is_max
            }
            if is_max:
                prev = self.config.get("settings_window_state", {})
                state["x"] = prev.get("x", self.normalGeometry().x())
                state["y"] = prev.get("y", self.normalGeometry().y())
                state["width"] = max(720, prev.get("width", self.normalGeometry().width()))
                state["height"] = max(620, prev.get("height", self.normalGeometry().height()))
            else:
                state["x"] = self.x()
                state["y"] = self.y()
                state["width"] = max(720, self.width())
                state["height"] = max(620, self.height())

            self.config.set("settings_window_state", state)
            logger.debug(f"Saved window state: {state}")
        except Exception as ex:
            logger.error(f"Error saving window state: {ex}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_debounce_save_timer') and not self.isMaximized():
            self._debounce_save_timer.start(250)

    def moveEvent(self, event):
        super().moveEvent(event)
        if hasattr(self, '_debounce_save_timer') and not self.isMaximized():
            self._debounce_save_timer.start(250)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            if hasattr(self, '_debounce_save_timer'):
                self._debounce_save_timer.start(250)

    def closeEvent(self, event):
        self._stop_mic_test()
        # Auto-persist API key if user typed or pasted a new key and simply closed the window
        try:
            from ..config import sanitize_api_key
            raw_k = self.api_key_input.text().strip()
            cleaned_k = sanitize_api_key(raw_k)
            if cleaned_k and cleaned_k != self.config.get_api_key():
                self.config.set_api_key(cleaned_k)
                self.gemini.set_api_key(cleaned_k)
                self.gemini.warm_connection()
                self.settings_applied.emit()
        except Exception as e:
            logger.debug(f"Auto-save on close note: {e}")

        if hasattr(self, 'live_sync_timer') and self.live_sync_timer:
            self.live_sync_timer.stop()
        if hasattr(self, '_debounce_save_timer') and self._debounce_save_timer.isActive():
            self._debounce_save_timer.stop()
        self._save_window_state()
        super().closeEvent(event)

    def _retranscribe_last_recording(self):
        if hasattr(self.main_app, "retranscribe_last_recording"):
            self.main_app.retranscribe_last_recording()

    def _on_test_cmd_changed(self):
        from app.commands import COMMAND_MAP
        cmd_id = self.cmd_test_combo.currentData()
        if cmd_id in COMMAND_MAP:
            cmd = COMMAND_MAP[cmd_id]
            self.txt_test_cmd_input.setText(cmd.sample_input)
            self.txt_test_cmd_output.clear()
            self.lbl_cmd_validation_status.setText(f"Loaded sample for {cmd.name}")

    def _run_interactive_command_test(self):
        from app.commands import COMMAND_MAP
        from app.config import sanitize_api_key
        from app.transformation.gemini_transform_service import GeminiTransformService

        cmd_id = self.cmd_test_combo.currentData()
        if cmd_id not in COMMAND_MAP:
            return
        cmd = COMMAND_MAP[cmd_id]
        inp = self.txt_test_cmd_input.toPlainText().strip()
        if not inp:
            self.lbl_cmd_validation_status.setText("⚠️ Please enter sample input.")
            return

        key_override = sanitize_api_key(self.api_key_input.text()) if hasattr(self, "api_key_input") else ""
        self.lbl_cmd_validation_status.setText("⏳ Running Gemini command & validator...")
        self.lbl_cmd_validation_status.setStyleSheet("color: #38BDF8; font-weight: 700;")
        self.btn_run_test_cmd.setEnabled(False)

        def _worker():
            try:
                service = getattr(self.main_app, "gemini_transform_service", None)
                if service is None:
                    service = GeminiTransformService(config_manager=self.config, api_key=key_override)
                res = service.execute_command_category(
                    cmd=cmd,
                    payload=inp,
                    api_key_override=key_override,
                )
                out_or_err = res.text if res.success else (res.error_message or f"{cmd.name} failed.")
                self.command_test_finished.emit(bool(res.success), out_or_err, inp, cmd)
            except Exception as e:
                self.command_test_finished.emit(False, str(e), inp, cmd)

        import threading
        threading.Thread(target=_worker, daemon=True, name="InteractiveCommandTest").start()

    def _on_interactive_command_test_result(self, success: bool, out_or_err: str, inp: str, cmd: object):
        self.btn_run_test_cmd.setEnabled(True)
        if success:
            self.txt_test_cmd_output.setText(out_or_err)
            is_valid, reason = cmd.validator(inp, out_or_err)
            if is_valid:
                self.lbl_cmd_validation_status.setText("✅ Passed Validator (Gemini API)")
                self.lbl_cmd_validation_status.setStyleSheet("color: #10B981; font-weight: 700;")
            else:
                self.lbl_cmd_validation_status.setText(f"⚠️ Validator note: {reason}")
                self.lbl_cmd_validation_status.setStyleSheet("color: #F59E0B; font-weight: 700;")
        else:
            self.txt_test_cmd_output.setText(f"Error: {out_or_err}")
            self.lbl_cmd_validation_status.setText("❌ Gemini API Error")
            self.lbl_cmd_validation_status.setStyleSheet("color: #EF4444; font-weight: 700;")
