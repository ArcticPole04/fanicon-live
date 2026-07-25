#!/usr/bin/env python3
"""Desktop GUI entry (also PyInstaller target)."""
from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root is on sys.path when running as script
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main() -> int:
    from gui.app import run

    return run()


if __name__ == "__main__":
    raise SystemExit(main())
