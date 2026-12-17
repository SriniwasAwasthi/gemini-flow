"""
Luxury Design System & Reusable Components for Gemini Flow (PyQt6)
Provides Obsidian Dark & Alabaster Light QSS themes, monochrome SVG icon rendering,
Apple-style ToggleSwitch (QCheckBox subclass), SegmentedControl, SegmentedVUMeter
(QProgressBar subclass), FailoverPipelineWidget, and Ctrl+K CommandPaletteDialog.
"""
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import Qt, QByteArray, QEvent, QRectF, QSize, pyqtSignal
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap
)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QProgressBar, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget
)


# ---------------------------------------------------------------------------
# Crisp Monochrome SVG Icon Engine (Zero OS Emoji Artifacts)
# ---------------------------------------------------------------------------

SVG_PATHS: Dict[str, str] = {
    "api": '<circle cx="12" cy="12" r="3.5"/><path d="M12 2v3M12 19v3M4.93 4.93l2.12 2.12M16.95 16.95l2.12 2.12M2 12h3M19 12h3M4.93 19.07l2.12-2.12M16.95 7.05l2.12-2.12"/>',
    "hotkeys": '<rect x="2" y="5" width="20" height="14" rx="2.5"/><path d="M6 9.5h.01M10 9.5h.01M14 9.5h.01M18 9.5h.01M6 13.5h.01M18 13.5h.01M9.5 13.5h5"/>',
    "cost": '<path d="M3 3v18h18"/><path d="M7 15l4-4 4 3 5-6"/>',
    "vocab": '<rect x="4" y="3" width="16" height="18" rx="2.5"/><path d="M8.5 3v18M12 8.5h4.5M12 12.5h4.5M12 16.5h3"/>',
    "dictionary": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/>',
    "quick": '<path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>',
    "history": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "ai": '<path d="M12 3l1.9 3.9L18 8.8l-3 2.9.7 4.2-3.7-2-3.7 2 .7-4.2-3-2.9 4.1-1.9z"/>',
    "audio": '<path d="M11 5L6 9H2v6h4l5 4V5z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/>',
    "mic": '<rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M8 22h8"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/>',
    "spark": '<path d="M12 2l2.4 7.2L22 12l-7.6 2.8L12 22l-2.4-7.2L2 12l7.6-2.8z"/>',
    "key": '<circle cx="7.5" cy="15.5" r="4.5"/><path d="M21 2l-9.6 9.6M15.5 7.5l3 3"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
    "lock": '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    "moon": '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "edit": '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
    "trash": '<polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    "copy": '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    "paste": '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1"/>',
    "pin": '<path d="M12 17v5M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>',
    "star": '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
    "refresh": '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
    "undo": '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
    "close": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "eye": '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
    "filter": '<polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    "send": '<line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>',
}


@lru_cache(maxsize=256)
def svg_pixmap(name: str, color: str = "#94A3B8", size: int = 16) -> QPixmap:
    """Renders a crisp vector SVG icon to a transparent QPixmap."""
    body = SVG_PATHS.get(name, SVG_PATHS["spark"])
    svg_str = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.65" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pix


def svg_icon(name: str, color: str = "#94A3B8", size: int = 16) -> QIcon:
    return QIcon(svg_pixmap(name, color, size))


# ---------------------------------------------------------------------------
# Apple-Style ToggleSwitch (QCheckBox Drop-in Subclass)
# ---------------------------------------------------------------------------

