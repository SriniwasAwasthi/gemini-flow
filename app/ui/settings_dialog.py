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

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject, QDate, QSize, QEvent, QPoint, QRect, QThread
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget, QLabel,
    QLineEdit, QPushButton, QComboBox, QRadioButton, QButtonGroup,
    QCheckBox, QTextEdit, QListWidget, QListWidgetItem, QProgressBar,
    QMessageBox, QFrame, QScrollArea, QApplication, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QListView,
    QInputDialog, QDialogButtonBox, QSizePolicy, QTreeWidget,
    QTreeWidgetItem, QMenu, QCalendarWidget, QStyledItemDelegate,
    QSplitter, QStackedWidget, QStyle, QStyleOptionViewItem, QLayout
)
from PyQt6.QtGui import (
    QFont, QFontMetrics, QColor, QIcon, QAction, QTextDocument, QTextOption, QTextCursor, QPainter,
    QLinearGradient, QBrush, QPen, QKeySequence, QShortcut
)
from .luxury_theme import (
    ToggleSwitch, SegmentedControl, SegmentedVUMeter,
    CommandPaletteDialog,
    LUXURY_DARK_STYLE, LUXURY_LIGHT_STYLE, svg_icon, svg_pixmap
)
from pynput import keyboard

from ..audio_recorder import AudioRecorder
from ..text_injector import TextInjector
from ..router.model_router import MODEL_REGISTRY, ModelRouter
from ..profiles.profile_manager import ProfileManager, BUILTIN_PROFILES
from ..vocabulary.vocab_engine import (
    VocabularyEngine,
    VocabularyEntry,
    DEFAULT_CATEGORIES,
    parse_aliases,
    infer_vocab_category,
    normalize_vocab_category,
)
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
from ..config import extract_snippet_triggers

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
    Prevents popup dropdowns from instantly snapping shut on mouse-release,
    closes immediately when an item is clicked/selected, and ignores accidental
    mouse-wheel scrolling while the dropdown is closed.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self._popup_open_time = 0.0
        self._item_activated = False
        self._view_filter_installed = False
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(16)
        self.activated.connect(self._mark_item_activated)

    def _mark_item_activated(self, _index: int = -1):
        self._item_activated = True

    def eventFilter(self, obj, event):
        if event is not None and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            self._item_activated = True
        return super().eventFilter(obj, event)

    def wheelEvent(self, event):
        if self.view() is not None and self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()

    def showPopup(self):
        import time
        self._item_activated = False
        self._popup_open_time = time.time()
        if not self._view_filter_installed and self.view() is not None and self.view().viewport() is not None:
            self.view().viewport().installEventFilter(self)
            self._view_filter_installed = True
        super().showPopup()

    def hidePopup(self):
        import time
        # Guard against phantom instant (<140ms) dismissal only when no item was interacted with
        if not self._item_activated and (time.time() - self._popup_open_time < 0.14):
            return
        self._item_activated = False
        super().hidePopup()

DARK_STYLE = """
QDialog {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #080C14, stop:0.5 #0B0F19, stop:1 #080C14);
    color: #F8FAFC;
    font-family: 'Century', 'Times New Roman', serif;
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
QLabel#heroBannerTitle { color: #FFFFFF; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 17px; font-weight: 800; }
QLabel#heroBannerSubtitle { color: #94A3B8; font-family: 'Times New Roman', 'Century', serif; font-size: 12px; }
QLabel#heroBannerQuote { color: #CBD5E1; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; font-style: italic; }
QTextEdit#historyDetailText, QTextEdit#showcaseOutputEdit {
    background-color: #0B1120;
    color: #F8FAFC;
    font-family: 'Times New Roman', 'Century', serif;
    border: 1px solid #334155;
    border-radius: 8px;
}
QLabel#blueSectionHeader, QLabel#blueSectionTitle {
    color: #38BDF8;
    font-family: 'Century', 'Bell MT', 'Times New Roman', serif;
    font-weight: 700;
    font-size: 15px;
    border: none;
    background: transparent;
}
QLabel#sidebarBrandTitle {
    color: #FFFFFF;
    font-family: 'Bell MT', 'Century', 'Times New Roman', serif;
    font-weight: 800;
    font-size: 16px;
}
QLabel#waveSlogan {
    color: #38BDF8;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
}
QLabel#descLabel { color: #94A3B8; font-family: 'Times New Roman', 'Century', serif; }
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
    font-family: 'Century', 'Times New Roman', serif;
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
    font-family: 'Comic Sans MS', 'Century', sans-serif;
    font-size: 11px;
    background: #0F172A;
    border: 1px solid #334155;
    padding: 7px 12px;
    border-radius: 6px;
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
    font-family: 'Century', 'Times New Roman', serif;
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
    font-family: 'Century', 'Times New Roman', serif;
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
    font-family: 'Times New Roman', 'Century', serif;
    border: 1.5px solid #CBD5E1;
    border-radius: 8px;
}
QLabel#blueSectionHeader, QLabel#blueSectionTitle {
    color: #0284C7;
    font-family: 'Century', 'Bell MT', 'Times New Roman', serif;
    font-weight: 700;
    font-size: 15px;
    border: none;
    background: transparent;
}
QLabel#sidebarBrandTitle {
    color: #0284C7;
    font-family: 'Bell MT', 'Century', 'Times New Roman', serif;
    font-weight: 800;
    font-size: 16px;
}
QLabel#waveSlogan {
    color: #0284C7;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
}
QLabel#heroBannerTitle { color: #000000; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 17px; font-weight: 800; }
QLabel#heroBannerSubtitle { color: #334155; font-family: 'Times New Roman', 'Century', serif; font-size: 12px; }
QLabel#heroBannerQuote { color: #0284C7; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; font-style: italic; }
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
    font-family: 'Century', 'Times New Roman', serif;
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
    font-family: 'Comic Sans MS', 'Century', sans-serif;
    font-size: 11px;
    font-weight: 600;
    background: #EFF6FF;
    border: 1.5px solid #93C5FD;
    padding: 7px 12px;
    border-radius: 6px;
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
    font-family: 'Century', 'Times New Roman', serif;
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

# Override with Linear / Apple / Stripe luxury obsidian & alabaster themes
DARK_STYLE = LUXURY_DARK_STYLE.replace("{CHECK_ICON}", _CHECK_ICON).replace("{RADIO_ICON}", _RADIO_ICON).replace("{CHEVRON_DOWN}", _CHEVRON_DOWN).replace("{CHEVRON_DOWN_HOVER}", _CHEVRON_DOWN_HOVER)
LIGHT_STYLE = LUXURY_LIGHT_STYLE.replace("{CHECK_ICON}", _CHECK_ICON).replace("{RADIO_ICON}", _RADIO_ICON).replace("{CHEVRON_DOWN}", _CHEVRON_DOWN_LIGHT).replace("{CHEVRON_DOWN_HOVER}", _CHEVRON_DOWN_HOVER)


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


class FlowLayout(QLayout):
    """Responsive wrapping flow layout for inline pill chips and diff previews."""

    def __init__(self, parent=None, margin: int = 0, h_spacing: int = 6, v_spacing: int = 6):
        super().__init__(parent)
        self.setContentsMargins(margin, margin, margin, margin)
        self._h_space = h_spacing
        self._v_space = v_spacing
        self._items = []

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def clear_widgets(self):
        while self._items:
            item = self._items.pop()
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0
        for item in self._items:
            sz = item.sizeHint()
            next_x = x + sz.width() + self._h_space
            if next_x - self._h_space > eff.right() and line_h > 0:
                x = eff.x()
                y = y + line_h + self._v_space
                next_x = x + sz.width() + self._h_space
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), sz))
            x = next_x
            line_h = max(line_h, sz.height())
        return y + line_h - rect.y() + m.bottom()


class TactileModeCard(QFrame):
    """Clickable Raycast/Linear-style mode selection card synced with a QRadioButton."""

    def __init__(self, radio: QRadioButton, title: str, subtitle: str, parent=None):
        super().__init__(parent)
        self.radio = radio
        self.setObjectName("modeCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)

        self.radio.setText("")
        self.radio.setFixedWidth(22)
        lay.addWidget(self.radio, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        self.lbl_title = QLabel(title, self)
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setStyleSheet("font-family: 'Century', 'Bell MT', serif; font-size: 13.5px; font-weight: 700; border: none; background: transparent;")
        self.lbl_sub = QLabel(subtitle, self)
        self.lbl_sub.setObjectName("descLabel")
        self.lbl_sub.setWordWrap(True)
        self.lbl_sub.setStyleSheet("font-family: 'Times New Roman', 'Century', serif; font-size: 12px; border: none; background: transparent;")
        text_col.addWidget(self.lbl_title)
        text_col.addWidget(self.lbl_sub)
        lay.addLayout(text_col, 1)

        self.radio.toggled.connect(self._sync_active_style)
        self._sync_active_style(self.radio.isChecked())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.radio.setChecked(True)
        super().mousePressEvent(event)

    def _sync_active_style(self, checked: bool):
        self.setProperty("active", "true" if checked else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


class HotkeyCaptureSignals(QObject):
    key_combo_updated = pyqtSignal(str, str)  # display_str, internal_str
    hotkey_changed = pyqtSignal(str, str)     # finalized display_str, internal_str
    reserved_key_detected = pyqtSignal(str)   # warning text


class HotkeyCaptureButton(QPushButton):
    """
    Compact tactile 'Record Key' trigger button that listens to physical keyboard presses
    in real time while rendering clean keycap badges alongside it.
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

        self.setMinimumHeight(34)
        self.setMinimumWidth(112)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        font = QFont("Century", 10)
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
        self.signals.hotkey_changed.emit(display_str, internal_str)

    def _update_button_text(self):
        if self.is_recording:
            self.setText("Press Keys...")
            self.setIcon(QIcon())
            if self.is_light:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: #FEF3C7;
                        color: #92400E;
                        border: 1.5px solid #D97706;
                        border-radius: 8px;
                        padding: 6px 14px;
                        font-size: 12px;
                        font-weight: 700;
                    }
                """)
            else:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: rgba(245, 158, 11, 0.16);
                        color: #FDE047;
                        border: 1.5px solid #F59E0B;
                        border-radius: 8px;
                        padding: 6px 14px;
                        font-size: 12px;
                        font-weight: 700;
                    }
                """)
        else:
            self.setText("Record Key")
            self.setIcon(QIcon())
            if self.is_light:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: #F8FAFC;
                        color: #1E293B;
                        border: 1px solid #CBD5E1;
                        border-radius: 8px;
                        padding: 6px 14px;
                        font-size: 12px;
                        font-weight: 600;
                    }
                    QPushButton:hover {
                        background-color: #EEF2FF;
                        border-color: #6366F1;
                        color: #3730A3;
                    }
                """)
            else:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: rgba(255, 255, 255, 0.055);
                        color: #E2E8F0;
                        border: 1px solid rgba(255, 255, 255, 0.12);
                        border-radius: 8px;
                        padding: 6px 14px;
                        font-size: 12px;
                        font-weight: 600;
                    }
                    QPushButton:hover {
                        background-color: rgba(99, 102, 241, 0.20);
                        border-color: rgba(129, 140, 248, 0.6);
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
            self.setText("Reserved Key")
            self._is_current_reserved = False
            self.setStyleSheet("""
                QPushButton {
                    background-color: rgba(239, 68, 68, 0.18);
                    color: #FCA5A5;
                    border: 1.5px solid #EF4444;
                    border-radius: 8px;
                    padding: 6px 14px;
                    font-size: 12px;
                    font-weight: 700;
                }
            """)
            self.signals.hotkey_changed.emit(self.display_str, self.internal_str)
            QTimer.singleShot(2200, self._update_button_text)
            return

        if getattr(self, "_max_combo_disp", "") and getattr(self, "_max_combo_inter", ""):
            self.display_str = self._max_combo_disp
            self.internal_str = self._max_combo_inter
        self._update_button_text()
        self.signals.hotkey_changed.emit(self.display_str, self.internal_str)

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
            self.setText("Reserved Key")
            self.setStyleSheet("""
                QPushButton {
                    background-color: rgba(239, 68, 68, 0.18);
                    color: #FCA5A5;
                    border: 1.5px solid #EF4444;
                    border-radius: 8px;
                    padding: 6px 14px;
                    font-size: 12px;
                    font-weight: 700;
                }
            """)
            self.signals.reserved_key_detected.emit(f"⚠️ {disp} (Reserved Windows Key)")
        else:
            self.display_str = disp
            self.internal_str = inter
            self.setText("Release Keys...")
            self.signals.hotkey_changed.emit(disp, inter)


def _dialog_theme_style(parent) -> str:
    return LIGHT_STYLE if getattr(parent, "theme_mode", "dark") == "light" else DARK_STYLE


class DictEditDialog(QDialog):
    """Modal dialog for creating or editing a phonetic dictionary entry."""
    def __init__(self, spoken: str = "", replacement: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Dictionary Entry" if spoken else "Add Dictionary Entry")
        self.setMinimumSize(480, 240)
        is_light = (getattr(parent, "theme_mode", "dark") == "light")
        self.setStyleSheet(LIGHT_STYLE if is_light else DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        desc = QLabel("Teach Gemini Flow how you want specific names, acronyms, or misheard words to be spelled.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 12px;")
        layout.addWidget(desc)

        layout.addWidget(QLabel("Spoken / Misheard Phrase (What speech-to-text might hear):"))
        self.spoken_input = QLineEdit(self)
        self.spoken_input.setPlaceholderText("e.g. Kubernetes, antiquee, Wisper...")
        self.spoken_input.setText(spoken)
        self.spoken_input.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {'#0F172A' if is_light else '#FFFFFF'}; padding: 8px 10px;"
        )
        layout.addWidget(self.spoken_input)

        layout.addWidget(QLabel("Target Replacement Spelling (What you actually want typed):"))
        self.replacement_input = QLineEdit(self)
        self.replacement_input.setPlaceholderText("e.g. Kubernetes, antiqui, Wispr...")
        self.replacement_input.setText(replacement)
        self.replacement_input.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {'#0284C7' if is_light else '#38BDF8'}; padding: 8px 10px;"
        )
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
    """Modal dialog for creating or editing a voice quick text expansion with one or more voice triggers."""
    def __init__(
        self,
        trigger: str = "",
        content: str = "",
        triggers: Optional[List[str]] = None,
        focus_new_trigger: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        initial_triggers: List[str] = []
        seen_init: set = set()
        for raw_t in (list(triggers or []) + ([trigger] if trigger else [])):
            t_clean = str(raw_t or "").strip()
            if t_clean and t_clean not in seen_init:
                seen_init.add(t_clean)
                initial_triggers.append(t_clean)

        is_edit = bool(initial_triggers or content.strip())
        self.setWindowTitle("Edit Quick Text" if is_edit else "Add Quick Text")
        self.setMinimumSize(560, 470)
        self.setStyleSheet(_dialog_theme_style(parent))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        trig_hdr = QHBoxLayout()
        trig_hdr.addWidget(QLabel("Voice Trigger Phrases (One per line — speak any to expand):"))
        trig_hdr.addStretch()
        self.trigger_count_pill = QLabel("0 triggers", self)
        self.trigger_count_pill.setObjectName("statScopeBadge")
        trig_hdr.addWidget(self.trigger_count_pill)
        layout.addLayout(trig_hdr)

        self.triggers_edit = QTextEdit(self)
        self.triggers_edit.setAcceptRichText(False)
        self.triggers_edit.setTabChangesFocus(True)
        self.triggers_edit.setMinimumHeight(115)
        self.triggers_edit.setMaximumHeight(165)
        self.triggers_edit.setPlaceholderText(
            "Enter one or more voice triggers (one per line), e.g.\n"
            "My protfolio\n"
            "my protfolio\n"
            "My portfolio.\n"
            "my portfolio.\n"
            "my profile"
        )
        init_text = "\n".join(initial_triggers)
        if focus_new_trigger and init_text:
            init_text += "\n"
        self.triggers_edit.setPlainText(init_text)
        self.triggers_edit.textChanged.connect(self._update_trigger_count_badge)
        layout.addWidget(self.triggers_edit)

        tip_lbl = QLabel("All voice triggers above share and paste the exact same Expanded Text below.", self)
        tip_lbl.setObjectName("descLabel")
        tip_lbl.setStyleSheet("font-size: 11px;")
        layout.addWidget(tip_lbl)

        layout.addWidget(QLabel("Expanded Text (What gets pasted):"))
        self.content_edit = QTextEdit(self)
        self.content_edit.setAcceptRichText(False)
        self.content_edit.setPlaceholderText("Enter the full text, profile, template, or links to expand...")
        self.content_edit.setPlainText(content)
        layout.addWidget(self.content_edit, 1)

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

        self._update_trigger_count_badge()
        if focus_new_trigger:
            self.triggers_edit.setFocus()
            self.triggers_edit.moveCursor(QTextCursor.MoveOperation.End)

    def _parsed_triggers(self) -> List[str]:
        triggers: List[str] = []
        seen: set = set()
        for line in self.triggers_edit.toPlainText().splitlines():
            t = line.strip()
            if t and t not in seen:
                seen.add(t)
                triggers.append(t)
        return triggers

    def _update_trigger_count_badge(self):
        count = len(self._parsed_triggers())
        self.trigger_count_pill.setText(f"{count} trigger" if count == 1 else f"{count} triggers")

    def _validate_and_accept(self):
        if not self._parsed_triggers():
            QMessageBox.warning(self, "Missing Trigger", "Please enter at least one voice trigger phrase.")
            return
        if not self.content_edit.toPlainText().strip():
            QMessageBox.warning(self, "Missing Content", "Please enter the expanded text.")
            return
        self.accept()

    def get_data(self) -> Dict[str, Any]:
        triggers = self._parsed_triggers()
        content = self.content_edit.toPlainText().strip()
        return {
            "trigger": triggers[0] if triggers else "",
            "triggers": triggers,
            "content": content,
            "text": content,
        }


class VocabEditDialog(QDialog):
    """Modal dialog for creating or editing a Personal AI Vocabulary entry."""
    def __init__(
        self,
        canonical: str = "",
        aliases: str = "",
        category: str = "Technical",
        enabled: bool = True,
        notes: str = "",
        parent=None,
        auto_categorize: bool = True,
    ):
        super().__init__(parent)
        self._is_edit_mode = bool(canonical and canonical.strip())
        self._user_selected_category = self._is_edit_mode or (not auto_categorize)
        self.setWindowTitle("Edit Vocabulary Term" if self._is_edit_mode else "Add Vocabulary Term")
        self.setMinimumSize(500, 380)
        is_light = (getattr(parent, "theme_mode", "dark") == "light")
        self.setStyleSheet(LIGHT_STYLE if is_light else DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        desc = QLabel("Define canonical terms, technical acronyms, or proper names with their spoken phonetic variants.")
        desc.setObjectName("descLabel")
        desc.setStyleSheet("font-size: 12px;")
        layout.addWidget(desc)

        layout.addWidget(QLabel("Canonical Term (Exact spelling to output):"))
        self.canonical_input = QLineEdit(self)
        self.canonical_input.setPlaceholderText("e.g. TypeScript, PyTorch, LeetCode, FastAPI...")
        self.canonical_input.setText(canonical)
        self.canonical_input.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {'#0284C7' if is_light else '#38BDF8'}; padding: 8px 10px;"
        )
        layout.addWidget(self.canonical_input)

        layout.addWidget(QLabel("Spoken Aliases / Phonetic Variants (comma separated):"))
        self.aliases_input = QLineEdit(self)
        self.aliases_input.setPlaceholderText("e.g. types script, type script, ts (separate with commas or semicolons)")
        self.aliases_input.setText(aliases)
        layout.addWidget(self.aliases_input)

        layout.addWidget(QLabel("Category:"))
        self.category_combo = SafeComboBox(self)
        # self.category_combo uses native view
        self.category_combo.addItems(DEFAULT_CATEGORIES)
        norm_cat = normalize_vocab_category(category) or "Technical"
        idx = self.category_combo.findText(norm_cat, Qt.MatchFlag.MatchFixedString)
        if idx >= 0:
            self.category_combo.setCurrentIndex(idx)
        self.category_combo.activated.connect(self._on_category_user_selected)
        layout.addWidget(self.category_combo)

        layout.addWidget(QLabel("Notes / Context (Optional):"))
        self.notes_input = QLineEdit(self)
        self.notes_input.setPlaceholderText("e.g. Senior dev tech stack, founder name...")
        self.notes_input.setText(notes)
        layout.addWidget(self.notes_input)

        self.cb_enabled = QCheckBox("Enabled (Active in prompt priming && auto-normalization)")
        self.cb_enabled.setChecked(enabled)
        layout.addWidget(self.cb_enabled)

        if not self._is_edit_mode and auto_categorize:
            self.canonical_input.textChanged.connect(self._auto_suggest_category)
            self.aliases_input.textChanged.connect(self._auto_suggest_category)
            self.notes_input.textChanged.connect(self._auto_suggest_category)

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

    def _on_category_user_selected(self, _index: int = -1):
        self._user_selected_category = True

    def _auto_suggest_category(self):
        if self._user_selected_category:
            return
        suggested = infer_vocab_category(
            self.canonical_input.text().strip(),
            parse_aliases(self.aliases_input.text()),
            self.notes_input.text().strip(),
            fallback="Technical",
        )
        idx = self.category_combo.findText(suggested, Qt.MatchFlag.MatchFixedString)
        if idx >= 0 and self.category_combo.currentIndex() != idx:
            self.category_combo.blockSignals(True)
            self.category_combo.setCurrentIndex(idx)
            self.category_combo.blockSignals(False)

    def _validate_and_accept(self):
        if not self.canonical_input.text().strip():
            QMessageBox.warning(self, "Missing Term", "Please enter the canonical term.")
            return
        self.accept()

    def get_data(self) -> Dict[str, Any]:
        raw_aliases = parse_aliases(self.aliases_input.text())
        cat_text = normalize_vocab_category(self.category_combo.currentText()) or "Technical"
        return {
            "canonical_term": self.canonical_input.text().strip(),
            "aliases": raw_aliases,
            "category": cat_text,
            "enabled": self.cb_enabled.isChecked(),
            "notes": self.notes_input.text().strip()
        }


class PromptResultDialog(QDialog):
    """Spacious modal dialog that displays the generated AI prompt with easy copy."""
    def __init__(self, prompt_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("✨ Generated AI Prompt")
        self.setMinimumSize(640, 480)
        is_light = (getattr(parent, "theme_mode", "dark") == "light")
        self.setStyleSheet(LIGHT_STYLE if is_light else DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        header = QLabel("✨ Your Optimized AI Prompt is Ready!", self)
        header.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {'#0284C7' if is_light else '#38BDF8'};")
        layout.addWidget(header)

        sub = QLabel("Formatted for ChatGPT, Claude, Gemini, or IDEs. Automatically copied to clipboard.", self)
        sub.setObjectName("descLabel")
        sub.setStyleSheet("font-size: 12px;")
        layout.addWidget(sub)

        self.prompt_view = QTextEdit(self)
        self.prompt_view.setReadOnly(True)
        self.prompt_view.setPlainText(prompt_text)
        self.prompt_view.setStyleSheet(
            f"background-color: {'#F8FAFC' if is_light else '#0B1120'}; "
            f"color: {'#0F172A' if is_light else '#F8FAFC'}; "
            f"border: 1px solid {'#CBD5E1' if is_light else '#334155'}; "
            "border-radius: 8px; padding: 12px; font-size: 13.5px; font-family: 'Times New Roman', 'Century', serif;"
        )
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
        is_light = (getattr(parent, "theme_mode", "dark") == "light")
        self.setStyleSheet(LIGHT_STYLE if is_light else DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        title = QLabel("✏️ Set Custom Transcript Title", self)
        title.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {'#0284C7' if is_light else '#38BDF8'};")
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
        self.title_input.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {'#0F172A' if is_light else '#FFFFFF'}; padding: 8px 10px;"
        )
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
        is_light = (getattr(parent, "theme_mode", "dark") == "light")
        self.setStyleSheet(LIGHT_STYLE if is_light else DARK_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        header = QLabel("📅 Select Date to Filter", self)
        header.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {'#0284C7' if is_light else '#38BDF8'};")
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


class NavigableTableWidget(QTableWidget):
    """
    Keyboard-friendly QTableWidget whose Up/Down/Home/End/PageUp/PageDown keys
    traverse strictly across visible rows in display order, keep row selection
    synchronized, and scroll minimally within its viewport.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def visible_rows(self) -> List[int]:
        """Returns row indices that are currently visible (not hidden by filters)."""
        return [r for r in range(self.rowCount()) if not self.isRowHidden(r)]

    def select_visible_row(self, target_row: int) -> None:
        """Synchronizes current cell, full-row selection, and viewport visibility."""
        if target_row < 0 or target_row >= self.rowCount():
            return
        self.setCurrentCell(target_row, 0)
        self.selectRow(target_row)
        idx = self.model().index(target_row, 0)
        if idx.isValid():
            self.scrollTo(idx, QAbstractItemView.ScrollHint.EnsureVisible)

    def ensure_visible_selection(self) -> None:
        """Selects the first visible row when current row is unset or filtered out."""
        visible = self.visible_rows()
        if not visible:
            self.clearSelection()
            self.setCurrentCell(-1, -1)
            return
        curr = self.currentRow()
        if curr not in visible:
            self.select_visible_row(visible[0])

    def _navigate_rows(self, step: int) -> bool:
        visible = self.visible_rows()
        if not visible:
            return True
        curr = self.currentRow()
        if curr in visible:
            pos = visible.index(curr)
            target = visible[max(0, min(len(visible) - 1, pos + step))]
        else:
            target = visible[0] if step >= 0 else visible[-1]
        self.select_visible_row(target)
        return True

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if not self.hasFocus():
            self.setFocus(Qt.FocusReason.MouseFocusReason)

    def keyPressEvent(self, event):
        if QApplication.activePopupWidget() is not None:
            event.ignore()
            return
        if self.state() == QAbstractItemView.State.EditingState:
            super().keyPressEvent(event)
            return
        key = event.key()
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            if key in (
                Qt.Key.Key_Down,
                Qt.Key.Key_Up,
                Qt.Key.Key_Home,
                Qt.Key.Key_End,
                Qt.Key.Key_PageDown,
                Qt.Key.Key_PageUp,
            ):
                event.ignore()
                return
            super().keyPressEvent(event)
            return
        nav_steps = {
            Qt.Key.Key_Down: 1,
            Qt.Key.Key_Up: -1,
            Qt.Key.Key_PageDown: 5,
            Qt.Key.Key_PageUp: -5,
        }
        if key in nav_steps:
            self._navigate_rows(nav_steps[key])
            event.accept()
            return
        if key == Qt.Key.Key_Home:
            visible = self.visible_rows()
            if visible:
                self.select_visible_row(visible[0])
            event.accept()
            return
        if key == Qt.Key.Key_End:
            visible = self.visible_rows()
            if visible:
                self.select_visible_row(visible[-1])
            event.accept()
            return
        super().keyPressEvent(event)


