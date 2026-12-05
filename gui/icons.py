"""Generate tiny theme icons (check / spin arrows) for QSS without external assets."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygon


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
        fg = QColor("#1a1f2b")
        accent = QColor("#3d6df0")
        muted = QColor("#667085")
        box_bg = QColor("#ffffff")
        box_border = QColor("#c0c9d9")
    else:
        fg = QColor("#e8eaef")
        accent = QColor("#3d6df0")
        muted = QColor("#9aa3b8")
        box_bg = QColor("#0f1218")
        box_border = QColor("#3a4256")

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

    # white tick only (transparent bg) — drawn ON TOP of CSS blue box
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
    # keep accent referenced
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

    # keep fg referenced for linters / future
    _ = fg
    return out
