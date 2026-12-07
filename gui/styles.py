"""Dark / Light stylesheets for Fanicon Archive GUI.

Re-export shim: the active visual system lives in ``gui/fluent_styles.py``.
"""

from __future__ import annotations

from .fluent_styles import (  # noqa: F401
    APP_STYLE,
    DARK,
    LIGHT,
    LOG_COLORS,
    TOKENS,
    _qss_file_url,
    stylesheet_for,
    tokens_for,
)