class HistoryTreeWidget(QTreeWidget):
    """
    Accessible QTreeWidget for dictation history that navigates strictly across
    visible transcript entries in visual order, skips non-selectable group headings,
    keeps selection/focus synchronized, and scrolls minimally within its own viewport.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("historyTree")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def visible_entry_items(self) -> List[QTreeWidgetItem]:
        """Returns all visible, selectable history entry leaf items in visual display order."""
        items: List[QTreeWidgetItem] = []
        root = self.invisibleRootItem()
        for i in range(root.childCount()):
            top_item = root.child(i)
            if top_item.isHidden():
                continue
            top_data = top_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(top_data, dict):
                items.append(top_item)
                continue
            if not top_item.isExpanded():
                continue
            for j in range(top_item.childCount()):
                leaf = top_item.child(j)
                if not leaf.isHidden() and isinstance(leaf.data(0, Qt.ItemDataRole.UserRole), dict):
                    items.append(leaf)
        return items

    def _navigate_entries(self, step: int) -> bool:
        leaves = self.visible_entry_items()
        if not leaves:
            return True

        curr = self.currentItem()
        if curr is None:
            sel = self.selectedItems()
            curr = sel[0] if sel else None

        idx = -1
        if curr is not None:
            for i, item in enumerate(leaves):
                if item is curr:
                    idx = i
                    break

        if idx == -1:
            # If focus/current was on a group heading, resolve relative to its visual position
            target = leaves[0] if step > 0 else leaves[-1]
            if curr is not None and not isinstance(curr.data(0, Qt.ItemDataRole.UserRole), dict):
                root = self.invisibleRootItem()
                curr_top_idx = root.indexOfChild(curr)
                if curr_top_idx >= 0:
                    if step > 0:
                        for leaf in leaves:
                            parent = leaf.parent()
                            if parent is not None and root.indexOfChild(parent) >= curr_top_idx:
                                target = leaf
                                break
                    else:
                        rev_match = None
                        for leaf in leaves:
                            parent = leaf.parent()
                            if parent is not None and root.indexOfChild(parent) < curr_top_idx:
                                rev_match = leaf
                        if rev_match is not None:
                            target = rev_match
                        else:
                            target = leaves[0]
        else:
            next_idx = max(0, min(len(leaves) - 1, idx + step))
            target = leaves[next_idx]

        if target is not self.currentItem() or target not in self.selectedItems():
            self.setCurrentItem(target)
        self.scrollToItem(target, QAbstractItemView.ScrollHint.EnsureVisible)
        return True

    def keyPressEvent(self, event):
        if QApplication.activePopupWidget() is not None:
            event.ignore()
            return
        if self.state() == QAbstractItemView.State.EditingState:
            super().keyPressEvent(event)
            return
        key = event.key()
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Home, Qt.Key.Key_End):
                event.ignore()
                return
            super().keyPressEvent(event)
            return
        if key == Qt.Key.Key_Down:
            self._navigate_entries(1)
            event.accept()
            return
        if key == Qt.Key.Key_Up:
            self._navigate_entries(-1)
            event.accept()
            return
        if key == Qt.Key.Key_Home:
            leaves = self.visible_entry_items()
            if leaves:
                if leaves[0] is not self.currentItem() or leaves[0] not in self.selectedItems():
                    self.setCurrentItem(leaves[0])
                self.scrollToItem(leaves[0], QAbstractItemView.ScrollHint.EnsureVisible)
            event.accept()
            return
        if key == Qt.Key.Key_End:
            leaves = self.visible_entry_items()
            if leaves:
                if leaves[-1] is not self.currentItem() or leaves[-1] not in self.selectedItems():
                    self.setCurrentItem(leaves[-1])
                self.scrollToItem(leaves[-1], QAbstractItemView.ScrollHint.EnsureVisible)
            event.accept()
            return
        super().keyPressEvent(event)


class HistoryTranscriptDelegate(QStyledItemDelegate):
    """
    Delegate for crisp multi-line transcript rendering in Column 0 of the History QTreeWidget
    while keeping metadata columns (Application, Model, Time) cleanly single-line and readable.
    """
    def sizeHint(self, option, index):
        if not index.parent().isValid():
            return QSize(option.rect.width(), 34)
        if index.column() == 0:
            text = index.data(Qt.ItemDataRole.DisplayRole) or ""
            raw_w = option.widget.columnWidth(0) if option.widget else 0
            col_w = raw_w if raw_w >= 140 else 280
            doc = QTextDocument()
            t_font = QFont("Times New Roman", 10)
            doc.setDefaultFont(t_font)
            txt_opt = QTextOption()
            txt_opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            doc.setDefaultTextOption(txt_opt)
            doc.setTextWidth(max(160, col_w - 22))
            doc.setPlainText(text)

            line_height = QFontMetrics(t_font).lineSpacing()
            needed_h = int(doc.size().height())
            return QSize(max(160, col_w), max(46, line_height + 16, needed_h + 18))
        base = super().sizeHint(option, index)
        return QSize(base.width() + 14, max(46, base.height() + 12))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        if not index.parent().isValid() or index.column() != 0:
            super().paint(painter, option, index)
            return

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""

        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        painter.save()
        painter.setFont(QFont("Times New Roman", 10))
        is_light = opt.palette.text().color().lightness() < 128
        if opt.state & QStyle.StateFlag.State_Selected:
            painter.setPen(QColor("#1E1B4B") if is_light else QColor("#FFFFFF"))
        else:
            fg = index.data(Qt.ItemDataRole.ForegroundRole)
            if isinstance(fg, QBrush):
                painter.setPen(fg.color())
            elif isinstance(fg, QColor):
                painter.setPen(fg)
            else:
                painter.setPen(opt.palette.text().color())

        text_rect = opt.rect.adjusted(8, 7, -8, -7)
        painter.drawText(
            text_rect,
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )
        painter.restore()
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
        if not self.isVisible():
            return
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
    """Luxury Obsidian Soundwave Card with VAD status at bottom of sidebar."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebarWaveCard")
        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(6, 8, 6, 8)
        vbox.setSpacing(5)
        vbox.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.wave_canvas = NeonWaveCanvas(self)
        vbox.addWidget(self.wave_canvas)

        self.slogan = QLabel("16KHZ SILERO VAD READY", self)
        self.slogan.setObjectName("waveSlogan")
        self.slogan.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.slogan.setStyleSheet("""
            font-size: 9px;
            font-weight: 700;
            letter-spacing: 0.9px;
            border: none;
            background: transparent;
        """)
        vbox.addWidget(self.slogan)


