"""
Screen-Aware Multimodal Vision Engine for Gemini Flow (Vision-Guided Voice).
Captures lightweight active window / screen context at the moment dictation begins,
enabling Gemini 2.5 Flash to 'see' what the user is talking about:
- Fixing code errors shown on screen
- Replying to an open email or chat message
- Filling in forms or writing relative to visible diagrams
"""
import io
import base64
import logging
import ctypes
from ctypes import wintypes, byref, Structure
from typing import Optional, Tuple, Any
try:
    from PIL import ImageGrab
except ImportError:
    ImageGrab = None

logger = logging.getLogger("GeminiFlow.VisionEngine")
user32 = ctypes.windll.user32


class RECT(Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class VisionEngine:
    _vision_mode_active: bool = False
    _last_skip_reason: str = ""

    # Built-in privacy blocklist for password managers, private browsing, and financial/auth windows
    SENSITIVE_PROCESS_KEYWORDS = (
        "1password", "bitwarden", "keepass", "keepassxc", "lastpass",
        "dashlane", "enpass", "roboform", "nordpass", "protonpass",
        "keeper", "credentialuibroker", "consent", "keychain",
    )
    SENSITIVE_TITLE_KEYWORDS = (
        "incognito", "inprivate", "private browsing", "tor browser",
        "password", "passkey", "vault", "authenticator", "two-factor", "2fa",
        "one-time password", "otp", "bank", "banking", "netbanking",
        "credit card", "debit card", "checkout", "payment", "paypal",
        "stripe", "venmo", "coinbase", "metamask", "binance",
        "sign in", "log in", "login", "tax return", "ssn",
    )

    @classmethod
    def get_last_skip_reason(cls) -> str:
        return cls._last_skip_reason

    @staticmethod
    def _get_window_title_and_process(hwnd: Optional[int]) -> Tuple[str, str]:
        title = ""
        proc_name = ""
        if not hwnd:
            return title, proc_name
        try:
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value or ""
        except Exception:
            pass
        try:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, byref(pid))
            if pid.value:
                PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                h_proc = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
                if h_proc:
                    try:
                        exe_buf = ctypes.create_unicode_buffer(512)
                        size = wintypes.DWORD(512)
                        if ctypes.windll.kernel32.QueryFullProcessImageNameW(h_proc, 0, exe_buf, byref(size)):
                            proc_name = exe_buf.value.rsplit("\\", 1)[-1]
                    finally:
                        ctypes.windll.kernel32.CloseHandle(h_proc)
        except Exception:
            pass
        return title, proc_name

    @classmethod
    def is_sensitive_window(
        cls,
        hwnd: Optional[int] = None,
        window_title: str = "",
        process_name: str = "",
        extra_blocklist: Optional[Any] = None,
    ) -> Tuple[bool, str]:
        """Returns (True, reason) if the target window matches a sensitive app or title."""
        if hwnd and (not window_title or not process_name):
            t, p = cls._get_window_title_and_process(hwnd)
            window_title = window_title or t
            process_name = process_name or p

        proc_low = (process_name or "").lower()
        title_low = (window_title or "").lower()

        for kw in cls.SENSITIVE_PROCESS_KEYWORDS:
            if kw in proc_low:
                return True, f"Sensitive app ({process_name})"
        for kw in cls.SENSITIVE_TITLE_KEYWORDS:
            if kw in title_low:
                return True, f"Sensitive window ({kw})"

        if extra_blocklist:
            bl_items = extra_blocklist.split(",") if isinstance(extra_blocklist, str) else extra_blocklist
            for item in bl_items:
                kw = str(item or "").strip().lower()
                if kw and (kw in proc_low or kw in title_low):
                    return True, f"Custom blocklist ({str(item).strip()})"

        return False, ""

    @classmethod
    def set_vision_mode(cls, active: bool):
        cls._vision_mode_active = bool(active)

    @classmethod
    def set_enabled(cls, active: bool):
        cls._vision_mode_active = bool(active)

    @classmethod
    def is_vision_mode_active(cls, config_manager: Optional[Any] = None) -> bool:
        if config_manager and hasattr(config_manager, "get"):
            return bool(config_manager.get("vision_guided_enabled", cls._vision_mode_active))
        return cls._vision_mode_active

    @classmethod
    def is_enabled(cls, config_manager: Optional[Any] = None) -> bool:
        return cls.is_vision_mode_active(config_manager)

    @classmethod
    def toggle_vision_mode(cls, config_manager: Optional[Any] = None) -> bool:
        new_val = not cls.is_vision_mode_active(config_manager)
        cls._vision_mode_active = new_val
        if config_manager and hasattr(config_manager, "set"):
            config_manager.set("vision_guided_enabled", new_val)
        return new_val

    @classmethod
    def capture_active_screen(
        cls,
        hwnd: Optional[int] = None,
        max_dim: int = 1280,
        quality: int = 75,
        config_manager: Optional[Any] = None,
    ) -> Optional[str]:
        """
        Strict Single-Window Privacy-Guarded Capture:
        - Never falls back to full-screen/all-monitors capture if hwnd or window rect is unavailable.
        - Automatically skips password managers, Incognito/InPrivate browsers, and banking/auth pages.
        - Scales down to max_dim for sub-100ms transfer and returns base64-encoded JPEG.
        """
        cls._last_skip_reason = ""
        try:
            if not hwnd:
                hwnd = user32.GetForegroundWindow()
            if not hwnd:
                cls._last_skip_reason = "No active foreground window"
                logger.info("[VISION ENGINE] Privacy Guard: skipped capture (no active window handle).")
                return None

            try:
                root_hwnd = user32.GetAncestor(hwnd, 2)  # GA_ROOT = 2
                if root_hwnd:
                    hwnd = root_hwnd
            except Exception:
                pass

            try:
                if user32.IsIconic(hwnd):
                    cls._last_skip_reason = "Active window is minimized"
                    return None
            except Exception:
                pass

            extra_bl = None
            if config_manager and hasattr(config_manager, "get"):
                extra_bl = config_manager.get("vision_privacy_blocklist", None)

            is_sens, reason = cls.is_sensitive_window(hwnd=hwnd, extra_blocklist=extra_bl)
            if is_sens:
                cls._last_skip_reason = reason
                logger.info(f"[VISION ENGINE] Privacy Guard: skipped screenshot for {reason}.")
                return None

            rect = RECT()
            if not user32.GetWindowRect(hwnd, byref(rect)):
                cls._last_skip_reason = "Invalid window bounds"
                return None
            if rect.right <= rect.left or rect.bottom <= rect.top:
                cls._last_skip_reason = "Collapsed window bounds"
                return None
            bbox = (rect.left, rect.top, rect.right, rect.bottom)

            # Grab strictly the active window bbox (all_screens=True allows negative multi-monitor coords with bbox)
            if ImageGrab is not None:
                try:
                    img = ImageGrab.grab(bbox=bbox, all_screens=True)
                    if img is not None:
                        if getattr(img, "mode", "RGB") != "RGB":
                            img = img.convert("RGB")

                        # Downsample to preserve bandwidth and keep payload ~100 KB
                        img.thumbnail((max_dim, int(max_dim * 0.75)))

                        bio = io.BytesIO()
                        img.save(bio, format="JPEG", quality=quality, optimize=True)
                        jpeg_bytes = bio.getvalue()

                        b64_str = base64.b64encode(jpeg_bytes).decode("utf-8")
                        logger.info(f"[VISION ENGINE] Captured single-window snippet: {img.size[0]}x{img.size[1]} ({len(jpeg_bytes)} bytes)")
                        return b64_str
                except Exception as pil_err:
                    logger.debug(f"[VISION ENGINE] PIL ImageGrab fallback to Qt grabWindow: {pil_err}")

            # Thread-safe fallback when Pillow is absent: Win32 GDI BitBlt + QImage (never uses QPixmap on worker threads)
            width = max(1, int(rect.right - rect.left))
            height = max(1, int(rect.bottom - rect.top))
            gdi32 = ctypes.windll.gdi32
            SRCCOPY = 0x00CC0020
            CAPTUREBLT = 0x40000000
            DIB_RGB_COLORS = 0

            class BITMAPINFOHEADER(Structure):
                _fields_ = [
                    ("biSize", wintypes.DWORD),
                    ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD),
                ]

            hdc_screen = user32.GetDC(0)
            if not hdc_screen:
                return None
            hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
            hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
            if not hdc_mem or not hbmp:
                if hdc_mem:
                    gdi32.DeleteDC(hdc_mem)
                if hbmp:
                    gdi32.DeleteObject(hbmp)
                user32.ReleaseDC(0, hdc_screen)
                return None

            raw_bgra = None
            try:
                old_obj = gdi32.SelectObject(hdc_mem, hbmp)
                try:
                    ok = gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, rect.left, rect.top, SRCCOPY | CAPTUREBLT)
                    if not ok:
                        ok = gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, rect.left, rect.top, SRCCOPY)
                    if ok:
                        bmi = BITMAPINFOHEADER()
                        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                        bmi.biWidth = width
                        bmi.biHeight = -height  # top-down DIB
                        bmi.biPlanes = 1
                        bmi.biBitCount = 32
                        bmi.biCompression = 0  # BI_RGB
                        buf_sz = width * height * 4
                        pixel_buf = ctypes.create_string_buffer(buf_sz)
                        lines = gdi32.GetDIBits(hdc_mem, hbmp, 0, height, pixel_buf, byref(bmi), DIB_RGB_COLORS)
                        if lines:
                            raw_bgra = pixel_buf.raw
                finally:
                    gdi32.SelectObject(hdc_mem, old_obj)
            finally:
                gdi32.DeleteObject(hbmp)
                gdi32.DeleteDC(hdc_mem)
                user32.ReleaseDC(0, hdc_screen)

            if not raw_bgra:
                return None

            from PyQt6.QtGui import QImage
            from PyQt6.QtCore import QBuffer, QIODevice, Qt
            qimg = QImage(raw_bgra, width, height, width * 4, QImage.Format.Format_RGB32).copy()
            if qimg.isNull():
                return None
            max_h = int(max_dim * 0.75)
            if qimg.width() > max_dim or qimg.height() > max_h:
                qimg = qimg.scaled(max_dim, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            if not qimg.save(buf, "JPEG", quality):
                return None
            jpeg_bytes = bytes(buf.data())
            b64_str = base64.b64encode(jpeg_bytes).decode("utf-8")
            logger.info(f"[VISION ENGINE] Captured GDI/QImage snippet: {qimg.width()}x{qimg.height()} ({len(jpeg_bytes)} bytes)")
            return b64_str
        except Exception as e:
            logger.warning(f"[VISION ENGINE] Failed to capture active screen: {e}")
            return None
