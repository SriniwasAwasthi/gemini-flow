"""
Liquid Voice Floating HUD Pill Widget for Gemini Flow (PyQt6)
Implements the Liquid Voice liquid-glass voice-input pill:
- Idle circular drop of liquid glass (72x72) with centered microphone trigger
- Spring-driven expansion into a recording bar (300x84) with liquid jelly squash-and-stretch
- Cancel (X) on the left, 15-bar speech-shaped waveform in the center, Send (↑) on the right
- Processing state gathers bars inward into a 3-dot rotating arc spinner while Action morphs to Stop (■)
- Done state draws an animated checkmark tick before melting smoothly back into the idle glass drop
- Real-time liquid glass optics: soft drop shadow, frosted translucent body, circular bevel with
  chromatic dispersion, fresnel rim, two-sided -45° directional glare, and 1px specular hairline
- Non-focus-stealing, always-on-top, draggable with persistent coordinates, and right-click context menu.
"""
import math
import time
import logging
from typing import Optional, List, Tuple

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QPoint, QRectF, QPointF
from PyQt6.QtWidgets import QWidget, QApplication, QMenu
from PyQt6.QtGui import (
    QPainter, QColor, QBrush, QPen, QFont, QFontMetrics,
    QPainterPath, QLinearGradient, QRadialGradient
)

logger = logging.getLogger("GeminiFlow.FloatingHUD")


# ---------------------------------------------------------------------------
# Liquid Voice Preset & Geometry Constants
# ---------------------------------------------------------------------------

GLASS_PRESET = {
    "refThickness": 20.0,
    "refDistance": 0.05,
    "refFactor": 1.4,
    "refDispersion": 7.0,
    "refFresnelRange": 30.0,
    "refFresnelHardness": 20.0,
    "refFresnelFactor": 20.0,
    "glareRange": 30.0,
    "glareHardness": 20.0,
    "glareFactor": 90.0,
    "glareConvergence": 50.0,
    "glareOppositeFactor": 80.0,
    "glareAngle": -45.0,
    "blurRadius": 1.0,
    "blurEdge": 1.0,
    "shadowExpand": 25.0,
    "shadowFactor": 15.0,
    "shadowPosition": (0.0, -10.0),
    "springSizeFactor": 10.0,
}

SIZE_IDLE = (36.0, 36.0)
SIZE_OPEN = (156.0, 40.0)
SCALE_S = SIZE_OPEN[1] / 104.0
BARS = 15
PAD_X = 14
PAD_Y = 12

# Speech-shaped sinusoidal waveform envelope: louder in the middle
ENVELOPE: List[float] = [
    0.45 + 0.55 * math.sin((math.pi * (i + 0.5)) / BARS)
    for i in range(BARS)
]

# Three processing dots arranged along a compact ~12px circular arc
DOTS: List[Tuple[float, float, float]] = []
for _angle_deg, _dot_size in ((0.0, 2.6), (42.0, 2.2), (84.0, 2.6)):
    _rad = math.radians(_angle_deg - 120.0)
    DOTS.append((
        _dot_size,
        12.0 + math.cos(_rad) * 4.0,
        12.0 + math.sin(_rad) * 4.0,
    ))


def _from_centre(i: int) -> float:
    return abs(i - (BARS - 1) / 2.0)


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _mix_color(c1: QColor, c2: QColor, t: float, alpha: Optional[int] = None) -> QColor:
    t = _clamp(t, 0.0, 1.0)
    r = int(round(_lerp(c1.red(), c2.red(), t)))
    g = int(round(_lerp(c1.green(), c2.green(), t)))
    b = int(round(_lerp(c1.blue(), c2.blue(), t)))
    a = int(round(_lerp(c1.alpha(), c2.alpha(), t))) if alpha is None else alpha
    return QColor(r, g, b, _clamp(a, 0, 255))


def _cubic_bezier_ease(x: float, x1: float = 0.22, y1: float = 1.0, x2: float = 0.36, y2: float = 1.0) -> float:
    """Evaluates cubic-bezier(x1, y1, x2, y2) at progress x in [0, 1]."""
    x = _clamp(x, 0.0, 1.0)
    if x <= 0.0 or x >= 1.0:
        return x
    lo, hi = 0.0, 1.0
    t = x
    for _ in range(12):
        t = 0.5 * (lo + hi)
        mt = 1.0 - t
        bx = 3.0 * mt * mt * t * x1 + 3.0 * mt * t * t * x2 + t * t * t
        if bx < x:
            lo = t
        else:
            hi = t
    mt = 1.0 - t
    return 3.0 * mt * mt * t * y1 + 3.0 * mt * t * t * y2 + t * t * t


class SpringValue:
    """Damped harmonic spring matching Motion spring parameters."""
    def __init__(self, initial: float, stiffness: float = 260.0, damping: float = 24.0, mass: float = 1.0):
        self.value = float(initial)
        self.target = float(initial)
        self.velocity = 0.0
        self.stiffness = stiffness
        self.damping = damping
        self.mass = mass
        self.delay_remaining = 0.0

    def set_target(
        self,
        target: float,
        stiffness: Optional[float] = None,
        damping: Optional[float] = None,
        delay: float = 0.0,
    ):
        self.target = float(target)
        if stiffness is not None:
            self.stiffness = float(stiffness)
        if damping is not None:
            self.damping = float(damping)
        self.delay_remaining = max(0.0, float(delay))

    def jump(self, value: float):
        self.value = float(value)
        self.target = float(value)
        self.velocity = 0.0
        self.delay_remaining = 0.0

    def step(self, dt: float):
        if dt <= 0.0:
            return
        if self.delay_remaining > 0.0:
            if dt <= self.delay_remaining:
                self.delay_remaining -= dt
                return
            dt -= self.delay_remaining
            self.delay_remaining = 0.0

        # Substep for unconditional stability even on high-stiffness press springs
        steps = max(1, int(math.ceil(dt / (1.0 / 120.0))))
        sub_dt = dt / steps
        for _ in range(steps):
            force = -self.stiffness * (self.value - self.target) - self.damping * self.velocity
            accel = force / self.mass
            self.velocity += accel * sub_dt
            self.value += self.velocity * sub_dt

    def is_settled(self, eps: float = 0.08, v_eps: float = 0.6) -> bool:
        return (
            self.delay_remaining <= 0.0
            and abs(self.value - self.target) < eps
            and abs(self.velocity) < v_eps
        )


class TweenValue:
    """Clamped tween value (never overshoots) for opacity, icon fades, and checkmark stroke."""
    def __init__(self, initial: float = 0.0):
        self.value = float(initial)
        self._start = float(initial)
        self._target = float(initial)
        self._duration = 0.0
        self._elapsed = 0.0
        self._delay = 0.0
        self._ease = "ease_out"
        self.active = False

    def jump(self, value: float):
        self.value = float(value)
        self._start = float(value)
        self._target = float(value)
        self.active = False

    def animate_to(self, target: float, duration: float = 0.2, delay: float = 0.0, ease: str = "ease_out"):
        self._start = self.value
        self._target = float(target)
        self._duration = max(0.0, float(duration))
        self._elapsed = 0.0
        self._delay = max(0.0, float(delay))
        self._ease = ease
        if self._duration <= 0.0 and self._delay <= 0.0:
            self.value = self._target
            self.active = False
        else:
            self.active = True

    def step(self, dt: float):
        if not self.active:
            return
        if self._delay > 0.0:
            if dt <= self._delay:
                self._delay -= dt
                return
            dt -= self._delay
            self._delay = 0.0

        if self._duration <= 0.0:
            self.value = self._target
            self.active = False
            return

        self._elapsed += dt
        p = _clamp(self._elapsed / self._duration, 0.0, 1.0)
        if self._ease == "ease_in":
            eased = p * p
        elif self._ease == "ease_in_out":
            eased = _cubic_bezier_ease(p, 0.65, 0.0, 0.35, 1.0)
        elif self._ease == "linear":
            eased = p
        else:
            eased = _cubic_bezier_ease(p, 0.22, 1.0, 0.36, 1.0)

        self.value = _lerp(self._start, self._target, eased)
        if p >= 1.0:
            self.value = self._target
            self.active = False