class ToggleSwitch(QCheckBox):
    """
    Drop-in QCheckBox replacement rendered as an Apple/Linear pill toggle switch.
    Preserves 100% of QCheckBox API (isChecked, setChecked, toggled, text).
    """

    def __init__(self, text: str = "", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self._is_light = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(26)
        if text:
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_theme(self, is_light: bool):
        self._is_light = is_light
        self.update()

    def minimumSizeHint(self) -> QSize:
        if not self.text():
            return QSize(44, 28)
        return QSize(120, 28)

    def sizeHint(self) -> QSize:
        base = super().sizeHint()
        return QSize(max(base.width() + 26, 60), max(base.height(), 28))

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        sw_w, sw_h = 38.0, 20.0
        sw_x = 2.0
        sw_y = (rect.height() - sw_h) / 2.0
        track = QRectF(sw_x, sw_y, sw_w, sw_h)

        checked = self.isChecked()
        hovered = self.underMouse()

        if checked:
            grad = QLinearGradient(sw_x, sw_y, sw_x + sw_w, sw_y + sw_h)
            grad.setColorAt(0.0, QColor("#6366F1"))
            grad.setColorAt(1.0, QColor("#4F46E5"))
            p.setBrush(QBrush(grad))
            p.setPen(QPen(QColor(255, 255, 255, 55), 1.0))
            p.drawRoundedRect(track, sw_h / 2.0, sw_h / 2.0)
            knob_x = sw_x + sw_w - 17.5
            knob_color = QColor("#FFFFFF")
        else:
            bg = QColor("#CBD5E1") if self._is_light else QColor(255, 255, 255, 30)
            bd = QColor("#94A3B8") if hovered and self._is_light else (
                QColor(129, 140, 248, 120) if hovered else QColor(255, 255, 255, 42)
            )
            p.setBrush(QBrush(bg))
            p.setPen(QPen(bd, 1.0))
            p.drawRoundedRect(track, sw_h / 2.0, sw_h / 2.0)
            knob_x = sw_x + 2.5
            knob_color = QColor("#FFFFFF") if self._is_light else QColor("#CBD5E1")

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(knob_color))
        p.drawEllipse(QRectF(knob_x, sw_y + 2.5, 15.0, 15.0))

        # Label text
        txt = self.text().replace("&&", "&")
        if txt:
            text_x = int(sw_x + sw_w + 12)
            p.setFont(self.font())
            if not self.isEnabled():
                p.setPen(QColor("#64748B"))
            elif self._is_light:
                p.setPen(QColor("#0F172A"))
            else:
                p.setPen(QColor("#E2E8F0"))
            avail_w = max(10, rect.width() - text_x - 4)
            elided = p.fontMetrics().elidedText(txt, Qt.TextElideMode.ElideRight, int(avail_w))
            p.drawText(
                QRectF(text_x, 0, avail_w, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                elided
            )
        p.end()


# ---------------------------------------------------------------------------
# Apple / Linear Segmented Control
# ---------------------------------------------------------------------------

class SegmentedControl(QFrame):
    """Sleek segmented tab switcher for Cost time ranges, History tabs, etc."""
    segment_changed = pyqtSignal(int, str)

    def __init__(self, items: List[str], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("luxurySegmented")
        self._items = list(items)
        self._buttons: List[QPushButton] = []
        self._active_idx = 0
        self._is_light = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)

        for idx, label in enumerate(self._items):
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(28)
            btn.clicked.connect(lambda _=False, i=idx: self.set_current_index(i))
            self._buttons.append(btn)
            lay.addWidget(btn)

        self._apply_styles()

    def set_current_index(self, idx: int, emit_signal: bool = True):
        if not (0 <= idx < len(self._buttons)):
            return
        self._active_idx = idx
        self._apply_styles()
        if emit_signal:
            self.segment_changed.emit(idx, self._items[idx])

    def current_index(self) -> int:
        return self._active_idx

    def set_theme(self, is_light: bool):
        self._is_light = is_light
        self._apply_styles()

    def _apply_styles(self):
        if self._is_light:
            self.setStyleSheet(
                "QFrame#luxurySegmented { background: #F1F5F9; border: 1px solid #E2E8F0; border-radius: 9px; }"
            )
            act_ss = (
                "QPushButton { background: #FFFFFF; color: #0F172A; border: 1px solid #CBD5E1; "
                "border-radius: 7px; padding: 4px 14px; font-weight: 600; font-size: 12px; }"
            )
            idle_ss = (
                "QPushButton { background: transparent; color: #64748B; border: none; "
                "border-radius: 7px; padding: 4px 14px; font-weight: 500; font-size: 12px; }"
                "QPushButton:hover { color: #0F172A; }"
            )
        else:
            self.setStyleSheet(
                "QFrame#luxurySegmented { background: rgba(255, 255, 255, 0.04); "
                "border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 9px; }"
            )
            act_ss = (
                "QPushButton { background: rgba(255, 255, 255, 0.11); color: #FFFFFF; "
                "border: 1px solid rgba(255, 255, 255, 0.14); border-radius: 7px; "
                "padding: 4px 14px; font-weight: 600; font-size: 12px; }"
            )
            idle_ss = (
                "QPushButton { background: transparent; color: #8E96AB; border: none; "
                "border-radius: 7px; padding: 4px 14px; font-weight: 500; font-size: 12px; }"
                "QPushButton:hover { color: #E2E8F0; }"
            )
        for idx, btn in enumerate(self._buttons):
            btn.setChecked(idx == self._active_idx)
            btn.setStyleSheet(act_ss if idx == self._active_idx else idle_ss)


# ---------------------------------------------------------------------------
# Precision Segmented LED VU Meter (QProgressBar Drop-in Subclass)
# ---------------------------------------------------------------------------

class SegmentedVUMeter(QProgressBar):
    """
    Drop-in QProgressBar replacement rendering 36 precision dB LED segments.
    Preserves setRange, setValue, value() for live microphone testing.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._is_light = False
        self.setMinimumHeight(20)
        self.setMaximumHeight(22)

    def set_theme(self, is_light: bool):
        self._is_light = is_light
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        segs = 36
        gap = 3.5
        w = float(self.width())
        h = float(self.height())
        seg_w = max(2.0, (w - (segs - 1) * gap) / segs)
        seg_h = min(14.0, h - 4.0)
        sy = (h - seg_h) / 2.0

        rng = max(1, self.maximum() - self.minimum())
        pct = max(0.0, min(1.0, (self.value() - self.minimum()) / rng))
        active = int(round(pct * segs))

        inactive_col = QColor("#E2E8F0") if self._is_light else QColor(255, 255, 255, 20)
        for i in range(segs):
            sx = i * (seg_w + gap)
            if i < active:
                if i < 24:
                    col = QColor("#10B981")
                elif i < 31:
                    col = QColor("#F59E0B")
                else:
                    col = QColor("#EF4444")
            else:
                col = inactive_col
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(col))
            p.drawRoundedRect(QRectF(sx, sy, seg_w, seg_h), 2.5, 2.5)
        p.end()


# ---------------------------------------------------------------------------
# Visual 3-Stage Failover Pipeline Card
# ---------------------------------------------------------------------------

class FailoverPipelineWidget(QFrame):
    """Visualizes Stage 1 (Cloud/Active) -> Stage 2 (Local GPU) -> Stage 3 (Offline Whisper)."""

    STAGE_META = {
        "offline-whisper": ("Offline Whisper AI", "Faster-Whisper INT8 · Sub-300ms local"),
        "groq-whisper-turbo": ("Groq Whisper Turbo", "Groq LPU Cloud · Sub-250ms"),
        "moonshine-onnx": ("Moonshine ONNX", "Edge CPU Speech · Sub-100ms"),
        "gemini-2.5-flash": ("Gemini 2.5 Flash", "store=false · thinking=off · <1.5s"),
        "gemini-3.5-flash-lite": ("Gemini 3.5 Flash-Lite", "Lowest latency cloud · <1.0s"),
        "ollama-qwen3": ("Ollama Qwen 3 1.7B", "100% Local GPU Offline Brain"),
    }

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("failoverCard")
        self._is_light = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("Resilient 3-Stage Failover Routing", self)
        title.setObjectName("blueSectionHeader")
        hdr.addWidget(title)
        hdr.addStretch()
        self.sub_badge = QLabel("2.0s connect timeout · Instant fast-fail on HTTP 401/403", self)
        self.sub_badge.setObjectName("descLabel")
        self.sub_badge.setStyleSheet("font-size: 11px; border: none; background: transparent;")
        hdr.addWidget(self.sub_badge)
        root.addLayout(hdr)

        row = QHBoxLayout()
        row.setSpacing(8)

        self.node1, self.n1_step, self.n1_name, self.n1_desc = self._make_node(
            "STAGE 1 · PRIMARY ENGINE", "Offline Whisper AI", "Faster-Whisper INT8 · Sub-300ms", True
        )
        self.arrow1 = QLabel("->", self)
        self.arrow1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.arrow1.setFixedWidth(22)

        self.node2, self.n2_step, self.n2_name, self.n2_desc = self._make_node(
            "STAGE 2 · LOCAL GPU POLISH", "Ollama Qwen 3 1.7B", "Private on-device refinement", False
        )
        self.arrow2 = QLabel("->", self)
        self.arrow2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.arrow2.setFixedWidth(22)

        self.node3, self.n3_step, self.n3_name, self.n3_desc = self._make_node(
            "STAGE 3 · OFFLINE SAFEGUARD", "Faster-Whisper small.en", "Zero-drop local rescue fallback", False
        )

        row.addWidget(self.node1, 1)
        row.addWidget(self.arrow1)
        row.addWidget(self.node2, 1)
        row.addWidget(self.arrow2)
        row.addWidget(self.node3, 1)
        root.addLayout(row)

        self.set_theme(False)

    def _make_node(self, step: str, name: str, desc: str, primary: bool):
        box = QFrame(self)
        box.setObjectName("pipeNodePrimary" if primary else "pipeNode")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(3)

        lbl_step = QLabel(step, box)
        lbl_step.setStyleSheet("font-size: 10px; font-weight: 700; letter-spacing: 0.6px; border: none; background: transparent;")
        lbl_name = QLabel(name, box)
        lbl_name.setStyleSheet("font-size: 13px; font-weight: 600; border: none; background: transparent;")
        lbl_desc = QLabel(desc, box)
        lbl_desc.setStyleSheet("font-size: 11px; border: none; background: transparent;")
        lbl_desc.setWordWrap(True)

        lay.addWidget(lbl_step)
        lay.addWidget(lbl_name)
        lay.addWidget(lbl_desc)
        return box, lbl_step, lbl_name, lbl_desc

    def update_active_model(self, model_code: str):
        name, desc = self.STAGE_META.get(model_code, (model_code or "Active Model", "Primary dictation engine"))
        self.n1_name.setText(name)
        self.n1_desc.setText(desc)

    def set_theme(self, is_light: bool):
        self._is_light = is_light
        if is_light:
            self.setStyleSheet("QFrame#failoverCard { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; }")
            self.node1.setStyleSheet("QFrame#pipeNodePrimary { background: #EEF2FF; border: 1px solid #818CF8; border-radius: 10px; }")
            self.node2.setStyleSheet("QFrame#pipeNode { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px; }")
            self.node3.setStyleSheet("QFrame#pipeNode { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px; }")
            self.n1_step.setStyleSheet("color: #4F46E5; font-size: 10px; font-weight: 700; border: none; background: transparent;")
            self.n2_step.setStyleSheet("color: #0284C7; font-size: 10px; font-weight: 700; border: none; background: transparent;")
            self.n3_step.setStyleSheet("color: #059669; font-size: 10px; font-weight: 700; border: none; background: transparent;")
            for lbl in (self.n1_name, self.n2_name, self.n3_name):
                lbl.setStyleSheet("color: #0F172A; font-size: 13px; font-weight: 600; border: none; background: transparent;")
            for lbl in (self.n1_desc, self.n2_desc, self.n3_desc):
                lbl.setStyleSheet("color: #475569; font-size: 11px; border: none; background: transparent;")
            arr_col = "#6366F1"
        else:
            self.setStyleSheet("QFrame#failoverCard { background: rgba(255,255,255,0.025); border: 1px solid rgba(255,255,255,0.075); border-radius: 12px; }")
            self.node1.setStyleSheet("QFrame#pipeNodePrimary { background: rgba(99,102,241,0.10); border: 1px solid rgba(129,140,248,0.45); border-radius: 10px; }")
            self.node2.setStyleSheet("QFrame#pipeNode { background: rgba(255,255,255,0.025); border: 1px solid rgba(255,255,255,0.075); border-radius: 10px; }")
            self.node3.setStyleSheet("QFrame#pipeNode { background: rgba(255,255,255,0.025); border: 1px solid rgba(255,255,255,0.075); border-radius: 10px; }")
            self.n1_step.setStyleSheet("color: #818CF8; font-size: 10px; font-weight: 700; border: none; background: transparent;")
            self.n2_step.setStyleSheet("color: #38BDF8; font-size: 10px; font-weight: 700; border: none; background: transparent;")
            self.n3_step.setStyleSheet("color: #34D399; font-size: 10px; font-weight: 700; border: none; background: transparent;")
            for lbl in (self.n1_name, self.n2_name, self.n3_name):
                lbl.setStyleSheet("color: #F8FAFC; font-size: 13px; font-weight: 600; border: none; background: transparent;")
            for lbl in (self.n1_desc, self.n2_desc, self.n3_desc):
                lbl.setStyleSheet("color: #8E96AB; font-size: 11px; border: none; background: transparent;")
            arr_col = "#6366F1"
        self.arrow1.setStyleSheet(f"color: {arr_col}; font-weight: 700; font-size: 13px; border: none; background: transparent;")
        self.arrow2.setStyleSheet(f"color: {arr_col}; font-weight: 700; font-size: 13px; border: none; background: transparent;")


# ---------------------------------------------------------------------------
# Ctrl+K Command Palette Overlay
# ---------------------------------------------------------------------------

class CommandPaletteDialog(QDialog):
    """Raycast / Linear-grade Ctrl+K Command Palette for jumping across tabs & actions."""

    _session_search_history: List[str] = []

    def __init__(
        self,
        entries: List[Tuple[str, str, Callable[[], None]]],
        is_light: bool = False,
        parent=None,
        config_manager=None,
    ):
        super().__init__(parent)
        self._entries = entries
        self._config = config_manager if config_manager is not None else getattr(parent, "config", None)
        self.setWindowTitle("Command Palette")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setModal(True)
        self.setFixedSize(540, 412)

        bg = "#FFFFFF" if is_light else "#0C0F18"
        bd = "#CBD5E1" if is_light else "rgba(255,255,255,0.14)"
        fg = "#0F172A" if is_light else "#F8FAFC"
        sub = "#64748B" if is_light else "#8E96AB"
        in_bg = "#F8FAFC" if is_light else "#07090F"
        sel_bg = "#EEF2FF" if is_light else "rgba(99,102,241,0.22)"
        sel_fg = "#3730A3" if is_light else "#FFFFFF"
        chip_bg = "rgba(99,102,241,0.10)" if is_light else "rgba(99,102,241,0.16)"
        clr_bg = "rgba(239,68,68,0.08)" if is_light else "rgba(239,68,68,0.14)"
        clr_fg = "#DC2626" if is_light else "#FCA5A5"

        self.setStyleSheet(f"""
            QDialog {{
                background-color: {bg};
                border: 1px solid {bd};
                border-radius: 14px;
                font-family: 'Century', 'Times New Roman', serif;
            }}
            QLineEdit {{
                background-color: {in_bg};
                color: {fg};
                border: 1px solid {bd};
                border-radius: 9px;
                padding: 10px 14px;
                font-family: 'Century', 'Times New Roman', serif;
                font-size: 13px;
            }}
            QListWidget {{
                background: transparent;
                border: none;
                color: {fg};
                font-family: 'Century', 'Times New Roman', serif;
                outline: none;
            }}
            QListWidget::item {{
                padding: 10px 12px;
                border-radius: 8px;
                font-size: 13px;
            }}
            QListWidget::item:selected {{
                background-color: {sel_bg};
                color: {sel_fg};
            }}
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(8)

        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Type a section or action (e.g. History, Test Mic, Theme, Save)...")
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._trigger_selected)
        self.search.installEventFilter(self)
        lay.addWidget(self.search)

        # Recent search term indicator + Clear History action
        recent_row = QHBoxLayout()
        recent_row.setContentsMargins(2, 0, 2, 0)
        recent_row.setSpacing(8)

        self.recent_search_btn = QPushButton(self)
        self.recent_search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_search_btn.setFlat(True)
        self.recent_search_btn.setStyleSheet(
            f"QPushButton {{ background: {chip_bg}; color: {fg}; border: 1px solid {bd}; "
            f"border-radius: 6px; padding: 3px 9px; font-size: 11px; text-align: left; }}"
            f"QPushButton:disabled {{ background: transparent; color: {sub}; border: none; }}"
        )
        self.recent_search_btn.clicked.connect(self._apply_recent_search)
        recent_row.addWidget(self.recent_search_btn, 0)
        recent_row.addStretch(1)

        self.clear_history_btn = QPushButton("Clear History", self)
        self.clear_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_history_btn.setStyleSheet(
            f"QPushButton {{ background: {clr_bg}; color: {clr_fg}; border: 1px solid {bd}; "
            f"border-radius: 6px; padding: 3px 9px; font-size: 11px; }}"
            f"QPushButton:disabled {{ background: transparent; color: {sub}; border: 1px solid transparent; }}"
        )
        self.clear_history_btn.clicked.connect(self.clear_search_history)
        recent_row.addWidget(self.clear_history_btn, 0)
        lay.addLayout(recent_row)

        self.list_widget = QListWidget(self)
        self.list_widget.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
        self.list_widget.itemActivated.connect(lambda _item: self._trigger_selected())
        self.list_widget.itemClicked.connect(lambda _item: self._trigger_selected())
        self.list_widget.installEventFilter(self)
        lay.addWidget(self.list_widget, 1)

        hint = QLabel("↑↓←→ Scroll  ·  Enter to run  ·  Esc to close", self)
        hint.setStyleSheet(f"color: {sub}; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; border: none; background: transparent;")
        hint.setAlignment(Qt.AlignmentFlag.AlignRight)
        lay.addWidget(hint)

        self._refresh_recent_bar()
        self._populate(self._entries)
        self.search.setFocus()

    def _get_search_history(self) -> List[str]:
        if self._config is not None and hasattr(self._config, "get"):
            try:
                stored = self._config.get("command_palette_search_history", None)
                if isinstance(stored, list):
                    return [str(x).strip() for x in stored if str(x).strip()]
            except Exception:
                pass
        return list(CommandPaletteDialog._session_search_history)

    def _save_search_term(self, term: str) -> None:
        clean = (term or "").strip()
        if not clean:
            return
        history = [h for h in self._get_search_history() if h.lower() != clean.lower()]
        history.insert(0, clean)
        history = history[:15]
        CommandPaletteDialog._session_search_history = list(history)
        if self._config is not None and hasattr(self._config, "set"):
            try:
                self._config.set("command_palette_search_history", history)
                if hasattr(self._config, "save_config"):
                    self._config.save_config()
            except Exception:
                pass
        self._refresh_recent_bar()

    def clear_search_history(self) -> None:
        """Clears persisted and session search history and resets the display."""
        CommandPaletteDialog._session_search_history = []
        if self._config is not None and hasattr(self._config, "set"):
            try:
                self._config.set("command_palette_search_history", [])
                if hasattr(self._config, "save_config"):
                    self._config.save_config()
            except Exception:
                pass
        self.search.clear()
        self._refresh_recent_bar()
        self.search.setFocus()

    def _apply_recent_search(self) -> None:
        history = self._get_search_history()
        if history:
            self.search.setText(history[0])
            self.search.setFocus()
            self.search.setCursorPosition(len(history[0]))

    def _refresh_recent_bar(self) -> None:
        history = self._get_search_history()
        if history:
            latest = history[0]
            disp = latest if len(latest) <= 28 else f"{latest[:25]}..."
            self.recent_search_btn.setText(f"Recent: {disp}")
            self.recent_search_btn.setToolTip(f"Click to reuse most recent search: {latest}")
            self.recent_search_btn.setEnabled(True)
            self.clear_history_btn.setEnabled(True)
        else:
            self.recent_search_btn.setText("Recent: None")
            self.recent_search_btn.setToolTip("")
            self.recent_search_btn.setEnabled(False)
            self.clear_history_btn.setEnabled(False)

    def _scroll_selection(self, delta: int) -> None:
        count = self.list_widget.count()
        if count <= 0:
            return
        cur = self.list_widget.currentRow()
        if cur < 0:
            next_row = 0 if delta >= 0 else count - 1
        else:
            next_row = (cur + delta) % count
        self.list_widget.setCurrentRow(next_row)
        item = self.list_widget.item(next_row)
        if item is not None:
            self.list_widget.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress and obj in (self.search, self.list_widget):
            key = event.key()
            if key == Qt.Key.Key_Down:
                self._scroll_selection(1)
                return True
            if key == Qt.Key.Key_Up:
                self._scroll_selection(-1)
                return True
            if key == Qt.Key.Key_Right:
                txt = self.search.text()
                if obj is self.list_widget or not txt or self.search.cursorPosition() >= len(txt):
                    self._scroll_selection(1)
                    hbar = self.list_widget.horizontalScrollBar()
                    if hbar and hbar.maximum() > 0:
                        hbar.setValue(min(hbar.maximum(), hbar.value() + 24))
                    return True
            if key == Qt.Key.Key_Left:
                txt = self.search.text()
                if obj is self.list_widget or not txt or self.search.cursorPosition() <= 0:
                    self._scroll_selection(-1)
                    hbar = self.list_widget.horizontalScrollBar()
                    if hbar and hbar.maximum() > 0:
                        hbar.setValue(max(0, hbar.value() - 24))
                    return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Right):
            self._scroll_selection(1)
            event.accept()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Left):
            self._scroll_selection(-1)
            event.accept()
            return
        super().keyPressEvent(event)

    def _populate(self, items):
        self.list_widget.clear()
        for title, category, cb in items:
            item = QListWidgetItem(f"{title}    [{category}]")
            item.setData(Qt.ItemDataRole.UserRole, cb)
            self.list_widget.addItem(item)
        if self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)
            first_item = self.list_widget.item(0)
            if first_item is not None:
                self.list_widget.scrollToItem(first_item, QAbstractItemView.ScrollHint.EnsureVisible)

    def _filter(self, q: str):
        ql = (q or "").lower().strip()
        filtered = [e for e in self._entries if not ql or ql in e[0].lower() or ql in e[1].lower()]
        self._populate(filtered)

    def _trigger_selected(self):
        cur = self.list_widget.currentItem()
        if not cur:
            return
        q = self.search.text().strip()
        if q:
            self._save_search_term(q)
        cb = cur.data(Qt.ItemDataRole.UserRole)
        self.accept()
        if callable(cb):
            cb()


