#!/usr/bin/env python3
"""Unified test runner for fanicon-live.

Default runs all fast offline suites (unittest + standalone regression scripts +
headless Qt GUI checks) with QT_QPA_PLATFORM=offscreen.

Usage:
    python run_tests.py           # fast offline suite (recommended)
    python run_tests.py --all     # also include live/ffmpeg integration scripts
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TESTS_DIR = ROOT / "tests"

UNITTEST_MODULES = [
    "tests_audit_recovery",
    "tests_batch1_fixes",
    "tests_batch2_fixes",
    "tests_batch3_fixes",
    "tests_recent_sync",
    "tests_features_123",
    "tests_feature_4",
    "tests_feature_5",
    "tests_features_6_7",
    "tests_gallery_grid",
    "tests_modern_qt_ui",
    "tests_workspace_refinement",
    "tests_recent_refinement",
    "tests_brand_workspace",
    "tests_media_interaction",
]

OFFLINE_SCRIPTS = [
    "tests_archive_integrity.py",
    "tests_http_resume.py",
    "tests_log_retention.py",
    "tests_review_2026_11_21.py",
    "tests_review_fixes.py",
    "tests_single_instance.py",
    "tests_timeline_v2.py",
    "tests_watermark_exit.py",
    "tests_search_lock.py",
    "tests_live_merge_order.py",
    "tests_dpapi_secrets.py",
    "tests_watcher.py",
    "tests_gui_display.py",
    "tests_last_sync_label.py",
    "tests_bat_scripts.py",
    "tests_lifecycle_locks.py",
    "tests_live_and_timeline_p2d.py",
    "tests_p3_hardening.py",
    "tests_p4_batch_a.py",
    "tests_p4_batch_b.py",
    "tests_aria2_backend.py",
    "tests_live_safety_and_coverage.py",
    "tests_structured_errors_and_diag.py",
    "tests_live_probe_and_confirm.py",
    "tests_architecture_guards.py",
]

INTEGRATION_SCRIPTS = [
    "tests_crash_recovery.py",
    "tests_live_smoke.py",
    "tests_gui_close.py",
]


def _run(cmd: list[str], env: dict[str, str], *, verbose: bool) -> tuple[bool, float, str]:
    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=not verbose,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    dt = time.monotonic() - t0
    out = "" if verbose else ((proc.stdout or "") + (proc.stderr or ""))
    return proc.returncode == 0, dt, out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run fanicon-live test suites")
    parser.add_argument("--all", action="store_true", help="Include live/ffmpeg integration scripts")
    parser.add_argument("--no-lint", action="store_true", help="Skip pre-flight compileall / ruff lint check")
    parser.add_argument("-v", "--verbose", action="store_true", help="Stream test output")
    args = parser.parse_args(argv)

    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{py_path}" if py_path else str(ROOT)

    failures: list[tuple[str, str]] = []
    total = 0
    t_total = time.monotonic()

    # 0. Pre-flight static syntax & ruff lint gate (matches CI pyproject.toml)
    if not args.no_lint:
        total += 1
        ok, dt, out = _run(
            [
                sys.executable,
                "-m",
                "compileall",
                "-q",
                "fanicon_archive",
                "gui",
                "main.py",
                "gui_main.py",
                "run_tests.py",
                "tests",
                "tools",
            ],
            env,
            verbose=args.verbose,
        )
        print(f"[{'PASS' if ok else 'FAIL'}] compileall  {dt:.2f}s")
        if not ok:
            failures.append(("compileall", out))
        ruff_bin = shutil.which("ruff")
        if ruff_bin:
            total += 1
            ok, dt, out = _run([ruff_bin, "check", "."], env, verbose=args.verbose)
            print(f"[{'PASS' if ok else 'FAIL'}] ruff check .  {dt:.2f}s")
            if not ok:
                failures.append(("ruff", out))
        else:
            print("[SKIP] ruff check . (ruff not installed)")

    # 1. Standard unittest suites in one invocation
    total += 1
    unittest_targets = [f"tests.{m}" for m in UNITTEST_MODULES]
    ok, dt, out = _run([sys.executable, "-m", "unittest", *unittest_targets], env, verbose=args.verbose)
    print(f"[{'PASS' if ok else 'FAIL'}] unittest ({', '.join(UNITTEST_MODULES)})  {dt:.2f}s")
    if not ok:
        failures.append(("unittest", out))

    # 2. Standalone regression scripts
    scripts = list(OFFLINE_SCRIPTS)
    if args.all:
        scripts.extend(INTEGRATION_SCRIPTS)

    for script in scripts:
        path = TESTS_DIR / script
        if not path.exists():
            continue
        total += 1
        ok, dt, out = _run([sys.executable, str(path)], env, verbose=args.verbose)
        print(f"[{'PASS' if ok else 'FAIL'}] {script}  {dt:.2f}s")
        if not ok:
            failures.append((script, out))

    elapsed = time.monotonic() - t_total
    print(f"\nSummary: {total - len(failures)}/{total} passed in {elapsed:.2f}s")
    if failures:
        for name, out in failures:
            print(f"\n--- FAILED: {name} ---")
            print(out[-2000:])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
