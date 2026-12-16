"""Theme icons (QSS PNGs + crisp 2x HiDPI vector QIcons) & Windows DWM titlebar helper."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygon


def _save(img: QImage, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(path), "PNG")
    # QSS on Windows wants forward slashes
    return path.resolve().as_posix()


def ensure_theme_icons(cache_dir: Path, *, theme: str = "dark") -> dict[str, str]:
    """Return map of icon name -> absolute posix path."""
    cache_dir = Path(cache_dir) / theme
    cache_dir.mkdir(parents=True, exist_ok=True)

    names = ("uncheck", "check", "up", "down")
    cached: dict[str, str] = {}
    all_present = True
    for name in names:
        p = cache_dir / f"{name}.png"
        try:
            if p.exists() and p.stat().st_size > 0:
                cached[name] = p.resolve().as_posix()
                continue
        except OSError:
            pass
        all_present = False
        break
    if all_present:
        return cached

    if theme == "light":
        fg = QColor("#181A1F")
        accent = QColor("#2F66D0")
        muted = QColor("#5A6373")
        box_bg = QColor("#FFFFFF")
        box_border = QColor("#C5CCD9")
    else:
        fg = QColor("#F1F3F6")
        accent = QColor("#5B8DEF")
        muted = QColor("#9AA3B2")
        box_bg = QColor("#151921")
        box_border = QColor("#566075")

    out: dict[str, str] = {}

    # unchecked box
    img = QImage(18, 18, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(box_bg)
    p.setPen(QPen(box_border, 1.5))
    p.drawRoundedRect(QRect(1, 1, 15, 15), 3, 3)
    p.end()
    out["uncheck"] = _save(img, cache_dir / "uncheck.png")

    # white tick only (transparent bg) — drawn ON TOP of CSS accent box
    img = QImage(16, 16, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#ffffff"), 2.2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.drawLine(3, 8, 6, 11)
    p.drawLine(6, 11, 12, 4)
    p.end()
    out["check"] = _save(img, cache_dir / "check.png")
    _ = accent

    # up arrow
    img = QImage(12, 8, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(muted)
    p.setPen(Qt.NoPen)
    p.drawPolygon(QPolygon([QPoint(1, 7), QPoint(6, 1), QPoint(11, 7)]))
    p.end()
    out["up"] = _save(img, cache_dir / "up.png")

    # down arrow
    img = QImage(12, 8, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(muted)
    p.setPen(Qt.NoPen)
    p.drawPolygon(QPolygon([QPoint(1, 1), QPoint(11, 1), QPoint(6, 7)]))
    p.end()
    out["down"] = _save(img, cache_dir / "down.png")

    _ = fg
    return out


# ------------------------------------------------------------------ 2x HiDPI Vector UI Icons
_ICON_CACHE: dict[tuple[str, str, int], QIcon] = {}


def make_brand_badge_pixmap(*, dark: bool = True, size: int = 34) -> QPixmap:
    """Render the gallery mark at 2x; the native application/tray icons stay unchanged."""
    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(dpr, dpr)

    bg = QLinearGradient(1, 0, size, size)
    bg.setColorAt(0, QColor("#A278FA" if dark else "#7F71EE"))
    bg.setColorAt(1, QColor("#4744CB"))
    border = QColor("#B7B7FF" if dark else "#7D78F2")
    fg = QColor("#FFFFFF")

    p.setBrush(bg)
    p.setPen(QPen(border, 1.2))
    p.drawRoundedRect(QRectF(1.0, 1.0, size - 2.0, size - 2.0), 8.5, 8.5)

    # Inner gallery frame icon
    m = size * 0.27
    w = size - m * 2
    frame = QRectF(m, m + 1.0, w, w - 2.0)
    pen = QPen(fg, 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(frame, 2.5, 2.5)
    # Sun dot
    p.setBrush(fg)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(frame.left() + w * 0.30, frame.top() + frame.height() * 0.33), 1.6, 1.6)
    # Mountain ridge
    p.setBrush(Qt.NoBrush)
    p.setPen(pen)
    ridge = QPainterPath()
    ridge.moveTo(frame.left() + 2.0, frame.bottom() - 2.0)
    ridge.lineTo(frame.left() + w * 0.42, frame.top() + frame.height() * 0.56)
    ridge.lineTo(frame.left() + w * 0.62, frame.top() + frame.height() * 0.72)
    ridge.lineTo(frame.left() + w * 0.78, frame.top() + frame.height() * 0.48)
    ridge.lineTo(frame.right() - 2.0, frame.bottom() - 2.0)
    p.drawPath(ridge)

    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def ui_icon(name: str, color: str = "#9AA3B2", size: int = 15) -> QIcon:
    """Return a crisp 2x HiDPI monochrome vector QIcon drawn on a 16x16 grid."""
    key = (name, color, size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    scale = (size * dpr) / 16.0
    p.scale(scale, scale)

    c = QColor(color)
    pen = QPen(c, 1.55, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    if name == "login":
        # User head + shoulders + key/arrow accent
        p.drawEllipse(QRectF(4.0, 2.2, 4.4, 4.4))
        path = QPainterPath()
        path.moveTo(1.8, 13.5)
        path.cubicTo(1.8, 10.2, 4.0, 9.0, 6.2, 9.0)
        path.cubicTo(8.4, 9.0, 10.6, 10.2, 10.6, 13.5)
        p.drawPath(path)
        p.drawLine(QPointF(11.5, 6.5), QPointF(14.5, 6.5))
        p.drawLine(QPointF(13.0, 5.0), QPointF(13.0, 8.0))
    elif name == "communities":
        # Two overlapping people silhouettes
        p.drawEllipse(QRectF(3.2, 2.8, 3.8, 3.8))
        p.drawEllipse(QRectF(9.2, 3.6, 3.2, 3.2))
        p1 = QPainterPath()
        p1.moveTo(1.5, 13.2)
        p1.cubicTo(1.5, 10.4, 3.3, 9.4, 5.1, 9.4)
        p1.cubicTo(6.9, 9.4, 8.7, 10.4, 8.7, 13.2)
        p.drawPath(p1)
        p2 = QPainterPath()
        p2.moveTo(9.4, 9.8)
        p2.cubicTo(11.5, 9.6, 14.2, 10.4, 14.4, 13.2)
        p.drawPath(p2)
    elif name == "sync":
        # Dual circular sync arrows
        p.drawArc(QRectF(2.5, 2.5, 11.0, 11.0), 30 * 16, 135 * 16)
        p.drawArc(QRectF(2.5, 2.5, 11.0, 11.0), 210 * 16, 135 * 16)
        p.drawLine(QPointF(11.5, 3.0), QPointF(13.4, 4.8))
        p.drawLine(QPointF(13.4, 4.8), QPointF(10.8, 5.4))
        p.drawLine(QPointF(4.5, 13.0), QPointF(2.6, 11.2))
        p.drawLine(QPointF(2.6, 11.2), QPointF(5.2, 10.6))
    elif name == "sync_full":
        # Download / archive box arrow
        p.drawLine(QPointF(8.0, 2.2), QPointF(8.0, 10.2))
        p.drawLine(QPointF(5.2, 7.6), QPointF(8.0, 10.4))
        p.drawLine(QPointF(10.8, 7.6), QPointF(8.0, 10.4))
        path = QPainterPath()
        path.moveTo(2.4, 10.2)
        path.lineTo(2.4, 13.0)
        path.lineTo(13.6, 13.0)
        path.lineTo(13.6, 10.2)
        p.drawPath(path)
    elif name == "stop":
        p.drawEllipse(QRectF(2.2, 2.2, 11.6, 11.6))
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(5.6, 5.6, 4.8, 4.8), 1.0, 1.0)
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(2.0, 4.2)
        path.lineTo(6.2, 4.2)
        path.lineTo(7.6, 5.8)
        path.lineTo(14.0, 5.8)
        path.lineTo(14.0, 12.8)
        path.lineTo(2.0, 12.8)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "broadcast":
        p.setBrush(c)
        p.drawEllipse(QPointF(8, 8), 1.3, 1.3)
        p.setBrush(Qt.NoBrush)
        for r in (4.0, 6.8):
            for start in (-48, 132):
                p.drawArc(QRectF(8 - r, 8 - r, 2 * r, 2 * r), start * 16, 96 * 16)
    elif name == "details":
        p.drawRoundedRect(QRectF(1.6, 2.3, 12.8, 11.4), 2, 2)
        p.drawLine(QPointF(9.5, 2.4), QPointF(9.5, 13.5))
    elif name in ("done", "error", "info", "skip", "pending"):
        p.drawEllipse(QPointF(8, 8), 6.4, 6.4)
        if name == "done":
            p.drawLine(QPointF(4.9, 8), QPointF(7.0, 10.2))
            p.drawLine(QPointF(7, 10.2), QPointF(11.5, 5.8))
        elif name == "error":
            p.drawLine(QPointF(5.6, 5.6), QPointF(10.4, 10.4))
            p.drawLine(QPointF(10.4, 5.6), QPointF(5.6, 10.4))
        elif name == "info":
            p.drawPoint(QPointF(8, 5))
            p.drawLine(QPointF(8, 7.7), QPointF(8, 11.5))
        elif name == "skip":
            p.drawLine(QPointF(5, 8), QPointF(11, 8))
        else:
            p.drawLine(QPointF(8, 4.8), QPointF(8, 8.2))
            p.drawLine(QPointF(8, 8.2), QPointF(10.4, 9.5))
    elif name == "config":
        # Horizontal sliders icon
        p.drawLine(QPointF(2.2, 5.0), QPointF(13.8, 5.0))
        p.drawLine(QPointF(2.2, 11.0), QPointF(13.8, 11.0))
        p.setBrush(c)
        p.drawEllipse(QPointF(5.5, 5.0), 1.7, 1.7)
        p.drawEllipse(QPointF(10.5, 11.0), 1.7, 1.7)
    elif name == "grid":
        for x, y in ((2.4, 2.4), (9.0, 2.4), (2.4, 9.0), (9.0, 9.0)):
            p.drawRoundedRect(QRectF(x, y, 4.6, 4.6), 1.1, 1.1)
    elif name == "list":
        for y in (4.0, 8.0, 12.0):
            p.drawLine(QPointF(5.2, y), QPointF(13.6, y))
            p.setBrush(c)
            p.drawEllipse(QPointF(2.8, y), 0.9, 0.9)
            p.setBrush(Qt.NoBrush)
    elif name == "refresh":
        p.drawArc(QRectF(2.6, 2.6, 10.8, 10.8), 40 * 16, 285 * 16)
        p.drawLine(QPointF(10.6, 2.4), QPointF(13.2, 4.2))
        p.drawLine(QPointF(13.2, 4.2), QPointF(10.4, 5.4))
    elif name == "search":
        p.drawEllipse(QRectF(2.4, 2.4, 8.2, 8.2))
        p.drawLine(QPointF(9.5, 9.5), QPointF(13.6, 13.6))
    elif name == "lightbox":
        p.drawEllipse(QRectF(2.4, 2.4, 8.2, 8.2))
        p.drawLine(QPointF(9.5, 9.5), QPointF(13.6, 13.6))
        p.drawLine(QPointF(5.0, 6.5), QPointF(8.0, 6.5))
        p.drawLine(QPointF(6.5, 5.0), QPointF(6.5, 8.0))
    elif name == "external":
        path = QPainterPath()
        path.moveTo(8.5, 3.0)
        path.lineTo(3.0, 3.0)
        path.lineTo(3.0, 13.0)
        path.lineTo(13.0, 13.0)
        path.lineTo(13.0, 7.5)
        p.drawPath(path)
        p.drawLine(QPointF(8.0, 8.0), QPointF(13.4, 2.6))
        p.drawLine(QPointF(10.0, 2.6), QPointF(13.4, 2.6))
        p.drawLine(QPointF(13.4, 2.6), QPointF(13.4, 6.0))
    elif name == "link":
        p.drawRoundedRect(QRectF(2.2, 5.4, 6.2, 5.2), 2.4, 2.4)
        p.drawRoundedRect(QRectF(7.6, 5.4, 6.2, 5.2), 2.4, 2.4)
    elif name == "terminal":
        p.drawRoundedRect(QRectF(2.0, 2.8, 12.0, 10.4), 2.0, 2.0)
        p.drawLine(QPointF(4.6, 6.2), QPointF(6.8, 8.0))
        p.drawLine(QPointF(6.8, 8.0), QPointF(4.6, 9.8))
        p.drawLine(QPointF(8.2, 9.8), QPointF(11.2, 9.8))
    elif name == "stats":
        p.drawEllipse(QRectF(3.0, 2.4, 10.0, 3.2))
        p.drawLine(QPointF(3.0, 4.0), QPointF(3.0, 12.0))
        p.drawLine(QPointF(13.0, 4.0), QPointF(13.0, 12.0))
        p.drawArc(QRectF(3.0, 6.4, 10.0, 3.2), 180 * 16, 180 * 16)
        p.drawArc(QRectF(3.0, 10.4, 10.0, 3.2), 180 * 16, 180 * 16)

    p.end()
    pm.setDevicePixelRatio(dpr)
    icon = QIcon(pm)
    _ICON_CACHE[key] = icon
    return icon


def apply_win_titlebar_theme(widget, *, dark: bool = True) -> None:
    """Sync the Windows 10/11 native DWM titlebar with the active dark/light theme."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        hwnd = int(widget.winId())
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi
        val = ctypes.c_int(1 if dark else 0)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win11 / Win10 20H1+), fallback 19
        res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        if res != 0:
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
        # DWMWA_CAPTION_COLOR = 35 (COLORREF is 0x00BBGGRR)
        caption_bgr = ctypes.c_int(0x000E0908 if dark else 0x00F1E8E7)
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_bgr), ctypes.sizeof(caption_bgr))
        # DWMWA_TEXT_COLOR = 36
        text_bgr = ctypes.c_int(0x00F6F3F1 if dark else 0x001F1A18)
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_bgr), ctypes.sizeof(text_bgr))
    except Exception:  # noqa: BLE001
        pass