# ---------------------------------------------------------------------------
# Luxury Obsidian Dark & Alabaster Light Stylesheets
# ---------------------------------------------------------------------------

LUXURY_DARK_STYLE = """
QDialog {
    background-color: #07090F;
    color: #F4F5F8;
    font-family: 'Century', 'Times New Roman', serif;
}
QFrame#globalTopBar {
    background-color: #0B0E17;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
}
QPushButton#cmdPaletteBtn {
    background-color: rgba(255, 255, 255, 0.035);
    color: #8E96AB;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 8px;
    padding: 6px 14px;
    text-align: left;
    font-family: 'Century', 'Times New Roman', serif;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#cmdPaletteBtn:hover {
    background-color: rgba(255, 255, 255, 0.065);
    color: #E2E8F0;
    border: 1px solid rgba(129, 140, 248, 0.45);
}
QLabel#globalStatusPill {
    color: #A7F3D0;
    background-color: rgba(16, 185, 129, 0.10);
    border: 1px solid rgba(16, 185, 129, 0.25);
    border-radius: 12px;
    padding: 4px 12px;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
    font-size: 11px;
    font-weight: 600;
}
QLabel#navGroupLabel {
    color: #525A70;
    font-family: 'Century', 'Bell MT', 'Times New Roman', serif;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.9px;
    padding: 8px 10px 2px 10px;
    border: none;
    background: transparent;
}
QTabWidget::pane {
    border: 1px solid rgba(255, 255, 255, 0.075);
    background-color: #0B0D14;
    border-radius: 14px;
    padding: 8px;
    top: 0px;
}
QTabBar {
    qproperty-drawBase: 0;
    background: transparent;
    border: none;
    margin-bottom: 6px;
}
QTabBar::tab {
    background: rgba(255, 255, 255, 0.03);
    color: #8E96AB;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 8px;
    padding: 7px 14px;
    margin-right: 4px;
    font-weight: 600;
    font-size: 12px;
}
QTabBar::tab:hover {
    background: rgba(255, 255, 255, 0.06);
    color: #F8FAFC;
}
QTabBar::tab:selected {
    background: rgba(99, 102, 241, 0.20);
    color: #FFFFFF;
    border: 1px solid rgba(129, 140, 248, 0.45);
}
QLabel {
    color: #E2E8F0;
    font-family: 'Century', 'Times New Roman', serif;
    font-size: 13px;
}
QLabel#descLabel {
    color: #8E96AB;
    font-family: 'Times New Roman', 'Century', serif;
    font-size: 12.5px;
}
QLineEdit, QTextEdit {
    background-color: #06080D;
    color: #F4F5F8;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 9px;
    padding: 8px 12px;
    font-size: 13px;
}
QLineEdit:hover, QTextEdit:hover {
    border: 1px solid rgba(129, 140, 248, 0.38);
}
QLineEdit:focus, QTextEdit:focus {
    border: 1px solid #6366F1;
    background-color: #090C14;
}
QComboBox {
    background-color: #06080D;
    color: #F4F5F8;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 9px;
    padding: 8px 12px;
    font-size: 13px;
    min-height: 22px;
}
QComboBox:hover {
    border: 1px solid rgba(129, 140, 248, 0.42);
}
QComboBox:focus {
    border: 1px solid #6366F1;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border-left: 1px solid rgba(255, 255, 255, 0.08);
    border-top-right-radius: 9px;
    border-bottom-right-radius: 9px;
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
    background-color: #0C0F18;
    color: #F4F5F8;
    selection-background-color: #4F46E5;
    selection-color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 9px;
    padding: 4px;
    outline: none;
}
QComboBox QAbstractItemView::item {
    padding: 8px 12px;
    min-height: 24px;
    border-radius: 6px;
}
QComboBox QAbstractItemView::item:hover {
    background-color: rgba(99, 102, 241, 0.22);
    color: #FFFFFF;
}
QComboBox QAbstractItemView::item:selected {
    background-color: #4F46E5;
    color: #FFFFFF;
}
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:1 #6366F1);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 8px;
    padding: 8px 16px;
    font-family: 'Century', 'Times New Roman', serif;
    font-weight: 600;
    font-size: 12.5px;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366F1, stop:1 #818CF8);
    border: 1px solid rgba(165, 180, 252, 0.5);
}
QPushButton:pressed {
    background: #4338CA;
}
QPushButton#secondaryBtn {
    background-color: rgba(255, 255, 255, 0.045);
    color: #CBD5E1;
    border: 1px solid rgba(255, 255, 255, 0.09);
    font-weight: 600;
}
QPushButton#secondaryBtn:hover {
    background-color: rgba(255, 255, 255, 0.085);
    border: 1px solid rgba(255, 255, 255, 0.20);
    color: #FFFFFF;
}
QPushButton#secondaryBtn:checked {
    background-color: rgba(99, 102, 241, 0.22);
    border: 1px solid rgba(129, 140, 248, 0.55);
    color: #E0E7FF;
}
QPushButton#refreshBtn {
    background: rgba(56, 189, 248, 0.10);
    color: #7DD3FC;
    border: 1px solid rgba(56, 189, 248, 0.28);
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
    font-size: 12px;
}
QPushButton#refreshBtn:hover {
    background: rgba(56, 189, 248, 0.20);
    border: 1px solid #38BDF8;
    color: #FFFFFF;
}
QPushButton#saveBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:1 #6366F1);
    color: #FFFFFF;
    font-weight: 600;
    font-size: 12.5px;
    border: 1px solid rgba(255, 255, 255, 0.22);
    border-radius: 9px;
    padding: 8px 20px;
}
QPushButton#saveBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366F1, stop:1 #818CF8);
}
QPushButton#successBtn {
    background: rgba(16, 185, 129, 0.18);
    color: #6EE7B7;
    border: 1px solid rgba(16, 185, 129, 0.38);
}
QPushButton#dangerBtn {
    background: rgba(239, 68, 68, 0.12);
    color: #FCA5A5;
    border: 1px solid rgba(239, 68, 68, 0.28);
    font-weight: 600;
}
QPushButton#dangerBtn:hover {
    background: rgba(239, 68, 68, 0.24);
    color: #FFFFFF;
    border: 1px solid rgba(239, 68, 68, 0.6);
}
QPushButton#recordKeyBtn {
    background-color: rgba(255, 255, 255, 0.04);
    color: #E0E7FF;
    border: 1px solid rgba(129, 140, 248, 0.42);
    border-radius: 9px;
    padding: 9px 16px;
    font-weight: 600;
    font-family: 'Century', 'Times New Roman', serif;
    text-align: center;
}
QPushButton#recordKeyBtn:hover {
    background-color: rgba(99, 102, 241, 0.16);
    border: 1px solid #818CF8;
}
QPushButton#recordKeyBtnActive {
    background-color: rgba(99, 102, 241, 0.28);
    color: #FDE047;
    border: 1.5px solid #F59E0B;
    border-radius: 9px;
    padding: 9px 16px;
    font-weight: 700;
    text-align: center;
}
QCheckBox {
    color: #E2E8F0;
    spacing: 10px;
    font-size: 13px;
    font-weight: 500;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1.5px solid #475569;
    background-color: #07090F;
}
QCheckBox::indicator:hover {
    border: 1.5px solid #818CF8;
}
QCheckBox::indicator:checked {
    border: 1.5px solid #6366F1;
    background-color: #4F46E5;
    image: url({CHECK_ICON});
}
QRadioButton {
    color: #F4F5F8;
    spacing: 10px;
    font-size: 13px;
    font-weight: 500;
}
QRadioButton::indicator {
    width: 18px;
    height: 18px;
    border-radius: 9px;
    border: 1.5px solid #475569;
    background-color: #07090F;
}
QRadioButton::indicator:hover {
    border: 1.5px solid #818CF8;
}
QRadioButton::indicator:checked {
    border: 1.5px solid #818CF8;
    background-color: #4F46E5;
    image: url({RADIO_ICON});
}
QListWidget, QTableWidget, QTreeWidget {
    background-color: #080A11;
    border: 1px solid rgba(255, 255, 255, 0.075);
    border-radius: 12px;
    color: #F4F5F8;
    padding: 6px;
    outline: none;
}
QTreeWidget#historyTree:focus {
    border: 1px solid rgba(129, 140, 248, 0.55);
}
QListWidget::item, QTreeWidget::item {
    padding: 6px 8px;
    border-radius: 0px;
    margin-bottom: 0px;
    background-color: transparent;
    border: none;
    border-bottom: 1px solid rgba(255, 255, 255, 0.045);
}
QListWidget::item:hover, QTreeWidget::item:hover {
    background-color: rgba(255, 255, 255, 0.04);
    color: #FFFFFF;
}
QListWidget::item:selected, QTreeWidget::item:selected {
    background-color: rgba(99, 102, 241, 0.16);
    border: none;
    border-bottom: 1px solid rgba(129, 140, 248, 0.35);
    color: #FFFFFF;
}
QTreeView::branch:hover, QTreeWidget::branch:hover {
    background-color: rgba(255, 255, 255, 0.04);
}
QTreeView::branch:selected, QTreeWidget::branch:selected {
    background-color: rgba(99, 102, 241, 0.16);
}
QTableWidget {
    gridline-color: transparent;
    selection-background-color: rgba(99, 102, 241, 0.11);
    selection-color: #FFFFFF;
    font-size: 13px;
}
QTableWidget::item {
    padding: 7px 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.055);
    color: #E2E8F0;
    font-size: 13px;
}
QTableWidget::item:selected {
    background-color: rgba(99, 102, 241, 0.11);
    color: #FFFFFF;
    font-weight: 600;
}
QTableWidget::item:hover {
    background-color: rgba(255, 255, 255, 0.04);
}
QHeaderView::section {
    background-color: #0B0E17;
    color: #64748B;
    padding: 6px 12px;
    border: none;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    font-family: 'Century', 'Bell MT', 'Times New Roman', serif;
    font-weight: 700;
    font-size: 11px;
    text-transform: uppercase;
}
QProgressBar {
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 7px;
    background: #06080D;
    text-align: center;
    color: #E2E8F0;
    font-weight: 600;
    font-size: 11px;
    min-height: 14px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6366F1, stop:1 #22D3EE);
    border-radius: 6px;
}
QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px;
    border-radius: 3px;
}
QScrollBar::handle:vertical {
    background: rgba(148, 163, 184, 0.25);
    min-height: 28px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(129, 140, 248, 0.65);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    height: 0px;
    width: 0px;
    background: none;
    border: none;
}
QScrollBar:horizontal {
    background: transparent;
    height: 7px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: rgba(148, 163, 184, 0.25);
    min-width: 28px;
    border-radius: 3px;
}
QSplitter::handle {
    background: rgba(255, 255, 255, 0.06);
    border-radius: 2px;
}
QSplitter::handle:hover {
    background: rgba(129, 140, 248, 0.45);
}
QMenu {
    background-color: #0D111A;
    color: #F4F5F8;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 10px;
    padding: 6px;
}
QMenu::item {
    padding: 8px 20px 8px 12px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: rgba(99, 102, 241, 0.25);
    color: #FFFFFF;
}
QMenu::separator {
    height: 1px;
    background: rgba(255, 255, 255, 0.08);
    margin: 4px 8px;
}
QCalendarWidget QWidget {
    background-color: #0D111A;
    color: #F4F5F8;
}
QFrame#leftSidebar {
    background-color: #090B10;
    border: 1px solid rgba(255, 255, 255, 0.075);
    border-radius: 14px;
}
QFrame#sidebarWaveCard {
    background: rgba(255, 255, 255, 0.025);
    border: 1px solid rgba(255, 255, 255, 0.075);
    border-radius: 10px;
    padding: 6px;
}
QFrame#tabHeroBanner {
    background: rgba(255, 255, 255, 0.025);
    border: 1px solid rgba(255, 255, 255, 0.075);
    border-radius: 12px;
    padding: 10px 14px;
}
QFrame#micCard, QFrame#dspCard, QFrame#offlineCard, QFrame#langCard,
QFrame#apiCard, QFrame#secCard, QFrame#showcaseCard, QFrame#milestoneCard,
QFrame#temporalStatCard, QFrame#autoCostCard, QFrame#sandboxCard,
QFrame#historyCard, QFrame#sampleCard, QFrame#profileDetailCard,
QFrame#promptCard, QFrame#contextIntelligenceCard, QFrame#kpiTile {
    background-color: rgba(255, 255, 255, 0.026);
    border: 1px solid rgba(255, 255, 255, 0.075);
    border-radius: 12px;
}
QFrame#spokenBox, QFrame#statHeroBox {
    background-color: rgba(99, 102, 241, 0.06);
    border: 1px solid rgba(129, 140, 248, 0.25);
    border-radius: 10px;
    padding: 8px;
}
QLabel#blueSectionHeader, QLabel#blueSectionTitle {
    color: #F4F5F8;
    font-family: 'Century', 'Bell MT', 'Times New Roman', serif;
    font-weight: 600;
    font-size: 14px;
    border: none;
    background: transparent;
}
QLabel#sidebarBrandTitle {
    color: #F8FAFC;
    font-family: 'Bell MT', 'Century', 'Times New Roman', serif;
    font-weight: 700;
    font-size: 15px;
}
QLabel#waveSlogan {
    color: #6E778D;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
}
QLabel#heroBannerTitle { color: #F8FAFC; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 17px; font-weight: 700; }
QLabel#heroBannerSubtitle { color: #8E96AB; font-family: 'Times New Roman', 'Century', serif; font-size: 12.5px; }
QLabel#heroBannerQuote { color: #818CF8; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; font-style: italic; }
QLabel#milestoneBadge, QLabel#sampleBadge, QLabel#showcaseBadge {
    color: #C7D2FE;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
    font-weight: 600;
    font-size: 11px;
    background: rgba(99, 102, 241, 0.16);
    border: 1px solid rgba(99, 102, 241, 0.35);
    border-radius: 10px;
    padding: 3px 10px;
}
QLabel#activePromptBadge, QLabel#autoCostBadge {
    color: #6EE7B7;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
    font-weight: 600;
    font-size: 11px;
    background: rgba(16, 185, 129, 0.12);
    border: 1px solid rgba(16, 185, 129, 0.28);
    border-radius: 10px;
    padding: 3px 10px;
}
QLabel#statScopeBadge {
    color: #A5B4FC;
    background: rgba(99, 102, 241, 0.14);
    border: 1px solid rgba(99, 102, 241, 0.28);
    border-radius: 8px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#statTimeSavedHero {
    font-size: 16px;
    font-weight: 700;
    color: #F8FAFC;
    border: none;
    background: transparent;
}
QLabel#statSpeedupBadge {
    color: #6EE7B7;
    font-weight: 600;
    font-size: 11px;
    background: rgba(16, 185, 129, 0.14);
    border: 1px solid rgba(16, 185, 129, 0.28);
    border-radius: 8px;
    padding: 2px 8px;
}
QLabel#statComparisonLabel { color: #8E96AB; font-size: 11px; border: none; background: transparent; }
QLabel#statPromptLabel { color: #8E96AB; font-size: 12px; font-weight: 500; border: none; background: transparent; }
QLabel#statValWhite, QLabel#statValMuted { color: #F4F5F8; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#statValBlue { color: #7DD3FC; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#statValGreen { color: #6EE7B7; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#statValGold { color: #FCD34D; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#kpiTitle { color: #7E879D; font-family: 'Century', 'Bell MT', 'Times New Roman', serif; font-size: 10.5px; font-weight: 700; letter-spacing: 0.6px; border: none; background: transparent; }
QLabel#kpiValue { color: #F8FAFC; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 23px; font-weight: 700; border: none; background: transparent; }
QLabel#kpiSub { color: #8E96AB; font-family: 'Times New Roman', 'Century', serif; font-size: 11.5px; border: none; background: transparent; }
QLabel#vocabTestOutput {
    color: #6EE7B7;
    font-family: 'Century', 'Times New Roman', serif;
    font-weight: 600;
    font-size: 13px;
    background: rgba(16, 185, 129, 0.08);
    border: 1px solid rgba(16, 185, 129, 0.22);
    border-radius: 8px;
    padding: 6px 10px;
}
QLabel#controlLabel, QLabel#vocabResultLabel { color: #CBD5E1; font-family: 'Century', 'Times New Roman', serif; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#milestoneDesc { color: #9BA3B8; font-family: 'Times New Roman', 'Century', serif; font-size: 13px; border: none; background: transparent; }
QPushButton#presetHotkeyBtn {
    background-color: rgba(255, 255, 255, 0.035);
    color: #94A3B8;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 13px;
    padding: 4px 12px;
    font-size: 11.5px;
    font-weight: 600;
}
QPushButton#presetHotkeyBtn:hover {
    background-color: rgba(99, 102, 241, 0.14);
    color: #FFFFFF;
    border: 1px solid rgba(129, 140, 248, 0.45);
}
QPushButton#presetHotkeyBtn[active="true"] {
    background-color: rgba(99, 102, 241, 0.24);
    color: #E0E7FF;
    border: 1px solid rgba(129, 140, 248, 0.65);
}
QLabel#keycapBadge {
    background-color: #161B2E;
    color: #C7D2FE;
    border: 1px solid rgba(129, 140, 248, 0.35);
    border-bottom: 2px solid rgba(99, 102, 241, 0.45);
    border-radius: 7px;
    padding: 5px 11px;
    font-family: 'Century', 'Times New Roman', serif;
    font-size: 12px;
    font-weight: 700;
}
QLabel#keycapPlus {
    color: #64748B;
    font-size: 12px;
    font-weight: 600;
    border: none;
    background: transparent;
}
QFrame#modeCard {
    background-color: rgba(255, 255, 255, 0.025);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
}
QFrame#modeCard:hover {
    background-color: rgba(255, 255, 255, 0.045);
    border: 1px solid rgba(129, 140, 248, 0.35);
}
QFrame#modeCard[active="true"] {
    background-color: rgba(99, 102, 241, 0.09);
    border: 1.5px solid rgba(129, 140, 248, 0.65);
}
QLabel#aliasChip {
    background-color: rgba(255, 255, 255, 0.055);
    color: #CBD5E1;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 10px;
    padding: 2px 9px;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
    font-size: 11px;
    font-weight: 500;
}
QPushButton#inlineEditBtn {
    background-color: rgba(255, 255, 255, 0.05);
    color: #CBD5E1;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 11px;
    padding: 2px 8px;
    min-height: 24px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#inlineEditBtn:hover {
    background-color: rgba(99, 102, 241, 0.20);
    color: #FFFFFF;
    border: 1px solid rgba(129, 140, 248, 0.5);
}
QPushButton#inlineRemoveBtn {
    background-color: rgba(239, 68, 68, 0.10);
    color: #FCA5A5;
    border: 1px solid rgba(239, 68, 68, 0.28);
    border-radius: 11px;
    padding: 2px 8px;
    min-height: 24px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#inlineRemoveBtn:hover {
    background-color: rgba(239, 68, 68, 0.25);
    color: #FFFFFF;
    border: 1px solid rgba(239, 68, 68, 0.55);
}
QFrame#quickTestBar {
    background-color: rgba(255, 255, 255, 0.025);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
}
QLabel#escInfoLabel {
    color: #BAE6FD;
    font-family: 'Comic Sans MS', 'Century', sans-serif;
    font-size: 11px;
    font-weight: 500;
    background: rgba(56, 189, 248, 0.08);
    border: 1px solid rgba(56, 189, 248, 0.24);
    padding: 7px 12px;
    border-radius: 10px;
}
QTabWidget#historyDetailTabs::pane {
    border: 1px solid rgba(255, 255, 255, 0.08);
    background-color: #07090F;
    border-radius: 10px;
}
QTabWidget#historyDetailTabs QTabBar::tab {
    background: rgba(255, 255, 255, 0.03);
    color: #8E96AB;
    padding: 5px 12px;
    font-family: 'Century', 'Times New Roman', serif;
    font-size: 11.5px;
    font-weight: 600;
}
QTabWidget#historyDetailTabs QTabBar::tab:selected {
    background: rgba(99, 102, 241, 0.18);
    color: #FFFFFF;
    border: 1px solid rgba(129, 140, 248, 0.4);
}
QTextEdit#historyDetailText, QTextEdit#historyRawDetailText, QTextEdit#snippetPreviewText {
    background-color: #07090F;
    color: #F1F5F9;
    border: none;
    font-family: 'Times New Roman', 'Century', serif;
    font-size: 13.5px;
    line-height: 1.55;
}
QLabel#historyBadge {
    color: #CBD5E1;
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#historyBadgeSafeguard {
    color: #6EE7B7;
    background-color: rgba(16, 185, 129, 0.12);
    border: 1px solid rgba(16, 185, 129, 0.28);
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#langStatusBadge {
    font-size: 12px;
    font-weight: 600;
    color: #6EE7B7;
    background-color: rgba(16, 185, 129, 0.10);
    padding: 6px 12px;
    border-radius: 9px;
    border: 1px solid rgba(16, 185, 129, 0.28);
}
QPushButton#langRegionBtn {
    font-size: 11px;
    font-weight: 600;
    padding: 5px 11px;
    border-radius: 8px;
    background-color: rgba(255, 255, 255, 0.04);
    color: #94A3B8;
    border: 1px solid rgba(255, 255, 255, 0.08);
}
QPushButton#langRegionBtn:hover {
    color: #FFFFFF;
    background-color: rgba(255, 255, 255, 0.08);
}
QPushButton#langRegionBtn:checked {
    background-color: rgba(99, 102, 241, 0.22);
    color: #E0E7FF;
    border: 1px solid rgba(129, 140, 248, 0.5);
}
QTableWidget#langTable {
    background-color: #07090F;
    border: 1px solid rgba(255, 255, 255, 0.075);
    border-radius: 10px;
    gridline-color: rgba(255, 255, 255, 0.05);
}
QFrame#filterTagBar {
    background-color: rgba(99, 102, 241, 0.10);
    border: 1px solid rgba(129, 140, 248, 0.35);
    border-radius: 8px;
    padding: 4px 10px;
}
QPushButton#langSuggestionBtn {
    font-size: 11px;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 8px;
    background-color: rgba(255, 255, 255, 0.05);
    color: #A5B4FC;
    border: 1px solid rgba(129, 140, 248, 0.35);
}
QFrame#tabSeparator {
    background-color: rgba(255, 255, 255, 0.08);
    max-height: 1px;
    margin: 8px 0;
}
"""

