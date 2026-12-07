"""Asynchronous thumbnail extraction for images and videos.

Strategy (zero extra pip dependencies):
  1. Images (.jpg/.png/.webp/.gif/.bmp): Qt ``QImageReader`` with ``setScaledSize``
     and EXIF auto-transform (fast, low memory, preserves transparency).
  2. Videos (.mp4/.mov/.mkv/.webm/.ts):
     a) Windows native Shell thumbnail API (``IShellItemImageFactory::GetImage``),
        which uses the exact same engine and thumbnail cache as Windows Explorer.
     b) Fallback to local ``ffmpeg`` single-frame extraction (hidden console).
  3. Audio / failed / missing / skipped / unsupported: crisp QPainter placeholder card.

All decoding happens on a bounded ``QThreadPool`` producing thread-safe
``QImage`` instances; conversion to ``QPixmap`` and LRU caching happen strictly
on the GUI thread.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QPoint, QRect, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QFont, QImage, QImageReader, QPainter, QPen, QPixmap, QPolygon

from fanicon_archive.media import _subprocess_hidden_kwargs

log = logging.getLogger("fanicon.gui")

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".ts", ".m4v"}
AUDIO_EXTS = {".m4a", ".mp3", ".aac", ".wav", ".ogg", ".opus"}


def is_image_path(path: Path | None) -> bool:
    return bool(path and path.suffix.lower() in IMAGE_EXTS)


def is_video_path(path: Path | None) -> bool:
    return bool(path and path.suffix.lower() in VIDEO_EXTS)


def is_audio_path(path: Path | None) -> bool:
    return bool(path and path.suffix.lower() in AUDIO_EXTS)


# ------------------------------------------------------------------ image decoding


def load_image_thumbnail(path: Path, size: QSize) -> QImage | None:
    """Decode an image directly at target bounds via QImageReader."""
    try:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        orig = reader.size()
        if orig.isValid() and (orig.width() > size.width() or orig.height() > size.height()):
            scaled = orig.scaled(size, Qt.KeepAspectRatio)
            if scaled.width() > 0 and scaled.height() > 0:
                reader.setScaledSize(scaled)
        img = reader.read()
        if img.isNull():
            return None
        # EXIF 90°/270° auto-transform swaps width and height after setScaledSize;
        # clamp once more if the rotated result exceeds the requested box.
        if img.width() > size.width() or img.height() > size.height():
            img = img.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return img
    except Exception as e:  # noqa: BLE001
        log.debug("image thumb failed %s: %s", path, e)
        return None


# ------------------------------------------------------------------ Windows Shell thumbnail
# Struct types and dedicated WinDLL bindings are initialized ONCE under a lock
# so concurrent QThreadPool workers never mutate global ctypes.windll argtypes.

_WIN_LOCK = threading.Lock()
_WIN_API: dict[str, Any] | None = None


def _get_win_shell_api() -> dict[str, Any] | None:
    global _WIN_API
    if sys.platform != "win32":
        return None
    if _WIN_API is not None:
        return _WIN_API
    with _WIN_LOCK:
        if _WIN_API is not None:
            return _WIN_API
        try:
            import ctypes
            from ctypes import wintypes

            class _GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            class _SIZE(ctypes.Structure):
                _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

            class _BITMAP(ctypes.Structure):
                _fields_ = [
                    ("bmType", wintypes.LONG),
                    ("bmWidth", wintypes.LONG),
                    ("bmHeight", wintypes.LONG),
                    ("bmWidthBytes", wintypes.LONG),
                    ("bmPlanes", wintypes.WORD),
                    ("bmBitsPixel", wintypes.WORD),
                    ("bmBits", ctypes.c_void_p),
                ]

            class _BITMAPINFOHEADER(ctypes.Structure):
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

            class _BITMAPINFO(ctypes.Structure):
                _fields_ = [
                    ("bmiHeader", _BITMAPINFOHEADER),
                    ("bmiColors", wintypes.DWORD * 3),
                ]

            # Dedicated WinDLL instances so our argtypes stay private to this module.
            ole32 = ctypes.WinDLL("ole32")
            shell32 = ctypes.WinDLL("shell32")
            gdi32 = ctypes.WinDLL("gdi32")
            user32 = ctypes.WinDLL("user32")

            ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            ole32.CoInitializeEx.restype = ctypes.c_long
            ole32.CoUninitialize.argtypes = []
            ole32.CoUninitialize.restype = None

            shell32.SHCreateItemFromParsingName.argtypes = [
                wintypes.LPCWSTR,
                ctypes.c_void_p,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            shell32.SHCreateItemFromParsingName.restype = ctypes.c_long

            gdi32.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            gdi32.GetObjectW.restype = ctypes.c_int
            gdi32.GetDIBits.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.UINT,
                wintypes.UINT,
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.UINT,
            ]
            gdi32.GetDIBits.restype = ctypes.c_int
            gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
            gdi32.DeleteObject.restype = wintypes.BOOL
            user32.GetDC.argtypes = [ctypes.c_void_p]
            user32.GetDC.restype = ctypes.c_void_p
            user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            user32.ReleaseDC.restype = ctypes.c_int

            # IID_IShellItemImageFactory = {BCC18B79-BA16-442F-80C4-8A59C30C463B}
            iid = _GUID(
                0xBCC18B79,
                0xBA16,
                0x442F,
                (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B),
            )

            get_image_proto = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                _SIZE,
                ctypes.c_int,
                ctypes.POINTER(wintypes.HBITMAP),
            )
            release_proto = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)

            _WIN_API = {
                "ctypes": ctypes,
                "wintypes": wintypes,
                "ole32": ole32,
                "shell32": shell32,
                "gdi32": gdi32,
                "user32": user32,
                "iid": iid,
                "SIZE": _SIZE,
                "BITMAP": _BITMAP,
                "BITMAPINFO": _BITMAPINFO,
                "BITMAPINFOHEADER": _BITMAPINFOHEADER,
                "GET_IMAGE_PROTO": get_image_proto,
                "RELEASE_PROTO": release_proto,
            }
            return _WIN_API
        except Exception as e:  # noqa: BLE001
            log.debug("win shell api init failed: %s", e)
            return None


def load_windows_shell_thumbnail(path: Path, size: QSize) -> QImage | None:
    """Extract a thumbnail via Windows IShellItemImageFactory::GetImage."""
    api = _get_win_shell_api()
    if api is None:
        return None

    ctypes = api["ctypes"]
    wintypes = api["wintypes"]
    ole32 = api["ole32"]
    shell32 = api["shell32"]
    gdi32 = api["gdi32"]
    user32 = api["user32"]

    COINIT_APARTMENTTHREADED = 0x2
    SIIGBF_BIGGERSIZEOK = 0x1
    SIIGBF_THUMBNAILONLY = 0x8

    hr_co = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    co_inited = hr_co in (0, 1)  # S_OK or S_FALSE
    ppv = ctypes.c_void_p()
    hbm = wintypes.HBITMAP()
    try:
        hr = shell32.SHCreateItemFromParsingName(
            str(path.resolve()), None, ctypes.byref(api["iid"]), ctypes.byref(ppv)
        )
        if hr != 0 or not ppv.value:
            return None

        vtable = ctypes.cast(ppv, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_image_fn = api["GET_IMAGE_PROTO"](vtable[3])

        req = api["SIZE"](max(32, size.width()), max(32, size.height()))
        hr = get_image_fn(ppv, req, SIIGBF_THUMBNAILONLY | SIIGBF_BIGGERSIZEOK, ctypes.byref(hbm))
        if hr != 0 or not hbm.value:
            return None

        bm = api["BITMAP"]()
        if not gdi32.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm)):
            return None
        w, h = int(bm.bmWidth), int(bm.bmHeight)
        if w <= 0 or h <= 0:
            return None

        bmi = api["BITMAPINFO"]()
        bmi.bmiHeader.biSize = ctypes.sizeof(api["BITMAPINFOHEADER"])
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        buf = (ctypes.c_ubyte * (w * h * 4))()
        hdc = user32.GetDC(None)
        try:
            lines = gdi32.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bmi), 0)
        finally:
            if hdc:
                user32.ReleaseDC(None, hdc)
        if lines <= 0:
            return None

        # Video thumbnails from Media Foundation often leave alpha=0; Format_RGB32
        # treats the top byte as opaque 0xFF so frames never render invisible.
        img = QImage(bytes(buf), w, h, w * 4, QImage.Format_RGB32).copy()
        if img.isNull():
            return None
        if w > size.width() or h > size.height():
            img = img.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return img
    except Exception as e:  # noqa: BLE001
        log.debug("shell thumb failed %s: %s", path, e)
        return None
    finally:
        if hbm.value:
            try:
                gdi32.DeleteObject(hbm)
            except Exception:  # noqa: BLE001
                pass
        if ppv.value:
            try:
                vtable = ctypes.cast(ppv, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                release_fn = api["RELEASE_PROTO"](vtable[2])
                release_fn(ppv)
            except Exception:  # noqa: BLE001
                pass
        if co_inited:
            try:
                ole32.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------ ffmpeg fallback


def load_ffmpeg_thumbnail(
    path: Path,
    size: QSize,
    ffmpeg: str | None,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> QImage | None:
    """Extract a single JPEG frame from a video via ffmpeg (hidden console)."""
    if not ffmpeg:
        return None
    vf = f"scale={max(32, size.width())}:{max(32, size.height())}:force_original_aspect_ratio=decrease"
    for seek in ("00:00:01", "0"):
        if should_cancel is not None and should_cancel():
            return None
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            seek,
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            vf,
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=6, **_subprocess_hidden_kwargs())
        except Exception as e:  # noqa: BLE001
            log.debug("ffmpeg thumb failed %s: %s", path, e)
            return None
        if r.returncode == 0 and r.stdout:
            img = QImage.fromData(r.stdout, "JPG")
            if not img.isNull():
                return img
    return None


# ------------------------------------------------------------------ decorative overlay & placeholders


def stamp_video_badge(img: QImage) -> QImage:
    """Draw a restrained centered translucent play badge on a video frame thumbnail."""
    out = img.convertToFormat(QImage.Format_ARGB32)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    badge_d = min(34, max(22, min(out.width(), out.height()) // 5))
    cx = (out.width() - badge_d) // 2
    cy = (out.height() - badge_d) // 2 - 4
    p.setBrush(QColor(12, 15, 22, 150))
    p.setPen(QPen(QColor(255, 255, 255, 165), 1.2))
    p.drawEllipse(cx, cy, badge_d, badge_d)
    p.setBrush(QColor(255, 255, 255, 235))
    p.setPen(Qt.NoPen)
    r = badge_d * 0.25
    mid_x = cx + badge_d / 2.0 + badge_d * 0.04
    mid_y = cy + badge_d / 2.0
    tri = QPolygon(
        [
            QPoint(int(mid_x - r * 0.7), int(mid_y - r)),
            QPoint(int(mid_x - r * 0.7), int(mid_y + r)),
            QPoint(int(mid_x + r * 1.05), int(mid_y)),
        ]
    )
    p.drawPolygon(tri)
    p.end()
    return out


def make_placeholder_image(kind: str, size: QSize, *, dark: bool = True) -> QImage:
    """Generate a crisp themed tile placeholder for audio / video / fail / skip / missing."""
    w, h = max(64, size.width()), max(48, size.height())
    img = QImage(w, h, QImage.Format_ARGB32)
    bg = QColor("#161A22") if dark else QColor("#ECEFF5")
    border = QColor("#2B313E") if dark else QColor("#DCE1EA")
    fg = QColor("#9AA3B2") if dark else QColor("#5A6373")
    accent_map = {
        "video": QColor("#5B8DEF") if dark else QColor("#2F66D0"),
        "live": QColor("#E56B6F") if dark else QColor("#C84349"),
        "voice": QColor("#49B675") if dark else QColor("#23854E"),
        "fail": QColor("#E26D6D") if dark else QColor("#C43E3E"),
        "skip": QColor("#E0A44B") if dark else QColor("#B87A14"),
        "missing": QColor("#667085") if dark else QColor("#8F98A8"),
        "image": QColor("#5B8DEF") if dark else QColor("#2F66D0"),
    }
    accent = accent_map.get(kind, QColor("#5B8DEF") if dark else QColor("#2F66D0"))
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(bg)
    p.setPen(QPen(border, 1.0))
    p.drawRoundedRect(QRect(1, 1, w - 2, h - 2), 10, 10)

    label_map = {
        "video": "VIDEO",
        "live": "LIVE MP4",
        "voice": "AUDIO",
        "fail": "FAILED",
        "skip": "SKIPPED",
        "missing": "MISSING",
        "image": "IMAGE",
    }
    cx, cy = w // 2, h // 2 - 8
    p.setBrush(accent)
    p.setPen(Qt.NoPen)
    if kind in ("video", "live"):
        p.drawEllipse(cx - 18, cy - 18, 36, 36)
        p.setBrush(QColor("#ffffff"))
        p.drawPolygon(QPolygon([QPoint(cx - 5, cy - 9), QPoint(cx - 5, cy + 9), QPoint(cx + 10, cy)]))
    elif kind == "voice":
        for dx, bh in ((-12, 12), (-4, 24), (4, 18), (12, 10)):
            p.drawRoundedRect(QRect(cx + dx - 2, cy - bh // 2, 4, bh), 2, 2)
    elif kind == "fail":
        p.drawEllipse(cx - 16, cy - 16, 32, 32)
        p.setPen(QPen(QColor("#ffffff"), 2.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(cx - 6, cy - 6, cx + 6, cy + 6)
        p.drawLine(cx + 6, cy - 6, cx - 6, cy + 6)
    elif kind == "skip":
        p.drawEllipse(cx - 16, cy - 16, 32, 32)
        p.setPen(QPen(QColor("#ffffff"), 2.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(cx - 7, cy, cx + 7, cy)
    else:
        p.drawRoundedRect(QRect(cx - 16, cy - 12, 32, 24), 4, 4)

    font = QFont("Segoe UI", 9, QFont.Bold)
    p.setFont(font)
    p.setPen(fg)
    p.drawText(QRect(4, h - 24, w - 8, 20), Qt.AlignCenter, label_map.get(kind, kind.upper()))
    p.end()
    return img


def extract_thumbnail_sync(
    path: Path,
    size: QSize,
    *,
    ffmpeg: str | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> QImage | None:
    """Synchronous thumbnail extraction (used by worker threads and tests)."""
    try:
        if not path or not path.exists() or not path.is_file():
            return None
    except OSError:
        return None
    if is_image_path(path):
        return load_image_thumbnail(path, size)
    if is_video_path(path):
        img = load_windows_shell_thumbnail(path, size)
        if img is None:
            img = load_ffmpeg_thumbnail(path, size, ffmpeg, should_cancel=should_cancel)
        if img is not None:
            return stamp_video_badge(img)
        return None
    return None


# ------------------------------------------------------------------ async pool + LRU cache


class _ThumbTask(QRunnable):
    def __init__(
        self,
        loader: "ThumbnailLoader",
        gen: int,
        key: str,
        path: Path,
        size: QSize,
        ffmpeg: str | None,
    ) -> None:
        super().__init__()
        self._loader = loader
        self._gen = gen
        self._key = key
        self._path = path
        self._size = size
        self._ffmpeg = ffmpeg

    def run(self) -> None:
        if self._gen != self._loader.generation:
            return
        try:
            img = extract_thumbnail_sync(
                self._path,
                self._size,
                ffmpeg=self._ffmpeg,
                should_cancel=lambda: self._gen != self._loader.generation,
            )
        except Exception as e:  # noqa: BLE001
            log.debug("thumb task failed %s: %s", self._path, e)
            return
        if self._gen != self._loader.generation:
            return
        if img is not None and not img.isNull():
            try:
                self._loader._worker_ready.emit(self._gen, self._key, img)
            except RuntimeError:
                pass


class ThumbnailLoader(QObject):
    """Non-blocking thumbnail loader with generation invalidation and LRU cache."""

    ready = Signal(str, QPixmap)
    _worker_ready = Signal(int, str, QImage)

    def __init__(self, *, max_cache: int = 256, max_threads: int = 3, parent=None) -> None:
        super().__init__(parent)
        self._max_cache = max(16, int(max_cache))
        self._cache: OrderedDict[tuple[str, int, int, int], QPixmap] = OrderedDict()
        self._inflight: set[tuple[int, str]] = set()
        self._key_meta: dict[str, tuple[Path, QSize]] = {}
        self._generation = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, int(max_threads)))
        self._worker_ready.connect(self._on_worker_ready)

    @property
    def generation(self) -> int:
        return self._generation

    def bump_generation(self) -> None:
        self._generation += 1
        self._inflight.clear()
        self._key_meta.clear()

    def _cache_key(self, path: Path, size: QSize) -> tuple[str, int, int, int]:
        try:
            mtime = int(path.stat().st_mtime_ns)
        except OSError:
            mtime = 0
        return (str(path).lower(), mtime, size.width(), size.height())

    def get_cached(self, path: Path, size: QSize) -> QPixmap | None:
        ck = self._cache_key(path, size)
        pm = self._cache.get(ck)
        if pm is not None:
            self._cache.move_to_end(ck)
        return pm

    def request(
        self,
        key: str,
        path: Path,
        size: QSize,
        *,
        ffmpeg: str | None = None,
    ) -> QPixmap | None:
        """Return cached QPixmap immediately or queue background extraction."""
        pm = self.get_cached(path, size)
        if pm is not None:
            return pm
        tag = (self._generation, key)
        if tag in self._inflight:
            return None
        self._inflight.add(tag)
        self._key_meta[key] = (path, size)
        self._pool.start(_ThumbTask(self, self._generation, key, path, size, ffmpeg))
        return None

    def _on_worker_ready(self, gen: int, key: str, img: QImage) -> None:
        self._inflight.discard((gen, key))
        if gen != self._generation:
            return
        pm = QPixmap.fromImage(img)
        if pm.isNull():
            return
        meta = self._key_meta.pop(key, None)
        if meta is not None:
            ck = self._cache_key(meta[0], meta[1])
            self._cache[ck] = pm
            self._cache.move_to_end(ck)
            while len(self._cache) > self._max_cache:
                self._cache.popitem(last=False)
        self.ready.emit(key, pm)

    def shutdown(self) -> None:
        self.bump_generation()
        self._pool.clear()
        self._pool.waitForDone(1500)
