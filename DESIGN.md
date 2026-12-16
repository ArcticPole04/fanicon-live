# Fanicon Live · Qt desktop design system

Use Qt Widgets, Fusion and a shared app stylesheet. The reference is a compact
download-manager workspace: restrained violet accents, a gently shaded navigation
rail and readable lists. Keep the focus on the user's archive. Do not add fake
activity metrics, decorative animations, web views or per-card child widgets.

## 1. Sources of truth

- [fluent_styles.py](gui/fluent_styles.py) owns the token pairs and QSS.
  Use `tokens_for(theme)` from [styles.py](gui/styles.py) in delegates.
  Use named object selectors for component-specific rules. Give controls their
  names **before** adding them to a dialog button box: Qt can polish them early.
- [icons.py](gui/icons.py) draws cached vector-style icons at 2×. UI geometry
  uses Qt logical pixels (DIP); do not multiply layout widths by screen DPR.
- [widgets.py](gui/widgets.py) provides shared text, field and status widgets.
  Elide where needed, but keep the full value accessible. A semantic glyph and
  its label travel together. Never rely on color alone.

| Role | Dark | Light |
| --- | --- | --- |
| Canvas / stage / card | `#0E0F14` / `#17191F` / `#191B23` | `#F7F8FC` / `#F1F2F9` / `#FFFFFF` |
| Text / secondary | `#F4F5FA` / `#B0B4C5` | `#18192D` / `#585E73` |
| Primary / focus | `#6158D8` / `#A8A2FF` | `#5549C8` / `#5549C8` |
| Success / warning / danger | `#68CEA7` / `#F6C267` / `#FD8D97` | `#137454` / `#89580D` / `#B62F47` |
| Progress fill | `#5B52CC` | `#B6AEFF` |

Progress numbers must remain legible on both empty track and fill. Use soft
segmented selections and explicit hover, pressed, disabled and focus treatments.
Use Segoe UI Variable Text with Segoe UI, Microsoft YaHei UI and PingFang SC
fallbacks, and Cascadia Mono / Consolas for numerical metadata. Page headings
are 19 DIP, body controls 13, secondary labels 12. Control corners use 7–8 DIP,
panel corners 11; use 5 × 10 DIP button padding by default.

## 2. Workspace

- Keep the existing seven-page QTabWidget as the single routing authority.
  The 224 DIP rail mirrors its current page; Ctrl+1 through Ctrl+7 are equivalent
  to clicking the page buttons. Account status, archive totals and folder links
  stay in the scrollable rail; shared commands and theme live above the content.
- Keep global busy/stop state, progress, the collapsible log and status bar
  reachable across pages. The desktop minimum is 1000 × 680 DIP. Default size
  targets 1240 × 820 within the available desktop.
- In the live table, completion and coverage are independent. Do not translate
  a playable file into an assurance of completeness. Keep the user's exact checked
  targets in the preflight dialog; zero selections disable confirmation.

## 3. Recent media

[GalleryGrid](gui/gallery_grid.py) lays out a uniform Qt IconMode view without
replacing its items. Work from the usable viewport, **not** the window width.
Reserve the scrollbar and one logical pixel to avoid Qt wrapping an exact-fit
last item. Choose a column count near a 190 DIP pitch, distribute remaining
width evenly, and inset each card by 4 DIP. A short last row stays aligned.
The delegate's size hint must equal the grid size, with no extra Qt spacing.

Collapse a burst of resize signals into one pending layout update. Preserve
the visible selection or scroll anchor even when the pitch stays constant
but the column count changes. A new selection takes priority. No rebuild,
refetch, thumbnail decode or database read belongs on the resize path.

The adjacent 312 DIP inspector can be resized or hidden. Preview and long
metadata may scroll independently but the four action buttons stay fixed.
Style the scroll **contents** as well as the viewport, especially in dark mode.

## 4. Change checks

Run `python run_tests.py` for the offline suite. The gallery and workspace tests
exercise real item rectangles, keyboard selection, layout churn, route parity,
busy controls, theme switching, inspector actions and preflight selection.
For visual review use installed fonts and the native platform plugin, not a
fontless offscreen backend. Compare the same local fixtures at the minimum
size and at wider 100%, 125% and 150% desktop scales.