LUXURY_LIGHT_STYLE = """
QDialog {
    background-color: #F4F6FA;
    color: #0F172A;
    font-family: 'Century', 'Times New Roman', serif;
}
QFrame#globalTopBar {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
}
QPushButton#cmdPaletteBtn {
    background-color: #F8FAFC;
    color: #64748B;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 6px 14px;
    text-align: left;
    font-family: 'Century', 'Times New Roman', serif;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#cmdPaletteBtn:hover {
    background-color: #EEF2FF;
    color: #1E293B;
    border: 1px solid #818CF8;
}
QLabel#globalStatusPill {
    color: #065F46;
    background-color: #ECFDF5;
    border: 1px solid #6EE7B7;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#navGroupLabel {
    color: #64748B;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.9px;
    padding: 8px 10px 2px 10px;
    border: none;
    background: transparent;
}
QTabWidget::pane {
    border: 1px solid #E2E8F0;
    background-color: #FFFFFF;
    border-radius: 14px;
    padding: 8px;
    top: 0px;
}
QTabBar {
    qproperty-drawBase: 0;
    background: transparent;
    border: none;
    margin-bottom: 6px;
}
QTabBar::tab {
    background: #F1F5F9;
    color: #475569;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 7px 14px;
    margin-right: 4px;
    font-weight: 600;
    font-size: 12px;
}
QTabBar::tab:selected {
    background: #EEF2FF;
    color: #4338CA;
    border: 1px solid #818CF8;
}
QLabel { color: #0F172A; font-size: 13px; }
QLabel#descLabel { color: #475569; font-size: 12px; }
QLineEdit, QTextEdit {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 9px;
    padding: 6px 12px;
    font-size: 13px;
    min-height: 20px;
}
QLineEdit:focus, QTextEdit:focus {
    border: 1.5px solid #4F46E5;
}
QComboBox {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 9px;
    padding: 8px 12px;
    font-size: 13px;
    min-height: 22px;
}
QComboBox:hover { border: 1px solid #818CF8; }
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border-left: 1px solid #E2E8F0;
}
QComboBox::down-arrow { image: url({CHEVRON_DOWN}); width: 14px; height: 14px; }
QComboBox::down-arrow:hover { image: url({CHEVRON_DOWN_HOVER}); }
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #0F172A;
    selection-background-color: #4F46E5;
    selection-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 9px;
    padding: 4px;
}
QPushButton {
    background-color: #4F46E5;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 8px 16px;
    font-weight: 600;
    font-size: 12.5px;
}
QPushButton:hover { background-color: #4338CA; }
QPushButton#secondaryBtn {
    background-color: #F8FAFC;
    color: #1E293B;
    border: 1px solid #CBD5E1;
}
QPushButton#secondaryBtn:hover {
    background-color: #EFF6FF;
    border: 1px solid #818CF8;
    color: #1E293B;
}
QPushButton#secondaryBtn:checked {
    background-color: #EEF2FF;
    border: 1px solid #6366F1;
    color: #3730A3;
}
QPushButton#refreshBtn {
    background-color: #EFF6FF;
    color: #0284C7;
    border: 1px solid #93C5FD;
}
QPushButton#saveBtn {
    background-color: #4F46E5;
    color: #FFFFFF;
    border-radius: 9px;
    padding: 8px 20px;
}
QPushButton#dangerBtn {
    background-color: #FEF2F2;
    color: #B91C1C;
    border: 1px solid #FECACA;
}
QPushButton#dangerBtn:hover {
    background-color: #DC2626;
    color: #FFFFFF;
}
QPushButton#recordKeyBtn {
    background-color: #F8FAFC;
    color: #1E293B;
    border: 1px solid #818CF8;
    border-radius: 9px;
    padding: 9px 16px;
    font-weight: 600;
    font-family: 'Century', 'Times New Roman', serif;
}
QPushButton#recordKeyBtnActive {
    background-color: #EEF2FF;
    color: #B45309;
    border: 1.5px solid #F59E0B;
    border-radius: 9px;
    padding: 9px 16px;
    font-weight: 700;
}
QCheckBox, QRadioButton { color: #0F172A; spacing: 10px; font-size: 13px; font-weight: 500; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 5px; border: 1.5px solid #94A3B8; background: #FFFFFF; }
QCheckBox::indicator:checked { border: 1.5px solid #4F46E5; background: #4F46E5; image: url({CHECK_ICON}); }
QRadioButton::indicator { width: 18px; height: 18px; border-radius: 9px; border: 1.5px solid #94A3B8; background: #FFFFFF; }
QRadioButton::indicator:checked { border: 1.5px solid #4F46E5; background: #4F46E5; image: url({RADIO_ICON}); }
QListWidget, QTableWidget, QTreeWidget {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    color: #0F172A;
    gridline-color: transparent;
    selection-background-color: #EEF2FF;
    selection-color: #1E1B4B;
    padding: 6px;
    outline: none;
}
QTreeWidget#historyTree:focus {
    border: 1px solid #6366F1;
}
QListWidget::item, QTreeWidget::item {
    padding: 6px 8px;
    border-bottom: 1px solid #F1F5F9;
}
QTableWidget::item {
    padding: 7px 12px;
    border-bottom: 1px solid #F1F5F9;
    color: #0F172A;
}
QListWidget::item:selected, QTreeWidget::item:selected, QTableWidget::item:selected {
    background-color: #EEF2FF;
    color: #1E1B4B;
}
QTreeView::branch:hover, QTreeWidget::branch:hover {
    background-color: #F8FAFC;
}
QTreeView::branch:selected, QTreeWidget::branch:selected {
    background-color: #EEF2FF;
}
QHeaderView::section {
    background-color: #F8FAFC;
    color: #475569;
    padding: 6px 12px;
    border: none;
    border-bottom: 1px solid #E2E8F0;
    font-weight: 700;
    font-size: 11px;
    text-transform: uppercase;
}
QProgressBar {
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    background: #F1F5F9;
    color: #1E1B4B;
    font-weight: 700;
    font-size: 11px;
    min-height: 20px;
    text-align: center;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #C7D2FE, stop:1 #A5F3FC);
    border-radius: 7px;
}
QMenu {
    background-color: #FFFFFF;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
    padding: 6px;
}
QMenu::item {
    padding: 8px 20px 8px 12px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: #EEF2FF;
    color: #3730A3;
}
QMenu::separator {
    height: 1px;
    background: #E2E8F0;
    margin: 4px 8px;
}
QCalendarWidget QWidget {
    background-color: #FFFFFF;
    color: #0F172A;
}
QFrame#leftSidebar {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 14px;
}
QFrame#sidebarWaveCard {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    padding: 6px;
}
QFrame#tabHeroBanner {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 10px 14px;
}
QFrame#micCard, QFrame#dspCard, QFrame#offlineCard, QFrame#langCard,
QFrame#apiCard, QFrame#secCard, QFrame#showcaseCard, QFrame#milestoneCard,
QFrame#temporalStatCard, QFrame#autoCostCard, QFrame#sandboxCard,
QFrame#historyCard, QFrame#sampleCard, QFrame#profileDetailCard,
QFrame#promptCard, QFrame#contextIntelligenceCard, QFrame#kpiTile {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
}
QFrame#spokenBox, QFrame#statHeroBox {
    background-color: #F8FAFC;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
    padding: 8px;
}
QLabel#blueSectionHeader, QLabel#blueSectionTitle { color: #0F172A; font-family: 'Century', 'Bell MT', 'Times New Roman', serif; font-weight: 600; font-size: 14px; border: none; background: transparent; }
QLabel#sidebarBrandTitle { color: #0F172A; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-weight: 700; font-size: 15px; }
QLabel#waveSlogan { color: #64748B; font-family: 'Comic Sans MS', 'Century', sans-serif; }
QLabel#heroBannerTitle { color: #0F172A; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 17px; font-weight: 700; }
QLabel#heroBannerSubtitle { color: #475569; font-family: 'Times New Roman', 'Century', serif; font-size: 12.5px; }
QLabel#heroBannerQuote { color: #4F46E5; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; font-style: italic; }
QLabel#descLabel { color: #64748B; font-family: 'Times New Roman', 'Century', serif; font-size: 12.5px; }
QLabel#globalStatusPill { color: #065F46; background-color: #ECFDF5; border: 1px solid #6EE7B7; border-radius: 12px; padding: 4px 12px; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; font-weight: 600; }
QLabel#navGroupLabel { color: #64748B; font-family: 'Century', 'Bell MT', 'Times New Roman', serif; font-size: 10px; font-weight: 700; letter-spacing: 0.9px; padding: 8px 10px 2px 10px; border: none; background: transparent; }
QHeaderView::section { font-family: 'Century', 'Bell MT', 'Times New Roman', serif; }
QLabel#milestoneBadge, QLabel#sampleBadge, QLabel#showcaseBadge {
    color: #3730A3; font-family: 'Comic Sans MS', 'Century', sans-serif; font-weight: 600; font-size: 11px;
    background: #EEF2FF; border: 1px solid #C7D2FE; border-radius: 10px; padding: 3px 10px;
}
QLabel#activePromptBadge, QLabel#autoCostBadge {
    color: #065F46; font-family: 'Comic Sans MS', 'Century', sans-serif; font-weight: 600; font-size: 11px;
    background: #ECFDF5; border: 1px solid #6EE7B7; border-radius: 10px; padding: 3px 10px;
}
QLabel#statScopeBadge { color: #3730A3; background: #EEF2FF; border: 1px solid #C7D2FE; border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 600; }
QLabel#statTimeSavedHero { font-size: 16px; font-weight: 700; color: #0F172A; border: none; background: transparent; }
QLabel#statSpeedupBadge { color: #065F46; font-weight: 600; font-size: 11px; background: #ECFDF5; border: 1px solid #6EE7B7; border-radius: 8px; padding: 2px 8px; }
QLabel#statComparisonLabel, QLabel#statPromptLabel { color: #475569; font-size: 12px; border: none; background: transparent; }
QLabel#statValWhite, QLabel#statValMuted { color: #0F172A; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#statValBlue { color: #0284C7; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#statValGreen { color: #059669; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#statValGold { color: #B45309; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#kpiTitle { color: #64748B; font-family: 'Century', 'Bell MT', 'Times New Roman', serif; font-size: 10.5px; font-weight: 700; letter-spacing: 0.6px; border: none; background: transparent; }
QLabel#kpiValue { color: #0F172A; font-family: 'Bell MT', 'Century', 'Times New Roman', serif; font-size: 23px; font-weight: 700; border: none; background: transparent; }
QLabel#kpiSub { color: #475569; font-family: 'Times New Roman', 'Century', serif; font-size: 11.5px; border: none; background: transparent; }
QLabel#vocabTestOutput { color: #065F46; font-family: 'Century', 'Times New Roman', serif; font-weight: 600; font-size: 13px; background: #ECFDF5; border: 1px solid #6EE7B7; border-radius: 8px; padding: 6px 10px; }
QLabel#controlLabel, QLabel#vocabResultLabel { color: #0F172A; font-family: 'Century', 'Times New Roman', serif; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QLabel#milestoneDesc { color: #475569; font-family: 'Times New Roman', 'Century', serif; font-size: 13px; border: none; background: transparent; }
QPushButton#presetHotkeyBtn { background-color: #FFFFFF; color: #475569; border: 1px solid #CBD5E1; border-radius: 13px; padding: 4px 12px; font-size: 11.5px; font-weight: 600; }
QPushButton#presetHotkeyBtn:hover { background-color: #EEF2FF; color: #3730A3; border: 1px solid #818CF8; }
QPushButton#presetHotkeyBtn[active="true"] { background-color: #EEF2FF; color: #3730A3; border: 1px solid #6366F1; }
QLabel#keycapBadge { background-color: #F1F5F9; color: #1E1B4B; border: 1px solid #CBD5E1; border-bottom: 2px solid #94A3B8; border-radius: 7px; padding: 5px 11px; font-family: 'Century', 'Times New Roman', serif; font-size: 12px; font-weight: 700; }
QLabel#keycapPlus { color: #64748B; font-size: 12px; font-weight: 600; border: none; background: transparent; }
QFrame#modeCard { background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; }
QFrame#modeCard:hover { background-color: #F8FAFC; border: 1px solid #818CF8; }
QFrame#modeCard[active="true"] { background-color: #EEF2FF; border: 1.5px solid #4F46E5; }
QLabel#aliasChip { background-color: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; border-radius: 10px; padding: 2px 9px; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; font-weight: 500; }
QPushButton#inlineEditBtn { background-color: #F8FAFC; color: #334155; border: 1px solid #CBD5E1; border-radius: 11px; padding: 2px 8px; min-height: 24px; font-size: 11px; font-weight: 600; }
QPushButton#inlineEditBtn:hover { background-color: #EEF2FF; color: #3730A3; border: 1px solid #818CF8; }
QPushButton#inlineRemoveBtn { background-color: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA; border-radius: 11px; padding: 2px 8px; min-height: 24px; font-size: 11px; font-weight: 600; }
QPushButton#inlineRemoveBtn:hover { background-color: #DC2626; color: #FFFFFF; border: 1px solid #DC2626; }
QFrame#quickTestBar { background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; }
QLabel#escInfoLabel { color: #0369A1; font-family: 'Comic Sans MS', 'Century', sans-serif; font-size: 11px; font-weight: 500; background: #F0F9FF; border: 1px solid #BAE6FD; padding: 7px 12px; border-radius: 10px; }
QTabWidget#historyDetailTabs::pane { border: 1px solid #E2E8F0; background-color: #FFFFFF; border-radius: 10px; }
QTabWidget#historyDetailTabs QTabBar::tab { background: #F1F5F9; color: #475569; padding: 5px 12px; font-family: 'Century', 'Times New Roman', serif; font-size: 11.5px; font-weight: 600; }
QTabWidget#historyDetailTabs QTabBar::tab:selected { background: #FFFFFF; color: #4F46E5; border-bottom: 2px solid #4F46E5; }
QTextEdit#historyDetailText, QTextEdit#historyRawDetailText, QTextEdit#snippetPreviewText { background-color: #FFFFFF; color: #0F172A; border: none; font-family: 'Times New Roman', 'Century', serif; font-size: 13.5px; }
QLabel#historyBadge { color: #334155; background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 8px; padding: 3px 9px; font-size: 11px; font-weight: 600; }
QLabel#historyBadgeSafeguard { color: #065F46; background: #ECFDF5; border: 1px solid #6EE7B7; border-radius: 8px; padding: 3px 9px; font-size: 11px; font-weight: 600; }
QLabel#langStatusBadge { font-size: 12px; font-weight: 600; color: #065F46; background: #ECFDF5; padding: 6px 12px; border-radius: 9px; border: 1px solid #6EE7B7; }
QPushButton#langRegionBtn { font-size: 11px; font-weight: 600; padding: 5px 11px; border-radius: 8px; background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; }
QPushButton#langRegionBtn:checked { background: #4F46E5; color: #FFFFFF; border: 1px solid #4F46E5; }
QTableWidget#langTable { background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; }
QFrame#filterTagBar { background-color: #EEF2FF; border: 1px solid #C7D2FE; border-radius: 8px; padding: 4px 10px; }
QPushButton#langSuggestionBtn { font-size: 11px; font-weight: 600; padding: 4px 10px; border-radius: 8px; background: #F8FAFC; color: #4F46E5; border: 1px solid #C7D2FE; }
QFrame#tabSeparator { background-color: #E2E8F0; max-height: 1px; margin: 8px 0; }
"""