class SidebarNavButton(QPushButton):
    """Luxury navigation pill button with monochrome SVG icon and 3px left accent."""
    def __init__(self, icon_key: str, label_str: str, index: int, parent=None):
        super().__init__(f"  {label_str}", parent)
        self.icon_key = icon_key
        self.index = index
        self.setFixedHeight(34)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(QFont("Century", 10, QFont.Weight.Medium))
        self.setIconSize(QSize(15, 15))
        self.is_active_state = False
        self.is_light_mode = False
        self.set_active(False)

    def set_theme(self, is_light: bool):
        self.is_light_mode = is_light
        self.set_active(self.is_active_state)

    def set_active(self, active: bool):
        self.is_active_state = active
        if active:
            icon_color = "#4F46E5" if self.is_light_mode else "#818CF8"
            self.setIcon(svg_icon(self.icon_key, icon_color, 15))
            if self.is_light_mode:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: #EEF2FF;
                        color: #1E1B4B;
                        border: 1px solid #C7D2FE;
                        border-left: 3px solid #4F46E5;
                        border-radius: 8px;
                        text-align: left;
                        padding-left: 10px;
                        font-weight: 600;
                        font-size: 12.5px;
                    }
                """)
            else:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: rgba(255, 255, 255, 0.065);
                        color: #FFFFFF;
                        border: 1px solid rgba(255, 255, 255, 0.09);
                        border-left: 3px solid #818CF8;
                        border-radius: 8px;
                        text-align: left;
                        padding-left: 10px;
                        font-weight: 600;
                        font-size: 12.5px;
                    }
                """)
        else:
            icon_color = "#64748B" if self.is_light_mode else "#7B8399"
            self.setIcon(svg_icon(self.icon_key, icon_color, 15))
            if self.is_light_mode:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: transparent;
                        color: #475569;
                        border: 1px solid transparent;
                        border-radius: 8px;
                        text-align: left;
                        padding-left: 12px;
                        font-weight: 500;
                        font-size: 12.5px;
                    }
                    QPushButton:hover {
                        background-color: #F1F5F9;
                        color: #0F172A;
                    }
                """)
            else:
                self.setStyleSheet("""
                    QPushButton {
                        background-color: transparent;
                        color: #949DB2;
                        border: 1px solid transparent;
                        border-radius: 8px;
                        text-align: left;
                        padding-left: 12px;
                        font-weight: 500;
                        font-size: 12.5px;
                    }
                    QPushButton:hover {
                        background-color: rgba(255, 255, 255, 0.045);
                        color: #F8FAFC;
                    }
                """)


class SettingsDialog(QDialog):
    settings_applied = pyqtSignal()
    api_test_finished = pyqtSignal(bool, str, str)  # (ok, msg, key)
    groq_api_test_finished = pyqtSignal(bool, str, str)  # (ok, msg, key)
    command_test_finished = pyqtSignal(bool, str, str, object)  # (ok, out_or_err, inp, cmd)
    benchmark_step = pyqtSignal(object, int)  # (result, step)
    benchmark_done = pyqtSignal(str)  # (model)
    audio_env_updated = pyqtSignal(object, bool)  # (env_dict, user_triggered)
    mic_test_started = pyqtSignal(bool, int)  # (ok, req_id)
    topology_hotplug_signal = pyqtSignal()

    def __init__(self, config_manager, gemini_engine, text_injector=None, main_app=None, parent=None):
        super().__init__(parent)
        self.config = config_manager
        self.gemini = gemini_engine
        self.text_injector = text_injector or TextInjector()
        self.main_app = main_app
        self.test_recorder = None
        self._pending_test_recorder = None
        self._mic_test_amp: float = 0.0
        self._mic_test_active: bool = False
        self._mic_test_starting: bool = False
        self._mic_test_req_id: int = 0
        self._last_mic_test_val: int = -1
        self._last_mic_test_hot: Optional[bool] = None
        self._mic_stream_op_lock = threading.Lock()
        self._mic_scan_in_flight: bool = False
        self.mic_test_timer = QTimer(self)
        self.mic_test_timer.setInterval(33)
        self.mic_test_timer.timeout.connect(self._update_mic_test_ui)

        # Connect background worker signals
        self.api_test_finished.connect(self._on_api_test_result)
        self.groq_api_test_finished.connect(self._on_groq_api_test_result)
        self.command_test_finished.connect(self._on_interactive_command_test_result)
        self.benchmark_step.connect(self._on_benchmark_step)
        self.benchmark_done.connect(self._on_benchmark_done)
        self.audio_env_updated.connect(self._on_audio_env_updated)
        self.mic_test_started.connect(self._on_mic_test_started)
        self.topology_hotplug_signal.connect(self._on_topology_hotplug_ui)
        try:
            from ..audio.device_detector import register_topology_change_callback
            register_topology_change_callback(self._emit_topology_hotplug)
        except Exception:
            pass

        # Advanced History Filter & Selection State
        self._history_search_query = ""
        self._history_filter_favorites = False
        self._history_filter_category = None  # "date", "model", "app", "transformation"
        self._history_filter_value = None
        self._selected_entry_id = None
        self._selected_entry_section = None

        # Live background sync state & timer (every 2.5 seconds)
        from ..config import HISTORY_FILE
        _init_history = self.config.get_history()
        self._last_history_mtime = HISTORY_FILE.stat().st_mtime if HISTORY_FILE.exists() else 0.0
        self._last_config_mtime = 0.0
        self._last_history_len = len(_init_history)
        self._last_top_id = _init_history[0].get("id", "") if _init_history else ""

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
        self._apply_window_icon(native_win32=False)
        self.setFont(QFont("Century", 10))
        self.setMinimumSize(1080, 680)
        self.theme_mode = self.config.get("theme_mode", "dark")

        # Debounce timer for geometry persistence (250ms)
        self._debounce_save_timer = QTimer(self)
        self._debounce_save_timer.setSingleShot(True)
        self._debounce_save_timer.setInterval(250)
        self._debounce_save_timer.timeout.connect(self._save_window_state)
        self._restore_window_state()

        self._deferred_history_loaded = False
        self._deferred_langs_loaded = False
        self._deferred_cost_loaded = False
        self._init_ui()
        self.setStyleSheet(LIGHT_STYLE if self.theme_mode == "light" else DARK_STYLE)
        self._load_values(defer_heavy_tabs=True)
        self._initial_load_done = True

    def _apply_window_icon(self, native_win32: bool = True):
        """Sets multi-resolution QIcon and Win32 WM_SETICON on the dialog handle."""
        try:
            root_dir = Path(__file__).resolve().parent.parent.parent
            ico_path = next(
                (p for p in (root_dir / "app_icon.ico", root_dir / "assets" / "app_icon.ico") if p.exists()),
                None,
            )
            png_path = next(
                (p for p in (root_dir / "app_icon.png", root_dir / "assets" / "app_icon.png") if p.exists()),
                None,
            )
            icon = QIcon()
            if ico_path:
                icon.addFile(str(ico_path))
            if png_path:
                icon.addFile(str(png_path))
            if not icon.isNull():
                self.setWindowIcon(icon)
                app_inst = QApplication.instance()
                if app_inst:
                    app_inst.setWindowIcon(icon)

            if native_win32 and ico_path and sys.platform == "win32":
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = int(self.winId())
                if hwnd:
                    cx_sm = user32.GetSystemMetrics(49) or 16
                    cy_sm = user32.GetSystemMetrics(50) or 16
                    cx_lg = user32.GetSystemMetrics(11) or 32
                    cy_lg = user32.GetSystemMetrics(12) or 32
                    h_sm = user32.LoadImageW(0, str(ico_path), 1, cx_sm, cy_sm, 0x0010)
                    h_lg = user32.LoadImageW(0, str(ico_path), 1, cx_lg, cy_lg, 0x0010)
                    if h_sm:
                        user32.SendMessageW(hwnd, 0x0080, 0, h_sm)
                    if h_lg:
                        user32.SendMessageW(hwnd, 0x0080, 1, h_lg)
        except Exception as e:
            logger.debug(f"SettingsDialog icon apply note: {e}")

    def _create_hero_banner(self, icon: str, title: str, subtitle: str, quote: str = "", quote_icon: str = "") -> QFrame:
        banner = QFrame(self)
        banner.setObjectName("tabHeroBanner")
        b_layout = QHBoxLayout(banner)
        b_layout.setContentsMargins(14, 10, 14, 10)
        b_layout.setSpacing(12)

        icon_key = icon if icon in ("api", "hotkeys", "cost", "vocab", "dictionary", "quick", "history", "ai", "audio", "key", "spark", "mic") else "spark"
        icon_container = QLabel(banner)
        icon_container.setFixedSize(38, 38)
        icon_container.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_container.setPixmap(svg_pixmap(icon_key, "#FFFFFF", 18))
        icon_container.setStyleSheet("""
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4F46E5, stop:1 #06B6D4);
            border-radius: 10px;
            border: 1px solid rgba(255, 255, 255, 0.20);
        """)
        b_layout.addWidget(icon_container)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        t_lbl = QLabel(title, banner)
        t_lbl.setObjectName("heroBannerTitle")
        t_lbl.setStyleSheet("font-family: 'Bell MT', 'Century', 'Times New Roman', serif; border: none; background: transparent;")
        text_box.addWidget(t_lbl)

        s_lbl = QLabel(subtitle, banner)
        s_lbl.setObjectName("heroBannerSubtitle")
        s_lbl.setWordWrap(True)
        s_lbl.setStyleSheet("font-family: 'Times New Roman', 'Century', serif; border: none; background: transparent;")
        text_box.addWidget(s_lbl)
        b_layout.addLayout(text_box, stretch=1)

        if quote:
            ql = QLabel(f'"{quote}"', banner)
            ql.setObjectName("heroBannerQuote")
            ql.setStyleSheet("font-family: 'Comic Sans MS', 'Century', sans-serif; border: none; background: transparent;")
            ql.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            b_layout.addWidget(ql)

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
        if hasattr(self, "btn_theme_toggle"):
            self.btn_theme_toggle.setText("Dark Mode" if is_light else "Light Mode")
            self.btn_theme_toggle.setIcon(svg_icon("moon" if is_light else "sun", "#475569" if is_light else "#CBD5E1", 14))
        for btn in getattr(self, "nav_buttons", []):
            if hasattr(btn, "set_theme"):
                btn.set_theme(is_light)
        for hk_name in ["hotkey_btn", "prompt_hotkey_btn", "transform_hotkey_btn", "recover_hotkey_btn"]:
            if hasattr(self, hk_name) and hasattr(getattr(self, hk_name), "set_theme"):
                getattr(self, hk_name).set_theme(is_light)
        for w in self.findChildren(ToggleSwitch):
            w.set_theme(is_light)
        for w in self.findChildren(SegmentedControl):
            w.set_theme(is_light)
        for w in self.findChildren(SegmentedVUMeter):
            w.set_theme(is_light)
        if hasattr(self, "cmd_palette_btn"):
            self.cmd_palette_btn.setIcon(svg_icon("search", "#64748B" if is_light else "#7C8499", 14))

        ico_col = "#475569" if is_light else "#CBD5E1"
        for btn_attr, ico_name in [
            ("btn_restart", "refresh"),
            ("btn_close", "close"),
            ("btn_undo_auto_learn", "undo"),
            ("btn_filter_by", "filter"),
            ("btn_history_retention", "lock"),
            ("btn_retranscribe_last", "mic"),
            ("btn_pin_selected", "pin"),
            ("btn_rename_selected", "edit"),
            ("btn_copy_selected", "copy"),
            ("btn_add_trigger_snippet", "plus"),
            ("btn_edit_snippet", "edit"),
            ("btn_test_mic", "mic"),
        ]:
            b = getattr(self, btn_attr, None)
            if b is not None:
                b.setIcon(svg_icon(ico_name, ico_col, 13))
        if hasattr(self, "btn_refresh_mics") and self.btn_refresh_mics:
            self.btn_refresh_mics.setIcon(svg_icon("refresh", "#0284C7" if is_light else "#7DD3FC", 13))

        if hasattr(self, "vision_privacy_notice") and self.vision_privacy_notice:
            self.vision_privacy_notice.setStyleSheet(
                "font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; color: #92400E; background: #FEF3C7; border: 1px solid #F59E0B; border-radius: 8px; padding: 8px 12px; margin-left: 50px;"
                if is_light
                else "font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; color: #FDE68A; background: rgba(245, 158, 11, 0.10); border: 1px solid rgba(245, 158, 11, 0.30); border-radius: 8px; padding: 8px 12px; margin-left: 50px;"
            )
        if hasattr(self, "dict_quick_test_output") and self.dict_quick_test_output:
            self.dict_quick_test_output.setStyleSheet(
                "color: #065F46; background: #ECFDF5; border: 1px solid #6EE7B7; border-radius: 10px; padding: 5px 12px; font-family: 'Century', 'Times New Roman', serif; font-size: 12px; font-weight: 600;"
                if is_light
                else "color: #6EE7B7; background: rgba(16, 185, 129, 0.12); border: 1px solid rgba(52, 211, 153, 0.35); border-radius: 10px; padding: 5px 12px; font-family: 'Century', 'Times New Roman', serif; font-size: 12px; font-weight: 600;"
            )
        if hasattr(self, "_cost_kpi_widgets") and "cost" in self._cost_kpi_widgets:
            self._cost_kpi_widgets["cost"][0].setStyleSheet(
                f"color: {'#059669' if is_light else '#34D399'}; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 23px; font-weight: 700; border: none; background: transparent;"
            )
        if hasattr(self, "history_tree") and self.history_tree:
            pal = self.history_tree.palette()
            pal.setColor(pal.ColorRole.Highlight, QColor("#EEF2FF") if is_light else QColor(99, 102, 241, 42))
            self.history_tree.setPalette(pal)

        if getattr(self, "_initial_load_done", False):
            if hasattr(self, "vocab_table") and self.vocab_table:
                self._refresh_vocab_table()
                self._filter_vocab_table(self.vocab_search.text() if hasattr(self, "vocab_search") else "")
                if hasattr(self, "vocab_test_input"):
                    self._on_vocab_test_changed(self.vocab_test_input.text())
            if hasattr(self, "dict_table") and self.dict_table:
                self._refresh_dictionary()
                self._filter_dictionary(self.dict_search.text() if hasattr(self, "dict_search") else "")
            if hasattr(self, "snippet_table") and self.snippet_table:
                self._refresh_snippets()
            if hasattr(self, "history_tree") and self.history_tree:
                self._refresh_history()
            if hasattr(self, "lang_table") and self.lang_table:
                self._update_lang_status_badge()
            if hasattr(self, "mic_status_badge") and self.mic_status_badge:
                self._update_mic_specs_display()
            if hasattr(self, "cb_auto_cost_mode") and self.cb_auto_cost_mode:
                self._on_auto_cost_toggled(self.cb_auto_cost_mode.isChecked())

    def _on_tab_changed(self, idx: int):
        for i, btn in enumerate(getattr(self, "nav_buttons", [])):
            btn.set_active(i == idx)
        if hasattr(self, "tabs") and idx >= 0:
            tab_txt = self.tabs.tabText(idx).lower()
            if "history" in tab_txt and not getattr(self, "_deferred_history_loaded", True):
                self._deferred_history_loaded = True
                self._refresh_history()
            elif "cost" in tab_txt and not getattr(self, "_deferred_cost_loaded", True):
                self._deferred_cost_loaded = True
                self._refresh_cost_stats()
            elif "audio" in tab_txt and not getattr(self, "_deferred_langs_loaded", True):
                self._deferred_langs_loaded = True
                self._populate_languages_table()
            if "audio" not in tab_txt and (getattr(self, "_mic_test_active", False) or getattr(self, "_mic_test_starting", False) or getattr(self, "test_recorder", None) is not None):
                self._stop_mic_test()
            if QApplication.activePopupWidget() is None:
                fw = QApplication.focusWidget()
                tab_focus_targets = [
                    (
                        "vocabulary",
                        getattr(self, "vocab_table", None),
                        (getattr(self, "vocab_search", None), getattr(self, "vocab_test_input", None)),
                    ),
                    (
                        "dictionary",
                        getattr(self, "dict_table", None),
                        (getattr(self, "dict_search", None), getattr(self, "dict_quick_test_input", None)),
                    ),
                    (
                        "quick text",
                        getattr(self, "snippet_table", None),
                        (getattr(self, "snippet_search", None), getattr(self, "snippet_preview_text", None)),
                    ),
                    (
                        "history",
                        getattr(self, "history_tree", None),
                        (getattr(self, "history_search", None), getattr(self, "history_detail_text", None), getattr(self, "history_raw_detail_text", None)),
                    ),
                ]
                for keyword, list_widget, preserve_widgets in tab_focus_targets:
                    if keyword in tab_txt and list_widget is not None:
                        if isinstance(list_widget, NavigableTableWidget):
                            list_widget.ensure_visible_selection()
                        if fw is None or fw not in preserve_widgets:
                            list_widget.setFocus(Qt.FocusReason.TabFocusReason)
                        break

    def _open_command_palette(self):
        entries = [
            ("Go to API & Routing", "Section 01", lambda: self.tabs.setCurrentIndex(0)),
            ("Go to Hotkeys Mode", "Section 02", lambda: self.tabs.setCurrentIndex(1)),
            ("Go to Cost & Productivity", "Section 03", lambda: self.tabs.setCurrentIndex(2)),
            ("Go to Vocabulary Engine", "Section 04", lambda: self.tabs.setCurrentIndex(3)),
            ("Go to Custom Dictionary", "Section 05", lambda: self.tabs.setCurrentIndex(4)),
            ("Go to Quick Text", "Section 06", lambda: self.tabs.setCurrentIndex(5)),
            ("Go to History", "Section 07", lambda: self.tabs.setCurrentIndex(6)),
            ("Go to AI Dictation", "Section 08", lambda: self.tabs.setCurrentIndex(7)),
            ("Go to Audio Device", "Section 09", lambda: self.tabs.setCurrentIndex(8)),
            ("Toggle Obsidian Dark / Light Theme", "Appearance", self._toggle_theme),
            ("Test & Save Gemini API Key", "Action", self._test_api),
            ("Test Microphone Input", "Action", lambda: (self.tabs.setCurrentIndex(8), self._toggle_mic_test())),
            ("Save & Apply Changes", "Action", self._save_settings),
        ]
        dlg = CommandPaletteDialog(entries, is_light=(self.theme_mode == "light"), parent=self)
        dlg.exec()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        # Global Luxury Top Bar (Brand + Ctrl+K Command Palette + Engine Status Pill)
        top_bar = QFrame(self)
        top_bar.setObjectName("globalTopBar")
        top_bar.setFixedHeight(48)
        tb_lay = QHBoxLayout(top_bar)
        tb_lay.setContentsMargins(14, 6, 14, 6)
        tb_lay.setSpacing(10)

        brand_badge = QLabel(top_bar)
        brand_badge.setFixedSize(26, 26)
        brand_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_badge.setPixmap(svg_pixmap("spark", "#FFFFFF", 14))
        brand_badge.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #6366F1, stop:1 #22D3EE); "
            "border-radius: 7px; border: none;"
        )
        tb_lay.addWidget(brand_badge)

        tb_title = QLabel("Gemini Flow", top_bar)
        tb_title.setObjectName("sidebarBrandTitle")
        tb_title.setStyleSheet("font-size: 13.5px; font-weight: 700; border: none; background: transparent;")
        tb_lay.addWidget(tb_title)

        tb_ver = QLabel("Enterprise", top_bar)
        tb_ver.setObjectName("milestoneBadge")
        tb_lay.addWidget(tb_ver)

        tb_lay.addStretch(1)

        self.cmd_palette_btn = QPushButton("Search commands, transcripts, or settings...    [Ctrl+K]", top_bar)
        self.cmd_palette_btn.setObjectName("cmdPaletteBtn")
        self.cmd_palette_btn.setMinimumWidth(340)
        self.cmd_palette_btn.setFixedHeight(32)
        self.cmd_palette_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cmd_palette_btn.setIcon(svg_icon("search", "#7C8499", 14))
        self.cmd_palette_btn.clicked.connect(self._open_command_palette)
        tb_lay.addWidget(self.cmd_palette_btn)

        tb_lay.addStretch(1)

        self.global_status_pill = QLabel("Engine Ready", top_bar)
        self.global_status_pill.setObjectName("globalStatusPill")
        tb_lay.addWidget(self.global_status_pill)

        layout.addWidget(top_bar)

        self._cmd_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self._cmd_shortcut.activated.connect(self._open_command_palette)

        # Main Body: Left Sidebar + Right Tabbed Stack
        main_body_layout = QHBoxLayout()
        main_body_layout.setSpacing(12)
        main_body_layout.setContentsMargins(0, 0, 0, 0)

        # 1. Left Vertical Navigation Sidebar (Grouped, Monochrome SVG Icons)
        self.sidebar_frame = QFrame(self)
        self.sidebar_frame.setObjectName("leftSidebar")
        self.sidebar_frame.setFixedWidth(216)
        sidebar_layout = QVBoxLayout(self.sidebar_frame)
        sidebar_layout.setContentsMargins(10, 10, 10, 10)
        sidebar_layout.setSpacing(2)

        self.nav_buttons = []
        nav_groups = [
            ("WORKSPACE", [
                ("api", "API General", 0),
                ("hotkeys", "Hotkeys Mode", 1),
                ("cost", "Cost Productivity", 2),
                ("history", "History", 6),
            ]),
            ("INTELLIGENCE", [
                ("vocab", "Vocabulary Engine", 3),
                ("dictionary", "Custom Dictionary", 4),
                ("quick", "Quick Text", 5),
                ("ai", "AI Dictation", 7),
            ]),
            ("CAPTURE", [
                ("audio", "Audio Device", 8),
            ]),
        ]

        # Build buttons indexed 0..8 matching self.tabs order
        buttons_by_idx = {}
        for group_title, items in nav_groups:
            grp_lbl = QLabel(group_title, self.sidebar_frame)
            grp_lbl.setObjectName("navGroupLabel")
            sidebar_layout.addWidget(grp_lbl)
            for icon_key, title_str, tab_idx in items:
                btn = SidebarNavButton(icon_key, title_str, tab_idx, self.sidebar_frame)
                btn.clicked.connect(lambda checked=False, i=tab_idx: self.tabs.setCurrentIndex(i))
                buttons_by_idx[tab_idx] = btn
                sidebar_layout.addWidget(btn)

        self.nav_buttons = [buttons_by_idx[i] for i in range(9)]

        sidebar_layout.addStretch()

        # Bottom Sidebar Soundwave Card
        self.sidebar_wave_card = SidebarWaveCard(self.sidebar_frame)
        sidebar_layout.addWidget(self.sidebar_wave_card)

        main_body_layout.addWidget(self.sidebar_frame)

        # 2. Right Content Panel (QTabWidget with invisible tab bar)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("contentTabs")
        self.tabs.tabBar().setVisible(False)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.tabs.addTab(self._create_general_tab(), "API_General")
        self.tabs.addTab(self._create_hotkeys_tab(), "Hotkeys_Mode")
        self.tabs.addTab(self._create_cost_tab(), "Cost_Productivity")
        self.tabs.addTab(self._create_vocabulary_tab(), "Vocabulary Engine")
        self.tabs.addTab(self._create_dictionary_tab(), "Custom Dictionary")
        self.tabs.addTab(self._create_snippets_tab(), "Quick Text")
        self.tabs.addTab(self._create_history_tab(), "History")
        self.tabs.addTab(self._create_ai_tab(), "AI Dictation")
        self.tabs.addTab(self._create_audio_tab(), "Audio Device")

        if self.nav_buttons:
            self.nav_buttons[0].set_active(True)

        main_body_layout.addWidget(self.tabs, stretch=1)
        layout.addLayout(main_body_layout)

        # Bottom Action Bar
        btn_box = QHBoxLayout()
        self.btn_theme_toggle = QPushButton("Light Mode" if self.theme_mode == "dark" else "Dark Mode", self)
        self.btn_theme_toggle.setObjectName("secondaryBtn")
        self.btn_theme_toggle.setMinimumHeight(36)
        self.btn_theme_toggle.setToolTip("Toggle between Obsidian Dark and Light Mode")
        self.btn_theme_toggle.clicked.connect(self._toggle_theme)
        btn_box.addWidget(self.btn_theme_toggle)

        self.save_status_label = QLabel("", self)
        self.save_status_label.setStyleSheet("color: #10B981; font-weight: 600; font-size: 12.5px; padding-left: 8px; border: none; background: transparent;")
        btn_box.addWidget(self.save_status_label)
        btn_box.addStretch()

        self.btn_save = QPushButton("Save && Apply Changes", self)
        self.btn_save.setObjectName("saveBtn")
        self.btn_save.setIcon(svg_icon("check", "#FFFFFF", 14))
        self.btn_save.setMinimumHeight(36)
        self.btn_save.clicked.connect(self._save_settings)
        btn_box.addWidget(self.btn_save)

        self.btn_restart = QPushButton("Restart App", self)
        self.btn_restart.setObjectName("secondaryBtn")
        self.btn_restart.setIcon(svg_icon("refresh", "#CBD5E1", 14))
        self.btn_restart.setMinimumHeight(36)
        self.btn_restart.setToolTip("Saves changes and cleanly reloads Gemini Flow without rebooting Windows")
        self.btn_restart.clicked.connect(self._restart_app)
        btn_box.addWidget(self.btn_restart)

        self.btn_close = QPushButton("Close", self)
        self.btn_close.setObjectName("secondaryBtn")
        self.btn_close.setIcon(svg_icon("close", "#CBD5E1", 14))
        self.btn_close.setMinimumHeight(36)
        self.btn_close.clicked.connect(self.close)
        btn_box.addWidget(self.btn_close)

        layout.addLayout(btn_box)
        self._apply_theme()

    def _create_general_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#generalScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("generalScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)

        # Top Hero Banner Card
        layout.addWidget(self._create_hero_banner(
            icon="api",
            title="Google Gemini AI & Cloud Inference Engine",
            subtitle="Configure encrypted DPAPI API credentials, resilient multi-model failover routing, and core desktop behavior.",
            quote="Zero latency, infinite scale."
        ))

        # 1. API Key Credentials Card
        api_card = QFrame(self)
        api_card.setObjectName("apiCard")
        api_card_layout = QVBoxLayout(api_card)
        api_card_layout.setContentsMargins(16, 14, 16, 14)
        api_card_layout.setSpacing(10)

        api_header_layout = QHBoxLayout()
        api_label = QLabel("Google Gemini API Key", api_card)
        api_label.setObjectName("blueSectionHeader")
        api_header_layout.addWidget(api_label)
        dpapi_pill = QLabel("Windows DPAPI Encrypted", api_card)
        dpapi_pill.setObjectName("activePromptBadge")
        api_header_layout.addWidget(dpapi_pill)
        api_header_layout.addStretch()

        self.btn_get_api_key = QPushButton("Get Free API Key (AI Studio) ->", api_card)
        self.btn_get_api_key.setObjectName("secondaryBtn")
        self.btn_get_api_key.setIcon(svg_icon("key", "#93C5FD", 13))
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

        self.btn_toggle_key = QPushButton("Show", api_card)
        self.btn_toggle_key.setObjectName("secondaryBtn")
        self.btn_toggle_key.setIcon(svg_icon("eye", "#CBD5E1", 13))
        self.btn_toggle_key.clicked.connect(self._toggle_key_echo)
        key_box.addWidget(self.btn_toggle_key)

        self.btn_paste_key = QPushButton("Paste && Test", api_card)
        self.btn_paste_key.setObjectName("secondaryBtn")
        self.btn_paste_key.setIcon(svg_icon("paste", "#CBD5E1", 13))
        self.btn_paste_key.setToolTip("Paste API key from clipboard, sanitize, and test automatically")
        self.btn_paste_key.clicked.connect(self._paste_api_key)
        key_box.addWidget(self.btn_paste_key)

        self.btn_clear_key = QPushButton("Clear", api_card)
        self.btn_clear_key.setObjectName("secondaryBtn")
        self.btn_clear_key.setIcon(svg_icon("close", "#CBD5E1", 13))
        self.btn_clear_key.setToolTip("Clear API key")
        self.btn_clear_key.clicked.connect(self._clear_api_key)
        key_box.addWidget(self.btn_clear_key)

        self.btn_test_api = QPushButton("Test && Save", api_card)
        self.btn_test_api.setObjectName("saveBtn")
        self.btn_test_api.setIcon(svg_icon("spark", "#FFFFFF", 13))
        self.btn_test_api.setToolTip("Validates connection to Gemini API and automatically activates the key")
        self.btn_test_api.clicked.connect(self._test_api)
        key_box.addWidget(self.btn_test_api)
        api_card_layout.addLayout(key_box)

        self.api_status_label = QLabel("", api_card)
        self.api_status_label.setStyleSheet("border: none; font-size: 12px;")
        self.api_status_label.setWordWrap(True)
        api_card_layout.addWidget(self.api_status_label)

        # Groq LPU Whisper API Key Section
        sep_groq = QFrame(api_card)
        sep_groq.setObjectName("tabSeparator")
        sep_groq.setFixedHeight(1)
        api_card_layout.addWidget(sep_groq)

        groq_header_layout = QHBoxLayout()
        groq_label = QLabel("Groq API Key (Whisper Large V3 Turbo · Sub-250ms LPU)", api_card)
        groq_label.setObjectName("blueSectionHeader")
        groq_header_layout.addWidget(groq_label)
        groq_header_layout.addStretch()

        self.btn_get_groq_key = QPushButton("Get Free Groq Key ->", api_card)
        self.btn_get_groq_key.setObjectName("secondaryBtn")
        self.btn_get_groq_key.setIcon(svg_icon("key", "#93C5FD", 13))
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

        self.btn_toggle_groq_key = QPushButton("Show", api_card)
        self.btn_toggle_groq_key.setObjectName("secondaryBtn")
        self.btn_toggle_groq_key.setIcon(svg_icon("eye", "#CBD5E1", 13))
        self.btn_toggle_groq_key.clicked.connect(self._toggle_groq_key_echo)
        groq_key_box.addWidget(self.btn_toggle_groq_key)

        self.btn_paste_groq_key = QPushButton("Paste && Test", api_card)
        self.btn_paste_groq_key.setObjectName("secondaryBtn")
        self.btn_paste_groq_key.setIcon(svg_icon("paste", "#CBD5E1", 13))
        self.btn_paste_groq_key.setToolTip("Paste Groq API key from clipboard, sanitize, and test automatically")
        self.btn_paste_groq_key.clicked.connect(self._paste_groq_key)
        groq_key_box.addWidget(self.btn_paste_groq_key)

        self.btn_clear_groq_key = QPushButton("Clear", api_card)
        self.btn_clear_groq_key.setObjectName("secondaryBtn")
        self.btn_clear_groq_key.setIcon(svg_icon("close", "#CBD5E1", 13))
        self.btn_clear_groq_key.setToolTip("Clear Groq API key")
        self.btn_clear_groq_key.clicked.connect(self._clear_groq_key)
        groq_key_box.addWidget(self.btn_clear_groq_key)

        self.btn_test_groq_api = QPushButton("Test && Save", api_card)
        self.btn_test_groq_api.setObjectName("saveBtn")
        self.btn_test_groq_api.setIcon(svg_icon("spark", "#FFFFFF", 13))
        self.btn_test_groq_api.setToolTip("Validates connection to Groq API and automatically activates the key")
        self.btn_test_groq_api.clicked.connect(self._test_groq_api)
        groq_key_box.addWidget(self.btn_test_groq_api)
        api_card_layout.addLayout(groq_key_box)

        self.groq_status_label = QLabel("", api_card)
        self.groq_status_label.setStyleSheet("border: none; font-size: 12px;")
        self.groq_status_label.setWordWrap(True)
        api_card_layout.addWidget(self.groq_status_label)

        layout.addWidget(api_card)

        # 2. Primary Model & Whisper Configuration Card
        routing_card = QFrame(tab)
        routing_card.setObjectName("secCard")
        rc_lay = QVBoxLayout(routing_card)
        rc_lay.setContentsMargins(16, 14, 16, 14)
        rc_lay.setSpacing(10)

        model_row = QHBoxLayout()
        model_label = QLabel("Primary AI Model / Routing Mode:", routing_card)
        model_label.setObjectName("controlLabel")
        model_label.setMinimumWidth(215)
        model_row.addWidget(model_label)

        self.model_combo = SafeComboBox(self)
        mv = self.model_combo.view()
        mv.setTextElideMode(Qt.TextElideMode.ElideRight)
        mv.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        mv.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.model_combo.setMaxVisibleItems(10)
        for text, data in [
            ("Offline Whisper AI (Faster-Whisper int8 — Sub-300ms — Default Recommended)", "offline-whisper"),
            ("Groq Whisper Large V3 Turbo (Ultra-Low Latency < 0.25s — Groq LPU)", "groq-whisper-turbo"),
            ("Moonshine ONNX (Useful-Sensors Edge Speech — Sub-100ms CPU)", "moonshine-onnx"),
            ("gemini-2.5-flash (Dedicated Speech & Multimodal — Ultra Fast < 1.5s)", "gemini-2.5-flash"),
            ("gemini-3.5-flash-lite (Lowest Latency < 1.0s)", "gemini-3.5-flash-lite"),
            ("ollama-qwen3 (Ollama Qwen 3 1.7B — 100% Local GPU Offline Brain)", "ollama-qwen3")
        ]:
            self.model_combo.addItem(text, data)
        _diag_tips = {
            "offline-whisper": "Offline Whisper AI (Faster-Whisper INT8 CPU).\n- Status: Built-in local offline engine with small.en/base.en/tiny.en weights.\n- Recommendation: Reliable offline dictation without internet.",
            "groq-whisper-turbo": "Groq Whisper Large V3 Turbo (Ultra-Low Latency < 0.25s).\n- Status: Cloud LPU inference via Groq API (whisper-large-v3-turbo).\n- Setup: Requires GROQ_API_KEY in environment or Settings.",
            "moonshine-onnx": "Moonshine ONNX (Useful-Sensors Moonshine edge speech engine).\n- Status: Ultra-fast sub-100ms on-device ASR without GPU.\n- Setup: Supports models/moonshine/ local weights (rescues via Offline Whisper AI if weights are not found).",
            "gemini-2.5-flash": "Gemini 2.5 Flash (Multimodal Cloud Speech).\n- Status: High accuracy and natural formatting (< 1.5s).\n- Setup: Requires Google Gemini API key.",
            "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (Lowest Latency Cloud Speech).\n- Status: Fast sub-second transcription (< 1.0s).\n- Setup: Requires Google Gemini API key.",
            "ollama-qwen3": "Ollama Qwen 3 1.7B (100% Local GPU Offline Brain, ~1.4 GB, think: false).\n- Status: Local LLM text correction via Ollama.\n- Setup: Requires Ollama server running on http://127.0.0.1:11434 with 'ollama pull qwen3:1.7b'."
        }
        for _i in range(self.model_combo.count()):
            _d = self.model_combo.itemData(_i)
            if _d in _diag_tips:
                self.model_combo.setItemData(_i, _diag_tips[_d], Qt.ItemDataRole.ToolTipRole)

        self.model_combo.currentIndexChanged.connect(self._on_general_model_combo_changed)
        model_row.addWidget(self.model_combo, stretch=1)
        rc_lay.addLayout(model_row)

        whisper_box = QHBoxLayout()
        whisper_lbl = QLabel("Offline Whisper Engine Model:", routing_card)
        whisper_lbl.setObjectName("controlLabel")
        whisper_lbl.setMinimumWidth(215)
        whisper_box.addWidget(whisper_lbl)
        self.whisper_model_combo = SafeComboBox(self)
        self.whisper_model_combo.addItems([
            "small.en (Recommended — 2.8x Real-Time, Highest Accuracy)",
            "base.en (Fast — Standard Accuracy)",
            "tiny.en (Ultra-Fast — Lightweight)"
        ])
        whisper_box.addWidget(self.whisper_model_combo, stretch=1)
        rc_lay.addLayout(whisper_box)
        layout.addWidget(routing_card)

        # 3. Grouped Behavior & Startup Card (Apple Pill ToggleSwitches)
        behav_card = QFrame(tab)
        behav_card.setObjectName("secCard")
        bh_lay = QVBoxLayout(behav_card)
        bh_lay.setContentsMargins(16, 12, 16, 12)
        bh_lay.setSpacing(8)

        bh_hdr = QLabel("Behavior & Startup Preferences", behav_card)
        bh_hdr.setObjectName("blueSectionHeader")
        bh_lay.addWidget(bh_hdr)

        self.cb_auto_paste = ToggleSwitch("Automatically paste transcribed text into active cursor position", behav_card)
        bh_lay.addWidget(self.cb_auto_paste)

        self.cb_sounds = ToggleSwitch("Play subtle acoustic feedback cues on start, stop, and cancellation", behav_card)
        bh_lay.addWidget(self.cb_sounds)

        self.cb_start_with_windows = ToggleSwitch("Start Gemini Flow automatically when Windows starts (Recommended)", behav_card)
        bh_lay.addWidget(self.cb_start_with_windows)

        layout.addWidget(behav_card)
        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _create_hotkeys_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#hotkeyScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("hotkeyScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)

        # Header + Inline Escape Tip (red-marked top-right header area) + OS Key Guard Badge
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(12)
        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(2)
        hk_page_title = QLabel("Hotkeys & Trigger Modes", tab)
        hk_page_title.setObjectName("heroBannerTitle")
        hdr_col.addWidget(hk_page_title)
        hk_page_sub = QLabel("Global hardware keyboard triggers with 35ms Push-to-Talk watchdog", tab)
        hk_page_sub.setObjectName("descLabel")
        hk_page_sub.setWordWrap(True)
        hdr_col.addWidget(hk_page_sub)
        hdr_row.addLayout(hdr_col, 1)

        esc_info = QLabel("Tip: Press Escape (Esc) anytime during active recording to cancel and discard speech immediately.", tab)
        esc_info.setObjectName("escInfoLabel")
        esc_info.setWordWrap(True)
        esc_info.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        hdr_row.addWidget(esc_info, 2, Qt.AlignmentFlag.AlignVCenter)

        self.hotkey_guard_pill = QLabel("● OS Reserved Key Guard: ON", tab)
        self.hotkey_guard_pill.setObjectName("activePromptBadge")
        hdr_row.addWidget(self.hotkey_guard_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(hdr_row)

        # Tactile Dictation Mode Cards (Toggle vs Push-to-Talk)
        self.radio_toggle = QRadioButton()
        self.radio_ptt = QRadioButton()
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.radio_toggle)
        self.mode_group.addButton(self.radio_ptt)

        modes_row = QHBoxLayout()
        modes_row.setSpacing(12)
        self.mode_card_toggle = TactileModeCard(
            self.radio_toggle,
            "Toggle Mode (Hands-Free)",
            "Press hotkey once to start recording, press again to stop & paste.",
            tab,
        )
        self.mode_card_ptt = TactileModeCard(
            self.radio_ptt,
            "Push-to-Talk Mode (35ms Watchdog)",
            "Hold hotkey to capture speech, release to transcribe & paste.",
            tab,
        )
        modes_row.addWidget(self.mode_card_toggle, 1)
        modes_row.addWidget(self.mode_card_ptt, 1)
        layout.addLayout(modes_row)

        def _make_keybind_card(title: str, subtitle: str, btn_widget: HotkeyCaptureButton, presets_list: list):
            card = QFrame(tab)
            card.setObjectName("secCard")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(16, 14, 16, 14)
            c_lay.setSpacing(10)

            top = QHBoxLayout()
            top.setSpacing(12)
            tcol = QVBoxLayout()
            tcol.setSpacing(2)
            tl = QLabel(title, card)
            tl.setObjectName("blueSectionHeader")
            tcol.addWidget(tl)
            sl = QLabel(subtitle, card)
            sl.setObjectName("descLabel")
            sl.setWordWrap(True)
            tcol.addWidget(sl)
            top.addLayout(tcol, 1)

            keycap_host = QWidget(card)
            keycap_host.setObjectName("keycapHost")
            keycap_host.setStyleSheet("QWidget#keycapHost { background: transparent; border: none; }")
            keycap_lay = QHBoxLayout(keycap_host)
            keycap_lay.setContentsMargins(0, 0, 0, 0)
            keycap_lay.setSpacing(6)
            top.addWidget(keycap_host)
            top.addWidget(btn_widget)
            c_lay.addLayout(top)

            warn_lbl = QLabel("", card)
            warn_lbl.setVisible(False)
            warn_lbl.setStyleSheet(
                "color: #FCA5A5; background: rgba(239, 68, 68, 0.12); "
                "border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 7px; "
                "padding: 4px 10px; font-size: 11.5px; font-weight: 600;"
            )
            c_lay.addWidget(warn_lbl)

            p_host = QWidget(card)
            p_host.setObjectName("presetHost")
            p_host.setStyleSheet("QWidget#presetHost { background: transparent; border: none; }")
            p_row = FlowLayout(p_host, margin=0, h_spacing=6, v_spacing=6)
            plbl = QLabel("PRESETS:", p_host)
            plbl.setObjectName("navGroupLabel")
            plbl.setStyleSheet("padding: 4px 6px 0 0; font-size: 10px; font-weight: 700; letter-spacing: 0.7px; border: none; background: transparent;")
            p_row.addWidget(plbl)

            preset_btns = []
            for p_title, disp, inter in presets_list:
                pbtn = QPushButton(p_title, p_host)
                pbtn.setObjectName("presetHotkeyBtn")
                pbtn.setCursor(Qt.CursorShape.PointingHandCursor)
                pbtn.setMinimumHeight(28)
                pbtn.setProperty("preset_internal", inter.lower())
                pbtn.clicked.connect(lambda _, b=btn_widget, d=disp, i=inter: b.set_hotkey(d, i))
                p_row.addWidget(pbtn)
                preset_btns.append(pbtn)
            c_lay.addWidget(p_host)

            def _render_keycaps(disp_str: str, inter_str: str = ""):
                while keycap_lay.count():
                    item = keycap_lay.takeAt(0)
                    w = item.widget()
                    if w is not None:
                        w.deleteLater()
                parts = [p.strip() for p in (disp_str or "").split("+") if p.strip()]
                if not parts:
                    parts = ["Unassigned"]
                for idx, part in enumerate(parts):
                    if idx > 0:
                        plus = QLabel("+", keycap_host)
                        plus.setObjectName("keycapPlus")
                        plus.setFixedWidth(14)
                        plus.setAlignment(Qt.AlignmentFlag.AlignCenter)
                        plus.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                        keycap_lay.addWidget(plus)
                    cap = QLabel(part, keycap_host)
                    cap.setObjectName("keycapBadge")
                    cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    cap.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                    cap.ensurePolished()
                    cap.setMinimumWidth(max(32, cap.fontMetrics().horizontalAdvance(part) + 26))
                    keycap_lay.addWidget(cap)
                keycap_lay.activate()
                keycap_host.updateGeometry()

                norm_inter = (inter_str or btn_widget.internal_str or "").strip().lower()
                norm_disp = (disp_str or "").strip().lower()
                for pb in preset_btns:
                    is_match = (pb.property("preset_internal") == norm_inter) or (pb.text().strip().lower() == norm_disp)
                    pb.setProperty("active", "true" if is_match else "false")
                    pb.style().unpolish(pb)
                    pb.style().polish(pb)
                warn_lbl.setVisible(False)

            def _show_reserved(msg: str):
                warn_lbl.setText(msg)
                warn_lbl.setVisible(True)
                QTimer.singleShot(2600, lambda: warn_lbl.setVisible(False))

            btn_widget.signals.hotkey_changed.connect(_render_keycaps)
            btn_widget.signals.reserved_key_detected.connect(_show_reserved)
            _render_keycaps(btn_widget.display_str, btn_widget.internal_str)
            return card

        self.hotkey_btn = HotkeyCaptureButton("Ctrl + Win", "<ctrl>+<cmd>", self)
        layout.addWidget(_make_keybind_card(
            "Voice Dictation Shortcut",
            "Triggers instant speech-to-text at your active cursor",
            self.hotkey_btn,
            [
                ("Ctrl + Win", "Ctrl + Win", "<ctrl>+<cmd>"),
                ("Ctrl + Space", "Ctrl + Space", "<ctrl>+<space>"),
                ("F8", "F8", "f8"),
                ("Alt + Space", "Alt + Space", "<alt>+<space>"),
                ("Ctrl + Shift + V", "Ctrl + Shift + V", "<ctrl>+<shift>+v")
            ]
        ))

        self.prompt_hotkey_btn = HotkeyCaptureButton("Ctrl + Shift + P", "<ctrl>+<shift>+p", self)
        layout.addWidget(_make_keybind_card(
            "AI Prompt Transformation",
            "Converts spoken ideas into structured AI Engineering Prompts",
            self.prompt_hotkey_btn,
            [
                ("Ctrl + Shift + P", "Ctrl + Shift + P", "<ctrl>+<shift>+p"),
                ("Ctrl + Shift + L", "Ctrl + Shift + L", "<ctrl>+<shift>+l"),
                ("Ctrl + Alt + P", "Ctrl + Alt + P", "<ctrl>+<alt>+p"),
                ("Alt + P", "Alt + P", "<alt>+p"),
                ("F9", "F9", "f9")
            ]
        ))

        self.transform_hotkey_btn = HotkeyCaptureButton("Ctrl + Shift + T", "<ctrl>+<shift>+t", self)
        layout.addWidget(_make_keybind_card(
            "Universal Text Transformation",
            "Transforms highlighted text in any Windows application",
            self.transform_hotkey_btn,
            [
                ("Ctrl + Shift + T", "Ctrl + Shift + T", "<ctrl>+<shift>+t"),
                ("Ctrl + Alt + T", "Ctrl + Alt + T", "<ctrl>+<alt>+t"),
                ("Alt + T", "Alt + T", "<alt>+t"),
                ("F10", "F10", "f10")
            ]
        ))

        self.recover_hotkey_btn = HotkeyCaptureButton("Shift + Alt + Z", "<shift>+<alt>+z", self)
        layout.addWidget(_make_keybind_card(
            "Paste Last Transcript / Recovery",
            "Re-pastes your most recent dictation from the local safeguard buffer",
            self.recover_hotkey_btn,
            [
                ("Shift + Alt + Z", "Shift + Alt + Z", "<shift>+<alt>+z"),
                ("Ctrl + Alt + Z", "Ctrl + Alt + Z", "<ctrl>+<alt>+z"),
                ("Ctrl + Shift + V", "Ctrl + Shift + V", "<ctrl>+<shift>+v"),
                ("Alt + Shift + V", "Alt + Shift + V", "<alt>+<shift>+v")
            ]
        ))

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
                return False, f"Invalid API key ({resp.status_code}): Current Groq API key is not recognized. {err_detail}\nTip: Ensure your key is active at https://console.groq.com/keys"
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
            try:
                from ..transformation.gemini_transform_service import GeminiTransformService
                from ..transcription.engine import UnifiedTranscriptionEngine
                GeminiTransformService.invalidate_auth_cache()
                UnifiedTranscriptionEngine.invalidate_auth_cache()
            except Exception:
                pass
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
            ("Moonshine ONNX (Useful-Sensors Edge Speech — Sub-100ms CPU)", "moonshine-onnx"),
            ("gemini-2.5-flash (Dedicated Speech & Multimodal — Ultra Fast < 1.5s)", "gemini-2.5-flash"),
            ("gemini-3.5-flash-lite (Lowest Latency < 1.0s)", "gemini-3.5-flash-lite"),
            ("ollama-qwen3 (Ollama Qwen 3 1.7B — 100% Local GPU Offline Brain)", "ollama-qwen3")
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
                "4. ollama-qwen3 (Ollama Qwen 3 1.7B — 100% Local GPU Offline Brain)",
                "⚡ ~0.15s – 0.40s (Local LLM Refinement)",
                "Coupled with Faster-Whisper, sends transcripts to local Qwen 3 1.7B (think: false; or on-device AI Polish Brain with 0ms delay if daemon is offline) for grammar, tense & formatting.",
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
            "\"hey team we gotta delay the launch to friday cause database test failed also Alex will prepare the slides and keep budget under five grand\"",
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
                "Dear Team,\n\nWe need to postpone our project launch to Friday due to unresolved database test failures. Alex will prepare the presentation slides, and we will ensure the overall budget remains strictly under $5,000."
            ),
            (
                "2",
                "✍️ Fix Grammar",
                "Fix the grammar:\nFix grammar:\nCorrect grammar:\nProofread this:",
                "Zero hallucination. Strictly fixes spelling, typos, punctuation & phrasing.",
                "Hey team, we've got to delay the launch to Friday because database tests failed. Also, Alex will prepare the slides and keep the budget under five grand."
            ),
            (
                "3",
                "💻 Generate Code",
                "Generate code in Python:\nWrite a python script to:\nWrite code in [Lang]:",
                "Generates clean, runnable code with proper syntax, variables & comments.",
                "def handle_launch_update(db_test_passed: bool, budget: float, slide_assignee: str):\n    if not db_test_passed:\n        print('Database test failed. Rescheduling launch to Friday.')\n    print(f'Assigning presentation slides to: {slide_assignee}')\n    MAX_BUDGET = 5000.00\n    if budget < MAX_BUDGET:\n        print(f'Budget approved: ${budget:,.2f} is under cap.')\n\nhandle_launch_update(db_test_passed=False, budget=4500.00, slide_assignee='Alex')"
            ),
            (
                "4",
                "📋 Summarize / TLDR",
                "Summarize this:\nGive me a summary:\nTLDR:\nBrief summary of:",
                "Extracts key decisions, deliverables & bulleted action items.",
                "• Launch Status: Postponed to Friday due to database test failure.\n• Presentation: Alex assigned to prepare presentation slides.\n• Budget Limit: Strictly capped under $5,000 total expenditure."
            ),
            (
                "5",
                "✨ Create AI Prompt",
                "Turn this into a prompt:\nCreate a prompt from this:\nPrompt enhancer:",
                "Formats raw ideas into structured prompts with Role, Objective & Steps.",
                "Role: Technical Project Lead\nObjective: Coordinate launch postponement and stakeholder update.\nContext: Database test failure identified prior to release.\nInstructions:\n1. Update deployment schedule to Friday.\n2. Request slide deck from Alex.\n3. Audit project burn to ensure it remains <= $5,000."
            ),
            (
                "6",
                "💬 Make Casual",
                "Make this casual:\nMake it friendly:\nFriendly tone:",
                "Friendly, conversational tone for chats, Slack & social messaging.",
                "Hey everyone! Looks like we need to push the launch back to Friday since the database test ran into some snags. Alex is on slides, and we'll keep everything under $5k!"
            ),
            (
                "7",
                "✂️ Shorten / Concise",
                "Make this shorter:\nShorten this:\nMake it concise:\nTrim this:",
                "Cuts word count into punchy brevity while keeping core facts.",
                "Launch delayed to Friday: database test failed. Alex: prepare slides. Budget: under $5,000."
            ),
            (
                "8",
                "📖 Expand / Elaborate",
                "Expand this:\nElaborate on this:\nAdd more detail to:",
                "Adds explanatory depth, strategic context, and thorough prose.",
                "Team Update: Following comprehensive database test runs, critical regressions were identified that necessitate shifting our target deployment date to Friday. Alex will oversee slide preparations for executive review. Fiscal oversight remains active to ensure total burn stays well below the $5,000 ceiling."
            ),
            (
                "9",
                "💡 Explain Concept",
                "Explain this:\nWhat does this mean:\nBreak down this:",
                "Step-by-step educational explanations and operational breakdowns.",
                "This project update contains three operational components:\n1. Release Delay: Moving the target date to Friday allows engineering to stabilize failing database tests.\n2. Ownership: Alex is designated to build the deck for team alignment.\n3. Cost Control: A strict $5k spending limit is maintained."
            ),
            (
                "10",
                "🌐 Translate",
                "Translate this to Spanish:\nTranslate to German:\nTranslate to French:",
                "Accurate, natural translation into the requested target language.",
                "[Spanish Translation]:\nHola equipo, tenemos que retrasar el lanzamiento para el viernes porque la prueba de la base de datos falló. Además, Alex preparará las diapositivas y mantendrá el presupuesto por debajo de cinco mil dólares."
            ),
            (
                "11",
                "📧 Draft Email",
                "Create an email:\nDraft an email to team about:\nWrite an email:",
                "Complete email with Subject line, greeting, body, and sign-off.",
                "Subject: Project Launch Update & Friday Timeline\n\nHi Team,\n\nPlease be advised that our project launch is rescheduled to Friday due to database testing delays. Alex will lead the presentation prep, and all operations remain within our $5,000 budget cap.\n\nBest regards,\nProject Lead"
            ),
            (
                "12",
                "🐛 GitHub Issue",
                "Create a GitHub issue:\nNew GitHub issue:\nBug report for:",
                "Structured Markdown issue with Title, Description & Tasks.",
                "## [BUG] Database Test Failures Blocking Release\n\n### Summary\nLaunch postponed to Friday to resolve database test failures.\n\n### Tasks\n- [ ] Fix failing database tests\n- [ ] Alex: Finalize presentation deck\n- [ ] Confirm total project costs remain < $5,000"
            ),
            (
                "13",
                "🚀 GitHub PR",
                "Create a pull request:\nCreate PR:\nPR description for:",
                "Summary of Changes, Motivation & Testing Verification checklist.",
                "### Summary of Changes\n- Addresses database test blockers ahead of Friday release.\n- Added stakeholder slide assets by Alex.\n- Confirmed budget compliance (< $5,000)."
            ),
            (
                "14",
                "☑️ Task List",
                "Create task list:\nCreate action items:\nGenerate todo list:",
                "Extracts actionable checklist with check-boxes [ ].",
                "- [ ] Resolve failing database test suites\n- [ ] Reschedule release deployment to Friday\n- [ ] Alex: Prepare presentation slides\n- [ ] Verify budget remains below $5,000"
            ),
            (
                "15",
                "📊 Format Table",
                "Format this into a table:\nFormat as a markdown table:\nFormat into table:",
                "Converts unstructured points into clean Markdown tables.",
                "| Milestone / Task | Detail | Owner | Status |\n|---|---|---|---|\n| Launch Date | Delayed to Friday | Team | Rescheduled |\n| Database Tests | Fix Failures | Dev Team | In Progress |\n| Presentation | Prepare Slides | Alex | In Progress |\n| Budget | Under $5,000 | Finance | Active |"
            ),
            (
                "16",
                "🔄 Rewrite / Polish",
                "Rewrite this:\nRephrase this:\nPolish this:",
                "Polishes sentence flow and vocabulary while preserving the exact meaning.",
                "Hey team, we must postpone the launch until Friday following recent database test failures. Alex will prepare the presentation slides, and we will ensure the overall budget stays strictly below $5,000."
            ),
        ]

        for r_idx, (num, cat, trigs, purp, ex_out) in enumerate(commands_data):
            cmd_table.insertRow(r_idx)
            cmd_table.setRowHeight(r_idx, 80)

            item_num = QTableWidgetItem(num)
            item_num.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item_num.setForeground(QColor("#38BDF8"))
            item_num.setFont(QFont("Century", 10, QFont.Weight.Bold))
            cmd_table.setItem(r_idx, 0, item_num)

            item_cat = QTableWidgetItem(cat)
            item_cat.setFont(QFont("Century", 10, QFont.Weight.Bold))
            item_cat.setForeground(QColor("#F8FAFC"))
            cmd_table.setItem(r_idx, 1, item_cat)

            item_trigs = QTableWidgetItem(trigs)
            item_trigs.setForeground(QColor("#FDE047"))
            item_trigs.setFont(QFont("Century", 9, QFont.Weight.Bold))
            cmd_table.setItem(r_idx, 2, item_trigs)

            item_purp = QTableWidgetItem(purp)
            item_purp.setForeground(QColor("#CBD5E1"))
            cmd_table.setItem(r_idx, 3, item_purp)

            item_out = QTableWidgetItem(ex_out)
            item_out.setForeground(QColor("#10B981"))
            item_out.setFont(QFont("Times New Roman", 10))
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
        if not hasattr(self, "profile_combo") or not self.profile_combo:
            return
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
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(2)
        header = QLabel("Personal AI Vocabulary Engine", self)
        header.setObjectName("heroBannerTitle")
        hdr_col.addWidget(header)
        desc = QLabel("Primes project codenames, camelCase APIs, and phonetic spellings", self)
        desc.setObjectName("descLabel")
        hdr_col.addWidget(desc)
        hdr_row.addLayout(hdr_col, 1)

        self.btn_add_vocab = QPushButton("Add Term", self)
        self.btn_add_vocab.setIcon(svg_icon("plus", "#FFFFFF", 13))
        self.btn_add_vocab.setMinimumHeight(34)
        self.btn_add_vocab.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_vocab.clicked.connect(self._on_add_vocab)
        hdr_row.addWidget(self.btn_add_vocab)
        layout.addLayout(hdr_row)

        # Search bar & category filter pills
        top_box = QHBoxLayout()
        top_box.setSpacing(8)
        self.vocab_search = QLineEdit(self)
        self.vocab_search.setPlaceholderText("Search canonical terms or aliases...")
        self.vocab_search.addAction(svg_icon("search", "#64748B", 14), QLineEdit.ActionPosition.LeadingPosition)
        self.vocab_search.textChanged.connect(self._filter_vocab_table)
        top_box.addWidget(self.vocab_search, stretch=1)

        self._vocab_category_filter = "All"
        self._vocab_cat_buttons = {}
        for cat in ("All", "Project", "Technical", "Programming", "Other"):
            cbtn = QPushButton("..." if cat == "Other" else cat, self)
            cbtn.setObjectName("langRegionBtn")
            cbtn.setCheckable(True)
            cbtn.setChecked(cat == "All")
            cbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            cbtn.setMinimumHeight(32)
            cbtn.setToolTip("Show other categories" if cat == "Other" else f"Filter by {cat}")
            cbtn.clicked.connect(lambda _=False, c=cat: self._on_vocab_category_clicked(c))
            self._vocab_cat_buttons[cat] = cbtn
            top_box.addWidget(cbtn)

        layout.addLayout(top_box)

        # Borderless Modern Vocab Table (Alias chips, Category pills, Active ToggleSwitch)
        self.vocab_table = NavigableTableWidget(self)
        self.vocab_table.setColumnCount(4)
        self.vocab_table.setHorizontalHeaderLabels(["CANONICAL TERM", "SPOKEN ALIASES / VARIANTS", "CATEGORY", "ACTIVE"])
        vh = self.vocab_table.horizontalHeader()
        vh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        vh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        vh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        vh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.vocab_table.setColumnWidth(2, 152)
        self.vocab_table.setColumnWidth(3, 174)
        vh.setFixedHeight(36)
        self.vocab_table.verticalHeader().setVisible(False)
        self.vocab_table.setShowGrid(False)
        self.vocab_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.vocab_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.vocab_table.customContextMenuRequested.connect(self._show_vocab_context_menu)
        self.vocab_table.cellClicked.connect(lambda _r, _c: self.vocab_table.setFocus(Qt.FocusReason.MouseFocusReason))
        self.vocab_table.doubleClicked.connect(self._on_edit_vocab)
        layout.addWidget(self.vocab_table, 1)

        # Live Normalization Sandbox Card
        sandbox_frame = QFrame(self)
        sandbox_frame.setObjectName("sandboxCard")
        sb_layout = QVBoxLayout(sandbox_frame)
        sb_layout.setContentsMargins(16, 14, 16, 14)
        sb_layout.setSpacing(10)

        sb_hdr = QHBoxLayout()
        sb_title = QLabel("Live Normalization Sandbox", self)
        sb_title.setObjectName("blueSectionHeader")
        sb_hdr.addWidget(sb_title)
        sb_hdr.addStretch()
        sb_pill = QLabel("● Real-Time Preview", self)
        sb_pill.setObjectName("activePromptBadge")
        sb_hdr.addWidget(sb_pill)
        sb_layout.addLayout(sb_hdr)

        in_row = QHBoxLayout()
        in_row.setSpacing(10)
        in_lbl = QLabel("Input:", self)
        in_lbl.setStyleSheet("color: #64748B; font-family: 'Century', 'Times New Roman', serif; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        in_row.addWidget(in_lbl)
        self.vocab_test_input = QLineEdit("alex deployed type script and pytorch on git hub", self)
        self.vocab_test_input.setPlaceholderText("Type spoken text with aliases...")
        self.vocab_test_input.setStyleSheet("font-family: 'Century', 'Times New Roman', serif; font-size: 12.5px;")
        self.vocab_test_input.textChanged.connect(self._on_vocab_test_changed)
        in_row.addWidget(self.vocab_test_input, 1)
        sb_layout.addLayout(in_row)

        out_box = QHBoxLayout()
        out_box.setSpacing(10)
        res_lbl = QLabel("Normalized:", self)
        res_lbl.setStyleSheet("color: #34D399; font-size: 12px; font-weight: 600; border: none; background: transparent;")
        out_box.addWidget(res_lbl, 0, Qt.AlignmentFlag.AlignTop)

        self.vocab_test_pills_host = QWidget(sandbox_frame)
        self.vocab_test_pills_host.setObjectName("vocabPillsHost")
        self.vocab_test_pills_host.setStyleSheet("QWidget#vocabPillsHost { background: transparent; border: none; }")
        self.vocab_test_flow = FlowLayout(self.vocab_test_pills_host, margin=2, h_spacing=5, v_spacing=5)
        out_box.addWidget(self.vocab_test_pills_host, 1)

        # Hidden plain-text fallback label preserved for programmatic inspection
        self.vocab_test_output = QLabel("", self)
        self.vocab_test_output.setVisible(False)
        sb_layout.addLayout(out_box)

        layout.addWidget(sandbox_frame)
        return tab

    def _on_vocab_category_clicked(self, category: str):
        self._vocab_category_filter = category
        for c, btn in getattr(self, "_vocab_cat_buttons", {}).items():
            btn.setChecked(c == category)
        self._filter_vocab_table(self.vocab_search.text() if hasattr(self, "vocab_search") else "")

    def _refresh_vocab_table(self):
        self.vocab_table.setRowCount(0)
        try:
            ve = VocabularyEngine.get_instance()
            entries = ve.entries
            if "All" in getattr(self, "_vocab_cat_buttons", {}):
                self._vocab_cat_buttons["All"].setText(f"All ({len(entries)})")

            is_light = (self.theme_mode == "light")
            cat_styles = {
                "project": ("#EEF2FF", "#4338CA", "#C7D2FE") if is_light else ("rgba(99, 102, 241, 0.16)", "#A5B4FC", "rgba(129, 140, 248, 0.32)"),
                "programming": ("#E0F2FE", "#0369A1", "#BAE6FD") if is_light else ("rgba(14, 165, 233, 0.15)", "#7DD3FC", "rgba(56, 189, 248, 0.32)"),
                "technical": ("#ECFDF5", "#047857", "#A7F3D0") if is_light else ("rgba(16, 185, 129, 0.14)", "#6EE7B7", "rgba(52, 211, 153, 0.30)"),
            }
            default_cat_style = ("#F3E8FF", "#6D28D9", "#DDD6FE") if is_light else ("rgba(168, 85, 247, 0.14)", "#D8B4FE", "rgba(192, 132, 252, 0.30)")

            for row, e in enumerate(entries):
                self.vocab_table.insertRow(row)
                self.vocab_table.setRowHeight(row, 48)

                it_term = QTableWidgetItem(e.canonical_term)
                it_term.setFont(QFont("Century", 10, QFont.Weight.DemiBold))
                it_term.setData(Qt.ItemDataRole.UserRole, {
                    "id": e.id,
                    "canonical": e.canonical_term,
                    "aliases": ", ".join(e.aliases),
                    "category": e.category,
                    "notes": e.notes,
                })
                self.vocab_table.setItem(row, 0, it_term)

                # Column 1: Alias pill chips
                alias_host = QWidget(self.vocab_table)
                alias_host.setObjectName("aliasHost")
                alias_host.setStyleSheet("QWidget#aliasHost { background: transparent; border: none; }")
                a_lay = QHBoxLayout(alias_host)
                a_lay.setContentsMargins(6, 4, 6, 4)
                a_lay.setSpacing(6)
                visible_aliases = list(e.aliases[:4])
                for al in visible_aliases:
                    chip = QLabel(al, alias_host)
                    chip.setObjectName("aliasChip")
                    a_lay.addWidget(chip)
                if len(e.aliases) > 4:
                    more_chip = QLabel(f"+{len(e.aliases) - 4}", alias_host)
                    more_chip.setObjectName("aliasChip")
                    a_lay.addWidget(more_chip)
                a_lay.addStretch()
                self.vocab_table.setCellWidget(row, 1, alias_host)

                # Column 2: Colored category badge (centered cleanly beneath CATEGORY header)
                cat_host = QWidget(self.vocab_table)
                cat_host.setObjectName("catHost")
                cat_host.setStyleSheet("QWidget#catHost { background: transparent; border: none; }")
                c_lay = QHBoxLayout(cat_host)
                c_lay.setContentsMargins(8, 4, 8, 4)
                c_lay.addStretch()
                c_bg, c_fg, c_bd = cat_styles.get((e.category or "").strip().lower(), default_cat_style)
                cat_badge = QLabel(e.category or "General", cat_host)
                cat_badge.setStyleSheet(
                    f"background: {c_bg}; color: {c_fg}; border: 1px solid {c_bd}; "
                    f"border-radius: 10px; padding: 2px 10px; font-size: 11px; font-weight: 600;"
                )
                c_lay.addWidget(cat_badge)
                c_lay.addStretch()
                self.vocab_table.setCellWidget(row, 2, cat_host)

                # Column 3: ToggleSwitch + subtle inline Edit/Delete actions (spaced cleanly without overlap/clipping)
                act_host = QWidget(self.vocab_table)
                act_host.setObjectName("vocabActHost")
                act_host.setStyleSheet("QWidget#vocabActHost { background: transparent; border: none; }")
                act_lay = QHBoxLayout(act_host)
                act_lay.setContentsMargins(10, 4, 20, 4)
                act_lay.setSpacing(10)
                act_lay.addStretch()

                sw = ToggleSwitch("", act_host)
                sw.set_theme(is_light)
                sw.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                sw.setFixedWidth(44)
                sw.setChecked(bool(e.enabled))
                sw.toggled.connect(lambda checked, canon=e.canonical_term: self._on_vocab_row_toggled(canon, checked))
                act_lay.addWidget(sw)

                btn_ed = QPushButton(act_host)
                btn_ed.setObjectName("vocabInlineEditBtn")
                btn_ed.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn_ed.setIcon(svg_icon("edit", "#475569" if is_light else "#94A3B8", 12))
                btn_ed.setFixedSize(28, 28)
                btn_ed.setStyleSheet(
                    "QPushButton { background-color: #FFFFFF; border: 1px solid #CBD5E1; min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; padding: 0px; border-radius: 7px; }"
                    "QPushButton:hover { background-color: #F1F5F9; border-color: #94A3B8; }"
                    if is_light else
                    "QPushButton { background-color: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.14); min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; padding: 0px; border-radius: 7px; }"
                    "QPushButton:hover { background-color: rgba(255, 255, 255, 0.12); border-color: rgba(255, 255, 255, 0.28); }"
                )
                btn_ed.setToolTip(f"Edit '{e.canonical_term}'")
                btn_ed.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_ed.clicked.connect(lambda _=False, canon=e.canonical_term, eid=e.id: self._on_edit_vocab_term(canon, entry_id=eid))
                act_lay.addWidget(btn_ed)

                btn_rm = QPushButton(act_host)
                btn_rm.setObjectName("vocabInlineRemoveBtn")
                btn_rm.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn_rm.setIcon(svg_icon("trash", "#B91C1C" if is_light else "#FCA5A5", 12))
                btn_rm.setFixedSize(28, 28)
                btn_rm.setStyleSheet(
                    "QPushButton { background-color: #FEF2F2; border: 1px solid #FECACA; min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; padding: 0px; border-radius: 7px; }"
                    "QPushButton:hover { background-color: #FEE2E2; border-color: #F87171; }"
                    if is_light else
                    "QPushButton { background-color: rgba(239, 68, 68, 0.08); border: 1px solid rgba(239, 68, 68, 0.25); min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; padding: 0px; border-radius: 7px; }"
                    "QPushButton:hover { background-color: rgba(239, 68, 68, 0.18); border-color: rgba(248, 113, 113, 0.50); }"
                )
                btn_rm.setToolTip(f"Delete '{e.canonical_term}'")
                btn_rm.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_rm.clicked.connect(lambda _=False, canon=e.canonical_term: self._on_delete_vocab_term(canon))
                act_lay.addWidget(btn_rm)
                act_lay.addStretch()

                self.vocab_table.setCellWidget(row, 3, act_host)
            if isinstance(self.vocab_table, NavigableTableWidget):
                self.vocab_table.ensure_visible_selection()
            elif self.vocab_table.rowCount() > 0:
                self.vocab_table.setCurrentCell(0, 0)
        except Exception as ex:
            logger.error(f"Error refreshing vocab table: {ex}")

    def _on_vocab_row_toggled(self, canonical_term: str, enabled: bool):
        try:
            ve = VocabularyEngine.get_instance()
            entry = next((e for e in ve.entries if e.canonical_term.lower() == canonical_term.lower()), None)
            if entry is not None:
                entry.enabled = bool(enabled)
                ve.save_vocabulary()
                self._on_vocab_test_changed(self.vocab_test_input.text())
        except Exception as ex:
            logger.debug(f"Vocab toggle note: {ex}")

    def _show_vocab_context_menu(self, pos):
        row = self.vocab_table.rowAt(pos.y())
        if row < 0:
            return
        self.vocab_table.selectRow(row)
        menu = QMenu(self)
        act_edit = menu.addAction("Edit Term")
        act_del = menu.addAction("Delete Term")
        chosen = menu.exec(self.vocab_table.viewport().mapToGlobal(pos))
        if chosen == act_edit:
            self._on_edit_vocab()
        elif chosen == act_del:
            self._on_delete_vocab()

    def _filter_vocab_table(self, query: str):
        q = (query or "").lower().strip()
        cat_filter = getattr(self, "_vocab_category_filter", "All").lower()
        for r in range(self.vocab_table.rowCount()):
            it = self.vocab_table.item(r, 0)
            meta = it.data(Qt.ItemDataRole.UserRole) if it else {}
            if isinstance(meta, dict):
                c_term = meta.get("canonical", "").lower()
                aliases = meta.get("aliases", "").lower()
                cat = meta.get("category", "").lower()
                notes = meta.get("notes", "").lower()
            else:
                c_term = it.text().lower() if it else ""
                aliases = ""
                cat = ""
                notes = ""
            q_match = (q in c_term) or (q in aliases) or (q in cat) or (q in notes)
            if cat_filter == "all":
                cat_match = True
            elif cat_filter == "other":
                cat_match = not any(std in cat for std in ("project", "technical", "programming"))
            else:
                cat_match = cat_filter in cat
            self.vocab_table.setRowHidden(r, not (q_match and cat_match))
        if isinstance(self.vocab_table, NavigableTableWidget):
            self.vocab_table.ensure_visible_selection()

    def _on_add_vocab(self):
        cat_filter = getattr(self, "_vocab_category_filter", "All")
        default_cat = cat_filter if cat_filter in ("Project", "Technical", "Programming") else "Technical"
        auto_cat = cat_filter in ("All", "Other", "Technical", "")
        dlg = VocabEditDialog(category=default_cat, parent=self, auto_categorize=auto_cat)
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
            self._filter_vocab_table(self.vocab_search.text())
            self._on_vocab_test_changed(self.vocab_test_input.text())

    def _on_edit_vocab(self):
        row = self.vocab_table.currentRow()
        if row < 0:
            return
        item = self.vocab_table.item(row, 0)
        if not item:
            return
        meta = item.data(Qt.ItemDataRole.UserRole)
        entry_id = meta.get("id", "") if isinstance(meta, dict) else ""
        self._on_edit_vocab_term(item.text(), entry_id=entry_id)

    def _on_edit_vocab_term(self, c_term: str, entry_id: str = ""):
        ve = VocabularyEngine.get_instance()
        entry = None
        if entry_id:
            entry = next((e for e in ve.entries if e.id == entry_id), None)
        if entry is None:
            entry = next((e for e in ve.entries if e.canonical_term.lower() == c_term.lower()), None)
        if not entry:
            return
        dlg = VocabEditDialog(
            canonical=entry.canonical_term,
            aliases=", ".join(entry.aliases),
            category=entry.category,
            enabled=entry.enabled,
            notes=entry.notes,
            parent=self,
            auto_categorize=False,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.get_data()
            if not ve.update_entry(entry.id, data):
                entry.canonical_term = data["canonical_term"]
                entry.aliases = data["aliases"]
                entry.category = data["category"]
                entry.enabled = data["enabled"]
                entry.notes = data["notes"]
                ve._version += 1
                ve.save_vocabulary()
            self._refresh_vocab_table()
            self._filter_vocab_table(self.vocab_search.text())
            self._on_vocab_test_changed(self.vocab_test_input.text())

    def _on_delete_vocab(self):
        row = self.vocab_table.currentRow()
        if row < 0:
            return
        item = self.vocab_table.item(row, 0)
        if not item:
            return
        self._on_delete_vocab_term(item.text())

    def _on_delete_vocab_term(self, c_term: str):
        res = QMessageBox.question(self, "Delete Term", f"Delete '{c_term}' from your vocabulary engine?")
        if res == QMessageBox.StandardButton.Yes:
            ve = VocabularyEngine.get_instance()
            ve.delete_entry(c_term)
            self._refresh_vocab_table()
            self._filter_vocab_table(self.vocab_search.text())
            self._on_vocab_test_changed(self.vocab_test_input.text())

    def _on_vocab_test_changed(self, text: str):
        try:
            ve = VocabularyEngine.get_instance()
            norm = ve.normalize(text)
            self.vocab_test_output.setText(norm)
            self._render_vocab_sandbox_pills(text, norm, ve)
        except Exception:
            self.vocab_test_output.setText(text)
            self._render_vocab_sandbox_pills(text, text, None)

    def _render_vocab_sandbox_pills(self, raw_text: str, norm_text: str, ve):
        if not hasattr(self, "vocab_test_flow") or self.vocab_test_flow is None:
            return
        self.vocab_test_flow.clear_widgets()
        is_light = (self.theme_mode == "light")
        plain_col = "#334155" if is_light else "#CBD5E1"
        pill_style = (
            "background: #E0F2FE; color: #0369A1; border: 1px solid #7DD3FC; border-radius: 6px; padding: 2px 8px; font-weight: 600; font-size: 12.5px;"
            if is_light
            else "background: rgba(56, 189, 248, 0.14); color: #E0F2FE; border: 1px solid rgba(56, 189, 248, 0.38); border-radius: 6px; padding: 2px 8px; font-weight: 600; font-size: 12.5px;"
        )

        import re
        # Identify active canonical terms present in the normalized string so they render as diff pills.
        # Guard against highlighting plain lowercase auto-learned common words that appeared unchanged in raw_text.
        active_terms = []
        if ve is not None:
            for e in getattr(ve, "entries", []):
                if not (getattr(e, "enabled", True) and getattr(e, "canonical_term", "")):
                    continue
                term = e.canonical_term.strip()
                if not term:
                    continue
                if getattr(e, "auto_learned", False) and term.islower() and term.isalpha():
                    if re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', raw_text or ""):
                        continue
                active_terms.append(term)
        active_terms = sorted(set(active_terms), key=len, reverse=True)

        if not norm_text:
            lbl = QLabel("(empty)", self.vocab_test_pills_host)
            lbl.setStyleSheet("color: #64748B; font-size: 12.5px; border: none; background: transparent;")
            self.vocab_test_flow.addWidget(lbl)
            return

        if active_terms:
            pattern = re.compile(
                r"(?<!\w)(" + "|".join(re.escape(t) for t in active_terms) + r")(?!\w)"
            )
            pos = 0
            for m in pattern.finditer(norm_text):
                if m.start() > pos:
                    seg = norm_text[pos:m.start()].strip()
                    if seg:
                        lbl = QLabel(seg, self.vocab_test_pills_host)
                        lbl.setStyleSheet(f"color: {plain_col}; font-size: 12.5px; border: none; background: transparent; padding: 2px 0;")
                        self.vocab_test_flow.addWidget(lbl)
                pill = QLabel(m.group(0), self.vocab_test_pills_host)
                pill.setStyleSheet(pill_style)
                self.vocab_test_flow.addWidget(pill)
                pos = m.end()
            if pos < len(norm_text):
                tail = norm_text[pos:].strip()
                if tail:
                    lbl = QLabel(tail, self.vocab_test_pills_host)
                    lbl.setStyleSheet(f"color: {plain_col}; font-size: 12.5px; border: none; background: transparent; padding: 2px 0;")
                    self.vocab_test_flow.addWidget(lbl)
        else:
            lbl = QLabel(norm_text, self.vocab_test_pills_host)
            lbl.setStyleSheet(f"color: {plain_col}; font-size: 12.5px; border: none; background: transparent;")
            self.vocab_test_flow.addWidget(lbl)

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
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#aiScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("aiScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)


        # Header & Intro
        ai_header = QLabel("AI Dictation & Context Intelligence", self)
        ai_header.setObjectName("heroBannerTitle")
        layout.addWidget(ai_header)

        ai_desc = QLabel(
            "Configure zero-config adaptive cleanup intensity, screen-aware vision context, and passive auto-learning.",
            self
        )
        ai_desc.setObjectName("descLabel")
        ai_desc.setWordWrap(True)
        layout.addWidget(ai_desc)

        # 0. Smart Zero-Config Auto Cleanup & Adaptive Writing Style Card
        cleanup_card = QFrame(tab)
        cleanup_card.setObjectName("promptCard")
        cc_layout = QVBoxLayout(cleanup_card)
        cc_layout.setContentsMargins(16, 14, 16, 14)
        cc_layout.setSpacing(8)

        cc_header = QHBoxLayout()
        cc_title = QLabel("Smart Auto Cleanup & Adaptive Style (Zero-Config)", cleanup_card)
        cc_title.setObjectName("blueSectionHeader")
        cc_header.addWidget(cc_title)
        cc_header.addStretch()
        cleanup_card_badge = QLabel("Automatic AI Routing Active", cleanup_card)
        cleanup_card_badge.setObjectName("activePromptBadge")
        cc_header.addWidget(cleanup_card_badge)
        cc_layout.addLayout(cc_header)

        auto_desc = QLabel(
            "In Auto mode, Gemini Flow adapts cleanup to your active app. Choose Verbatim / None for 100% word-for-word speech extraction without filler removal or rewriting.",
            cleanup_card,
        )
        auto_desc.setObjectName("descLabel")
        auto_desc.setWordWrap(True)
        cc_layout.addWidget(auto_desc)

        clean_row = QHBoxLayout()
        clean_row.setSpacing(12)
        clean_lbl = QLabel("Cleanup Mode:", cleanup_card)
        clean_lbl.setObjectName("controlLabel")
        clean_lbl.setMinimumWidth(140)
        clean_row.addWidget(clean_lbl)

        self.cleanup_level_combo = SafeComboBox(cleanup_card)
        self.cleanup_level_combo.addItem("Auto (App-Aware Routing — Recommended)", "auto")
        self.cleanup_level_combo.addItem("Verbatim / None (100% Exact Spoken Words)", "none")
        self.cleanup_level_combo.addItem("Light (Remove Fillers & Fix Grammar)", "light")
        self.cleanup_level_combo.addItem("Medium (Concise Executive Polish)", "medium")
        self.cleanup_level_combo.setToolTip(
            "Select 'Verbatim / None' to preserve every spoken word exactly without filler stripping or LLM rewriting."
        )
        clean_row.addWidget(self.cleanup_level_combo, 1)
        cc_layout.addLayout(clean_row)

        style_row = QHBoxLayout()
        style_row.setSpacing(12)
        style_lbl = QLabel("Writing Style:", cleanup_card)
        style_lbl.setObjectName("controlLabel")
        style_lbl.setMinimumWidth(140)
        style_row.addWidget(style_lbl)

        self.writing_style_combo = SafeComboBox(cleanup_card)
        self.writing_style_combo.addItem("Auto (Match Active App)", "auto")
        self.writing_style_combo.addItem("Formal (Standard Punctuation & Capitalization)", "formal")
        self.writing_style_combo.addItem("Casual (Natural Chat Flow)", "casual")
        self.writing_style_combo.addItem("Very Casual (Minimal Trailing Punctuation)", "very_casual")
        self.writing_style_combo.addItem("Excited (Preserve Exclamations)", "excited")
        style_row.addWidget(self.writing_style_combo, 1)
        cc_layout.addLayout(style_row)

        layout.addWidget(cleanup_card)

        # 0b. Vision-Guided Voice & Context Intelligence Card
        context_card = QFrame(tab)
        context_card.setObjectName("contextIntelligenceCard")
        cx_layout = QVBoxLayout(context_card)
        cx_layout.setContentsMargins(16, 14, 16, 14)
        cx_layout.setSpacing(10)

        cx_header = QHBoxLayout()
        cx_title = QLabel("Vision-Guided Voice & Context Intelligence", context_card)
        cx_title.setObjectName("blueSectionHeader")
        cx_header.addWidget(cx_title)
        cx_header.addStretch()
        cx_badge = QLabel("Multimodal & Screen Aware", context_card)
        cx_badge.setObjectName("activePromptBadge")
        cx_header.addWidget(cx_badge)
        cx_layout.addLayout(cx_header)

        # 1. Vision-Guided Voice Toggle
        self.cb_vision_guided = ToggleSwitch("Enable Vision-Guided Voice (Multimodal Active Window Context)", context_card)
        cx_layout.addWidget(self.cb_vision_guided)

        vg_desc = QLabel("Captures a lightweight screenshot of ONLY the active foreground window at dictation start so Gemini can read open code, emails, or forms. Privacy Guard skips password managers, Incognito/InPrivate windows, and banking/login pages.", context_card)
        vg_desc.setObjectName("descLabel")
        vg_desc.setStyleSheet("font-size: 11.5px; margin-left: 50px; border: none; background: transparent;")
        vg_desc.setWordWrap(True)
        cx_layout.addWidget(vg_desc)

        self.vision_privacy_notice = QLabel(
            "Privacy Notice: When enabled, a single-window JPEG screenshot of your active foreground app is sent to Google Gemini (stateless store=False, never saved to disk) during dictation. Privacy Guard blocks password managers, Incognito/InPrivate tabs, and banking/login windows.",
            context_card,
        )
        self.vision_privacy_notice.setWordWrap(True)
        self.vision_privacy_notice.setStyleSheet(
            "font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; color: #FDE68A; background: rgba(245, 158, 11, 0.10); "
            "border: 1px solid rgba(245, 158, 11, 0.30); border-radius: 8px; padding: 8px 12px; margin-left: 50px;"
        )
        self.vision_privacy_notice.setVisible(False)
        cx_layout.addWidget(self.vision_privacy_notice)
        self.cb_vision_guided.toggled.connect(self.vision_privacy_notice.setVisible)

        bl_row = QHBoxLayout()
        bl_row.setContentsMargins(50, 2, 0, 4)
        bl_lbl = QLabel("Extra Privacy Blocklist (apps/titles):", context_card)
        bl_lbl.setObjectName("controlLabel")
        bl_row.addWidget(bl_lbl)
        self.vision_blocklist_input = QLineEdit(context_card)
        self.vision_blocklist_input.setPlaceholderText("Comma-separated keywords, e.g.: chase, fidelity, secret-doc, slack-dm")
        self.vision_blocklist_input.setToolTip("Any active window whose process name or title contains one of these keywords will skip screen capture (audio-only).")
        bl_row.addWidget(self.vision_blocklist_input, 1)
        cx_layout.addLayout(bl_row)

        # 2. Caret Context & Password Guard Toggle
        self.cb_caret_context = ToggleSwitch("Windows Caret Context & Password Field Guard", context_card)
        cx_layout.addWidget(self.cb_caret_context)

        caret_desc = QLabel("Inspects active cursor context to intelligently format leading spaces and quotation capitalization, while blocking dictation over password fields.", context_card)
        caret_desc.setObjectName("descLabel")
        caret_desc.setStyleSheet("font-size: 11.5px; margin-left: 50px; border: none; background: transparent;")
        caret_desc.setWordWrap(True)
        cx_layout.addWidget(caret_desc)

        # 3. Auto-Learning Dictionary Toggle
        self.cb_auto_learner = ToggleSwitch("Passive Auto-Learning Dictionary (Smart Correction Monitor)", context_card)
        cx_layout.addWidget(self.cb_auto_learner)

        al_desc = QLabel("Passively detects manual word corrections immediately after pasting and registers them into your Custom Dictionary & Vocabulary Engine.", context_card)
        al_desc.setObjectName("descLabel")
        al_desc.setStyleSheet("font-size: 11.5px; margin-left: 50px; border: none; background: transparent;")
        al_desc.setWordWrap(True)
        cx_layout.addWidget(al_desc)

        layout.addWidget(context_card)

        # Hidden legacy input for backwards compatibility
        self.vocab_input = QLineEdit(self)
        self.vocab_input.setVisible(False)

        layout.addStretch()

        scroll.setWidget(tab)
        return scroll

    def _create_dictionary_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(2)
        d_title = QLabel("Custom Phonetic Dictionary", self)
        d_title.setObjectName("heroBannerTitle")
        hdr_col.addWidget(d_title)
        desc = QLabel("Exact regex word-boundary substitutions for names, acronyms, and jargon", self)
        desc.setObjectName("descLabel")
        desc.setWordWrap(True)
        hdr_col.addWidget(desc)
        hdr_row.addLayout(hdr_col, 1)

        guard_pill = QLabel("● Regex Boundary Guard: ON", self)
        guard_pill.setObjectName("milestoneBadge")
        hdr_row.addWidget(guard_pill)
        layout.addLayout(hdr_row)

        top_box = QHBoxLayout()
        top_box.setSpacing(8)
        self.dict_search = QLineEdit(self)
        self.dict_search.setPlaceholderText("Filter phonetic rules (e.g. FastAPI, Wispr, TypeScript)...")
        self.dict_search.setMinimumWidth(180)
        self.dict_search.addAction(svg_icon("search", "#64748B", 14), QLineEdit.ActionPosition.LeadingPosition)
        self.dict_search.textChanged.connect(self._filter_dictionary)
        top_box.addWidget(self.dict_search, 1)

        self.btn_undo_auto_learn = QPushButton("Undo Learned", self)
        self.btn_undo_auto_learn.setObjectName("secondaryBtn")
        self.btn_undo_auto_learn.setIcon(svg_icon("undo", "#CBD5E1", 13))
        self.btn_undo_auto_learn.setMinimumHeight(34)
        self.btn_undo_auto_learn.setToolTip("Revert the most recent word automatically learned after dictation")
        self.btn_undo_auto_learn.clicked.connect(self._undo_last_auto_learned)
        top_box.addWidget(self.btn_undo_auto_learn)

        self.btn_add_dict = QPushButton("Add Word Pair", self)
        self.btn_add_dict.setIcon(svg_icon("plus", "#FFFFFF", 13))
        self.btn_add_dict.setMinimumHeight(34)
        self.btn_add_dict.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_dict.clicked.connect(self._add_dict_entry)
        top_box.addWidget(self.btn_add_dict)
        layout.addLayout(top_box)

        # Borderless Phonetic Rule Mapper Table (Spoken -> Target Pill + Inline Edit/Remove)
        self.dict_table = NavigableTableWidget(self)
        self.dict_table.setColumnCount(4)
        self.dict_table.setHorizontalHeaderLabels(["SPOKEN / HEARD PHRASE", "", "TARGET REPLACEMENT SPELLING", "ACTIONS"])
        dh = self.dict_table.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        dh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        dh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        dh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.dict_table.setColumnWidth(1, 34)
        self.dict_table.setColumnWidth(3, 198)
        dh.setFixedHeight(38)
        self.dict_table.verticalHeader().setDefaultSectionSize(48)
        self.dict_table.verticalHeader().setVisible(False)
        self.dict_table.setShowGrid(False)
        self.dict_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.dict_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.dict_table.itemSelectionChanged.connect(self._on_dict_row_selected)
        self.dict_table.itemClicked.connect(self._on_dict_row_selected)
        self.dict_table.cellClicked.connect(lambda _r, _c: self.dict_table.setFocus(Qt.FocusReason.MouseFocusReason))
        self.dict_table.itemDoubleClicked.connect(self._edit_dict_entry)
        layout.addWidget(self.dict_table, 1)

        # Live Quick Test Bar (Matches Phonetic Rule Mapper Card without horizontal overflow)
        qt_bar = QFrame(self)
        qt_bar.setObjectName("quickTestBar")
        qt_lay = QHBoxLayout(qt_bar)
        qt_lay.setContentsMargins(14, 10, 14, 10)
        qt_lay.setSpacing(10)

        qt_lbl = QLabel("QUICK TEST:", qt_bar)
        qt_lbl.setStyleSheet("color: #818CF8; font-family: 'Century', 'Bell MT', serif; font-size: 11px; font-weight: 700; letter-spacing: 0.6px; border: none; background: transparent;")
        qt_lay.addWidget(qt_lbl)

        self.dict_quick_test_input = QLineEdit("running pie torch on local host", qt_bar)
        self.dict_quick_test_input.setPlaceholderText("Test phonetic rule substitution live...")
        self.dict_quick_test_input.setMinimumWidth(160)
        self.dict_quick_test_input.setStyleSheet("font-family: 'Century', 'Times New Roman', serif; font-size: 12.5px;")
        self.dict_quick_test_input.textChanged.connect(self._on_dict_quick_test_changed)
        qt_lay.addWidget(self.dict_quick_test_input, 1)

        qt_arrow = QLabel("->", qt_bar)
        qt_arrow.setStyleSheet("color: #64748B; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        qt_lay.addWidget(qt_arrow)

        self.dict_quick_test_output = QLineEdit("", qt_bar)
        self.dict_quick_test_output.setPlaceholderText("Live rule output...")
        self.dict_quick_test_output.setReadOnly(True)
        self.dict_quick_test_output.setObjectName("vocabTestOutput")
        self.dict_quick_test_output.setMinimumWidth(160)
        self.dict_quick_test_output.setStyleSheet(
            "color: #6EE7B7; background: rgba(16, 185, 129, 0.12); "
            "border: 1px solid rgba(52, 211, 153, 0.35); border-radius: 10px; "
            "padding: 5px 12px; font-family: 'Century', 'Times New Roman', serif; font-size: 12px; font-weight: 600;"
        )
        qt_lay.addWidget(self.dict_quick_test_output, 1)
        layout.addWidget(qt_bar)

        self.dict_selection_info = QLabel("", self)
        self.dict_selection_info.setVisible(False)
        return tab

    def _create_snippets_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(12)
        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(3)
        s_title = QLabel("Quick Text · Voice Macro Snippets", self)
        s_title.setObjectName("heroBannerTitle")
        hdr_col.addWidget(s_title)
        desc = QLabel("Speak a trigger phrase to paste multi-line templates, links, or intros with zero LLM latency.", self)
        desc.setObjectName("descLabel")
        desc.setWordWrap(True)
        hdr_col.addWidget(desc)
        hdr_row.addLayout(hdr_col, 1)

        self.btn_add_snippet = QPushButton("Add Quick Text", self)
        self.btn_add_snippet.setIcon(svg_icon("plus", "#FFFFFF", 13))
        self.btn_add_snippet.setMinimumHeight(34)
        self.btn_add_snippet.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_snippet.clicked.connect(self._add_snippet_entry)
        hdr_row.addWidget(self.btn_add_snippet, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(hdr_row)

        top_box = QHBoxLayout()
        self.snippet_search = QLineEdit(self)
        self.snippet_search.setPlaceholderText("Search voice trigger phrases or expanded snippet content...")
        self.snippet_search.addAction(svg_icon("search", "#64748B", 14), QLineEdit.ActionPosition.LeadingPosition)
        self.snippet_search.textChanged.connect(self._filter_snippets)
        top_box.addWidget(self.snippet_search, 1)
        layout.addLayout(top_box)

        # Master-Detail Split Studio (eliminates empty table void & shows full multi-line template)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setHandleWidth(6)

        self.snippet_table = NavigableTableWidget(self)
        self.snippet_table.setColumnCount(2)
        self.snippet_table.setHorizontalHeaderLabels(["VOICE TRIGGER PHRASE", "PREVIEW"])
        sh = self.snippet_table.horizontalHeader()
        sh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        sh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.snippet_table.setColumnWidth(0, 215)
        sh.setFixedHeight(36)
        self.snippet_table.verticalHeader().setDefaultSectionSize(44)
        self.snippet_table.verticalHeader().setVisible(False)
        self.snippet_table.setShowGrid(False)
        self.snippet_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.snippet_table.setWordWrap(False)
        self.snippet_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.snippet_table.itemSelectionChanged.connect(self._on_snippet_selected)
        self.snippet_table.cellClicked.connect(lambda _r, _c: self.snippet_table.setFocus(Qt.FocusReason.MouseFocusReason))
        self.snippet_table.doubleClicked.connect(self._edit_snippet_entry)
        splitter.addWidget(self.snippet_table)

        preview_card = QFrame(self)
        preview_card.setObjectName("historyCard")
        pv_lay = QVBoxLayout(preview_card)
        pv_lay.setContentsMargins(16, 14, 16, 14)
        pv_lay.setSpacing(10)

        pv_hdr = QHBoxLayout()
        self.snippet_preview_title = QLabel("Select a Voice Trigger", preview_card)
        self.snippet_preview_title.setObjectName("blueSectionHeader")
        self.snippet_preview_title.setWordWrap(True)
        pv_hdr.addWidget(self.snippet_preview_title, 1)
        shield_pill = QLabel("Token-Shielded Expansion", preview_card)
        shield_pill.setObjectName("activePromptBadge")
        pv_hdr.addWidget(shield_pill)
        pv_lay.addLayout(pv_hdr)

        self.snippet_triggers_wrap = QWidget(preview_card)
        self.snippet_triggers_wrap.setObjectName("snippetTriggersWrap")
        self.snippet_triggers_wrap.setStyleSheet("QWidget#snippetTriggersWrap { background: transparent; border: none; }")
        self.snippet_triggers_flow = FlowLayout(self.snippet_triggers_wrap, margin=0, h_spacing=6, v_spacing=6)
        self.snippet_triggers_wrap.setVisible(False)
        pv_lay.addWidget(self.snippet_triggers_wrap)

        self.snippet_preview_text = QTextEdit(preview_card)
        self.snippet_preview_text.setObjectName("snippetPreviewText")
        self.snippet_preview_text.setReadOnly(True)
        self.snippet_preview_text.setPlaceholderText("Select any trigger on the left to inspect its full multi-line template...")
        pv_lay.addWidget(self.snippet_preview_text, 1)

        pv_actions = QHBoxLayout()
        pv_actions.setSpacing(8)
        self.btn_copy_snippet = QPushButton("Copy Expansion", preview_card)
        self.btn_copy_snippet.setObjectName("saveBtn")
        self.btn_copy_snippet.setStyleSheet("padding: 6px 14px; font-size: 12px;")
        self.btn_copy_snippet.setIcon(svg_icon("copy", "#FFFFFF", 13))
        self.btn_copy_snippet.clicked.connect(self._copy_selected_snippet)
        pv_actions.addWidget(self.btn_copy_snippet)

        self.btn_add_trigger_snippet = QPushButton("+ Add Trigger", preview_card)
        self.btn_add_trigger_snippet.setObjectName("secondaryBtn")
        self.btn_add_trigger_snippet.setStyleSheet("padding: 6px 12px; font-size: 12px;")
        self.btn_add_trigger_snippet.setIcon(svg_icon("plus", "#CBD5E1", 13))
        self.btn_add_trigger_snippet.setToolTip("Add another voice trigger phrase while retaining this same text preview")
        self.btn_add_trigger_snippet.clicked.connect(self._add_trigger_to_selected)
        pv_actions.addWidget(self.btn_add_trigger_snippet)

        self.btn_edit_snippet = QPushButton("Edit Selected", preview_card)
        self.btn_edit_snippet.setObjectName("secondaryBtn")
        self.btn_edit_snippet.setStyleSheet("padding: 6px 12px; font-size: 12px;")
        self.btn_edit_snippet.setIcon(svg_icon("edit", "#CBD5E1", 13))
        self.btn_edit_snippet.clicked.connect(self._edit_snippet_entry)
        pv_actions.addWidget(self.btn_edit_snippet)

        pv_actions.addStretch()

        self.btn_delete_snippet = QPushButton("Delete", preview_card)
        self.btn_delete_snippet.setObjectName("dangerBtn")
        self.btn_delete_snippet.setStyleSheet("padding: 6px 12px; font-size: 12px;")
        self.btn_delete_snippet.setIcon(svg_icon("trash", "#FCA5A5", 13))
        self.btn_delete_snippet.clicked.connect(self._delete_snippet_entry)
        pv_actions.addWidget(self.btn_delete_snippet)
        pv_lay.addLayout(pv_actions)

        splitter.addWidget(preview_card)
        splitter.setSizes([470, 500])
        layout.addWidget(splitter, 1)

        return tab

    def _create_audio_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#audioScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("audioScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)

        # 1. Smart Auto-Detected Microphone Input Card
        mic_card = QFrame(tab)
        mic_card.setObjectName("micCard")
        mic_card_layout = QVBoxLayout(mic_card)
        mic_card_layout.setContentsMargins(16, 16, 16, 16)
        mic_card_layout.setSpacing(12)

        mic_header_box = QHBoxLayout()
        mic_header_label = QLabel("Primary Audio Input Microphone", mic_card)
        mic_header_label.setObjectName("blueSectionHeader")
        mic_header_box.addWidget(mic_header_label)
        mic_header_box.addStretch()

        self.mic_status_badge = QLabel("Scanning audio devices...", mic_card)
        self.mic_status_badge.setObjectName("activePromptBadge")
        mic_header_box.addWidget(self.mic_status_badge)
        mic_card_layout.addLayout(mic_header_box)

        self.mic_desc = QLabel(
            "Automatically detects wireless earbuds, USB-C/3.5mm wired headsets, or built-in array microphones.",
            mic_card
        )
        self.mic_desc.setWordWrap(True)
        self.mic_desc.setObjectName("descLabel")
        mic_card_layout.addWidget(self.mic_desc)

        # Auto-Detected Hardware Specifications Panel
        self.mic_specs_frame = QFrame(mic_card)
        self.mic_specs_frame.setObjectName("spokenBox")
        specs_layout = QVBoxLayout(self.mic_specs_frame)
        specs_layout.setContentsMargins(12, 10, 12, 10)
        specs_layout.setSpacing(6)

        row1 = QHBoxLayout()
        row1.setSpacing(16)
        self.lbl_spec_status = QLabel("Connection Status: Checking...", self.mic_specs_frame)
        self.lbl_spec_status.setObjectName("controlLabel")
        self.lbl_spec_conn_type = QLabel("Connection Type: Checking...", self.mic_specs_frame)
        self.lbl_spec_conn_type.setObjectName("controlLabel")
        row1.addWidget(self.lbl_spec_status, 1)
        row1.addWidget(self.lbl_spec_conn_type, 1)
        specs_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(16)
        self.lbl_spec_category = QLabel("Device Category / Connector: Checking...", self.mic_specs_frame)
        self.lbl_spec_category.setStyleSheet("font-size: 12px; font-weight: 600; color: #38BDF8; border: none; background: transparent;")
        self.lbl_spec_device = QLabel("Active Microphone: Auto-Selecting...", self.mic_specs_frame)
        self.lbl_spec_device.setStyleSheet("font-size: 12px; font-weight: 600; color: #10B981; border: none; background: transparent;")
        row2.addWidget(self.lbl_spec_category, 1)
        row2.addWidget(self.lbl_spec_device, 1)
        specs_layout.addLayout(row2)
        mic_card_layout.addWidget(self.mic_specs_frame)

        # Device Selector Row
        mic_row = QHBoxLayout()
        mic_row.setSpacing(10)
        self.mic_combo = SafeComboBox(mic_card)
        self.mic_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mic_combo.setMinimumContentsLength(24)
        self._last_mic_signature = None
        self._last_audio_env = None
        # Populate immediate placeholder item without blocking Qt GUI thread on PortAudio/COM hardware scans
        self.mic_combo.addItem("✨ Auto-Detect Best Microphone (Recommended)", None)
        self.mic_combo.currentIndexChanged.connect(self._on_mic_selection_changed)
        mic_row.addWidget(self.mic_combo, stretch=4)

        self.btn_refresh_mics = QPushButton("Rescan Devices", mic_card)
        self.btn_refresh_mics.setObjectName("refreshBtn")
        self.btn_refresh_mics.setIcon(svg_icon("refresh", "#7DD3FC", 13))
        self.btn_refresh_mics.setToolTip("Rescan connected wired or wireless audio devices")
        self.btn_refresh_mics.clicked.connect(self._on_rescan_mics_clicked)
        mic_row.addWidget(self.btn_refresh_mics, stretch=1)
        mic_card_layout.addLayout(mic_row)

        # Precision Segmented LED VU Meter Row
        test_box = QHBoxLayout()
        test_box.setSpacing(10)
        self.btn_test_mic = QPushButton("Test Microphone", mic_card)
        self.btn_test_mic.setObjectName("secondaryBtn")
        self.btn_test_mic.setIcon(svg_icon("mic", "#CBD5E1", 13))
        self.btn_test_mic.setToolTip("Click and speak into your microphone to verify audio signal capture")
        self.btn_test_mic.clicked.connect(self._toggle_mic_test)
        test_box.addWidget(self.btn_test_mic)

        self.mic_level_bar = SegmentedVUMeter(mic_card)
        self.mic_level_bar.setRange(0, 100)
        self.mic_level_bar.setValue(0)
        self.mic_level_bar.setTextVisible(False)
        test_box.addWidget(self.mic_level_bar, stretch=1)

        self.mic_level_label = QLabel("0%", mic_card)
        self.mic_level_label.setStyleSheet("color: #8E96AB; font-size: 12px; font-weight: 700; min-width: 42px; font-family: 'Century', 'Times New Roman', serif; border: none; background: transparent;")
        test_box.addWidget(self.mic_level_label)
        mic_card_layout.addLayout(test_box)

        layout.addWidget(mic_card)

        # 2. DSP Noise Gate & Fan Rumble Suppression Card (Apple Pill Toggles)
        dsp_card = QFrame(tab)
        dsp_card.setObjectName("dspCard")
        dsp_card_layout = QVBoxLayout(dsp_card)
        dsp_card_layout.setContentsMargins(16, 16, 16, 16)
        dsp_card_layout.setSpacing(10)

        dsp_header_box = QHBoxLayout()
        dsp_header = QLabel("Acoustic DSP Noise Suppression & Motor Rumble Filters", dsp_card)
        dsp_header.setObjectName("blueSectionHeader")
        dsp_header_box.addWidget(dsp_header)
        dsp_header_box.addStretch()
        dsp_pill = QLabel("Sub-5ms Real-Time DSP", dsp_card)
        dsp_pill.setObjectName("milestoneBadge")
        dsp_header_box.addWidget(dsp_pill)
        dsp_card_layout.addLayout(dsp_header_box)

        self.cb_dsp_fan_filter = ToggleSwitch("Real-Time Ceiling Fan && AC Motor Rumble Filter (85 Hz Butterworth High-Pass)", dsp_card)
        dsp_card_layout.addWidget(self.cb_dsp_fan_filter)

        fan_desc = QLabel("Attenuates 50/60 Hz electrical hums and 20-75 Hz ceiling fan blade motor rumble without voice distortion.", dsp_card)
        fan_desc.setObjectName("descLabel")
        fan_desc.setStyleSheet("font-size: 11.5px; margin-left: 50px; border: none; background: transparent;")
        dsp_card_layout.addWidget(fan_desc)

        self.cb_dsp_noise_gate = ToggleSwitch("Dynamic RMS Audio Noise Gate (Mutes background hiss, breath && room noise)", dsp_card)
        dsp_card_layout.addWidget(self.cb_dsp_noise_gate)

        gate_desc = QLabel("Automatically suppresses background room echo, air hiss, and quiet breaths during speech pauses.", dsp_card)
        gate_desc.setObjectName("descLabel")
        gate_desc.setStyleSheet("font-size: 11.5px; margin-left: 50px; border: none; background: transparent;")
        dsp_card_layout.addWidget(gate_desc)

        self.cb_whisper_mode = ToggleSwitch("Whisper Mode (Boost Quiet && Subvocalized Speech +12dB with Soft Limiter)", dsp_card)
        dsp_card_layout.addWidget(self.cb_whisper_mode)

        whisper_desc = QLabel("Applies a +9dB to +12dB soft-saturating tanh limiter gain for quiet late-night dictation.", dsp_card)
        whisper_desc.setObjectName("descLabel")
        whisper_desc.setStyleSheet("font-size: 11.5px; margin-left: 50px; border: none; background: transparent;")
        dsp_card_layout.addWidget(whisper_desc)

        layout.addWidget(dsp_card)

        # 3. Offline Speech Recognition Fallback Card
        offline_card = QFrame(tab)
        offline_card.setObjectName("offlineCard")
        offline_card_layout = QVBoxLayout(offline_card)
        offline_card_layout.setContentsMargins(16, 16, 16, 16)
        offline_card_layout.setSpacing(8)

        offline_header_box = QHBoxLayout()
        offline_header = QLabel("Local On-Device Offline Speech Fallback", offline_card)
        offline_header.setObjectName("blueSectionHeader")
        offline_header_box.addWidget(offline_header)
        offline_header_box.addStretch()
        offline_pill = QLabel("100% On-Device · Zero Internet Required", offline_card)
        offline_pill.setObjectName("activePromptBadge")
        offline_header_box.addWidget(offline_pill)
        offline_card_layout.addLayout(offline_header_box)

        self.cb_offline_fallback = ToggleSwitch("Embedded Local Faster-Whisper AI Fallback (100% Private Offline Speech)", offline_card)
        offline_card_layout.addWidget(self.cb_offline_fallback)

        offline_desc = QLabel("Seamlessly transcribes locally on CPU cores with Faster-Whisper when internet drops or API quotas expire.", offline_card)
        offline_desc.setObjectName("descLabel")
        offline_desc.setStyleSheet("font-size: 11.5px; margin-left: 50px; border: none; background: transparent;")
        offline_card_layout.addWidget(offline_desc)

        layout.addWidget(offline_card)

        # 4. Spoken Language Selection Card
        lang_card = QFrame()
        lang_card.setObjectName("langCard")
        lang_card_layout = QVBoxLayout(lang_card)
        lang_card_layout.setSpacing(10)
        lang_card_layout.setContentsMargins(16, 14, 16, 14)

        lang_hdr_top = QHBoxLayout()
        lang_header = QLabel("Spoken Language Selection (200+ Languages)", lang_card)
        lang_header.setObjectName("blueSectionHeader")
        lang_hdr_top.addWidget(lang_header)
        lang_hdr_top.addStretch()
        lang_card_layout.addLayout(lang_hdr_top)

        lang_desc = QLabel(
            "Filter and select your preferred spoken languages to condition recognition and guarantee authentic native script.",
            lang_card
        )
        lang_desc.setWordWrap(True)
        lang_desc.setObjectName("descLabel")
        lang_card_layout.addWidget(lang_desc)

        top_lang_bar = QHBoxLayout()
        top_lang_bar.setSpacing(8)
        self.lang_status_badge = QLabel("Active: English Only (Default)")
        self.lang_status_badge.setObjectName("langStatusBadge")
        top_lang_bar.addWidget(self.lang_status_badge, stretch=1)

        self.btn_lang_default_en = QPushButton("English Only")
        self.btn_lang_default_en.setObjectName("secondaryBtn")
        self.btn_lang_default_en.setToolTip("Reset to English only (0 other languages selected)")
        self.btn_lang_default_en.clicked.connect(self._select_english_only)
        top_lang_bar.addWidget(self.btn_lang_default_en)

        self.btn_lang_select_all = QPushButton("Select All")
        self.btn_lang_select_all.setObjectName("secondaryBtn")
        self.btn_lang_select_all.setToolTip("Select all supported languages for universal auto-detection")
        self.btn_lang_select_all.clicked.connect(self._select_all_languages)
        top_lang_bar.addWidget(self.btn_lang_select_all)

        self.btn_lang_clear = QPushButton("Clear All")
        self.btn_lang_clear.setObjectName("secondaryBtn")
        self.btn_lang_clear.setToolTip("Clear all selections (reverting to English default)")
        self.btn_lang_clear.clicked.connect(self._clear_all_languages)
        top_lang_bar.addWidget(self.btn_lang_clear)
        lang_card_layout.addLayout(top_lang_bar)

        search_box = QHBoxLayout()
        self.lang_search = QLineEdit()
        self.lang_search.setMinimumHeight(36)
        self.lang_search.addAction(svg_icon("search", "#64748B", 14), QLineEdit.ActionPosition.LeadingPosition)
        self.lang_search.setPlaceholderText("Search 200+ languages by name, native script, country, or code (e.g. Marathi, हिन्दी, mr, es, fr)...")
        self.lang_search.textChanged.connect(self._filter_languages_table)
        search_box.addWidget(self.lang_search)
        lang_card_layout.addLayout(search_box)

        self.lang_suggestion_widget = QWidget()
        self.lang_suggestion_layout = QHBoxLayout(self.lang_suggestion_widget)
        self.lang_suggestion_layout.setContentsMargins(2, 2, 2, 4)
        self.lang_suggestion_layout.setSpacing(6)
        self.lang_suggestion_widget.setVisible(False)
        lang_card_layout.addWidget(self.lang_suggestion_widget)

        cat_outer = QVBoxLayout()
        cat_outer.setSpacing(6)
        cat_row1 = QHBoxLayout()
        cat_row1.setSpacing(6)
        cat_row2 = QHBoxLayout()
        cat_row2.setSpacing(6)
        self.lang_region_buttons = {}
        all_region_labels = list(REGIONS) + ["Selected Only"]
        for i, r_name in enumerate(all_region_labels):
            btn = QPushButton(r_name)
            btn.setCheckable(True)
            btn.setObjectName("langRegionBtn")
            if r_name == REGION_ALL:
                btn.setChecked(True)
            btn.clicked.connect(lambda checked, r=r_name: self._on_lang_region_clicked(r))
            self.lang_region_buttons[r_name] = btn
            (cat_row1 if i < 4 else cat_row2).addWidget(btn)
        cat_row1.addStretch()
        cat_row2.addStretch()
        cat_outer.addLayout(cat_row1)
        cat_outer.addLayout(cat_row2)
        lang_card_layout.addLayout(cat_outer)

        self.lang_table = QTableWidget()
        self.lang_table.setObjectName("langTable")
        self.lang_table.setColumnCount(4)
        self.lang_table.setHorizontalHeaderLabels(["Select", "Language (English)", "Native Script", "Region & Code"])
        self.lang_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.lang_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.lang_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.lang_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.lang_table.horizontalHeader().setFixedHeight(32)
        self.lang_table.verticalHeader().setVisible(False)
        self.lang_table.setShowGrid(False)
        self.lang_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.lang_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.lang_table.setMinimumHeight(260)
        self.lang_table.setMaximumHeight(340)
        self.lang_table.cellClicked.connect(self._on_lang_cell_clicked)
        self.lang_table.itemChanged.connect(self._on_lang_item_changed)
        lang_card_layout.addWidget(self.lang_table)

        layout.addWidget(lang_card)
        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _create_history_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        # 1. Clean Top Toolbar
        top_box = QHBoxLayout()
        top_box.setSpacing(8)

        self.history_search = QLineEdit(self)
        self.history_search.setPlaceholderText("Search transcripts, titles, apps, models...")
        self.history_search.addAction(svg_icon("search", "#64748B", 13), QLineEdit.ActionPosition.LeadingPosition)
        self.history_search.setMinimumWidth(120)
        self.history_search.textChanged.connect(self._on_search_text_changed)
        top_box.addWidget(self.history_search, stretch=1)

        _hist_btn_ss = "padding: 5px 10px; font-size: 11.5px;"

        self.btn_filter_favorites = QPushButton("Favorites", self)
        self.btn_filter_favorites.setCheckable(True)
        self.btn_filter_favorites.setObjectName("secondaryBtn")
        self.btn_filter_favorites.setStyleSheet(_hist_btn_ss)
        self.btn_filter_favorites.setIcon(svg_icon("star", "#FBBF24", 13))
        self.btn_filter_favorites.setMinimumHeight(34)
        self.btn_filter_favorites.setToolTip("Show only favorited transcripts")
        self.btn_filter_favorites.clicked.connect(self._toggle_favorite_filter)
        top_box.addWidget(self.btn_filter_favorites)

        self.btn_filter_by = QPushButton("Filter By", self)
        self.btn_filter_by.setObjectName("secondaryBtn")
        self.btn_filter_by.setStyleSheet(_hist_btn_ss)
        self.btn_filter_by.setIcon(svg_icon("filter", "#CBD5E1", 13))
        self.btn_filter_by.setMinimumHeight(34)
        self.btn_filter_by.clicked.connect(self._show_filter_menu)
        top_box.addWidget(self.btn_filter_by)

        self.btn_history_retention = QPushButton("Retention", self)
        self.btn_history_retention.setObjectName("secondaryBtn")
        self.btn_history_retention.setStyleSheet(_hist_btn_ss)
        self.btn_history_retention.setIcon(svg_icon("lock", "#CBD5E1", 13))
        self.btn_history_retention.setMinimumHeight(34)
        self.btn_history_retention.setToolTip("Configure auto-retention days and purge expired history records")
        self.btn_history_retention.clicked.connect(self._show_retention_dialog)
        top_box.addWidget(self.btn_history_retention)

        self.btn_retranscribe_last = QPushButton("Re-transcribe Last", self)
        self.btn_retranscribe_last.setObjectName("secondaryBtn")
        self.btn_retranscribe_last.setStyleSheet(_hist_btn_ss)
        self.btn_retranscribe_last.setIcon(svg_icon("mic", "#CBD5E1", 13))
        self.btn_retranscribe_last.setMinimumHeight(34)
        self.btn_retranscribe_last.setToolTip("Re-transcribe the most recently recorded WAV audio with the active engine")
        self.btn_retranscribe_last.clicked.connect(self._retranscribe_last_recording)
        top_box.addWidget(self.btn_retranscribe_last)

        self.btn_clear_history = QPushButton("Clear History", self)
        self.btn_clear_history.setObjectName("dangerBtn")
        self.btn_clear_history.setStyleSheet(_hist_btn_ss)
        self.btn_clear_history.setIcon(svg_icon("trash", "#FCA5A5", 13))
        self.btn_clear_history.setMinimumHeight(34)
        self.btn_clear_history.setToolTip("Clear unpinned history (pinned items are strictly preserved)")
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
        self.filter_tag_label.setStyleSheet("color: #818CF8; font-weight: 600; font-size: 12px; border: none; background: transparent;")
        tag_layout.addWidget(self.filter_tag_label)
        tag_layout.addStretch()

        self.btn_clear_filter = QPushButton("Reset Filter", self.filter_tag_bar)
        self.btn_clear_filter.setObjectName("secondaryBtn")
        self.btn_clear_filter.setStyleSheet("padding: 2px 10px; font-size: 11px; height: 24px;")
        self.btn_clear_filter.clicked.connect(self._reset_all_filters)
        tag_layout.addWidget(self.btn_clear_filter)

        self.filter_tag_bar.setVisible(False)
        layout.addWidget(self.filter_tag_bar)

        # 3. Master-Detail Split Pane (Feed on Left + Safeguard Inspector on Right)
        history_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        history_splitter.setHandleWidth(6)

        self.history_tree = HistoryTreeWidget(self)
        self.history_tree.setHeaderLabels(["Transcript / Title", "Application", "Model", "Time"])
        self.history_tree.setWordWrap(False)
        self.history_tree.setUniformRowHeights(False)
        self.history_tree.setIndentation(14)
        self.history_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.history_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_tree.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        pal = self.history_tree.palette()
        pal.setColor(pal.ColorRole.Highlight, QColor(99, 102, 241, 42))
        self.history_tree.setPalette(pal)
        self.history_tree.setItemDelegate(HistoryTranscriptDelegate(self.history_tree))

        header = self.history_tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(70)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.history_tree.setColumnWidth(1, 100)
        self.history_tree.setColumnWidth(2, 148)
        self.history_tree.setColumnWidth(3, 96)
        header.sectionHandleDoubleClicked.connect(self.history_tree.resizeColumnToContents)
        header.sectionResized.connect(lambda idx, o, n: self.history_tree.scheduleDelayedItemsLayout())

        self.history_tree.setMinimumWidth(480)
        self.history_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history_tree.customContextMenuRequested.connect(self._show_history_context_menu)
        self.history_tree.itemSelectionChanged.connect(self._on_history_tree_selection_changed)
        self.history_tree.itemDoubleClicked.connect(lambda item, col: self._copy_selected_history())
        history_splitter.addWidget(self.history_tree)

        # 4. Right Inspector Drawer
        self.history_card = QFrame(self)
        self.history_card.setObjectName("historyCard")
        self.history_card.setMinimumWidth(385)
        card_layout = QVBoxLayout(self.history_card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(10)

        self.history_detail_title = QLabel("Select a transcript to inspect", self.history_card)
        self.history_detail_title.setObjectName("blueSectionHeader")
        self.history_detail_title.setWordWrap(True)
        card_layout.addWidget(self.history_detail_title)

        badge_host = QWidget(self.history_card)
        badge_host.setObjectName("historyBadgeHost")
        badge_host.setStyleSheet("QWidget#historyBadgeHost { background: transparent; border: none; }")
        badge_row = FlowLayout(badge_host, margin=0, h_spacing=6, v_spacing=6)
        self.history_badge_app = QLabel("", badge_host)
        self.history_badge_app.setObjectName("historyBadge")
        self.history_badge_app.setVisible(False)
        badge_row.addWidget(self.history_badge_app)

        self.history_badge_model = QLabel("", badge_host)
        self.history_badge_model.setObjectName("historyBadge")
        self.history_badge_model.setVisible(False)
        badge_row.addWidget(self.history_badge_model)

        self.history_badge_time = QLabel("", badge_host)
        self.history_badge_time.setObjectName("historyBadge")
        self.history_badge_time.setVisible(False)
        badge_row.addWidget(self.history_badge_time)

        self.history_badge_safeguard = QLabel("", badge_host)
        self.history_badge_safeguard.setObjectName("historyBadgeSafeguard")
        self.history_badge_safeguard.setVisible(False)
        badge_row.addWidget(self.history_badge_safeguard)
        card_layout.addWidget(badge_host)

        # Dual Inspector Tabs (AI Prompt vs Normal Speech Safeguard)
        self.history_detail_tabs = QTabWidget(self.history_card)
        self.history_detail_tabs.setObjectName("historyDetailTabs")
        self.history_detail_tabs.tabBar().setUsesScrollButtons(False)
        self.history_detail_tabs.tabBar().setExpanding(False)

        tab_prompt = QWidget()
        p_lay = QVBoxLayout(tab_prompt)
        p_lay.setContentsMargins(6, 6, 6, 6)
        self.history_detail_text = QTextEdit(tab_prompt)
        self.history_detail_text.setObjectName("historyDetailText")
        self.history_detail_text.setReadOnly(True)
        self.history_detail_text.setPlaceholderText("Select any transcript on the left to inspect and manage...")
        p_lay.addWidget(self.history_detail_text)
        self.history_detail_tabs.addTab(tab_prompt, "Converted AI Prompt")

        tab_raw = QWidget()
        r_lay = QVBoxLayout(tab_raw)
        r_lay.setContentsMargins(6, 6, 6, 6)
        self.history_raw_detail_text = QTextEdit(tab_raw)
        self.history_raw_detail_text.setObjectName("historyRawDetailText")
        self.history_raw_detail_text.setReadOnly(True)
        self.history_raw_detail_text.setPlaceholderText("Exact normal spoken speech (safeguard recovery)...")
        r_lay.addWidget(self.history_raw_detail_text)
        self.history_detail_tabs.addTab(tab_raw, "Raw Speech Safeguard")

        card_layout.addWidget(self.history_detail_tabs, 1)

        # Metadata quick actions row (Pin, Favorite, Rename, Delete)
        _insp_btn_ss = "padding: 5px 9px; font-size: 11.5px;"
        meta_actions = QHBoxLayout()
        meta_actions.setSpacing(6)
        self.btn_pin_selected = QPushButton("Pin", self.history_card)
        self.btn_pin_selected.setObjectName("secondaryBtn")
        self.btn_pin_selected.setStyleSheet(_insp_btn_ss)
        self.btn_pin_selected.setIcon(svg_icon("pin", "#CBD5E1", 12))
        self.btn_pin_selected.clicked.connect(self._toggle_pin_selected)
        self.btn_pin_selected.setEnabled(False)
        meta_actions.addWidget(self.btn_pin_selected)

        self.btn_fav_selected = QPushButton("Favorite", self.history_card)
        self.btn_fav_selected.setObjectName("secondaryBtn")
        self.btn_fav_selected.setStyleSheet(_insp_btn_ss)
        self.btn_fav_selected.setIcon(svg_icon("star", "#FBBF24", 12))
        self.btn_fav_selected.clicked.connect(self._toggle_fav_selected)
        self.btn_fav_selected.setEnabled(False)
        meta_actions.addWidget(self.btn_fav_selected)

        self.btn_rename_selected = QPushButton("Rename", self.history_card)
        self.btn_rename_selected.setObjectName("secondaryBtn")
        self.btn_rename_selected.setStyleSheet(_insp_btn_ss)
        self.btn_rename_selected.setIcon(svg_icon("edit", "#CBD5E1", 12))
        self.btn_rename_selected.clicked.connect(self._rename_selected_history)
        self.btn_rename_selected.setEnabled(False)
        meta_actions.addWidget(self.btn_rename_selected)

        meta_actions.addStretch()

        self.btn_delete_selected = QPushButton("Delete", self.history_card)
        self.btn_delete_selected.setObjectName("dangerBtn")
        self.btn_delete_selected.setStyleSheet(_insp_btn_ss)
        self.btn_delete_selected.setIcon(svg_icon("trash", "#FCA5A5", 12))
        self.btn_delete_selected.clicked.connect(self._delete_selected_history)
        self.btn_delete_selected.setEnabled(False)
        meta_actions.addWidget(self.btn_delete_selected)
        card_layout.addLayout(meta_actions)

        # Primary Delivery Actions Row
        action_row = QHBoxLayout()
        action_row.setSpacing(6)

        self.btn_reinsert_selected = QPushButton("Paste AI Prompt", self.history_card)
        self.btn_reinsert_selected.setObjectName("saveBtn")
        self.btn_reinsert_selected.setStyleSheet("padding: 5px 10px; font-size: 11.5px;")
        self.btn_reinsert_selected.setIcon(svg_icon("send", "#FFFFFF", 12))
        self.btn_reinsert_selected.clicked.connect(self._reinsert_selected_history)
        self.btn_reinsert_selected.setEnabled(False)
        action_row.addWidget(self.btn_reinsert_selected)

        self.btn_copy_selected = QPushButton("Copy AI Prompt", self.history_card)
        self.btn_copy_selected.setObjectName("secondaryBtn")
        self.btn_copy_selected.setStyleSheet(_insp_btn_ss)
        self.btn_copy_selected.setIcon(svg_icon("copy", "#CBD5E1", 12))
        self.btn_copy_selected.clicked.connect(self._copy_selected_history)
        self.btn_copy_selected.setEnabled(False)
        action_row.addWidget(self.btn_copy_selected)

        self.btn_copy_raw_selected = QPushButton("Copy Raw", self.history_card)
        self.btn_copy_raw_selected.setObjectName("secondaryBtn")
        self.btn_copy_raw_selected.setStyleSheet(_insp_btn_ss)
        self.btn_copy_raw_selected.setIcon(svg_icon("copy", "#94A3B8", 12))
        self.btn_copy_raw_selected.clicked.connect(self._copy_raw_selected_history)
        self.btn_copy_raw_selected.setVisible(False)
        self.btn_copy_raw_selected.setEnabled(False)
        action_row.addWidget(self.btn_copy_raw_selected)

        self.btn_reinsert_raw_selected = QPushButton("Paste Raw", self.history_card)
        self.btn_reinsert_raw_selected.setObjectName("secondaryBtn")
        self.btn_reinsert_raw_selected.setStyleSheet(_insp_btn_ss)
        self.btn_reinsert_raw_selected.clicked.connect(self._reinsert_raw_selected_history)
        self.btn_reinsert_raw_selected.setVisible(False)
        self.btn_reinsert_raw_selected.setEnabled(False)
        action_row.addWidget(self.btn_reinsert_raw_selected)

        action_row.addStretch()
        card_layout.addLayout(action_row)

        history_splitter.addWidget(self.history_card)
        history_splitter.setSizes([595, 425])
        layout.addWidget(history_splitter, 1)
        return tab

    def _create_cost_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } QWidget#costScrollChild { background: transparent; }")

        tab = QWidget()
        tab.setObjectName("costScrollChild")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)

        # Top Page Header + Segmented Time Switcher
        hdr_row = QHBoxLayout()
        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(2)
        c_title = QLabel("Cost & Productivity", tab)
        c_title.setObjectName("heroBannerTitle")
        hdr_col.addWidget(c_title)
        c_sub = QLabel("Real-time token economics, time savings, and writing velocity across 29 milestone tiers.", tab)
        c_sub.setObjectName("descLabel")
        c_sub.setWordWrap(True)
        hdr_col.addWidget(c_sub)
        hdr_row.addLayout(hdr_col, 1)

        self.cost_period_seg = SegmentedControl(["Today", "This Week", "All-Time"], tab)
        self.cost_period_seg.set_current_index(1, emit_signal=False)
        self.cost_period_seg.segment_changed.connect(self._on_cost_period_changed)
        hdr_row.addWidget(self.cost_period_seg)
        layout.addLayout(hdr_row)

        # 1. Unified 4-Tile Hero KPI Row (Updates dynamically with selected Segmented Tab)
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self._cost_kpi_widgets: Dict[str, Tuple[QLabel, QLabel]] = {}
        kpi_defs = [
            ("time_saved", "TIME SAVED", "+0s", "0.0x faster than typing"),
            ("volume", "SPOKEN VOLUME", "0 words", "0 dictations · 0 prompts"),
            ("tokens", "TOKEN USAGE", "0", "1,000,000 / day Free Quota"),
            ("cost", "EST. API COST", "$0.0000", "Smart Economizer active"),
        ]
        for k_key, k_title, k_def, k_sub in kpi_defs:
            tile = QFrame(tab)
            tile.setObjectName("kpiTile")
            t_lay = QVBoxLayout(tile)
            t_lay.setContentsMargins(16, 14, 16, 14)
            t_lay.setSpacing(4)
            lbl_t = QLabel(k_title, tile)
            lbl_t.setObjectName("kpiTitle")
            lbl_v = QLabel(k_def, tile)
            lbl_v.setObjectName("kpiValue")
            if k_key == "cost":
                lbl_v.setStyleSheet("color: #34D399; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 23px; font-weight: 700; border: none; background: transparent;")
            lbl_s = QLabel(k_sub, tile)
            lbl_s.setObjectName("kpiSub")
            t_lay.addWidget(lbl_t)
            t_lay.addWidget(lbl_v)
            t_lay.addWidget(lbl_s)
            self._cost_kpi_widgets[k_key] = (lbl_v, lbl_s)
            kpi_row.addWidget(tile, 1)
        layout.addLayout(kpi_row)

        # 2. Writing Milestone Progress Card
        milestone_card = QFrame(self)
        milestone_card.setObjectName("milestoneCard")
        m_layout = QVBoxLayout(milestone_card)
        m_layout.setContentsMargins(16, 14, 16, 14)
        m_layout.setSpacing(8)

        m_top = QHBoxLayout()
        m_title = QLabel("Writing Publication Milestone", milestone_card)
        m_title.setObjectName("blueSectionHeader")
        m_top.addWidget(m_title)
        m_top.addStretch()

        self.lbl_milestone_badge = QLabel("Voice Novice", milestone_card)
        self.lbl_milestone_badge.setObjectName("milestoneBadge")
        m_top.addWidget(self.lbl_milestone_badge)
        m_layout.addLayout(m_top)

        self.lbl_milestone_desc = QLabel("Start dictating to unlock voice writing milestones!", milestone_card)
        self.lbl_milestone_desc.setWordWrap(True)
        self.lbl_milestone_desc.setObjectName("milestoneDesc")
        m_layout.addWidget(self.lbl_milestone_desc)

        self.milestone_progress_bar = QProgressBar(milestone_card)
        self.milestone_progress_bar.setRange(0, 100)
        self.milestone_progress_bar.setValue(0)
        self.milestone_progress_bar.setTextVisible(True)
        self.milestone_progress_bar.setMinimumHeight(16)
        m_layout.addWidget(self.milestone_progress_bar)
        layout.addWidget(milestone_card)

        # 3. Auto Cost Mode Economizer Card (with Apple ToggleSwitch)
        auto_cost_card = QFrame(self)
        auto_cost_card.setObjectName("autoCostCard")
        ac_layout = QVBoxLayout(auto_cost_card)
        ac_layout.setContentsMargins(16, 14, 16, 14)
        ac_layout.setSpacing(8)

        ac_header = QHBoxLayout()
        ac_title = QLabel("Auto Cost Mode (Smart Economizer)", auto_cost_card)
        ac_title.setObjectName("blueSectionHeader")
        ac_header.addWidget(ac_title)
        ac_header.addStretch()

        self.auto_cost_badge = QLabel("ACTIVE · ~85% CHEAPER", auto_cost_card)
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

        self.cb_auto_cost_mode = ToggleSwitch("Enable Auto Cost Mode (Recommended for maximum speed and lowest API costs)", auto_cost_card)
        self.cb_auto_cost_mode.setChecked(True)
        self.cb_auto_cost_mode.toggled.connect(self._on_auto_cost_toggled)
        ac_layout.addWidget(self.cb_auto_cost_mode)
        layout.addWidget(auto_cost_card)

        layout.addStretch()
        scroll.setWidget(tab)
        return scroll

    def _on_cost_period_changed(self, idx: int, _label: str):
        self._update_cost_hero_kpis(idx)

    def _update_cost_hero_kpis(self, idx: int):
        stats = getattr(self, "_last_cost_stats", None)
        if not stats or not hasattr(self, "_cost_kpi_widgets"):
            return
        keys = ["today", "this_week", "all_time"]
        d = stats.get(keys[max(0, min(2, idx))], stats.get("this_week", {}))
        if not d:
            return
        self._cost_kpi_widgets["time_saved"][0].setText(f"+{d.get('time_saved_str', '0s')}")
        self._cost_kpi_widgets["time_saved"][1].setText(
            f"{d.get('speedup_multiplier', '0.0x')} faster · vs ~{d.get('typing_time_str', '0s')}"
        )
        self._cost_kpi_widgets["volume"][0].setText(f"{d.get('total_words', 0):,} words")
        self._cost_kpi_widgets["volume"][1].setText(
            f"{d.get('dictations', 0)} dictations · {d.get('transformations', 0)} transforms"
        )
        self._cost_kpi_widgets["tokens"][0].setText(str(d.get("tokens_used_str", "0")).replace(" tokens", ""))
        self._cost_kpi_widgets["tokens"][1].setText(str(d.get("tokens_left_str", "1,000,000 Free Quota")))
        self._cost_kpi_widgets["cost"][0].setText(d.get("cost_formatted", "$0.0000"))
        self._cost_kpi_widgets["cost"][1].setText("Smart Economizer active" if self.cb_auto_cost_mode.isChecked() else "Standard routing")

    def _update_cost_prediction(self, *args):
        """No-op stub (interactive voice cost predictor and pricing matrix cards removed)."""
        pass

    def _on_auto_cost_toggled(self, checked: bool):
        if hasattr(self, 'auto_cost_badge') and self.auto_cost_badge:
            is_light = (self.theme_mode == "light")
            if checked:
                self.auto_cost_badge.setText("ACTIVE · ~85% CHEAPER")
                if is_light:
                    self.auto_cost_badge.setStyleSheet("color: #065F46; font-weight: 600; font-size: 11px; background: #ECFDF5; border: 1px solid #6EE7B7; border-radius: 10px; padding: 3px 10px;")
                else:
                    self.auto_cost_badge.setStyleSheet("color: #6EE7B7; font-weight: 600; font-size: 11px; background: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.28); border-radius: 10px; padding: 3px 10px;")
            else:
                self.auto_cost_badge.setText("OFF · STANDARD")
                if is_light:
                    self.auto_cost_badge.setStyleSheet("color: #64748B; font-weight: 500; font-size: 11px; background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 10px; padding: 3px 10px;")
                else:
                    self.auto_cost_badge.setStyleSheet("color: #94A3B8; font-weight: 500; font-size: 11px; background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.1); border-radius: 10px; padding: 3px 10px;")
        self.config.set("auto_cost_mode", checked)
        if hasattr(self, "cost_period_seg"):
            self._update_cost_hero_kpis(self.cost_period_seg.current_index())

    def _refresh_cost_stats(self):
        """Calculates and refreshes the live Cost & Productivity metrics across Today, This Week, and All-Time."""
        if not hasattr(self, '_cost_kpi_widgets') or not self._cost_kpi_widgets:
            return
        try:
            history = self.config.get_history()
            stats = CostAwarenessTracker.get_aggregated_stats(history, current_api_key=self.config.get_api_key())
            self._last_cost_stats = stats

            if hasattr(self, "cost_period_seg"):
                self._update_cost_hero_kpis(self.cost_period_seg.current_index())

            milestone: MilestoneInfo = stats["milestone"]
            self.lbl_milestone_badge.setText(milestone.rank_title)
            self.lbl_milestone_desc.setText(
                f"You have dictated {milestone.current_words:,} total words so far! {milestone.description}"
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
        # Column 0 checkbox toggles natively via ItemIsUserCheckable + itemChanged;
        # clicking columns 1..3 toggles column 0's checkbox cleanly without double-toggling.
        if col == 0:
            return
        chk_item = self.lang_table.item(row, 0)
        if not chk_item:
            return
        curr_state = chk_item.checkState()
        new_state = Qt.CheckState.Unchecked if curr_state == Qt.CheckState.Checked else Qt.CheckState.Checked
        chk_item.setCheckState(new_state)

    def _on_lang_item_changed(self, item: QTableWidgetItem):
        if item and item.column() == 0:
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
                is_light = (self.theme_mode == "light")
                lbl = QLabel("💡 Did you mean / Suggested:")
                lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {'#0369A1' if is_light else '#38BDF8'}; margin-right: 4px;")
                self.lang_suggestion_layout.addWidget(lbl)

                chip_ss = """
                        QPushButton {
                            font-size: 11px;
                            font-weight: 600;
                            padding: 3px 8px;
                            border-radius: 4px;
                            background-color: #EFF6FF;
                            color: #0369A1;
                            border: 1px solid #BAE6FD;
                        }
                        QPushButton:hover {
                            background-color: #0284C7;
                            border: 1px solid #0284C7;
                            color: #FFFFFF;
                        }
                    """ if is_light else """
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
                    """
                for s_name in suggestions[:4]:
                    s_obj = get_language_by_name(s_name)
                    s_flag = s_obj.flag if s_obj else "🌐"
                    btn = QPushButton(f"{s_flag} {s_name}")
                    btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn.setToolTip(f"Click to search and select {s_name}")
                    btn.setStyleSheet(chip_ss)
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

    def _format_clean_mic_label(self, dev: Dict[str, Any]) -> str:
        conn_type = dev.get("connection_type", "Built-in")
        category = dev.get("device_category", "Microphone")
        friendly = dev.get("friendly_name") or dev.get("name", "Microphone")
        if conn_type == "Wireless":
            return f"🎧 {friendly}  •  Wireless ({category})"
        if conn_type == "Wired":
            return f"🎧 {friendly}  •  Wired ({category})"
        return f"🎙️ {friendly}  •  Built-in"

    def _update_mic_specs_display(self, env: Optional[Dict[str, Any]] = None):
        if not hasattr(self, "mic_status_badge"):
            return
        if env is None:
            env = getattr(self, "_last_audio_env", None) or AudioRecorder.get_audio_environment_status()

        conn_status = env.get("connection_status", "no_device")
        rec_dev = env.get("recommended_device")
        devices = env.get("devices") or []

        # If user manually chose a specific mic in the dropdown, show specs for that mic
        chosen_dev = rec_dev
        if hasattr(self, "mic_combo") and self.mic_combo.currentData() is not None:
            sel_idx = self.mic_combo.currentData()
            for d in devices:
                if d.get("index") == sel_idx:
                    chosen_dev = d
                    break

        is_light = (getattr(self, "theme_mode", "dark") == "light")
        if conn_status == "wireless_connected" and chosen_dev:
            badge_text = f"🟢 Wireless Connected • {chosen_dev.get('device_category', 'Audio')}"
            badge_style = (
                "font-size: 11px; font-weight: 700; color: #065F46; background: #ECFDF5; "
                "border: 1px solid #A7F3D0; border-radius: 6px; padding: 3px 10px;"
                if is_light else
                "font-size: 11px; font-weight: 700; color: #10B981; background: rgba(16, 185, 129, 0.14); "
                "border: 1px solid rgba(16, 185, 129, 0.38); border-radius: 6px; padding: 3px 10px;"
            )
            status_str = "Wireless Device Connected"
        elif conn_status == "wired_connected" and chosen_dev:
            badge_text = f"🟢 Wired Connected • {chosen_dev.get('device_category', 'Audio')}"
            badge_style = (
                "font-size: 11px; font-weight: 700; color: #065F46; background: #ECFDF5; "
                "border: 1px solid #A7F3D0; border-radius: 6px; padding: 3px 10px;"
                if is_light else
                "font-size: 11px; font-weight: 700; color: #10B981; background: rgba(16, 185, 129, 0.14); "
                "border: 1px solid rgba(16, 185, 129, 0.38); border-radius: 6px; padding: 3px 10px;"
            )
            status_str = "Wired Device Connected"
        elif conn_status == "internal_only" and chosen_dev:
            badge_text = "🔵 No External Device • Built-in Mic Active"
            badge_style = (
                "font-size: 11px; font-weight: 700; color: #0369A1; background: #F0F9FF; "
                "border: 1px solid #BAE6FD; border-radius: 6px; padding: 3px 10px;"
                if is_light else
                "font-size: 11px; font-weight: 700; color: #38BDF8; background: rgba(56, 189, 248, 0.14); "
                "border: 1px solid rgba(56, 189, 248, 0.38); border-radius: 6px; padding: 3px 10px;"
            )
            status_str = "No External Device Connected (Using Built-in Mic)"
        else:
            badge_text = "🔴 No Microphone Connected"
            badge_style = (
                "font-size: 11px; font-weight: 700; color: #B91C1C; background: #FEF2F2; "
                "border: 1px solid #FECACA; border-radius: 6px; padding: 3px 10px;"
                if is_light else
                "font-size: 11px; font-weight: 700; color: #F87171; background: rgba(239, 68, 68, 0.14); "
                "border: 1px solid rgba(239, 68, 68, 0.38); border-radius: 6px; padding: 3px 10px;"
            )
            status_str = "No Device Connected"

        self.mic_status_badge.setText(badge_text)
        self.mic_status_badge.setStyleSheet(badge_style)
        if hasattr(self, "lbl_spec_category"):
            self.lbl_spec_category.setStyleSheet(
                f"font-size: 12px; font-weight: 600; color: {'#0369A1' if is_light else '#38BDF8'}; border: none; background: transparent;"
            )
        if hasattr(self, "lbl_spec_device"):
            self.lbl_spec_device.setStyleSheet(
                f"font-size: 12px; font-weight: 600; color: {'#047857' if is_light else '#10B981'}; border: none; background: transparent;"
            )
        self.mic_desc.setText(env.get("status_detail", ""))

        if chosen_dev:
            c_type = chosen_dev.get("connection_type", "Unknown")
            c_type_disp = "Wireless (Bluetooth)" if c_type == "Wireless" else ("Wired" if c_type == "Wired" else "Built-in (Internal)")
            cat_disp = chosen_dev.get("connector_detail") or chosen_dev.get("device_category", "Microphone")
            dev_disp = chosen_dev.get("friendly_name") or chosen_dev.get("name", "Default")
        else:
            c_type_disp = "None"
            cat_disp = "None Detected"
            dev_disp = "No Active Microphone"

        self.lbl_spec_status.setText(f"Connection Status: {status_str}")
        self.lbl_spec_conn_type.setText(f"Connection Type: {c_type_disp}")
        self.lbl_spec_category.setText(f"Category / Connector: {cat_disp}")
        self.lbl_spec_device.setText(f"Active Microphone: {dev_disp}")

    def _on_mic_selection_changed(self):
        if getattr(self, "_mic_test_active", False) or getattr(self, "_mic_test_starting", False):
            self._stop_mic_test()
        self._update_mic_specs_display()

    @staticmethod
    def _compute_mic_signature(env: Dict[str, Any]):
        devices = env.get("devices") or []
        return (
            env.get("connection_status"),
            tuple((d.get("index"), d.get("name"), d.get("connection_type"), d.get("device_category")) for d in devices),
        )

    def _apply_audio_env(self, env: Dict[str, Any], force_rebuild: bool = False):
        self._last_audio_env = env
        devices = env.get("devices") or []
        sig = self._compute_mic_signature(env)
        sig_changed = (sig != getattr(self, "_last_mic_signature", None))
        self._last_mic_signature = sig

        if not force_rebuild and not sig_changed and self.mic_combo.count() > 0:
            return

        # Never clobber an open dropdown popup during background polling
        if not force_rebuild and self.mic_combo.view() is not None and self.mic_combo.view().isVisible():
            return

        curr_data = self.mic_combo.currentData() if hasattr(self, 'mic_combo') and self.mic_combo.count() > 0 else None
        if curr_data is None and hasattr(self, "config") and self.config:
            curr_data = self.config.get("input_device_index")
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        self.mic_combo.addItem("✨ Auto-Detect Best Microphone (Recommended)", None)
        selected_idx = 0
        for i, dev in enumerate(devices):
            self.mic_combo.addItem(self._format_clean_mic_label(dev), dev['index'])
            if curr_data is not None and dev['index'] == curr_data:
                selected_idx = i + 1
        self.mic_combo.setCurrentIndex(selected_idx)
        self.mic_combo.blockSignals(False)
        self._update_mic_specs_display(env)

    def _populate_mics(self):
        env = AudioRecorder.get_audio_environment_status(force_refresh=False)
        self._apply_audio_env(env, force_rebuild=True)

    def _on_rescan_mics_clicked(self):
        self._start_async_mic_scan(force_refresh=True, user_triggered=True)

    def _emit_topology_hotplug(self):
        """Thread-safe trampoline from background Win32 topology watcher to Qt GUI thread."""
        try:
            self.topology_hotplug_signal.emit()
        except Exception:
            pass

    def _on_topology_hotplug_ui(self):
        """Runs on Qt GUI thread whenever wired/wireless audio hardware changes."""
        try:
            if (
                self.isVisible()
                and not getattr(self, "_mic_test_active", False)
                and not getattr(self, "_mic_test_starting", False)
            ):
                self._start_async_mic_scan(force_refresh=True, user_triggered=False)
        except Exception:
            pass

    def _start_async_mic_scan(self, force_refresh: bool = True, user_triggered: bool = False):
        if getattr(self, "_mic_scan_in_flight", False):
            return
        self._mic_scan_in_flight = True
        if user_triggered and hasattr(self, "btn_refresh_mics") and self.btn_refresh_mics:
            self.btn_refresh_mics.setEnabled(False)
            self.btn_refresh_mics.setText("Scanning...")

        def _worker():
            env = None
            try:
                env = AudioRecorder.get_audio_environment_status(force_refresh=force_refresh)
            except Exception as e:
                logger.debug(f"Async audio device scan note: {e}")
            finally:
                try:
                    self.audio_env_updated.emit(env, user_triggered)
                except Exception:
                    self._mic_scan_in_flight = False

        threading.Thread(target=_worker, daemon=True, name="SettingsAudioScan").start()

    def _on_audio_env_updated(self, env: object, user_triggered: bool):
        self._mic_scan_in_flight = False
        if hasattr(self, "btn_refresh_mics") and self.btn_refresh_mics:
            self.btn_refresh_mics.setEnabled(True)
            self.btn_refresh_mics.setText("Rescan Devices")
        if isinstance(env, dict):
            self._apply_audio_env(env, force_rebuild=user_triggered)

    def _load_values(self, defer_heavy_tabs: bool = False):
        # API Key
        current_k = self.config.get_api_key()
        self.api_key_input.setText(current_k)
        gemini_is_invalid = False
        try:
            from ..transcription.engine import UnifiedTranscriptionEngine
            from ..transformation.gemini_transform_service import GeminiTransformService
            gemini_is_invalid = bool(
                current_k
                and (
                    current_k in UnifiedTranscriptionEngine._gemini_invalid_keys
                    or current_k in GeminiTransformService._gemini_invalid_keys
                )
            )
        except Exception:
            pass
        if not current_k:
            self.api_status_label.setText("⚠️ Gemini API key not configured. Click '📋 Paste & Test' or paste your key above.")
            self.api_status_label.setStyleSheet("color: #F59E0B; border: none;")
        elif gemini_is_invalid:
            self.api_status_label.setText("❌ Invalid API key: Current Gemini API key is not recognized. Please paste a valid key.")
            self.api_status_label.setStyleSheet("color: #EF4444; font-weight: 600; border: none;")
        else:
            self.api_status_label.setText("🔑 Key loaded. Click '⚡ Test & Save' or press Enter to verify connection anytime.")
            self.api_status_label.setStyleSheet("color: #94A3B8; border: none;")

        # Groq API Key
        if hasattr(self, 'groq_key_input'):
            groq_k = self.config.get("groq_api_key", "") or os.environ.get("GROQ_API_KEY", "")
            self.groq_key_input.setText(groq_k)
            groq_is_invalid = False
            try:
                from ..transcription.engine import UnifiedTranscriptionEngine
                from ..transformation.gemini_transform_service import GeminiTransformService
                groq_is_invalid = bool(
                    groq_k
                    and (
                        groq_k in UnifiedTranscriptionEngine._groq_invalid_keys
                        or groq_k in GeminiTransformService._groq_invalid_keys
                    )
                )
            except Exception:
                pass
            if groq_is_invalid:
                self.groq_status_label.setText("❌ Invalid API key: Current Groq API key is not recognized (HTTP 401). Please paste a valid key.")
                self.groq_status_label.setStyleSheet("color: #EF4444; font-weight: 600; border: none;")
            elif groq_k:
                self.groq_status_label.setText("⚡ Groq API key loaded. Click '⚡ Test & Save' to verify anytime.")
                self.groq_status_label.setStyleSheet("color: #10B981; border: none;")
            else:
                self.groq_status_label.setText("⚠️ Groq API key not configured. Click '📋 Paste & Test' or paste your key above.")
                self.groq_status_label.setStyleSheet("color: #F59E0B; border: none;")

        # Model Selection (Production Models)
        model_name = self.config.get("model_name", "gemini-2.5-flash")
        if model_name == "ollama-qwen2.5":
            model_name = "ollama-qwen3"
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
        if hasattr(self, "profile_combo") and self.profile_combo:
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
        if hasattr(self, "cb_auto_prompt") and self.cb_auto_prompt:
            self.cb_auto_prompt.setChecked(self.config.get("auto_prompt_conversion", False))
        self.cb_start_with_windows.setChecked(self.config.get("start_with_windows", True))

        # Preset Mode
        preset = self.config.get("mode_preset", "clean_dictation")

        vocab = self.config.get("custom_vocabulary", [])
        self.vocab_input.setText(", ".join(vocab))

        # Audio Device & DSP / Offline Options
        dev_idx = self.config.get("input_device_index")
        if dev_idx is not None:
            matched_idx = 0
            for i in range(self.mic_combo.count()):
                if self.mic_combo.itemData(i) == dev_idx:
                    matched_idx = i
                    break
            self.mic_combo.setCurrentIndex(matched_idx)
        else:
            self.mic_combo.setCurrentIndex(0)
        self._update_mic_specs_display()

        if hasattr(self, 'cb_dsp_fan_filter') and self.cb_dsp_fan_filter:
            self.cb_dsp_fan_filter.setChecked(self.config.get("dsp_fan_filter_enabled", True))
        if hasattr(self, 'cb_dsp_noise_gate') and self.cb_dsp_noise_gate:
            self.cb_dsp_noise_gate.setChecked(self.config.get("dsp_noise_gate_enabled", False))
        if hasattr(self, 'cb_offline_fallback') and self.cb_offline_fallback:
            self.cb_offline_fallback.setChecked(self.config.get("offline_fallback_enabled", True))
        if hasattr(self, 'cb_whisper_mode') and self.cb_whisper_mode:
            self.cb_whisper_mode.setChecked(bool(self.config.get("whisper_mode", False) or self.config.get("whisper_mode_enabled", False)))
        if hasattr(self, 'cb_vision_guided') and self.cb_vision_guided:
            vg_on = bool(self.config.get("vision_guided_enabled", False))
            self.cb_vision_guided.setChecked(vg_on)
            if hasattr(self, 'vision_privacy_notice') and self.vision_privacy_notice:
                self.vision_privacy_notice.setVisible(vg_on)
        if hasattr(self, 'vision_blocklist_input') and self.vision_blocklist_input:
            bl = self.config.get("vision_privacy_blocklist", [])
            if isinstance(bl, list):
                self.vision_blocklist_input.setText(", ".join(str(x).strip() for x in bl if str(x).strip()))
            elif isinstance(bl, str):
                self.vision_blocklist_input.setText(bl)
        if hasattr(self, 'cb_caret_context') and self.cb_caret_context:
            self.cb_caret_context.setChecked(bool(self.config.get("caret_context_enabled", True)))
        if hasattr(self, 'cb_auto_learner') and self.cb_auto_learner:
            self.cb_auto_learner.setChecked(bool(self.config.get("auto_learn_enabled", True)))
        if hasattr(self, 'cleanup_level_combo') and self.cleanup_level_combo:
            c_lvl = str(self.config.get("cleanup_level", "auto")).lower()
            idx = self.cleanup_level_combo.findData(c_lvl)
            if idx >= 0:
                self.cleanup_level_combo.setCurrentIndex(idx)
        if hasattr(self, 'writing_style_combo') and self.writing_style_combo:
            w_style = str(self.config.get("writing_style", "auto")).lower()
            idx = self.writing_style_combo.findData(w_style)
            if idx >= 0:
                self.writing_style_combo.setCurrentIndex(idx)

        if not defer_heavy_tabs:
            self._deferred_langs_loaded = True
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
        if not defer_heavy_tabs:
            self._deferred_history_loaded = True
            self._deferred_cost_loaded = True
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
            "moonshine-onnx": "Moonshine ONNX (Useful-Sensors Edge Speech — Sub-100ms CPU)",
            "gemini-2.5-flash": "Gemini 2.5 Flash (Flagship Speech & AI Grammar Polish)",
            "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (Lowest Latency Cloud Speech)",
            "ollama-qwen3": "Ollama Qwen 3 1.7B (100% Local GPU Offline Brain)"
        }
        name = display_names.get(model_code, model_code)
        if hasattr(self, "router_active_badge") and self.router_active_badge:
            self.router_active_badge.setText(f"Active AI Model: {name}")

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
            if model_code == "ollama-qwen3":
                self.config.set("ollama_model", "qwen3:1.7b")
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
            if model_code == "ollama-qwen3":
                self.config.set("ollama_model", "qwen3:1.7b")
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

            # Live audio hardware hot-plug refresh off the GUI thread when Audio Device tab is visible
            if (
                self.isVisible()
                and hasattr(self, "tabs")
                and hasattr(self, "mic_combo")
                and not getattr(self, "_mic_test_active", False)
                and not getattr(self, "_mic_test_starting", False)
                and not getattr(self, "_mic_scan_in_flight", False)
                and not (self.mic_combo.view() is not None and self.mic_combo.view().isVisible())
            ):
                curr_tab_text = self.tabs.tabText(self.tabs.currentIndex()).lower()
                if "audio" in curr_tab_text:
                    self._start_async_mic_scan(force_refresh=True, user_triggered=False)

            # Intentionally do not overwrite in-memory state from disk while user is configuring settings
            pass
        except Exception as e:
            logger.debug(f"Live poll note: {e}")

    # --- Dictionary Management ---
    def _on_dict_row_selected(self, item=None):
        sel_row = self.dict_table.currentRow()
        is_light = (self.theme_mode == "light")
        for r in range(self.dict_table.rowCount()):
            pill = getattr(self, "_dict_target_pills", {}).get(r)
            if pill is not None:
                if r == sel_row:
                    pill.setStyleSheet(
                        "background: #ECFDF5; color: #065F46; border: 1px solid #34D399; border-radius: 11px; padding: 3px 12px; font-size: 12px; font-weight: 600;"
                        if is_light
                        else "background: rgba(16, 185, 129, 0.16); color: #6EE7B7; border: 1px solid rgba(52, 211, 153, 0.45); border-radius: 11px; padding: 3px 12px; font-size: 12px; font-weight: 600;"
                    )
                else:
                    pill.setStyleSheet(
                        "background: #F1F5F9; color: #1E293B; border: 1px solid #CBD5E1; border-radius: 11px; padding: 3px 12px; font-size: 12px; font-weight: 500;"
                        if is_light
                        else "background: rgba(255, 255, 255, 0.055); color: #E2E8F0; border: 1px solid rgba(255, 255, 255, 0.11); border-radius: 11px; padding: 3px 12px; font-size: 12px; font-weight: 500;"
                    )

        if sel_row >= 0:
            spoken_item = self.dict_table.item(sel_row, 0)
            rep_pill = getattr(self, "_dict_target_pills", {}).get(sel_row)
            spoken = spoken_item.text() if spoken_item else ""
            rep = rep_pill.text() if rep_pill else ""
            self.dict_selection_info.setText(f"Selected: \"{spoken}\" -> \"{rep}\"")
        else:
            self.dict_selection_info.setText("")

    def _refresh_dictionary(self):
        self.dict_table.setRowCount(0)
        self._dict_target_pills = {}
        dictionary = self.config.get_dictionary()
        item_font = QFont("Century", 10, QFont.Weight.Medium)
        is_light = (self.theme_mode == "light")

        for row, entry in enumerate(dictionary):
            self.dict_table.insertRow(row)
            self.dict_table.setRowHeight(row, 48)
            scope_val = str(entry.get("app_scope", "global") or "global").strip().lower()
            is_auto = bool(entry.get("auto_learned", False))
            tip_parts = []
            if scope_val != "global":
                tip_parts.append(f"App Scope: {scope_val}")
            if is_auto:
                tip_parts.append("Auto-Learned")
            tip_str = " | ".join(tip_parts)

            item_spoken = QTableWidgetItem(entry.get("spoken", ""))
            item_spoken.setData(Qt.ItemDataRole.UserRole, row)
            item_spoken.setFont(item_font)
            item_spoken.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            if tip_str:
                item_spoken.setToolTip(tip_str)
            self.dict_table.setItem(row, 0, item_spoken)

            # Column 1: Clean ASCII arrow '->'
            arr_item = QTableWidgetItem("->")
            arr_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            arr_item.setForeground(QColor("#64748B"))
            arr_item.setData(Qt.ItemDataRole.UserRole, {"replacement": entry.get("replacement", ""), "app_scope": scope_val, "auto_learned": is_auto})
            self.dict_table.setItem(row, 1, arr_item)

            # Column 2: Target Replacement Pill
            rep_host = QWidget(self.dict_table)
            rep_host.setObjectName("dictRepHost")
            rep_host.setStyleSheet("QWidget#dictRepHost { background: transparent; border: none; }")
            rep_lay = QHBoxLayout(rep_host)
            rep_lay.setContentsMargins(6, 4, 6, 4)
            rep_pill = QLabel(entry.get("replacement", ""), rep_host)
            if tip_str:
                rep_pill.setToolTip(tip_str)
            rep_lay.addWidget(rep_pill)
            rep_lay.addStretch()
            self._dict_target_pills[row] = rep_pill
            self.dict_table.setCellWidget(row, 2, rep_host)

            # Column 3: Inline Edit & Remove Buttons (spaced cleanly with scrollbar clearance)
            act_host = QWidget(self.dict_table)
            act_host.setObjectName("dictActHost")
            act_host.setStyleSheet("QWidget#dictActHost { background: transparent; border: none; }")
            act_lay = QHBoxLayout(act_host)
            act_lay.setContentsMargins(6, 4, 12, 4)
            act_lay.setSpacing(10)
            act_lay.addStretch()

            btn_ed = QPushButton("Edit", act_host)
            btn_ed.setObjectName("inlineEditBtn")
            btn_ed.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_ed.setFixedSize(56, 28)
            btn_ed.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_ed.clicked.connect(lambda _=False, idx=row: self._edit_dict_entry_at(idx))
            act_lay.addWidget(btn_ed)

            btn_rm = QPushButton("Remove", act_host)
            btn_rm.setObjectName("inlineRemoveBtn")
            btn_rm.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_rm.setFixedSize(78, 28)
            btn_rm.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_rm.clicked.connect(lambda _=False, idx=row: self._delete_dict_entry_at(idx))
            act_lay.addWidget(btn_rm)
            act_lay.addStretch()

            self.dict_table.setCellWidget(row, 3, act_host)

        if self.dict_table.rowCount() > 0:
            self.dict_table.setCurrentCell(0, 0)
        self._on_dict_row_selected()
        if hasattr(self, "dict_quick_test_input"):
            self._on_dict_quick_test_changed(self.dict_quick_test_input.text())

    def _on_dict_quick_test_changed(self, text: str):
        if not hasattr(self, "dict_quick_test_output"):
            return
        res = text or ""
        try:
            import re
            dictionary = self.config.get_dictionary() or []
            # Apply longest spoken phrases first with word boundaries
            sorted_rules = sorted(
                [d for d in dictionary if isinstance(d, dict) and d.get("spoken") and d.get("replacement")],
                key=lambda d: len(str(d.get("spoken", ""))),
                reverse=True,
            )
            for d in sorted_rules:
                sp = str(d.get("spoken", "")).strip()
                rep = str(d.get("replacement", "")).strip()
                if not sp:
                    continue
                # Support slash-separated variants if any, e.g. "Shriniwas / Shreenivas"
                variants = [v.strip() for v in sp.split("/") if v.strip()] if "/" in sp else [sp]
                for var in variants:
                    pat = re.compile(r"(?<!\w)" + re.escape(var) + r"(?!\w)", re.IGNORECASE)
                    res = pat.sub(rep, res)
        except Exception as e:
            logger.debug(f"Dictionary quick test note: {e}")
        self.dict_quick_test_output.setText(f'"{res}"' if res else "")

    def _filter_dictionary(self, query: str):
        query = (query or "").lower()
        for row in range(self.dict_table.rowCount()):
            spoken = (self.dict_table.item(row, 0).text() if self.dict_table.item(row, 0) else "").lower()
            pill = getattr(self, "_dict_target_pills", {}).get(row)
            rep = pill.text().lower() if pill else ""
            self.dict_table.setRowHidden(row, query not in spoken and query not in rep)
        if isinstance(self.dict_table, NavigableTableWidget):
            self.dict_table.ensure_visible_selection()
        self._on_dict_row_selected()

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
        self._edit_dict_entry_at(actual_idx)

    def _edit_dict_entry_at(self, actual_idx: int):
        dictionary = self.config.get_dictionary()
        if actual_idx < 0 or actual_idx >= len(dictionary):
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
        self._delete_dict_entry_at(actual_idx)

    def _delete_dict_entry_at(self, actual_idx: int):
        dictionary = self.config.get_dictionary()
        if 0 <= actual_idx < len(dictionary):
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
    def _clear_snippet_trigger_chips(self):
        if not hasattr(self, "snippet_triggers_flow"):
            return
        while self.snippet_triggers_flow.count():
            item = self.snippet_triggers_flow.takeAt(0)
            if item is not None:
                w = item.widget()
                if w is not None:
                    w.deleteLater()

    def _refresh_snippets(self, select_content: Optional[str] = None):
        prev_row = self.snippet_table.currentRow()
        self.snippet_table.setRowCount(0)
        snippets = self.config.get_snippets()
        item_font = QFont("Century", 10)
        item_font.setWeight(QFont.Weight.DemiBold)
        target_row = 0
        for idx, snip in enumerate(snippets):
            triggers = extract_snippet_triggers(snip)
            if not triggers:
                continue
            primary_trig = triggers[0]
            display_trig = primary_trig if len(triggers) == 1 else f"{primary_trig}  (+{len(triggers) - 1})"
            tbl_row = self.snippet_table.rowCount()
            self.snippet_table.insertRow(tbl_row)
            self.snippet_table.setRowHeight(tbl_row, 42)
            item_trig = QTableWidgetItem(display_trig)
            item_trig.setData(Qt.ItemDataRole.UserRole, idx)
            item_trig.setData(Qt.ItemDataRole.UserRole + 1, triggers)
            item_trig.setToolTip("\n".join(f"• {t}" for t in triggers))
            item_trig.setFont(item_font)
            item_trig.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            full_cnt = snip.get("content", "")
            content_preview = full_cnt.replace("\n", "  |  ")
            item_content = QTableWidgetItem(content_preview)
            item_content.setData(Qt.ItemDataRole.UserRole, full_cnt)
            item_content.setFont(item_font)
            item_content.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            self.snippet_table.setItem(tbl_row, 0, item_trig)
            self.snippet_table.setItem(tbl_row, 1, item_content)
            if select_content is not None and full_cnt == select_content:
                target_row = tbl_row
        if select_content is None and 0 <= prev_row < self.snippet_table.rowCount():
            target_row = prev_row
        if self.snippet_table.rowCount() > 0:
            self.snippet_table.setCurrentCell(target_row, 0)
            self._on_snippet_selected()
        elif hasattr(self, "snippet_preview_title"):
            self.snippet_preview_title.setText("No Voice Triggers Configured")
            self._clear_snippet_trigger_chips()
            if hasattr(self, "snippet_triggers_wrap"):
                self.snippet_triggers_wrap.setVisible(False)
            self.snippet_preview_text.clear()
        if hasattr(self, "snippet_search") and self.snippet_search.text():
            self._filter_snippets(self.snippet_search.text())

    def _on_snippet_selected(self):
        if not hasattr(self, "snippet_preview_text"):
            return
        row = self.snippet_table.currentRow()
        if row < 0:
            return
        trig_item = self.snippet_table.item(row, 0)
        cont_item = self.snippet_table.item(row, 1)
        triggers = (trig_item.data(Qt.ItemDataRole.UserRole + 1) if trig_item else None) or []
        if not triggers and trig_item and trig_item.text():
            triggers = [trig_item.text()]
        full_content = (cont_item.data(Qt.ItemDataRole.UserRole) if cont_item else "") or ""

        if len(triggers) <= 1:
            trig = triggers[0] if triggers else ""
            self.snippet_preview_title.setText(f'Trigger: "{trig}"')
        else:
            self.snippet_preview_title.setText(f"{len(triggers)} Voice Triggers → Same Preview")

        self._clear_snippet_trigger_chips()
        if hasattr(self, "snippet_triggers_wrap"):
            is_light = (getattr(self, "theme_mode", "dark") == "light")
            chip_css = (
                "background: #EEF2FF; color: #3730A3; border: 1px solid #C7D2FE; "
                "border-radius: 6px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
                if is_light
                else "background: rgba(99, 102, 241, 0.16); color: #C7D2FE; border: 1px solid rgba(129, 140, 248, 0.35); "
                "border-radius: 6px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
            )
            for t in triggers:
                chip = QLabel(t, self.snippet_triggers_wrap)
                chip.setStyleSheet(chip_css)
                self.snippet_triggers_flow.addWidget(chip)
            self.snippet_triggers_wrap.setVisible(bool(triggers))

        self.snippet_preview_text.setPlainText(full_content)

    def _copy_selected_snippet(self):
        if hasattr(self, "snippet_preview_text"):
            txt = self.snippet_preview_text.toPlainText()
            if txt:
                QApplication.clipboard().setText(txt)
                if hasattr(self, "save_status_label"):
                    self.save_status_label.setText("Snippet copied to clipboard!")
                    QTimer.singleShot(2500, lambda: self.save_status_label.setText("") if hasattr(self, "save_status_label") else None)

    def _filter_snippets(self, query: str):
        query = query.lower()
        for row in range(self.snippet_table.rowCount()):
            trig_item = self.snippet_table.item(row, 0)
            triggers = (trig_item.data(Qt.ItemDataRole.UserRole + 1) if trig_item else None) or []
            trig_haystack = " ".join(str(t) for t in triggers).lower() if triggers else (trig_item.text() if trig_item else "").lower()
            content = (self.snippet_table.item(row, 1).text() if self.snippet_table.item(row, 1) else "").lower()
            self.snippet_table.setRowHidden(row, bool(query) and (query not in trig_haystack and query not in content))
        if isinstance(self.snippet_table, NavigableTableWidget):
            self.snippet_table.ensure_visible_selection()
        self._on_snippet_selected()

    def _add_snippet_entry(self):
        dlg = SnippetEditDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.get_data()
            snippets = self.config.get_snippets()
            matched_existing = any(
                (s.get("content") or s.get("text") or "").strip() == data["content"]
                for s in snippets
            )
            snippets.append(data)
            self.config.set_snippets(snippets)
            self._refresh_snippets(select_content=data["content"])
            if matched_existing and hasattr(self, "save_status_label"):
                self.save_status_label.setText("Added voice trigger(s) to existing preview!")
                QTimer.singleShot(3000, lambda: self.save_status_label.setText("") if hasattr(self, "save_status_label") else None)

    def _edit_snippet_entry(self, _index=None, focus_new_trigger: bool = False):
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
        existing_triggers = extract_snippet_triggers(entry)
        dlg = SnippetEditDialog(
            trigger=existing_triggers[0] if existing_triggers else "",
            triggers=existing_triggers,
            content=entry.get("content", ""),
            focus_new_trigger=focus_new_trigger,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_data = dlg.get_data()
            snippets[actual_idx] = new_data
            self.config.set_snippets(snippets)
            self._refresh_snippets(select_content=new_data["content"])

    def _add_trigger_to_selected(self):
        self._edit_snippet_entry(focus_new_trigger=True)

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
        menu.setStyleSheet(_dialog_theme_style(self))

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
            "ollama-qwen3"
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
        from ..config import HISTORY_FILE
        saved_id = self._selected_entry_id
        saved_section = self._selected_entry_section

        existing_root = self.history_tree.invisibleRootItem()
        had_existing_nodes = existing_root.childCount() > 0
        seen_sections = set()
        expanded_sections = set()
        for i in range(existing_root.childCount()):
            top = existing_root.child(i)
            sec_key = top.data(0, Qt.ItemDataRole.UserRole)
            if sec_key is not None:
                seen_sections.add(sec_key)
                if top.isExpanded():
                    expanded_sections.add(sec_key)

        history = self.config.get_history()
        try:
            if HISTORY_FILE.exists():
                self._last_history_mtime = HISTORY_FILE.stat().st_mtime
            self._last_history_len = len(history)
            self._last_top_id = history[0].get("id", "") if history else ""
        except Exception:
            pass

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

        self.history_tree.setUpdatesEnabled(False)
        self.history_tree.blockSignals(True)
        try:
            self.history_tree.clear()

            # 1. Pinned Group (at top if any pinned entries match filter)
            if pinned_entries:
                pinned_root = QTreeWidgetItem(self.history_tree)
                pinned_root.setText(0, f"📌 Pinned Transcripts ({len(pinned_entries)})")
                pinned_root.setData(0, Qt.ItemDataRole.UserRole, "__pinned__")
                pinned_root.setFlags(Qt.ItemFlag.ItemIsEnabled)
                pinned_root.setFirstColumnSpanned(True)
                pinned_root.setForeground(0, QColor("#F59E0B"))
                pinned_font = pinned_root.font(0)
                pinned_font.setBold(True)
                pinned_root.setFont(0, pinned_font)
                pinned_expanded = ("__pinned__" in expanded_sections) if (had_existing_nodes and "__pinned__" in seen_sections) else True
                pinned_root.setExpanded(pinned_expanded)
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
                b_root.setData(0, Qt.ItemDataRole.UserRole, b_name)
                b_root.setFlags(Qt.ItemFlag.ItemIsEnabled)
                b_root.setFirstColumnSpanned(True)
                b_root.setForeground(0, QColor("#38BDF8"))
                b_font = b_root.font(0)
                b_font.setBold(True)
                b_root.setFont(0, b_font)
                if had_existing_nodes and b_name in seen_sections:
                    b_root.setExpanded(b_name in expanded_sections)
                elif b_name in ("Today", "Yesterday", "Earlier this Week"):
                    b_root.setExpanded(True)
                else:
                    b_root.setExpanded(False)

                for entry in b_list:
                    self._add_tree_item(b_root, entry)

            self.history_tree.doItemsLayout()
        finally:
            self.history_tree.blockSignals(False)
            self.history_tree.setUpdatesEnabled(True)

        self._selected_entry_id = saved_id
        self._selected_entry_section = saved_section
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
            # Multi-line preview showing both AI Prompt and Spoken Dictation cleanly aligned
            prompt_preview = format_history_preview(text, max_chars=140, max_lines=2)
            raw_preview = format_history_preview(raw_text, max_chars=100, max_lines=1)
            if custom_title:
                col0_text = f"{pin_mark}{fav_mark}✨ {custom_title} — [Prompt: \"{prompt_preview}\" | 🗣️ Spoken: \"{raw_preview}\"]"
            else:
                col0_text = f"{pin_mark}{fav_mark}✨ Prompt: \"{prompt_preview}\"\n🗣️ Spoken: \"{raw_preview}\""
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

        # Column 1: Application (single-line)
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
        is_light = (self.theme_mode == "light")
        item.setText(1, f"{app_icon} {app_name}")
        item.setTextAlignment(1, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        item.setForeground(1, QColor("#1E293B" if is_light else "#CBD5E1"))

        # Column 2: Model (single-line)
        model_name = entry.get("model", "gemini-3.5-flash")
        short_model = model_name.replace("gemini-", "")
        item.setText(2, f"🤖 {short_model}")
        item.setTextAlignment(2, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        item.setForeground(2, QColor("#475569" if is_light else "#94A3B8"))

        # Column 3: Time (single-line)
        time_str = entry.get("time_str", "")
        if " " in time_str:
            time_only = time_str.split(" ", 1)[1]
        else:
            time_only = time_str
        item.setText(3, f"🕒 {time_only}")
        item.setTextAlignment(3, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        item.setForeground(3, QColor("#475569" if is_light else "#94A3B8"))

        item.setData(0, Qt.ItemDataRole.UserRole, entry)

    def _restore_tree_selection(self):
        root = self.history_tree.invisibleRootItem()
        if self._selected_entry_id:
            fallback_match = None
            for i in range(root.childCount()):
                cat_node = root.child(i)
                cat_sec = cat_node.data(0, Qt.ItemDataRole.UserRole)
                for j in range(cat_node.childCount()):
                    leaf = cat_node.child(j)
                    entry = leaf.data(0, Qt.ItemDataRole.UserRole)
                    if isinstance(entry, dict) and entry.get("id") == self._selected_entry_id:
                        if self._selected_entry_section is None or cat_sec == self._selected_entry_section:
                            if not cat_node.isExpanded():
                                cat_node.setExpanded(True)
                            self.history_tree.setCurrentItem(leaf)
                            self.history_tree.scrollToItem(leaf, QAbstractItemView.ScrollHint.EnsureVisible)
                            return
                        if fallback_match is None:
                            fallback_match = (cat_node, leaf)
            if fallback_match is not None:
                cat_node, leaf = fallback_match
                if not cat_node.isExpanded():
                    cat_node.setExpanded(True)
                self.history_tree.setCurrentItem(leaf)
                self.history_tree.scrollToItem(leaf, QAbstractItemView.ScrollHint.EnsureVisible)
                return

        visible_leaves = self.history_tree.visible_entry_items() if hasattr(self.history_tree, "visible_entry_items") else []
        if visible_leaves:
            self.history_tree.setCurrentItem(visible_leaves[0])
            self.history_tree.scrollToItem(visible_leaves[0], QAbstractItemView.ScrollHint.EnsureVisible)
            return

        if root.childCount() > 0:
            for i in range(root.childCount()):
                cat_node = root.child(i)
                if cat_node.childCount() > 0:
                    cat_node.setExpanded(True)
                    first_leaf = cat_node.child(0)
                    self.history_tree.setCurrentItem(first_leaf)
                    self.history_tree.scrollToItem(first_leaf, QAbstractItemView.ScrollHint.EnsureVisible)
                    return

        self._set_detail_empty()

    def _on_history_tree_selection_changed(self):
        items = self.history_tree.selectedItems()
        if not items:
            self._set_detail_empty()
            return
        item = items[0]
        entry = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(entry, dict):
            self._set_detail_empty()
            return

        self._selected_entry_id = entry.get("id")
        parent = item.parent()
        self._selected_entry_section = parent.data(0, Qt.ItemDataRole.UserRole) if parent is not None else None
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
            header_str = f"AI Prompt ({words} words, {chars} chars, {duration}s)"
            if title:
                header_str = f"{title} — AI Prompt ({words} words, {chars} chars, {duration}s)"
            self.history_detail_title.setText(header_str)
            self.history_detail_tabs.setTabText(0, "Converted AI Prompt")
            self.history_detail_tabs.setTabText(1, "Raw Speech Safeguard")
            self.history_detail_tabs.setTabVisible(1, True)

            self.btn_copy_selected.setText("Copy AI Prompt")
            self.btn_copy_raw_selected.setVisible(True)
            self.btn_copy_raw_selected.setEnabled(bool(raw_text))
            self.btn_copy_raw_selected.setText("Copy Raw")

            self.btn_reinsert_selected.setText("Paste AI Prompt")
            self.btn_reinsert_raw_selected.setVisible(True)
            self.btn_reinsert_raw_selected.setEnabled(bool(raw_text))

            self.history_badge_safeguard.setText("Speech Safeguard Ready")
            self.history_badge_safeguard.setVisible(True)
        else:
            header_str = f"{title if title else 'Full Transcription'} ({words} words, {chars} chars, {duration}s)"
            self.history_detail_title.setText(header_str)
            self.history_detail_tabs.setTabText(0, "Full Transcription")
            self.history_detail_tabs.setTabVisible(1, False)

            self.btn_copy_selected.setText("Copy Text")
            self.btn_copy_raw_selected.setVisible(False)
            self.btn_copy_raw_selected.setEnabled(False)

            self.btn_reinsert_selected.setText("Reinsert (Paste)")
            self.btn_reinsert_raw_selected.setVisible(False)
            self.btn_reinsert_raw_selected.setEnabled(False)

            self.history_badge_safeguard.setVisible(False)

        self.history_badge_app.setText(f"App: {app_name}")
        self.history_badge_app.setVisible(True)
        self.history_badge_model.setText(f"Model: {model}")
        self.history_badge_model.setVisible(True)
        t_disp = entry.get("time_str", "").strip()
        if t_disp:
            self.history_badge_time.setText(f"Time: {t_disp}")
            self.history_badge_time.setVisible(True)
        else:
            self.history_badge_time.setVisible(False)
        self.history_detail_text.setPlainText(text)
        self.history_raw_detail_text.setPlainText(raw_text or text)

        # Highlight low-confidence / uncertain spans in amber inside history_detail_text
        uncertain_spans = entry.get("uncertain_spans") or []
        try:
            self.history_detail_text.setExtraSelections([])
            if uncertain_spans and text:
                from PyQt6.QtWidgets import QTextEdit
                from PyQt6.QtGui import QTextCharFormat, QColor, QTextCursor
                extra_sels = []
                fmt = QTextCharFormat()
                fmt.setBackground(QColor(245, 158, 11, 55))
                fmt.setUnderlineColor(QColor(245, 158, 11))
                fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
                doc = self.history_detail_text.document()
                for span in uncertain_spans:
                    if not span:
                        continue
                    cursor = doc.find(str(span))
                    while not cursor.isNull():
                        sel = QTextEdit.ExtraSelection()
                        sel.cursor = cursor
                        sel.format = fmt
                        extra_sels.append(sel)
                        cursor = doc.find(str(span), cursor)
                if extra_sels:
                    self.history_detail_text.setExtraSelections(extra_sels)
                if mode not in ("prompt_generation", "prompt_enhancer") and not prompt:
                    self.history_badge_safeguard.setText(f"⚠️ Uncertain: {', '.join(str(u) for u in uncertain_spans[:4])}")
                    self.history_badge_safeguard.setVisible(True)
        except Exception:
            pass

        self.btn_pin_selected.setEnabled(True)
        self.btn_pin_selected.setText("Unpin" if is_pinned else "Pin")
        self.btn_fav_selected.setEnabled(True)
        self.btn_fav_selected.setText("Favorited" if is_fav else "Favorite")
        self.btn_rename_selected.setEnabled(True)
        self.btn_copy_selected.setEnabled(bool(text))
        self.btn_reinsert_selected.setEnabled(bool(text))
        self.btn_delete_selected.setEnabled(True)

    def _set_detail_empty(self):
        self._selected_entry_id = None
        self._selected_entry_section = None
        self.history_detail_title.setText("Select a transcript to inspect")
        self.history_badge_app.setText("")
        self.history_badge_app.setVisible(False)
        self.history_badge_model.setText("")
        self.history_badge_model.setVisible(False)
        if hasattr(self, "history_badge_time"):
            self.history_badge_time.setText("")
            self.history_badge_time.setVisible(False)
        self.history_badge_safeguard.setVisible(False)
        try:
            self.history_detail_text.setExtraSelections([])
        except Exception:
            pass
        self.history_detail_text.clear()
        self.history_raw_detail_text.clear()
        self.history_detail_tabs.setTabText(0, "Converted AI Prompt")
        self.history_detail_tabs.setTabVisible(1, True)
        self.btn_pin_selected.setEnabled(False)
        self.btn_pin_selected.setText("Pin")
        self.btn_fav_selected.setEnabled(False)
        self.btn_fav_selected.setText("Favorite")
        self.btn_rename_selected.setEnabled(False)
        self.btn_copy_selected.setText("Copy Text")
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
        menu.setStyleSheet(_dialog_theme_style(self))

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
        self.config._save_history(history)
        self._refresh_history()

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
        dlg.setStyleSheet(_dialog_theme_style(self))

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(14)

        is_light = (self.theme_mode == "light")
        header = QLabel("🔒 Privacy & History Retention Governance", dlg)
        header.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {'#0284C7' if is_light else '#38BDF8'};")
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
            try:
                from ..transformation.gemini_transform_service import GeminiTransformService
                from ..transcription.engine import UnifiedTranscriptionEngine
                GeminiTransformService.invalidate_auth_cache()
                UnifiedTranscriptionEngine.invalidate_auth_cache()
            except Exception:
                pass
            self.api_status_label.setText(f"✅ {msg} — Key automatically saved & activated!")
            self.api_status_label.setStyleSheet("color: #10B981; font-weight: 600; border: none;")
            self.settings_applied.emit()
        else:
            self.api_status_label.setText(f"❌ {msg}")
            self.api_status_label.setStyleSheet("color: #EF4444; border: none;")

    def _toggle_mic_test(self):
        if getattr(self, "_mic_test_active", False) or getattr(self, "_mic_test_starting", False) or (self.test_recorder and self.test_recorder.is_recording):
            self._stop_mic_test()
        else:
            self._start_mic_test()

    def _start_mic_test(self):
        if getattr(self, "_mic_test_starting", False) or getattr(self, "_mic_test_active", False):
            return
        # Avoid fighting with an active dictation stream
        if getattr(self, "main_app", None) and getattr(getattr(self.main_app, "recorder", None), "is_recording", False):
            QMessageBox.information(self, "Dictation Active", "Please stop active voice dictation before testing the microphone.")
            return

        self._mic_test_req_id += 1
        req_id = self._mic_test_req_id
        self._mic_test_starting = True
        self._mic_test_active = False
        self._mic_test_amp = 0.0
        self._last_mic_test_val = -1
        self._last_mic_test_hot = None
        dev_idx = self.mic_combo.currentData()
        self.btn_test_mic.setText("Starting...")

        def _open_worker():
            rec = None
            ok = False
            with self._mic_stream_op_lock:
                if req_id != self._mic_test_req_id:
                    return
                try:
                    rec = AudioRecorder(on_amplitude=self._capture_test_amplitude, monitor_only=True)
                    rec.set_device(dev_idx)
                    ok = rec.start_recording()
                except Exception as e:
                    logger.debug(f"Mic test start worker error: {e}")
                    ok = False

                if req_id != self._mic_test_req_id:
                    # User stopped/closed while stream was opening; clean up immediately off GUI thread
                    if rec is not None:
                        try:
                            rec.stop_recording(fast_streaming=True)
                        except Exception:
                            pass
                    return

                if ok:
                    self._pending_test_recorder = rec
                elif rec is not None:
                    try:
                        rec.stop_recording(fast_streaming=True)
                    except Exception:
                        pass

            try:
                self.mic_test_started.emit(ok, req_id)
            except Exception:
                pass

        threading.Thread(target=_open_worker, daemon=True, name="MicTestStart").start()

    def _on_mic_test_started(self, ok: bool, req_id: int):
        if req_id != self._mic_test_req_id:
            pending = getattr(self, "_pending_test_recorder", None)
            if pending is not None:
                self._pending_test_recorder = None
                pending.is_recording = False
                def _cleanup_stale():
                    with self._mic_stream_op_lock:
                        try:
                            pending.stop_recording(fast_streaming=True)
                        except Exception:
                            pass
                threading.Thread(target=_cleanup_stale, daemon=True, name="MicTestCleanup").start()
            return

        self._mic_test_starting = False
        if ok and getattr(self, "_pending_test_recorder", None) is not None:
            self.test_recorder = self._pending_test_recorder
            self._pending_test_recorder = None
            self._mic_test_active = True
            self._last_mic_test_val = -1
            self._last_mic_test_hot = None
            self.btn_test_mic.setText("Stop Test")
            if hasattr(self, "mic_test_timer") and self.mic_test_timer:
                self.mic_test_timer.start()
        else:
            self._pending_test_recorder = None
            self._mic_test_active = False
            self.btn_test_mic.setText("Test Microphone")
            self.mic_level_bar.setValue(0)
            if hasattr(self, 'mic_level_label') and self.mic_level_label:
                self.mic_level_label.setText("0%")
            QMessageBox.warning(self, "Mic Error", "Could not start microphone stream.")

    def _capture_test_amplitude(self, amp: float):
        # Invoked from PortAudio real-time callback thread: NEVER touch Qt widgets here.
        try:
            self._mic_test_amp = float(amp)
        except Exception:
            pass

    def _on_test_amplitude(self, amp: float):
        # Thread-safe fallback: only update widgets directly if called on the Qt GUI thread.
        self._capture_test_amplitude(amp)
        if QThread.currentThread() == self.thread():
            self._apply_mic_level_to_widgets(amp)

    def _update_mic_test_ui(self):
        if not getattr(self, "_mic_test_active", False):
            if hasattr(self, "mic_test_timer") and self.mic_test_timer:
                self.mic_test_timer.stop()
            return
        rec = self.test_recorder
        if rec is None or not rec.is_recording or rec.device_disconnected:
            self._stop_mic_test()
            return
        self._apply_mic_level_to_widgets(self._mic_test_amp)

    def _apply_mic_level_to_widgets(self, amp: float):
        val = max(0, min(100, int(float(amp) * 100)))
        if val == getattr(self, "_last_mic_test_val", -1):
            return
        self._last_mic_test_val = val
        self.mic_level_bar.setValue(val)
        if hasattr(self, 'mic_level_label') and self.mic_level_label:
            self.mic_level_label.setText(f"{val}%")
            is_hot = val > 15
            if is_hot != getattr(self, "_last_mic_test_hot", None):
                self._last_mic_test_hot = is_hot
                if is_hot:
                    self.mic_level_label.setStyleSheet(
                        "color: #10B981; font-weight: bold; font-size: 12px; border: none; background: transparent;"
                    )
                else:
                    self.mic_level_label.setStyleSheet(
                        "color: #94A3B8; font-size: 12px; border: none; background: transparent;"
                    )

    def _stop_mic_test(self):
        self._mic_test_req_id += 1
        self._mic_test_starting = False
        self._mic_test_active = False
        self._mic_test_amp = 0.0
        self._last_mic_test_val = -1
        self._last_mic_test_hot = None
        if hasattr(self, "mic_test_timer") and self.mic_test_timer and self.mic_test_timer.isActive():
            self.mic_test_timer.stop()

        rec = self.test_recorder
        self.test_recorder = None
        pending = getattr(self, "_pending_test_recorder", None)
        self._pending_test_recorder = None
        if rec is not None:
            rec.is_recording = False
        if pending is not None and pending is not rec:
            pending.is_recording = False

        if hasattr(self, 'btn_test_mic') and self.btn_test_mic:
            self.btn_test_mic.setText("Test Microphone")
        if hasattr(self, 'mic_level_bar') and self.mic_level_bar:
            self.mic_level_bar.setValue(0)
        if hasattr(self, 'mic_level_label') and self.mic_level_label:
            self.mic_level_label.setText("0%")
            self.mic_level_label.setStyleSheet("color: #8E96AB; font-size: 12px; font-weight: 700; min-width: 42px; font-family: 'Century', 'Times New Roman', serif; border: none; background: transparent;")

        if rec is not None or pending is not None:
            def _close_bg():
                with self._mic_stream_op_lock:
                    for r in (rec, pending):
                        if r is not None:
                            try:
                                r.stop_recording(fast_streaming=True)
                            except Exception as e:
                                logger.debug(f"Mic test stop note: {e}")

            threading.Thread(target=_close_bg, daemon=True, name="MicTestStop").start()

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
        custom_prompt = self.custom_prompt_edit.toPlainText().strip() if (hasattr(self, "custom_prompt_edit") and self.custom_prompt_edit) else self.config.get("custom_prompt", "")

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
        if hasattr(self, "profile_combo") and self.profile_combo:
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

        p_title = self.prompt_title_input.text().strip() if (hasattr(self, "prompt_title_input") and self.prompt_title_input) else ""
        custom_prompt = self.custom_prompt_edit.toPlainText().strip() if (hasattr(self, "custom_prompt_edit") and self.custom_prompt_edit) else self.config.get("custom_prompt", "")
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
        updates["auto_prompt_conversion"] = self.cb_auto_prompt.isChecked() if (hasattr(self, "cb_auto_prompt") and self.cb_auto_prompt) else False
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
            fan_on = self.cb_dsp_fan_filter.isChecked()
            updates["dsp_fan_filter_enabled"] = fan_on
            if hasattr(self.main_app, 'recorder') and self.main_app.recorder:
                self.main_app.recorder.enable_dsp = fan_on
        if hasattr(self, 'cb_dsp_noise_gate') and self.cb_dsp_noise_gate:
            ng_on = self.cb_dsp_noise_gate.isChecked()
            updates["dsp_noise_gate_enabled"] = ng_on
            if hasattr(self.main_app, 'recorder') and self.main_app.recorder:
                self.main_app.recorder.enable_noise_gate = ng_on
        if hasattr(self, 'cb_offline_fallback') and self.cb_offline_fallback:
            updates["offline_fallback_enabled"] = self.cb_offline_fallback.isChecked()
        if hasattr(self, 'cb_whisper_mode') and self.cb_whisper_mode:
            wm = self.cb_whisper_mode.isChecked()
            updates["whisper_mode"] = wm
            updates["whisper_mode_enabled"] = wm
            if hasattr(self.main_app, 'recorder') and self.main_app.recorder:
                self.main_app.recorder.whisper_mode = wm
                if getattr(self.main_app.recorder, '_noise_suppressor', None) is not None:
                    self.main_app.recorder._noise_suppressor.whisper_mode = wm
            if hasattr(self.main_app, 'hud') and self.main_app.hud:
                self.main_app.hud.update()
        if hasattr(self, 'cb_vision_guided') and self.cb_vision_guided:
            vg = self.cb_vision_guided.isChecked()
            updates["vision_guided_enabled"] = vg
            try:
                from app.intelligence.vision_engine import VisionEngine
                VisionEngine.set_enabled(vg)
                VisionEngine.set_vision_mode(vg)
            except Exception:
                pass
            if hasattr(self.main_app, 'hud') and self.main_app.hud:
                self.main_app.hud.update()
        if hasattr(self, 'vision_blocklist_input') and self.vision_blocklist_input:
            raw_bl = self.vision_blocklist_input.text().strip()
            updates["vision_privacy_blocklist"] = [x.strip() for x in raw_bl.split(",") if x.strip()] if raw_bl else []
        if hasattr(self, 'cb_caret_context') and self.cb_caret_context:
            updates["caret_context_enabled"] = self.cb_caret_context.isChecked()
        if hasattr(self, 'cb_auto_learner') and self.cb_auto_learner:
            updates["auto_learn_enabled"] = self.cb_auto_learner.isChecked()
        if hasattr(self, 'cleanup_level_combo') and self.cleanup_level_combo:
            updates["cleanup_level"] = self.cleanup_level_combo.currentData() or "auto"
        else:
            updates["cleanup_level"] = "auto"
        if hasattr(self, 'writing_style_combo') and self.writing_style_combo:
            updates["writing_style"] = self.writing_style_combo.currentData() or "auto"
        else:
            updates["writing_style"] = "auto"

        if hasattr(self, 'lang_table') and self.lang_table and getattr(self, "_deferred_langs_loaded", True):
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
        prev_len_hist = len(self.config.get_history())
        self.config.update_many(updates)
        self.config.enforce_retention()
        hist_purged = (len(self.config.get_history()) != prev_len_hist)

        self.gemini.set_api_key(key)
        self.gemini.set_model(model_code)

        # Allow GUI events to process so UI never freezes or shows white screen
        QApplication.processEvents()

        # Refresh lightweight / changed views immediately; avoid redundant History/Language/Table rebuilds
        self._refresh_saved_prompts()
        if getattr(self, "_deferred_history_loaded", False) and hist_purged:
            self._refresh_history()
        if getattr(self, "_deferred_cost_loaded", False):
            self._refresh_cost_stats()
        self._on_profile_combo_changed()
        self._on_vocab_test_changed(self.vocab_test_input.text())
        if hasattr(self, "_update_lang_status_badge") and getattr(self, "_deferred_langs_loaded", False):
            self._update_lang_status_badge(updates.get("selected_languages"))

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
        self._apply_window_icon()
        if getattr(self, "_last_audio_env", None) is None and hasattr(self, "_start_async_mic_scan"):
            QTimer.singleShot(50, lambda: (self._start_async_mic_scan(force_refresh=False, user_triggered=False) if getattr(self, "_last_audio_env", None) is None else None))
        QTimer.singleShot(0, self.update)

    def hideEvent(self, event):
        self._stop_mic_test()
        if hasattr(self, 'live_sync_timer') and self.live_sync_timer and self.live_sync_timer.isActive():
            self.live_sync_timer.stop()
        super().hideEvent(event)

    def reject(self):
        self._stop_mic_test()
        if hasattr(self, 'live_sync_timer') and self.live_sync_timer and self.live_sync_timer.isActive():
            self.live_sync_timer.stop()
        super().reject()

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
