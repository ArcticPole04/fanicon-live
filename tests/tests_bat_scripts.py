"""Regression tests for Windows CLI .bat wrappers (REV-011 / TASK-003).

Verifies:
1. None of the 5 CLI .bat scripts re-executes the command on non-zero exit codes.
2. record.bat appends --on-air ONLY when invoked with no arguments, and preserves
   --card-id when arguments are passed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    if not sys.platform.startswith("win"):
        print("SKIP: .bat wrapper tests require Windows cmd.exe")
        return 0

    tmp = Path(tempfile.mkdtemp(prefix="fanicon_bat_"))
    try:
        log_file = tmp / "invocations.log"
        fake_py = tmp / "py.bat"
        fake_py.write_text(
            f'@echo off\necho %* >> "{log_file}"\nexit /b 2\n',
            encoding="ascii",
        )
        env = dict(os.environ)
        env["PATH"] = f"{tmp};{env.get('PATH', '')}"
        env["FANICON_NO_PAUSE"] = "1"

        cases = [
            ("sync.bat", ["--full"], "-3 main.py sync --full"),
            ("watch.bat", ["--no-record"], "-3 main.py watch --no-record"),
            ("fix-live.bat", ["--force"], "-3 main.py fix-live --live-workers 2 --force"),
            ("login.bat", [], "-3 main.py login"),
            ("record.bat", [], "-3 main.py record --on-air"),
            ("record.bat", ["--card-id", "123", "--fanclub-id", "456"], "-3 main.py record --card-id 123 --fanclub-id 456"),
        ]

        for bat_name, args, expected_line in cases:
            if log_file.exists():
                log_file.unlink()
            bat_path = ROOT / "scripts" / bat_name
            proc = subprocess.run(
                ["cmd", "/c", str(bat_path), *args],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            assert proc.returncode == 2, f"{bat_name} expected rc=2, got {proc.returncode}"
            lines = [
                ln.strip()
                for ln in log_file.read_text(encoding="ascii").splitlines()
                if ln.strip()
            ]
            assert len(lines) == 1, f"{bat_name} {args} executed {len(lines)} times: {lines}"
            assert lines[0] == expected_line, f"{bat_name} {args}: got {lines[0]!r}, expected {expected_line!r}"
            if bat_name == "record.bat" and args:
                assert "--on-air" not in lines[0], f"record.bat leaked --on-air into {lines[0]!r}"
            print(f"PASS  {bat_name} {args} -> 1 invocation, args={lines[0]!r}")

        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
