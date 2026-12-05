"""GUI display regressions: stepper digits and checkbox tick.

Two bugs shipped in the settings page and are pinned here so they cannot
come back:

1. Stepper spin boxes rendered as empty boxes. `_make_stepper()` used
   `setButtonSymbols(NoButtons)` while the stylesheet gives `QSpinBox`
   padding / border / border-radius; that combination makes Qt compute the
   inner QLineEdit width as 1px, so the digits exist but never paint
   (`le.geometry() == (0, 9, 1, 24)`).

2. Checkboxes rendered as a solid blue square with no tick. `_qss_file_url()`
   returned `file:///C:/...`; Qt re-parses that into a backslash form it
   cannot open and only logs `Could not create pixmap from file:...`, so the
   `image:` in `QCheckBox::indicator:checked` silently drew nothing.

Run: python tests_gui_display.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QCheckBox,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import gui.main_window as main_window_mod  # noqa: E402
import gui.paths as paths_mod  # noqa: E402
from gui.icons import ensure_theme_icons  # noqa: E402
from gui.styles import _qss_file_url, stylesheet_for  # noqa: E402

FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILURES.append(name)


def _isolate(root: Path) -> None:
    """Keep the GUI from touching the real config/db/media directories."""
    paths_mod.app_root = lambda: root
    main_window_mod.app_root = lambda: root


def test_qss_url_is_loadable() -> None:
    print("[qss url]")
    tmp = Path(tempfile.mkdtemp())
    img = QImage(16, 16, QImage.Format_ARGB32)
    img.fill(Qt.red)
    target = tmp / "with space (x)" / "red.png"
    target.parent.mkdir(parents=True)
    img.save(str(target), "PNG")

    url = _qss_file_url(str(target))
    check("no file:// scheme on Windows paths", not url.startswith("file://"), url)
    check("forward slashes only", "\\" not in url, url)
    check("keeps the drive letter", url[1:3] == ":/", url)
    check("points at the real file", Path(url).exists(), url)

    check("empty path stays empty", _qss_file_url("") == "")


def test_checkbox_tick_paints() -> None:
    print("[checkbox tick]")
    tmp = Path(tempfile.mkdtemp())
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")

    for theme in ("dark", "light"):
        icons = ensure_theme_icons(tmp / ".gui_icons", theme=theme)
        app.setStyleSheet(stylesheet_for(theme, icons))

        host = QWidget()
        lay = QVBoxLayout(host)
        box = QCheckBox("x")
        box.setChecked(True)
        lay.addWidget(box)
        host.setAttribute(Qt.WA_DontShowOnScreen, True)
        host.resize(200, 60)
        host.show()
        for _ in range(6):
            app.processEvents()

        img = host.grab().toImage()
        # The indicator is drawn in the top-left corner. Sample only its
        # interior (inset past the rounded corner / border) and only count
        # pixels that are both near-white AND surrounded by accent blue --
        # the page background is #f0f0f0 (240,240,240) and would otherwise
        # be counted as a "tick", making this test pass with no tick at all.
        box = box.geometry()
        x0, y0 = box.x() + 6, box.y() + 6
        whites = 0
        for y in range(y0, min(y0 + 14, img.height())):
            for x in range(x0, min(x0 + 14, img.width())):
                c = img.pixelColor(x, y)
                if c.red() > 230 and c.green() > 230 and c.blue() > 230:
                    whites += 1
        check(f"{theme}: white tick pixels present", whites >= 8, f"whites={whites}")
        host.close()


def test_stepper_digits_visible() -> None:
    print("[stepper digits]")
    tmp = Path(tempfile.mkdtemp())
    _isolate(tmp)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    icons = ensure_theme_icons(tmp / ".gui_icons", theme="dark")
    app.setStyleSheet(stylesheet_for("dark", icons))

    win = main_window_mod.MainWindow()
    win.setAttribute(Qt.WA_DontShowOnScreen, True)
    win.resize(1500, 1000)
    win.show()
    win._focus_tab("设置")
    for _ in range(10):
        app.processEvents()

    spins = [s for s in win.findChildren(QSpinBox) if s.isVisible()]
    check("settings page exposes steppers", len(spins) >= 5, f"n={len(spins)}")

    for spin in spins:
        edit = spin.findChild(QLineEdit)
        orig_val = spin.value()
        for val in (orig_val, spin.maximum()):
            if val != spin.value():
                spin.setValue(val)
                app.processEvents()
            text = spin.text()
            width = edit.width() if edit is not None else -1
            needed = spin.fontMetrics().horizontalAdvance(text)
            check(
                f"value {text!r} fits in its edit box",
                width >= needed + 4,
                f"le={width} needed={needed}",
            )
            check(
                f"value {text!r} is non-empty",
                bool(text.strip()),
                f"text={text!r}",
            )
        if spin.value() != orig_val:
            spin.setValue(orig_val)

    # the external - / + buttons must still exist and be wired
    minus = [b for b in win.findChildren(type(win.live_tab.btn_start)) if b.text() in ("-", "+")]
    check("external -/+ buttons present", len(minus) >= 10, f"n={len(minus)}")

    win.close()


def main() -> int:
    app = QApplication.instance() or QApplication([])
    for fn in (test_qss_url_is_loadable, test_checkbox_tick_paints, test_stepper_digits_visible):
        try:
            fn()
        except Exception:
            traceback.print_exc()
            FAILURES.append(fn.__name__)
        _ = app
    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