class AudioWaveWidget(QWidget):
    """
    Compatibility shim preserved for any legacy callers inspecting `hud.wave_widget`.
    The active 15-bar waveform is rendered directly inside the Liquid Glass pill.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_animating = False
        self.target_amplitude = 0.0
        self.hide()

    def start_animation(self):
        self.is_animating = True

    def stop_animation(self):
        self.is_animating = False
        self.target_amplitude = 0.0

    def set_amplitude(self, amp: float):
        self.target_amplitude = _clamp(amp, 0.08, 1.0)


class FloatingHUD(QWidget):
    """
    Liquid Voice Floating HUD (PyQt6).
    Renders a translucent liquid-glass drop (72x72) that springs smoothly into a
    recording pill (300x84) with Cancel, 15-bar live speech waveform, and Send/Stop,
    transitions into a 3-dot rotating arc spinner while processing, draws a checkmark
    on completion, and melts back into the idle drop.
    """
    # Thread-safe signals for UI & interactive button control
    state_signal = pyqtSignal(str, str)       # (state_name, message)
    amplitude_signal = pyqtSignal(float)      # (volume_amplitude 0.0-1.0)
    _hide_signal = pyqtSignal()
    mic_clicked = pyqtSignal()
    cancel_clicked = pyqtSignal()
    send_clicked = pyqtSignal()
    uncertain_fix_applied = pyqtSignal(str, str)  # (spoken_span, replacement)

    STATE_LISTENING = "listening"
    STATE_PROCESSING = "processing"
    STATE_PASTED = "pasted"
    STATE_COPIED = "copied"
    STATE_ERROR = "error"
    STATE_CANCELLED = "cancelled"
    STATE_PROMPT = "prompt"
    STATE_OFFLINE = "offline"
    STATE_READY = "ready"
    STATE_IDLE = "idle"

    def __init__(self, config_manager, main_app=None):
        super().__init__()
        self.config = config_manager
        self.main_app = main_app
        self.audio_recorder = None
        self.current_state = self.STATE_IDLE
        self.current_message = ""
        self.current_border_color = "rgba(129, 140, 248, 0.55)"

        # Drag & interactive button hit-testing state
        self._drag_start_pos: Optional[QPoint] = None
        self._drag_offset: Optional[QPoint] = None
        self._is_dragging = False
        self._pressed_btn: Optional[str] = None
        self._hovered_btn: Optional[str] = None
        self._last_context_menu_ts: float = 0.0

        # Current outer window pill dimensions (updated cleanly on state transitions)
        self._win_pill_w = int(SIZE_IDLE[0])
        self._win_pill_h = int(SIZE_IDLE[1])

        # Motion / Spring states (starting with entrance drop growth 12 -> 36)
        self._w_spring = SpringValue(12.0, stiffness=180.0, damping=14.0)
        self._w_spring.set_target(SIZE_IDLE[0], stiffness=180.0, damping=14.0)
        self._h_spring = SpringValue(12.0, stiffness=180.0, damping=16.0)
        self._h_spring.set_target(SIZE_IDLE[1], stiffness=180.0, damping=16.0)

        self._y_breathe_t = -1.0  # >= 0 while breathing [0, 2.5, 0] over 0.45s
        self._y_offset = 0.0

        # Theme transition (0.0 = light glass, 1.0 = dark glass)
        is_dark = (self.config.get("theme_mode", "dark") != "light") if self.config else True
        self._dark_tween = TweenValue(1.0 if is_dark else 0.0)

        # Controls visibility & tactile press scales
        self._mic_opacity = TweenValue(0.0)
        self._mic_opacity.animate_to(1.0, duration=0.25, delay=0.20)
        self._mic_scale = SpringValue(0.4, stiffness=260.0, damping=26.0)
        self._mic_scale.set_target(1.0, stiffness=260.0, damping=26.0, delay=0.20)

        self._cancel_opacity = TweenValue(0.0)
        self._cancel_scale = SpringValue(0.6, stiffness=260.0, damping=26.0)
        self._cancel_x = SpringValue(-12.0, stiffness=260.0, damping=26.0)

        self._action_opacity = TweenValue(0.0)
        self._action_scale = SpringValue(0.6, stiffness=260.0, damping=26.0)
        self._action_x = SpringValue(12.0, stiffness=260.0, damping=26.0)

        self._send_ico_opacity = TweenValue(1.0)
        self._send_ico_rotate = TweenValue(0.0)
        self._stop_ico_opacity = TweenValue(0.0)
        self._stop_ico_scale = SpringValue(0.5, stiffness=420.0, damping=30.0)

        self._dots_opacity = TweenValue(0.0)
        self._dots_scale = SpringValue(0.6, stiffness=260.0, damping=26.0)
        self._spin_angle = 0.0

        self._done_opacity = TweenValue(0.0)
        self._done_scale = SpringValue(0.6, stiffness=260.0, damping=26.0)
        self._check_progress = TweenValue(0.0)

        self._status_opacity = TweenValue(0.0)

        self._btn_press = {
            "mic": SpringValue(1.0, stiffness=500.0, damping=18.0),
            "cancel": SpringValue(1.0, stiffness=500.0, damping=18.0),
            "action": SpringValue(1.0, stiffness=500.0, damping=18.0),
        }

        # 15-bar waveform state
        self._bar_in = [SpringValue(0.0, stiffness=260.0, damping=26.0) for _ in range(BARS)]
        self._bar_levels = [0.2] * BARS
        self._wave_live = False
        self._live_amp = 0.15

        # Cached button hit rects (widget-local coordinates)
        self._rect_mic = QRectF()
        self._rect_cancel = QRectF()
        self._rect_action = QRectF()
        self._rect_pill = QRectF()
        self._rect_fix_chip = QRectF()

        # Interactive uncertain-span review state (Step 5)
        self._uncertain_spans: List[str] = []
        self._uncertain_full_text: str = ""
        self._uncertain_suggestions: dict = {}

        # Compatibility shim
        self.wave_widget = AudioWaveWidget(self)

        # Auto-return / auto-hide timer
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.hide_smooth)

        # 60 FPS animation loop
        self._t0 = time.perf_counter()
        self._last_tick = self._t0
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._on_tick)

        self._init_window_flags()
        self._init_ui()
        self._setup_signals()

    def _init_window_flags(self):
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool |
            Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

    def _init_ui(self):
        self.setFixedSize(
            self._win_pill_w + 2 * PAD_X,
            self._win_pill_h + 2 * PAD_Y
        )
        self.reposition()
        self._start_anim_loop()
        if not self._is_auto_hide_enabled():
            self.show()

    def _setup_signals(self):
        self.state_signal.connect(self._handle_state_change)
        self.amplitude_signal.connect(self._on_amplitude)
        self._hide_signal.connect(self._hide_smooth_slot)

    def _is_auto_hide_enabled(self) -> bool:
        return bool(self.config.get("hud_auto_hide_idle", False)) if self.config else False

    def set_theme(self, theme_mode: str):
        """Smoothly transitions liquid glass appearance between 'light' and 'dark'."""
        target = 0.0 if theme_mode == "light" else 1.0
        self._dark_tween.animate_to(target, duration=0.90, ease="ease_in_out")
        self._start_anim_loop()

    def _sync_theme_from_config(self):
        if not self.config:
            return
        mode = self.config.get("theme_mode", "dark")
        target = 0.0 if mode == "light" else 1.0
        if abs(self._dark_tween._target - target) > 0.01:
            self._dark_tween.animate_to(target, duration=0.90, ease="ease_in_out")

    # -------------------------------------------------------------------------
    # Positioning & Center-Anchored Window Resizing
    # -------------------------------------------------------------------------
    def reposition(self, force_default: bool = False):
        """
        Positions the Liquid Voice pill at the user's saved coordinates or
        bottom-center (55px above taskbar).
        """
        custom_x = self.config.get("hud_custom_x") if self.config else None
        custom_y = self.config.get("hud_custom_y") if self.config else None

        if not force_default and custom_x is not None and custom_y is not None:
            try:
                cx = int(custom_x)
                cy = int(custom_y)
                for screen in QApplication.screens():
                    geo = screen.availableGeometry()
                    if (geo.x() - self.width() + 30 <= cx <= geo.x() + geo.width() - 30 and
                            geo.y() - 10 <= cy <= geo.y() + geo.height() - 20):
                        self.move(cx, cy)
                        return
            except Exception as e:
                logger.debug(f"Reposition custom coordinates check: {e}")

        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        x = geo.x() + (geo.width() - self.width()) // 2
        y = geo.y() + geo.height() - self.height() - 55 + PAD_Y
        self.move(x, y)

    def _resize_window_preserving_center(self, pill_w: int, pill_h: int):
        """Resizes the transparent outer canvas while anchoring the pill center."""
        new_win_w = int(pill_w) + 2 * PAD_X
        new_win_h = int(pill_h) + 2 * PAD_Y
        if new_win_w == self.width() and new_win_h == self.height():
            return

        old_cx = self.x() + self.width() / 2.0
        old_cy = self.y() + self.height() / 2.0
        self._win_pill_w = int(pill_w)
        self._win_pill_h = int(pill_h)
        self.setFixedSize(new_win_w, new_win_h)

        if self.isVisible() or (self.config and self.config.get("hud_custom_x") is not None):
            new_x = int(round(old_cx - new_win_w / 2.0))
            new_y = int(round(old_cy - new_win_h / 2.0))
            self.move(new_x, new_y)
        else:
            self.reposition()

    # -------------------------------------------------------------------------
    # Public Thread-Safe API
    # -------------------------------------------------------------------------
    def set_partial_text(self, partial_text: str):
        if not partial_text:
            return
        disp = partial_text[-35:] if len(partial_text) > 35 else partial_text
        self.state_signal.emit(self.STATE_PROCESSING, disp)

    def show_state(self, state: str, message: str = ""):
        self.state_signal.emit(state, message)

    def update_volume(self, amp: float):
        self.amplitude_signal.emit(amp)

    def _on_amplitude(self, amp: float):
        self._live_amp = _clamp(float(amp), 0.0, 1.0)
        self.wave_widget.set_amplitude(self._live_amp)

    def hide_smooth(self):
        """Thread-safe trigger to melt the pill back into the idle liquid glass drop (or hide if auto-hide is enabled)."""
        from PyQt6.QtCore import QThread
        if QThread.currentThread() != self.thread():
            self._hide_signal.emit()
            return
        self._hide_smooth_slot()

    def _hide_smooth_slot(self):
        self.hide_timer.stop()
        self.wave_widget.stop_animation()
        self._collapse_to_idle()
        if self._is_auto_hide_enabled():
            QTimer.singleShot(380, self._hide_if_idle)

    def _hide_if_idle(self):
        if self.current_state == self.STATE_IDLE and self._is_auto_hide_enabled():
            self.hide()

    # -------------------------------------------------------------------------
    # State Machine Transitions (Matching LiquidVoice Lifecycle)
    # -------------------------------------------------------------------------
    def _handle_state_change(self, state: str, message: str):
        self.hide_timer.stop()
        self._sync_theme_from_config()
        self.current_state = state
        self.current_message = message or ""

        if state == self.STATE_IDLE:
            self._collapse_to_idle()
            return

        if state == self.STATE_LISTENING:
            # Open into recording bar: Cancel on left, 15-bar waveform center, Send on right
            self.current_border_color = "rgba(129, 140, 248, 0.65)"
            self._resize_window_preserving_center(int(SIZE_OPEN[0]), int(SIZE_OPEN[1]))

            self._mic_opacity.animate_to(0.0, duration=0.16)
            self._mic_scale.set_target(0.6, stiffness=420.0, damping=30.0)

            self._dots_opacity.animate_to(0.0, duration=0.14)
            self._done_opacity.animate_to(0.0, duration=0.14)
            self._status_opacity.animate_to(0.0, duration=0.12)
            self._check_progress.jump(0.0)

            self._w_spring.set_target(SIZE_OPEN[0], stiffness=260.0, damping=24.0)
            self._h_spring.set_target(SIZE_OPEN[1], stiffness=260.0, damping=24.0)

            self._send_ico_opacity.jump(1.0)
            self._send_ico_rotate.jump(0.0)
            self._stop_ico_opacity.jump(0.0)
            self._stop_ico_scale.jump(0.5)

            self._bar_levels = [0.22] * BARS
            self._wave_live = True
            self.wave_widget.start_animation()

            self._cancel_x.jump(-8.0)
            self._cancel_x.set_target(0.0, stiffness=340.0, damping=26.0, delay=0.02)
            self._cancel_scale.set_target(1.0, stiffness=340.0, damping=26.0, delay=0.02)
            self._cancel_opacity.animate_to(1.0, duration=0.14, delay=0.02)

            self._action_x.jump(8.0)
            self._action_x.set_target(0.0, stiffness=340.0, damping=26.0, delay=0.03)
            self._action_scale.set_target(1.0, stiffness=340.0, damping=26.0, delay=0.03)
            self._action_opacity.animate_to(1.0, duration=0.14, delay=0.03)

            for i, mv in enumerate(self._bar_in):
                mv.set_target(1.0, stiffness=340.0, damping=26.0, delay=0.02 + _from_centre(i) * 0.008)

            self.show()

        elif state in (self.STATE_PROCESSING, self.STATE_PROMPT):
            # Gather waveform bars into center, breathe vertically, show 3-dot spinner + Stop icon
            self.current_border_color = (
                "rgba(245, 158, 11, 0.70)" if state == self.STATE_PROMPT
                else "rgba(192, 132, 252, 0.70)"
            )
            target_w = int(SIZE_OPEN[0])
            if self.current_message:
                target_w = max(int(SIZE_OPEN[0]), self._measure_text_pill_width(self.current_message, extra=100))
            self._resize_window_preserving_center(target_w, int(SIZE_OPEN[1]))

            self._mic_opacity.animate_to(0.0, duration=0.14)
            self._done_opacity.animate_to(0.0, duration=0.14)
            self._check_progress.jump(0.0)

            self._w_spring.set_target(float(target_w), stiffness=260.0, damping=24.0)
            self._h_spring.set_target(SIZE_OPEN[1], stiffness=260.0, damping=24.0)
            self._trigger_breathe()

            # Ensure Cancel & Action buttons stay visible
            self._cancel_opacity.animate_to(1.0, duration=0.18)
            self._cancel_scale.set_target(1.0, stiffness=260.0, damping=26.0)
            self._cancel_x.set_target(0.0, stiffness=260.0, damping=26.0)
            self._action_opacity.animate_to(1.0, duration=0.18)
            self._action_scale.set_target(1.0, stiffness=260.0, damping=26.0)
            self._action_x.set_target(0.0, stiffness=260.0, damping=26.0)

            # Gather bars inward from outer edge toward center
            max_dist = (BARS - 1) / 2.0
            for i, mv in enumerate(self._bar_in):
                mv.set_target(0.0, stiffness=420.0, damping=30.0, delay=(max_dist - _from_centre(i)) * 0.012)
            self._wave_live = False
            self.wave_widget.stop_animation()

            # Crossfade 3-dot spinner in and morph Send -> Stop
            self._dots_opacity.animate_to(1.0, duration=0.22, delay=0.12)
            self._dots_scale.set_target(1.0, stiffness=260.0, damping=26.0, delay=0.12)

            self._send_ico_opacity.animate_to(0.0, duration=0.18, ease="ease_in")
            self._send_ico_rotate.animate_to(90.0, duration=0.18, ease="ease_in")
            self._stop_ico_opacity.animate_to(1.0, duration=0.18, delay=0.08)
            self._stop_ico_scale.jump(0.5)
            self._stop_ico_scale.set_target(1.0, stiffness=420.0, damping=30.0, delay=0.08)

            self._status_opacity.animate_to(1.0 if self.current_message else 0.0, duration=0.18, delay=0.08)
            self.show()

        elif state in (self.STATE_PASTED, self.STATE_COPIED, self.STATE_READY):
            # Done state: hide spinner, draw animated SVG checkmark, show message, melt back to idle
            if state == self.STATE_COPIED:
                self.current_border_color = "rgba(56, 189, 248, 0.72)"
            else:
                self.current_border_color = "rgba(16, 185, 129, 0.72)"

            disp = self.current_message or (
                "Copied!" if state == self.STATE_COPIED
                else ("Ready" if state == self.STATE_READY else "Pasted!")
            )
            self.current_message = disp
            target_w = max(int(SIZE_OPEN[0]), self._measure_text_pill_width(disp, extra=58))
            self._resize_window_preserving_center(target_w, int(SIZE_OPEN[1]))

            self._w_spring.set_target(float(target_w), stiffness=260.0, damping=24.0)
            self._h_spring.set_target(SIZE_OPEN[1], stiffness=260.0, damping=24.0)

            self._mic_opacity.animate_to(0.0, duration=0.14)
            self._dots_opacity.animate_to(0.0, duration=0.18, ease="ease_in")
            self._cancel_opacity.animate_to(0.0, duration=0.16, ease="ease_in")
            self._action_opacity.animate_to(0.0, duration=0.16, ease="ease_in")
            for mv in self._bar_in:
                mv.set_target(0.0, stiffness=420.0, damping=30.0)
            self._wave_live = False
            self.wave_widget.stop_animation()

            self._done_opacity.animate_to(1.0, duration=0.22)
            self._done_scale.set_target(1.0, stiffness=260.0, damping=26.0)
            self._check_progress.jump(0.0)
            self._check_progress.animate_to(1.0, duration=0.40, delay=0.08)
            self._status_opacity.animate_to(1.0, duration=0.20, delay=0.06)

            self.show()
            timeout_ms = 4200 if self._uncertain_spans else (1600 if len(disp) > 16 else 1200)
            self.hide_timer.start(timeout_ms)

        elif state in (self.STATE_ERROR, self.STATE_CANCELLED, self.STATE_OFFLINE):
            if state == self.STATE_OFFLINE:
                self.current_border_color = "rgba(56, 189, 248, 0.75)"
                default_msg = "Offline Speech (Local)"
                timeout_ms = 1800
            elif state == self.STATE_CANCELLED:
                self.current_border_color = "rgba(239, 68, 68, 0.72)"
                default_msg = "Cancelled"
                timeout_ms = 1200
            else:
                self.current_border_color = "rgba(239, 68, 68, 0.78)"
                default_msg = "Error"
                timeout_ms = 2400

            disp = self.current_message or default_msg
            self.current_message = disp
            target_w = max(int(SIZE_OPEN[0]), self._measure_text_pill_width(disp, extra=58))
            self._resize_window_preserving_center(target_w, int(SIZE_OPEN[1]))

            self._w_spring.set_target(float(target_w), stiffness=260.0, damping=24.0)
            self._h_spring.set_target(SIZE_OPEN[1], stiffness=260.0, damping=24.0)

            self._mic_opacity.animate_to(0.0, duration=0.14)
            self._dots_opacity.animate_to(0.0, duration=0.14)
            self._done_opacity.animate_to(0.0, duration=0.14)
            self._cancel_opacity.animate_to(0.0, duration=0.16)
            self._action_opacity.animate_to(0.0, duration=0.16)
            for mv in self._bar_in:
                mv.set_target(0.0, stiffness=420.0, damping=30.0)
            self._wave_live = False
            self.wave_widget.stop_animation()

            self._status_opacity.animate_to(1.0, duration=0.20)
            self.show()
            self.hide_timer.start(timeout_ms)

        self._start_anim_loop()

    def _collapse_to_idle(self):
        self.current_state = self.STATE_IDLE
        self.current_message = ""
        self.current_border_color = "rgba(129, 140, 248, 0.55)"
        self._rect_fix_chip = QRectF()
        self._uncertain_spans = []
        self._uncertain_suggestions = {}

        self._cancel_opacity.animate_to(0.0, duration=0.16, ease="ease_in")
        self._cancel_scale.set_target(0.6, stiffness=420.0, damping=30.0)
        self._action_opacity.animate_to(0.0, duration=0.16, ease="ease_in")
        self._action_scale.set_target(0.6, stiffness=420.0, damping=30.0)
        self._dots_opacity.animate_to(0.0, duration=0.16, ease="ease_in")
        self._done_opacity.animate_to(0.0, duration=0.16, ease="ease_in")
        self._status_opacity.animate_to(0.0, duration=0.14, ease="ease_in")
        self._check_progress.jump(0.0)

        for mv in self._bar_in:
            mv.set_target(0.0, stiffness=420.0, damping=30.0)
        self._wave_live = False

        self._w_spring.set_target(SIZE_IDLE[0], stiffness=260.0, damping=24.0, delay=0.06)
        self._h_spring.set_target(SIZE_IDLE[1], stiffness=260.0, damping=24.0, delay=0.06)

        self._mic_opacity.animate_to(1.0, duration=0.22, delay=0.18)
        self._mic_scale.set_target(1.0, stiffness=260.0, damping=26.0, delay=0.18)

        self._start_anim_loop()

    def _trigger_breathe(self):
        self._y_breathe_t = 0.0

    def _measure_text_pill_width(self, text: str, extra: int = 58) -> int:
        font = QFont("Century", 9, QFont.Weight.DemiBold)
        fm = QFontMetrics(font)
        return min(340, fm.horizontalAdvance(text) + extra)

    # -------------------------------------------------------------------------
    # 60 FPS Animation Loop
    # -------------------------------------------------------------------------
    def _start_anim_loop(self):
        if not self._anim_timer.isActive():
            self._last_tick = time.perf_counter()
            self._anim_timer.start(16)

    def _on_tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_tick))
        self._last_tick = now
        t = now - self._t0

        # 1. Step geometry springs
        self._w_spring.step(dt)
        self._h_spring.step(dt)
        self._dark_tween.step(dt)

        # Breathe micro-dip [0, 2.5, 0] over 0.45s
        if self._y_breathe_t >= 0.0:
            self._y_breathe_t += dt
            if self._y_breathe_t >= 0.45:
                self._y_breathe_t = -1.0
                self._y_offset = 0.0
            else:
                p = self._y_breathe_t / 0.45
                if p < 0.5:
                    self._y_offset = 2.5 * _cubic_bezier_ease(p * 2.0)
                else:
                    self._y_offset = 2.5 * (1.0 - _cubic_bezier_ease((p - 0.5) * 2.0))

        # 2. Step control springs & tweens
        self._mic_opacity.step(dt)
        self._mic_scale.step(dt)
        self._cancel_opacity.step(dt)
        self._cancel_scale.step(dt)
        self._cancel_x.step(dt)
        self._action_opacity.step(dt)
        self._action_scale.step(dt)
        self._action_x.step(dt)
        self._send_ico_opacity.step(dt)
        self._send_ico_rotate.step(dt)
        self._stop_ico_opacity.step(dt)
        self._stop_ico_scale.step(dt)
        self._dots_opacity.step(dt)
        self._dots_scale.step(dt)
        self._done_opacity.step(dt)
        self._done_scale.step(dt)
        self._check_progress.step(dt)
        self._status_opacity.step(dt)

        for sp in self._btn_press.values():
            sp.step(dt)

        for mv in self._bar_in:
            mv.step(dt)

        # 3. Update waveform bars when live
        if self._wave_live or any(mv.value > 0.01 for mv in self._bar_in):
            syll = 0.55 + 0.45 * math.sin(t * 5.3) * math.sin(t * 1.7 + 1.0)
            pause = 0.25 if math.sin(t * 0.9) > 0.82 else 1.0
            mic_drive = _clamp(self._live_amp * 1.45, 0.16, 1.0)
            for i in range(BARS):
                n = 0.5 + 0.5 * math.sin(t * 9.0 + i * 1.9) * math.cos(t * 4.1 - i * 0.7)
                v = max(0.12, (0.35 * syll * pause + 0.65 * mic_drive) * (0.35 + 0.65 * n))
                self._bar_levels[i] += (v - self._bar_levels[i]) * 0.22

        # 4. Rotate 3-dot spinner (0.9s per 360 deg revolution)
        if self._dots_opacity.value > 0.01:
            self._spin_angle = (self._spin_angle + (360.0 / 0.9) * dt) % 360.0

        # 5. Shrink window bounds cleanly once settled in idle drop
        if (
            self.current_state == self.STATE_IDLE
            and self._win_pill_w != int(SIZE_IDLE[0])
            and self._w_spring.is_settled()
            and self._h_spring.is_settled()
        ):
            self._resize_window_preserving_center(int(SIZE_IDLE[0]), int(SIZE_IDLE[1]))

        self.update()

        # Pause 60fps loop when completely settled in idle (saves CPU)
        if self._can_pause_loop():
            self._anim_timer.stop()

    def _can_pause_loop(self) -> bool:
        if self.current_state != self.STATE_IDLE:
            return False
        if self._wave_live or self._y_breathe_t >= 0.0 or self._dots_opacity.value > 0.01:
            return False
        if not (self._w_spring.is_settled() and self._h_spring.is_settled()):
            return False
        if self._dark_tween.active or self._mic_opacity.active or not self._mic_scale.is_settled():
            return False
        if self._cancel_opacity.active or self._action_opacity.active or self._done_opacity.active:
            return False
        if any(sp.is_settled() is False for sp in self._btn_press.values()):
            return False
        return True

    # -------------------------------------------------------------------------
    # Mouse Drag, Interactive Button Clicks & Right-Click Context Menu
    # -------------------------------------------------------------------------
    def _hit_test_button(self, pos: QPointF) -> Optional[str]:
        if (
            self._uncertain_spans
            and self.current_state in (self.STATE_PASTED, self.STATE_COPIED, self.STATE_OFFLINE)
            and not self._rect_fix_chip.isEmpty()
            and self._rect_fix_chip.adjusted(-4, -4, 4, 4).contains(pos)
        ):
            return "fix_chip"
        if self._mic_opacity.value > 0.4 and self._rect_mic.contains(pos):
            return "mic"
        if self._cancel_opacity.value > 0.4 and self._rect_cancel.contains(pos):
            return "cancel"
        if self._action_opacity.value > 0.4 and self._rect_action.contains(pos):
            return "action"
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if not self._rect_pill.adjusted(-8, -8, 8, 8).contains(pos):
                event.ignore()
                return
            self._drag_start_pos = event.globalPosition().toPoint()
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._is_dragging = False
            btn = self._hit_test_button(pos)
            self._pressed_btn = btn
            if btn and btn in self._btn_press:
                self._btn_press[btn].set_target(0.92, stiffness=600.0, damping=30.0)
                self._start_anim_loop()
            event.accept()
            return

        if event.button() == Qt.MouseButton.RightButton:
            pos = event.position()
            if not self._rect_pill.adjusted(-10, -10, 10, 10).contains(pos):
                event.ignore()
                return
            self._is_dragging = False
            self._drag_start_pos = None
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_start_pos is not None:
            delta = (event.globalPosition().toPoint() - self._drag_start_pos).manhattanLength()
            if delta > 5:
                if not self._is_dragging:
                    self._is_dragging = True
                    if self._pressed_btn and self._pressed_btn in self._btn_press:
                        self._btn_press[self._pressed_btn].set_target(1.0, stiffness=500.0, damping=18.0)
                        self._pressed_btn = None
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                new_pos = event.globalPosition().toPoint() - self._drag_offset
                self.move(new_pos)
                event.accept()
                return
        else:
            btn = self._hit_test_button(event.position())
            if btn != self._hovered_btn:
                self._hovered_btn = btn
                self.setCursor(Qt.CursorShape.PointingHandCursor if btn else Qt.CursorShape.ArrowCursor)
                self.update()

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._is_dragging:
            self._is_dragging = False
            self.unsetCursor()
            if self.config:
                self.config.set("hud_custom_x", self.x())
                self.config.set("hud_custom_y", self.y())
                self.config.set("hud_position", "custom")
            logger.info(f"Liquid HUD positioned and saved to ({self.x()}, {self.y()})")
            self._drag_start_pos = None
            event.accept()
            return

        if event.button() == Qt.MouseButton.RightButton:
            self._drag_start_pos = None
            self._show_context_menu(event.globalPosition().toPoint())
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            released_btn = self._hit_test_button(event.position())
            pressed_btn = self._pressed_btn
            self._pressed_btn = None
            self._drag_start_pos = None
            if pressed_btn and pressed_btn in self._btn_press:
                self._btn_press[pressed_btn].set_target(1.0, stiffness=500.0, damping=18.0)
                self._start_anim_loop()

            if pressed_btn and released_btn == pressed_btn:
                self._dispatch_button_click(pressed_btn)
            event.accept()
            return

        self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if self._hovered_btn is not None:
            self._hovered_btn = None
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def set_uncertain_review(
        self,
        spans: List[str],
        full_text: str = "",
        suggestions: Optional[dict] = None,
    ):
        """Stores uncertain spans & phonetic suggestions for interactive 1-click HUD fixing."""
        self._uncertain_spans = [str(s).strip() for s in (spans or []) if str(s).strip()][:5]
        self._uncertain_full_text = str(full_text or "")
        self._uncertain_suggestions = dict(suggestions or {})

    def apply_uncertain_fix(self, old_span: str, replacement: str):
        """Applies a user-selected replacement for an uncertain span and notifies listeners."""
        old_s = str(old_span or "").strip()
        new_s = str(replacement or "").strip()
        if not old_s or not new_s:
            return
        if old_s in self._uncertain_spans:
            self._uncertain_spans = [s for s in self._uncertain_spans if s != old_s]
        self._rect_fix_chip = QRectF()
        self.uncertain_fix_applied.emit(old_s, new_s)

    def _show_uncertain_fix_menu(self):
        """Displays a quick fix menu for the active uncertain span with phonetic suggestions."""
        if not self._uncertain_spans:
            return
        self.hide_timer.stop()
        target_span = self._uncertain_spans[0]
        cands = list(self._uncertain_suggestions.get(target_span) or [])

        menu = QMenu(self)
        title_act = menu.addAction(f"Fix '{target_span}':")
        title_act.setEnabled(False)
        menu.addSeparator()

        for cand in cands:
            act = menu.addAction(f"Replace with '{cand}'")
            act.triggered.connect(lambda _chk=False, s=target_span, c=cand: self.apply_uncertain_fix(s, c))

        custom_act = menu.addAction("Custom replacement...")

        def _prompt_custom():
            from PyQt6.QtWidgets import QInputDialog
            val, ok = QInputDialog.getText(
                self,
                "Correct Uncertain Word",
                f"Replace '{target_span}' with (teaches AutoLearner):",
                text=cands[0] if cands else target_span,
            )
            if ok and val and val.strip():
                self.apply_uncertain_fix(target_span, val.strip())

        custom_act.triggered.connect(_prompt_custom)
        dismiss_act = menu.addAction("Dismiss")
        dismiss_act.triggered.connect(lambda _chk=False: self.set_uncertain_review([], ""))

        popup_pt = self.mapToGlobal(QPoint(int(self._rect_pill.left()), int(self._rect_pill.top() - 8)))
        menu.exec(popup_pt)

    def _dispatch_button_click(self, btn: str):
        if btn == "fix_chip":
            self._show_uncertain_fix_menu()
            return
        if btn == "mic":
            self.mic_clicked.emit()
        elif btn == "cancel":
            self.cancel_clicked.emit()
        elif btn == "action":
            if self.current_state == self.STATE_LISTENING:
                self.send_clicked.emit()
            elif self.current_state in (self.STATE_PROCESSING, self.STATE_PROMPT):
                self.cancel_clicked.emit()

    def contextMenuEvent(self, event):
        # Primary trigger is mouseReleaseEvent(RightButton); fallback here if Qt
        # dispatches contextMenuEvent directly without mouseReleaseEvent.
        if time.monotonic() - getattr(self, "_last_context_menu_ts", 0.0) > 0.18:
            self._show_context_menu(event.globalPos())
        event.accept()

    def _show_context_menu(self, global_pos: QPoint):
        """Show the luxurious glassmorphic HUD Command Popover."""
        self._last_context_menu_ts = time.monotonic()
        if getattr(self, "_command_popover", None) is not None:
            try:
                self._command_popover.close()
                self._command_popover.deleteLater()
            except Exception:
                pass
            self._command_popover = None

        popover = _HUDCommandPopover(self)
        self._command_popover = popover
        popover.popup_at(global_pos)


    # Liquid Glass Paint Engine (Ported from LiquidVoice WebGL Shader)
    # -------------------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Compute liquid jelly geometry from spring velocities:
        # w = W * (1 + squash * 0.25), h = Hh * (1 - squash)
        k = GLASS_PRESET["springSizeFactor"] / 10.0
        squash = _clamp((self._w_spring.velocity / 5200.0) * k, -0.14, 0.14)
        w = max(12.0, self._w_spring.value * (1.0 + squash * 0.25))
        h = max(12.0, self._h_spring.value * (1.0 - squash))

        cx = self.width() / 2.0
        cy = self.height() / 2.0 + self._y_offset
        rect = QRectF(cx - w / 2.0, cy - h / 2.0, w, h)
        self._rect_pill = rect
        radius = min(w, h) / 2.0

        dark = self._dark_tween.value
        t_now = time.perf_counter() - self._t0

        # 1. Soft Drop Shadow (preset y is up, so screen offset flips to +y)
        shadow_expand = GLASS_PRESET["shadowExpand"] * SCALE_S
        shadow_dx = GLASS_PRESET["shadowPosition"][0] * SCALE_S
        shadow_dy = -GLASS_PRESET["shadowPosition"][1] * SCALE_S
        shadow_strength = (GLASS_PRESET["shadowFactor"] * 0.01) * _lerp(1.0, 2.2, dark)

        shadow_layers = 6
        for idx in range(shadow_layers, 0, -1):
            frac = idx / float(shadow_layers)
            exp = shadow_expand * frac
            s_rect = rect.adjusted(-exp, -exp, exp, exp).translated(shadow_dx, shadow_dy)
            s_rad = radius + exp
            alpha = int(round(255 * shadow_strength * (1.0 - frac * 0.72) * 0.28))
            if alpha > 0:
                sp_path = QPainterPath()
                sp_path.addRoundedRect(s_rect, s_rad, s_rad)
                painter.fillPath(sp_path, QColor(2, 6, 23, _clamp(alpha, 0, 120)))

        # 2. Pill Clipping Path
        pill_path = QPainterPath()
        pill_path.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(pill_path)

        # 3. Frosted Liquid Glass Body (Day sky crystal vs Night sky obsidian glass)
        body_top = _mix_color(QColor(218, 238, 255, 205), QColor(34, 54, 96, 188), dark)
        body_mid = _mix_color(QColor(184, 220, 252, 190), QColor(20, 34, 66, 198), dark)
        body_bot = _mix_color(QColor(156, 204, 248, 200), QColor(12, 22, 46, 210), dark)
        body_grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        body_grad.setColorAt(0.0, body_top)
        body_grad.setColorAt(0.5, body_mid)
        body_grad.setColorAt(1.0, body_bot)
        painter.fillPath(pill_path, QBrush(body_grad))

        # Subtle moving caustic glow inside the liquid glass
        caustic_x = cx + math.sin(t_now * 0.9) * (w * 0.22)
        caustic_y = cy + math.cos(t_now * 0.7) * (h * 0.16)
        caustic = QRadialGradient(QPointF(caustic_x, caustic_y), max(w, h) * 0.65)
        caustic.setColorAt(0.0, _mix_color(QColor(255, 255, 255, 65), QColor(56, 189, 248, 52), dark))
        caustic.setColorAt(0.6, _mix_color(QColor(140, 220, 255, 25), QColor(99, 102, 241, 22), dark))
        caustic.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(pill_path, QBrush(caustic))

        # 4. Circular Bevel & Chromatic Dispersion Fringe (top-left cyan / bottom-right violet)
        bevel_grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        bevel_grad.setColorAt(0.0, _mix_color(QColor(135, 235, 255, 95), QColor(56, 189, 248, 70), dark))
        bevel_grad.setColorAt(0.35, QColor(255, 255, 255, 0))
        bevel_grad.setColorAt(0.65, QColor(255, 255, 255, 0))
        bevel_grad.setColorAt(1.0, _mix_color(QColor(190, 175, 255, 85), QColor(168, 85, 247, 68), dark))
        bevel_pen = QPen(QBrush(bevel_grad), max(3.0, GLASS_PRESET["refThickness"] * SCALE_S * 0.36))
        painter.setPen(bevel_pen)
        painter.drawRoundedRect(rect.adjusted(1.5, 1.5, -1.5, -1.5), max(1.0, radius - 1.5), max(1.0, radius - 1.5))

        # 5. Fresnel Edge Luminance
        fresnel_alpha = int(round(GLASS_PRESET["refFresnelFactor"] * 1.4 * _lerp(0.85, 0.60, dark)))
        fresnel_pen = QPen(QColor(224, 242, 254, _clamp(fresnel_alpha, 0, 90)), 3.2)
        painter.setPen(fresnel_pen)
        painter.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), max(1.0, radius - 1.0), max(1.0, radius - 1.0))

        # 6. Two-Sided Directional Glare (-45 deg primary + 80% opposite rim)
        glare_a = math.radians(GLASS_PRESET["glareAngle"])
        lx, ly = math.cos(glare_a), math.sin(glare_a)
        glare_grad = QLinearGradient(
            cx - lx * w * 0.5, cy - ly * h * 0.5,
            cx + lx * w * 0.5, cy + ly * h * 0.5,
        )
        g_main = int(round(255 * (GLASS_PRESET["glareFactor"] * 0.01) * _lerp(0.55, 0.45, dark)))
        g_opp = int(round(g_main * (GLASS_PRESET["glareOppositeFactor"] * 0.01)))
        glare_grad.setColorAt(0.0, QColor(255, 255, 255, _clamp(g_opp, 0, 180)))
        glare_grad.setColorAt(0.24, QColor(255, 255, 255, 0))
        glare_grad.setColorAt(0.74, QColor(255, 255, 255, 0))
        glare_grad.setColorAt(1.0, QColor(255, 255, 255, _clamp(g_main, 0, 210)))
        painter.setPen(QPen(QBrush(glare_grad), 2.4))
        painter.drawRoundedRect(rect.adjusted(1.2, 1.2, -1.2, -1.2), max(1.0, radius - 1.2), max(1.0, radius - 1.2))

        # 7. Subtle state border accent if non-idle
        if self.current_state != self.STATE_IDLE:
            state_c = self._state_accent_color()
            if state_c.alpha() > 0:
                painter.setPen(QPen(state_c, 1.5))
                painter.drawRoundedRect(rect.adjusted(0.8, 0.8, -0.8, -0.8), max(1.0, radius - 0.8), max(1.0, radius - 0.8))

        # 8. Draw Interactive Controls & Animations inside the same clipped pill coordinate space
        ink = _mix_color(QColor(15, 23, 42, 235), QColor(248, 250, 252, 240), dark)
        self._paint_controls(painter, rect, cx, cy, ink, dark)

        painter.restore()

        # 9. Outer 1px Specular Hairline + Top-Arc Luxury Rim Sheen
        hairline_alpha = int(round(255 * _lerp(0.36, 0.26, dark)))
        painter.setPen(QPen(QColor(255, 255, 255, hairline_alpha), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(1.0, radius - 0.5), max(1.0, radius - 0.5))

        # 10. Vision-Guided Voice state is shown in the right-click menu;
        # avoid drawing an overlapping corner badge on top of the HUD mic/action buttons.

    def _state_accent_color(self) -> QColor:
        if self.current_state == self.STATE_LISTENING:
            return QColor(129, 140, 248, 120)
        if self.current_state == self.STATE_PROCESSING:
            return QColor(192, 132, 252, 135)
        if self.current_state == self.STATE_PROMPT:
            return QColor(245, 158, 11, 145)
        if self.current_state in (self.STATE_PASTED, self.STATE_READY):
            return QColor(16, 185, 129, 150)
        if self.current_state in (self.STATE_COPIED, self.STATE_OFFLINE):
            return QColor(56, 189, 248, 150)
        if self.current_state in (self.STATE_ERROR, self.STATE_CANCELLED):
            return QColor(239, 68, 68, 160)
        return QColor(0, 0, 0, 0)

    def _paint_controls(self, painter: QPainter, rect: QRectF, cx: float, cy: float, ink: QColor, dark: float):
        # A. Mic Button (Idle Drop)
        if self._mic_opacity.value > 0.01:
            op = _clamp(self._mic_opacity.value, 0.0, 1.0)
            sc = self._mic_scale.value * self._btn_press["mic"].value
            self._rect_mic = QRectF(cx - 14.0, cy - 14.0, 28.0, 28.0)
            self._paint_button_hover(painter, self._rect_mic, "mic", op, dark)
            painter.save()
            painter.translate(cx, cy)
            painter.scale(sc, sc)
            c = QColor(ink.red(), ink.green(), ink.blue(), int(ink.alpha() * op))
            self._draw_mic_svg(painter, c)
            painter.restore()
        else:
            self._rect_mic = QRectF()

        # B. Cancel Button (Left side in recording/processing)
        if self._cancel_opacity.value > 0.01:
            op = _clamp(self._cancel_opacity.value, 0.0, 1.0)
            sc = self._cancel_scale.value * self._btn_press["cancel"].value
            bx = rect.left() + 6.0 + 14.0 + self._cancel_x.value
            self._rect_cancel = QRectF(bx - 14.0, cy - 14.0, 28.0, 28.0)
            self._paint_button_hover(painter, self._rect_cancel, "cancel", op, dark)
            painter.save()
            painter.translate(bx, cy)
            painter.scale(sc, sc)
            c = QColor(ink.red(), ink.green(), ink.blue(), int(ink.alpha() * op))
            self._draw_cancel_svg(painter, c)
            painter.restore()
        else:
            self._rect_cancel = QRectF()

        # C. Action Button (Right side: Send ↑ or Stop ■)
        if self._action_opacity.value > 0.01:
            op = _clamp(self._action_opacity.value, 0.0, 1.0)
            sc = self._action_scale.value * self._btn_press["action"].value
            bx = rect.right() - 6.0 - 14.0 + self._action_x.value
            self._rect_action = QRectF(bx - 14.0, cy - 14.0, 28.0, 28.0)
            self._paint_button_hover(painter, self._rect_action, "action", op, dark)

            if self._send_ico_opacity.value > 0.01:
                painter.save()
                painter.translate(bx, cy)
                painter.rotate(self._send_ico_rotate.value)
                painter.scale(sc, sc)
                c = QColor(ink.red(), ink.green(), ink.blue(), int(ink.alpha() * op * _clamp(self._send_ico_opacity.value, 0.0, 1.0)))
                self._draw_send_svg(painter, c)
                painter.restore()

            if self._stop_ico_opacity.value > 0.01:
                painter.save()
                painter.translate(bx, cy)
                ssc = sc * self._stop_ico_scale.value
                painter.scale(ssc, ssc)
                c = QColor(ink.red(), ink.green(), ink.blue(), int(ink.alpha() * op * _clamp(self._stop_ico_opacity.value, 0.0, 1.0)))
                self._draw_stop_svg(painter, c)
                painter.restore()
        else:
            self._rect_action = QRectF()

        # D. 15-Bar Speech-Shaped Waveform
        bar_w = 1.8
        bar_gap = 2.4
        total_wave_w = BARS * bar_w + (BARS - 1) * bar_gap
        wave_start_x = cx - total_wave_w / 2.0
        has_bars = any(mv.value > 0.01 for mv in self._bar_in)
        if has_bars:
            painter.setPen(Qt.PenStyle.NoPen)
            for i in range(BARS):
                k = _clamp(self._bar_in[i].value, 0.0, 1.2)
                if k <= 0.01:
                    continue
                bar_op = _clamp(k * 1.4, 0.0, 1.0)
                bh = 2.5 + ENVELOPE[i] * self._bar_levels[i] * 14.0 * k
                bx = wave_start_x + i * (bar_w + bar_gap)
                by = cy - bh / 2.0
                c = QColor(ink.red(), ink.green(), ink.blue(), int(ink.alpha() * bar_op))
                painter.setBrush(c)
                painter.drawRoundedRect(QRectF(bx, by, bar_w, bh), bar_w / 2.0, bar_w / 2.0)

        # E-H. Center Icon & Optional Status Message (inline horizontal layout for 40px pill)
        has_msg = bool(self.current_message) and self._status_opacity.value > 0.05
        btns_visible = (self._cancel_opacity.value > 0.25 or self._action_opacity.value > 0.25)
        margin_x = 38.0 if btns_visible else 16.0
        avail_w = max(40.0, rect.width() - margin_x * 2.0)

        font = QFont("Century", 9, QFont.Weight.DemiBold)
        fm = QFontMetrics(font)
        elided_msg = fm.elidedText(self.current_message, Qt.TextElideMode.ElideRight, int(max(20.0, avail_w - 20.0))) if has_msg else ""
        msg_w = fm.horizontalAdvance(elided_msg) if has_msg else 0.0
        if has_msg:
            total_content_w = 18.0 + msg_w
            content_left = _clamp(cx - total_content_w / 2.0, rect.left() + margin_x, rect.right() - margin_x - total_content_w)
            icon_x = content_left + 6.0
        else:
            icon_x = cx
        icon_y = cy

        # E. 3-Dot Rotating Arc Spinner (Processing / Prompt)
        if self._dots_opacity.value > 0.01:
            op = _clamp(self._dots_opacity.value, 0.0, 1.0)
            sc = self._dots_scale.value
            painter.save()
            painter.translate(icon_x, icon_y)
            painter.scale(sc, sc)
            painter.rotate(self._spin_angle)
            painter.setPen(Qt.PenStyle.NoPen)
            c = QColor(ink.red(), ink.green(), ink.blue(), int(ink.alpha() * op))
            painter.setBrush(c)
            for dot_s, dx, dy in DOTS:
                # DOTS coordinates are centered at (12, 12)
                painter.drawEllipse(QPointF(dx - 12.0, dy - 12.0), dot_s / 2.0, dot_s / 2.0)
            painter.restore()

        # F. Self-Drawing Checkmark Tick (Done: Pasted / Copied / Ready)
        if self._done_opacity.value > 0.01:
            op = _clamp(self._done_opacity.value, 0.0, 1.0)
            sc = self._done_scale.value
            prog = _clamp(self._check_progress.value, 0.0, 1.0)
            painter.save()
            painter.translate(icon_x, icon_y)
            painter.scale(sc, sc)
            accent = _mix_color(QColor(5, 150, 105), QColor(52, 211, 153), dark)
            c = QColor(accent.red(), accent.green(), accent.blue(), int(255 * op))
            self._draw_animated_check_svg(painter, c, prog)
            painter.restore()

        # G. Error / Cancelled / Offline Badge Icon (when neither dots nor done is active)
        if self.current_state in (self.STATE_ERROR, self.STATE_CANCELLED, self.STATE_OFFLINE) and self._status_opacity.value > 0.01:
            op = _clamp(self._status_opacity.value, 0.0, 1.0)
            painter.save()
            painter.translate(icon_x, icon_y)
            if self.current_state == self.STATE_OFFLINE:
                c = QColor(56, 189, 248, int(245 * op))
                self._draw_mic_svg(painter, c)
            else:
                c = QColor(248, 113, 113, int(245 * op))
                self._draw_cancel_svg(painter, c)
            painter.restore()

        # H. Brief Status Message Caption (inline beside the 12px icon)
        if has_msg:
            op = _clamp(self._status_opacity.value, 0.0, 1.0)
            painter.setFont(font)
            text_c = _mix_color(QColor(15, 23, 42), QColor(241, 245, 249), dark)
            text_c.setAlpha(int(235 * op))
            painter.setPen(text_c)
            text_rect = QRectF(icon_x + 12.0, cy - 11.0, max(20.0, msg_w + 4.0), 22.0)
            if self._uncertain_spans and self.current_state in (self.STATE_PASTED, self.STATE_COPIED, self.STATE_OFFLINE):
                self._rect_fix_chip = text_rect
                chip_bg = QColor(245, 158, 11, int(48 * op)) if self._hovered_btn == "fix_chip" else QColor(245, 158, 11, int(28 * op))
                painter.save()
                painter.setBrush(QBrush(chip_bg))
                painter.setPen(QPen(QColor(245, 158, 11, int(130 * op)), 0.9))
                painter.drawRoundedRect(text_rect.adjusted(-3, 0, 3, 0), 6.0, 6.0)
                painter.restore()
            else:
                self._rect_fix_chip = QRectF()
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_msg)
        elif self._uncertain_spans and self.current_state in (self.STATE_PASTED, self.STATE_COPIED, self.STATE_OFFLINE):
            self._rect_fix_chip = rect
        else:
            self._rect_fix_chip = QRectF()

    def _paint_button_hover(self, painter: QPainter, btn_rect: QRectF, name: str, op: float, dark: float):
        if self._hovered_btn != name and self._pressed_btn != name:
            return
        alpha = int((42 if self._pressed_btn == name else 24) * op)
        fill = QColor(255, 255, 255, alpha) if dark >= 0.5 else QColor(15, 23, 42, alpha)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(btn_rect)

    # -------------------------------------------------------------------------
    # Exact SVG Vector Icons (24x24 viewBox scaled to ~12px, centered at origin)
    # -------------------------------------------------------------------------
    def _draw_mic_svg(self, painter: QPainter, color: QColor):
        # 12x12 scaled from 24x24 viewBox
        s = 12.0 / 24.0
        painter.save()
        painter.scale(s, s)
        painter.translate(-12.0, -12.0)
        pen = QPen(color, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Capsule: <rect x="9" y="2.5" width="6" height="12" rx="3" />
        painter.drawRoundedRect(QRectF(9.0, 2.5, 6.0, 12.0), 3.0, 3.0)
        # Cradle arc + stem: <path d="M5 11a7 7 0 0 0 14 0M12 18v3.5" />
        painter.drawArc(QRectF(5.0, 4.0, 14.0, 14.0), 180 * 16, 180 * 16)
        painter.drawLine(QPointF(12.0, 18.0), QPointF(12.0, 21.5))
        painter.restore()

    def _draw_cancel_svg(self, painter: QPainter, color: QColor):
        # 12x12 scaled from 24x24 viewBox: M6 6l12 12M18 6L6 18
        s = 12.0 / 24.0
        painter.save()
        painter.scale(s, s)
        painter.translate(-12.0, -12.0)
        pen = QPen(color, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(6.0, 6.0), QPointF(18.0, 18.0))
        painter.drawLine(QPointF(18.0, 6.0), QPointF(6.0, 18.0))
        painter.restore()

    def _draw_send_svg(self, painter: QPainter, color: QColor):
        # 12x12 scaled from 24x24 viewBox: M12 19V5M6 11l6-6 6 6
        s = 12.0 / 24.0
        painter.save()
        painter.scale(s, s)
        painter.translate(-12.0, -12.0)
        pen = QPen(color, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(QPointF(12.0, 19.0), QPointF(12.0, 5.0))
        path = QPainterPath()
        path.moveTo(6.0, 11.0)
        path.lineTo(12.0, 5.0)
        path.lineTo(18.0, 11.0)
        painter.drawPath(path)
        painter.restore()

    def _draw_stop_svg(self, painter: QPainter, color: QColor):
        # 11x11 scaled from 24x24 viewBox: <rect x="5.5" y="5.5" width="13" height="13" rx="2.5" />
        s = 11.0 / 24.0
        painter.save()
        painter.scale(s, s)
        painter.translate(-12.0, -12.0)
        pen = QPen(color, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(5.5, 5.5, 13.0, 13.0), 2.5, 2.5)
        painter.restore()

    def _draw_animated_check_svg(self, painter: QPainter, color: QColor, progress: float):
        # 12x12 scaled from 24x24 viewBox: M5 12.5l4.5 4.5L19 7.5
        if progress <= 0.001:
            return
        s = 12.0 / 24.0
        painter.save()
        painter.scale(s, s)
        painter.translate(-12.0, -12.0)
        pen = QPen(color, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Segment 1: (5, 12.5) -> (9.5, 17.0), length ~ 6.364
        # Segment 2: (9.5, 17.0) -> (19.0, 7.5), length ~ 13.435
        len1 = math.hypot(4.5, 4.5)
        len2 = math.hypot(9.5, -9.5)
        total = len1 + len2
        drawn = progress * total

        path = QPainterPath()
        path.moveTo(5.0, 12.5)
        if drawn <= len1:
            t1 = drawn / len1
            path.lineTo(5.0 + 4.5 * t1, 12.5 + 4.5 * t1)
        else:
            path.lineTo(9.5, 17.0)
            t2 = min(1.0, (drawn - len1) / len2)
            path.lineTo(9.5 + 9.5 * t2, 17.0 - 9.5 * t2)

        painter.drawPath(path)
        painter.restore()


class _HUDCommandPopover(QWidget):
    """
    Luxurious glassmorphic command popover for the Liquid Voice Floating HUD.
    Uses a standalone frameless Tool window + QApplication outside-click filter
    so right-clicking a WindowDoesNotAcceptFocus HUD works 100% reliably on Windows.
    """

    POPUP_W = 332
    SHADOW_PAD = 16
    CORNER_R = 18.0

    def __init__(self, hud: "FloatingHUD"):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.hud = hud
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self._hover_id: Optional[str] = None
        self._pressed_id: Optional[str] = None
        self._hit_rects: List[Tuple[str, QRectF]] = []
        self._app_filter_installed = False
        self._opened_at: float = 0.0

        self._header_h = 48
        self._quick_h = 42
        self._row_h = 52
        self._footer_h = 22
        self._pad_x = 16
        self._gap_y = 7
        content_h = (
            14
            + self._header_h
            + 10
            + self._quick_h
            + 12
            + (4 * self._row_h)
            + (3 * self._gap_y)
            + 10
            + self._footer_h
            + 10
        )
        self.resize(self.POPUP_W + 2 * self.SHADOW_PAD, content_h + 2 * self.SHADOW_PAD)

    def _install_outside_filter(self):
        app = QApplication.instance()
        if app and not self._app_filter_installed:
            app.installEventFilter(self)
            self._app_filter_installed = True

    def _remove_outside_filter(self):
        app = QApplication.instance()
        if app and self._app_filter_installed:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
            self._app_filter_installed = False

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if event.type() == QEvent.Type.MouseButtonPress and self.isVisible():
            try:
                gpos = event.globalPosition().toPoint()
                if not self.geometry().contains(gpos):
                    self.close()
            except Exception:
                pass
        elif event.type() == QEvent.Type.ApplicationDeactivate and self.isVisible():
            # Grace period prevents immediate self-dismissal when Windows delays foreground activation
            if time.monotonic() - self._opened_at > 0.35:
                self.close()
        return super().eventFilter(obj, event)

    def closeEvent(self, event):
        self._remove_outside_filter()
        if getattr(self.hud, "_command_popover", None) is self:
            self.hud._command_popover = None
        super().closeEvent(event)

    def _is_dark(self) -> bool:
        return self.hud._dark_tween._target >= 0.5

    def _get_states(self) -> dict:
        cfg = self.hud.config
        is_whisper = bool(
            cfg.get("whisper_mode", False) or cfg.get("whisper_mode_enabled", False)
        ) if cfg else False
        is_vision = bool(cfg.get("vision_guided_enabled", False)) if cfg else False
        is_auto_hide = self.hud._is_auto_hide_enabled()
        is_dark = self._is_dark()
        return {
            "whisper": is_whisper,
            "vision": is_vision,
            "autohide": is_auto_hide,
            "dark": is_dark,
        }

    def popup_at(self, global_pos: QPoint):
        """Position cleanly near global_pos, clamped to the active screen's work area."""
        screen = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRectF(0, 0, 1920, 1080).toRect()

        w, h = self.width(), self.height()
        # Prefer opening above the HUD if near bottom of screen, otherwise below
        x = global_pos.x() - w // 2
        if global_pos.y() - h + self.SHADOW_PAD >= avail.top():
            y = global_pos.y() - h + self.SHADOW_PAD - 6
        else:
            y = global_pos.y() - self.SHADOW_PAD + 8

        x = max(avail.left() + 6, min(x, avail.right() - w - 6))
        y = max(avail.top() + 6, min(y, avail.bottom() - h - 6))
        self.move(x, y)
        self._opened_at = time.monotonic()
        self._install_outside_filter()
        self.show()
        self.raise_()
        self.activateWindow()
        try:
            import ctypes
            ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
        except Exception:
            pass

    def _hit_test(self, pos: QPointF) -> Optional[str]:
        for item_id, rect in self._hit_rects:
            if rect.contains(pos):
                return item_id
        return None

    def mouseMoveEvent(self, event):
        hid = self._hit_test(event.position())
        if hid != self._hover_id:
            self._hover_id = hid
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if hid else Qt.CursorShape.ArrowCursor
            )
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover_id is not None:
            self._hover_id = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_id = self._hit_test(event.position())
            if self._pressed_id:
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            released_id = self._hit_test(event.position())
            target = self._pressed_id
            self._pressed_id = None
            self.update()
            if target and target == released_id:
                self._activate(target)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def _activate(self, item_id: str):
        cfg = self.hud.config
        st = self._get_states()

        if item_id == "move":
            self.close()
            self.hud.setCursor(Qt.CursorShape.SizeAllCursor)
            self.hud.show_state(self.hud.STATE_PROCESSING, "Drag to Place...")
        elif item_id == "reset":
            self.close()
            if cfg:
                cfg.set("hud_custom_x", None)
                cfg.set("hud_custom_y", None)
                cfg.set("hud_position", "bottom_center")
            self.hud.reposition(force_default=True)
            logger.info("Liquid HUD position reset to default bottom-center.")
        elif item_id == "whisper" and cfg:
            new_val = not st["whisper"]
            cfg.set("whisper_mode", new_val)
            cfg.set("whisper_mode_enabled", new_val)
            if self.hud.audio_recorder:
                self.hud.audio_recorder.whisper_mode = new_val
                if getattr(self.hud.audio_recorder, "_noise_suppressor", None) is not None:
                    self.hud.audio_recorder._noise_suppressor.whisper_mode = new_val
            self.hud.show_state(
                self.hud.STATE_READY, "Whisper Mode ON" if new_val else "Whisper Mode OFF"
            )
            self.update()
        elif item_id == "vision" and cfg:
            new_val = not st["vision"]
            cfg.set("vision_guided_enabled", new_val)
            try:
                from app.intelligence.vision_engine import VisionEngine
                VisionEngine.set_enabled(new_val)
                VisionEngine.set_vision_mode(new_val)
            except Exception:
                pass
            self.hud.show_state(
                self.hud.STATE_READY, "Vision Voice ON" if new_val else "Vision Voice OFF"
            )
            self.hud.update()
            self.update()
        elif item_id == "settings":
            self.close()
            if getattr(self.hud, "main_app", None) and hasattr(self.hud.main_app, "open_settings"):
                self.hud.main_app.open_settings()
        elif item_id == "autohide" and cfg:
            new_val = not st["autohide"]
            cfg.set("hud_auto_hide_idle", new_val)
            if new_val and self.hud.current_state == self.hud.STATE_IDLE:
                self.hud.hide()
            elif not new_val:
                self.hud.show()
                self.hud._start_anim_loop()
            self.update()
        elif item_id == "theme":
            new_theme = "light" if st["dark"] else "dark"
            if cfg:
                cfg.set("theme_mode", new_theme)
            self.hud.set_theme(new_theme)
            self.update()

    # ------------------------------------------------------------------
    # Custom Vector Iconography & Switch Painters
    # ------------------------------------------------------------------
    @staticmethod
    def _draw_pill_switch(painter: QPainter, rect: QRectF, active: bool, accent: QColor, is_dark: bool):
        r = rect.height() / 2.0
        if active:
            track_col = QColor(accent.red(), accent.green(), accent.blue(), 220)
            border_col = QColor(255, 255, 255, 65)
        else:
            track_col = QColor(51, 65, 85, 180) if is_dark else QColor(203, 213, 225, 220)
            border_col = QColor(255, 255, 255, 28) if is_dark else QColor(15, 23, 42, 24)

        painter.setBrush(QBrush(track_col))
        painter.setPen(QPen(border_col, 1.0))
        painter.drawRoundedRect(rect, r, r)

        knob_d = rect.height() - 4.0
        knob_x = (rect.right() - knob_d - 2.0) if active else (rect.left() + 2.0)
        knob_rect = QRectF(knob_x, rect.top() + 2.0, knob_d, knob_d)
        painter.setBrush(QBrush(QColor(255, 255, 255)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(knob_rect)

    @staticmethod
    def _draw_vector_icon(painter: QPainter, kind: str, center: QPointF, color: QColor):
        painter.save()
        pen = QPen(color, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cx, cy = center.x(), center.y()

        if kind == "move":
            # 4-way crosshair arrows
            painter.drawLine(QPointF(cx - 5.5, cy), QPointF(cx + 5.5, cy))
            painter.drawLine(QPointF(cx, cy - 5.5), QPointF(cx, cy + 5.5))
            for dx, dy in [(-5.5, 0), (5.5, 0)]:
                s = 1 if dx < 0 else -1
                painter.drawLine(QPointF(cx + dx, cy), QPointF(cx + dx + 2.2 * s, cy - 2.0))
                painter.drawLine(QPointF(cx + dx, cy), QPointF(cx + dx + 2.2 * s, cy + 2.0))
            for dx, dy in [(0, -5.5), (0, 5.5)]:
                s = 1 if dy < 0 else -1
                painter.drawLine(QPointF(cx, cy + dy), QPointF(cx - 2.0, cy + dy + 2.2 * s))
                painter.drawLine(QPointF(cx, cy + dy), QPointF(cx + 2.0, cy + dy + 2.2 * s))
        elif kind == "reset":
            # Target / dock-to-bottom-center icon
            painter.drawRoundedRect(QRectF(cx - 6.0, cy - 5.0, 12.0, 10.0), 2.5, 2.5)
            painter.setBrush(QBrush(color))
            painter.drawRoundedRect(QRectF(cx - 3.2, cy + 1.5, 6.4, 1.8), 0.9, 0.9)
        elif kind == "whisper":
            # Acoustic wave bars
            heights = [3.2, 6.2, 4.4, 5.4]
            xs = [-4.5, -1.5, 1.5, 4.5]
            for x_off, h in zip(xs, heights):
                painter.drawLine(QPointF(cx + x_off, cy - h), QPointF(cx + x_off, cy + h))
        elif kind == "vision":
            # Precision optical aperture / eye
            path = QPainterPath()
            path.moveTo(cx - 7.0, cy)
            path.quadTo(cx, cy - 5.8, cx + 7.0, cy)
            path.quadTo(cx, cy + 5.8, cx - 7.0, cy)
            painter.drawPath(path)
            painter.drawEllipse(QPointF(cx, cy), 2.4, 2.4)
        elif kind == "autohide":
            # Glass droplet
            path = QPainterPath()
            path.moveTo(cx, cy - 6.0)
            path.cubicTo(cx + 5.0, cy - 0.5, cx + 5.0, cy + 5.5, cx, cy + 5.5)
            path.cubicTo(cx - 5.0, cy + 5.5, cx - 5.0, cy - 0.5, cx, cy - 6.0)
            painter.drawPath(path)
        elif kind == "theme":
            # Crescent / sun ring
            painter.drawEllipse(QPointF(cx, cy), 4.2, 4.2)
            for ang in range(0, 360, 45):
                rad = math.radians(ang)
                painter.drawLine(
                    QPointF(cx + 5.8 * math.cos(rad), cy + 5.8 * math.sin(rad)),
                    QPointF(cx + 6.9 * math.cos(rad), cy + 6.9 * math.sin(rad)),
                )

        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        self._hit_rects.clear()
        st = self._get_states()
        is_dark = st["dark"]

        panel = QRectF(
            self.SHADOW_PAD,
            self.SHADOW_PAD,
            self.width() - 2 * self.SHADOW_PAD,
            self.height() - 2 * self.SHADOW_PAD,
        )

        # 1. Soft multi-layered drop shadow
        for i in range(4):
            expand = (4 - i) * 2.5
            alpha = 18 + i * 10 if is_dark else 8 + i * 5
            s_rect = panel.adjusted(-expand, -expand + 3.0, expand, expand + 3.0)
            painter.setBrush(QBrush(QColor(2, 6, 23, alpha)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(s_rect, self.CORNER_R + expand * 0.4, self.CORNER_R + expand * 0.4)

        # 2. Frosted Glass Body + Multi-Stop Luxury Gradient & Top Specular Sheen
        body_grad = QLinearGradient(panel.topLeft(), panel.bottomRight())
        if is_dark:
            body_grad.setColorAt(0.0, QColor(17, 24, 39, 250))
            body_grad.setColorAt(0.5, QColor(12, 18, 34, 250))
            body_grad.setColorAt(1.0, QColor(7, 11, 22, 252))
        else:
            body_grad.setColorAt(0.0, QColor(255, 255, 255, 252))
            body_grad.setColorAt(0.55, QColor(248, 250, 252, 250))
            body_grad.setColorAt(1.0, QColor(238, 242, 248, 248))

        painter.setBrush(QBrush(body_grad))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(panel, self.CORNER_R, self.CORNER_R)

        # Top-edge luminous specular sheen
        sheen_grad = QLinearGradient(panel.left() + 24, panel.top(), panel.right() - 24, panel.top())
        sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        sheen_grad.setColorAt(0.5, QColor(255, 255, 255, 115 if is_dark else 235))
        sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(QPen(QBrush(sheen_grad), 1.2))
        painter.drawLine(
            QPointF(panel.left() + self.CORNER_R, panel.top() + 1.0),
            QPointF(panel.right() - self.CORNER_R, panel.top() + 1.0),
        )

        # Ambient top-left glow
        glow = QRadialGradient(QPointF(panel.left() + 60, panel.top() + 20), 170.0)
        glow.setColorAt(0.0, QColor(99, 102, 241, 34 if is_dark else 20))
        glow.setColorAt(1.0, QColor(99, 102, 241, 0))
        painter.setBrush(QBrush(glow))
        painter.drawRoundedRect(panel, self.CORNER_R, self.CORNER_R)

        # Specular hairline border
        rim_grad = QLinearGradient(panel.topLeft(), panel.bottomRight())
        if is_dark:
            rim_grad.setColorAt(0.0, QColor(255, 255, 255, 72))
            rim_grad.setColorAt(0.5, QColor(148, 163, 184, 34))
            rim_grad.setColorAt(1.0, QColor(99, 102, 241, 68))
        else:
            rim_grad.setColorAt(0.0, QColor(255, 255, 255, 220))
            rim_grad.setColorAt(1.0, QColor(148, 163, 184, 110))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(rim_grad), 1.15))
        painter.drawRoundedRect(panel, self.CORNER_R, self.CORNER_R)

        text_primary = QColor(248, 250, 252) if is_dark else QColor(15, 23, 42)
        text_muted = QColor(148, 163, 184) if is_dark else QColor(100, 116, 139)
        divider_col = QColor(255, 255, 255, 20) if is_dark else QColor(15, 23, 42, 18)

        x0 = panel.left() + self._pad_x
        cw = panel.width() - 2 * self._pad_x
        y = panel.top() + 12

        # 3. Branded Header Bar
        header_rect = QRectF(x0, y, cw, self._header_h)
        dot_color = QColor(16, 185, 129) if st["vision"] or st["whisper"] else QColor(99, 102, 241)
        painter.setBrush(QBrush(QColor(dot_color.red(), dot_color.green(), dot_color.blue(), 60)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(x0 + 8, y + 14), 6.5, 6.5)
        painter.setBrush(QBrush(dot_color))
        painter.drawEllipse(QPointF(x0 + 8, y + 14), 3.2, 3.2)

        f_title = QFont("Bell MT", 10, QFont.Weight.DemiBold)
        f_title.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.1)
        painter.setFont(f_title)
        painter.setPen(text_primary)
        painter.drawText(
            QRectF(x0 + 21, y + 4, cw - 110, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "GEMINI FLOW",
        )

        f_sub = QFont("Times New Roman", 8)
        painter.setFont(f_sub)
        painter.setPen(text_muted)
        painter.drawText(
            QRectF(x0 + 21, y + 22, cw - 110, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Liquid HUD Control",
        )

        # Settings quick-action pill + Theme status pill on right of header
        settings_rect = QRectF(header_rect.right() - 144, y + 8, 58, 22)
        self._hit_rects.append(("settings", settings_rect))
        s_hov = self._hover_id == "settings"
        painter.setBrush(QBrush(QColor(255, 255, 255, 24 if s_hov else 12) if is_dark else QColor(15, 23, 42, 18 if s_hov else 8)))
        painter.setPen(QPen(QColor(148, 163, 184, 95 if s_hov else 45), 1.0))
        painter.drawRoundedRect(settings_rect, 11.0, 11.0)
        f_badge = QFont("Century", 7, QFont.Weight.Bold)
        f_badge.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.7)
        painter.setFont(f_badge)
        painter.setPen(text_primary if s_hov else text_muted)
        painter.drawText(settings_rect, Qt.AlignmentFlag.AlignCenter, "SETTINGS")

        badge_rect = QRectF(header_rect.right() - 80, y + 8, 80, 22)
        painter.setBrush(QBrush(QColor(99, 102, 241, 34 if is_dark else 24)))
        painter.setPen(QPen(QColor(129, 140, 248, 85), 1.0))
        painter.drawRoundedRect(badge_rect, 11.0, 11.0)
        painter.setFont(f_badge)
        painter.setPen(QColor(165, 180, 252) if is_dark else QColor(79, 70, 229))
        painter.drawText(
            badge_rect,
            Qt.AlignmentFlag.AlignCenter,
            "DARK GLASS" if is_dark else "LIGHT GLASS",
        )

        y += self._header_h + 2
        painter.setPen(QPen(divider_col, 1.0))
        painter.drawLine(QPointF(x0, y), QPointF(x0 + cw, y))
        y += 8

        # 4. Quick-Position Row (Reset Center)
        quick_items = [
            ("reset", "reset", "Reset Center", QRectF(x0, y, cw, self._quick_h)),
        ]
        f_btn = QFont("Century", 9, QFont.Weight.DemiBold)
        for item_id, icon_kind, label, r in quick_items:
            self._hit_rects.append((item_id, r))
            hovered = self._hover_id == item_id
            pressed = self._pressed_id == item_id
            if pressed:
                bg = QColor(99, 102, 241, 75 if is_dark else 45)
            elif hovered:
                bg = QColor(255, 255, 255, 22) if is_dark else QColor(15, 23, 42, 16)
            else:
                bg = QColor(255, 255, 255, 11) if is_dark else QColor(15, 23, 42, 8)
            bd = QColor(129, 140, 248, 120) if hovered else divider_col
            painter.setBrush(QBrush(bg))
            painter.setPen(QPen(bd, 1.0))
            painter.drawRoundedRect(r, 10.0, 10.0)

            icon_col = QColor(165, 180, 252) if hovered else text_muted
            self._draw_vector_icon(painter, icon_kind, QPointF(r.left() + 20, r.center().y()), icon_col)
            painter.setFont(f_btn)
            painter.setPen(text_primary)
            painter.drawText(
                QRectF(r.left() + 34, r.top(), r.width() - 40, r.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

        y += self._quick_h + 10

        # 5. Interactive Luxury Toggle Rows
        rows = [
            (
                "whisper",
                "whisper",
                "Whisper Mode",
                "3.5× acoustic pre-amp gain" if st["whisper"] else "Standard microphone gain",
                st["whisper"],
                QColor(16, 185, 129),  # Emerald
            ),
            (
                "vision",
                "vision",
                "Vision-Guided Voice",
                "Active window context · Gemini" if st["vision"] else "Screen context disabled",
                st["vision"],
                QColor(99, 102, 241),  # Indigo
            ),
            (
                "autohide",
                "autohide",
                "Auto-Hide When Idle",
                "Hides drop when inactive" if st["autohide"] else "Always show idle glass drop",
                st["autohide"],
                QColor(56, 189, 248),  # Sky cyan
            ),
            (
                "theme",
                "theme",
                "Light Glass Mode",
                "Switch to Dark Glass" if not st["dark"] else "Switch to Light Glass",
                not st["dark"],
                QColor(245, 158, 11),  # Amber
            ),
        ]

        f_row_title = QFont("Century", 9, QFont.Weight.DemiBold)
        f_row_sub = QFont("Times New Roman", 8)

        for idx, (item_id, icon_kind, title, subtitle, is_on, accent) in enumerate(rows):
            r = QRectF(x0, y, cw, self._row_h)
            self._hit_rects.append((item_id, r))
            hovered = self._hover_id == item_id
            pressed = self._pressed_id == item_id

            if pressed:
                row_bg = QColor(accent.red(), accent.green(), accent.blue(), 42)
            elif hovered:
                row_bg = QColor(255, 255, 255, 18) if is_dark else QColor(15, 23, 42, 14)
            elif is_on:
                row_bg = QColor(accent.red(), accent.green(), accent.blue(), 20 if is_dark else 16)
            else:
                row_bg = QColor(255, 255, 255, 6) if is_dark else QColor(15, 23, 42, 5)

            row_bd = (
                QColor(accent.red(), accent.green(), accent.blue(), 110)
                if (hovered or is_on)
                else divider_col
            )
            painter.setBrush(QBrush(row_bg))
            painter.setPen(QPen(row_bd, 1.0))
            painter.drawRoundedRect(r, 11.0, 11.0)

            # Icon badge circle
            icon_box = QRectF(r.left() + 10, r.center().y() - 14, 28, 28)
            box_bg = (
                QColor(accent.red(), accent.green(), accent.blue(), 40)
                if is_on
                else (QColor(255, 255, 255, 12) if is_dark else QColor(15, 23, 42, 10))
            )
            painter.setBrush(QBrush(box_bg))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(icon_box, 8.0, 8.0)
            self._draw_vector_icon(
                painter,
                icon_kind,
                icon_box.center(),
                accent if is_on else text_muted,
            )

            # Title + Technical Subtitle
            text_x = icon_box.right() + 10
            text_w = r.width() - 96
            painter.setFont(f_row_title)
            painter.setPen(text_primary)
            painter.drawText(
                QRectF(text_x, r.top() + 7, text_w, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                title,
            )
            painter.setFont(f_row_sub)
            painter.setPen(accent.lighter(125) if (is_on and is_dark) else text_muted)
            painter.drawText(
                QRectF(text_x, r.top() + 24, text_w, 16),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                subtitle,
            )

            # Pill toggle switch
            sw_rect = QRectF(r.right() - 46, r.center().y() - 10, 34, 20)
            self._draw_pill_switch(painter, sw_rect, is_on, accent, is_dark)

            y += self._row_h + (self._gap_y if idx < len(rows) - 1 else 0)

        # 6. Luxury Footer Micro-Bar (Privacy Shield + Shortcut Hint)
        y += 10
        painter.setPen(QPen(divider_col, 1.0))
        painter.drawLine(QPointF(x0, y), QPointF(x0 + cw, y))
        y += 5
        f_foot = QFont("Comic Sans MS", 7)
        painter.setFont(f_foot)
        painter.setPen(QColor(16, 185, 129) if st["vision"] else text_muted)
        shield_label = "● Privacy Guard: Single-Window & Blocklist Active" if st["vision"] else "● Audio-Only Privacy Mode"
        painter.drawText(
            QRectF(x0, y, cw - 65, self._footer_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            shield_label,
        )
        painter.setPen(text_muted)
        painter.drawText(
            QRectF(x0 + cw - 65, y, 65, self._footer_h),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            "Esc to close",
        )

    # -------------------------------------------------------------------------
