"""Systemic architecture, security, packaging, and boundary guard tests.

Turns recurring real-world failure modes into permanent automated gates:
  1. Core package (`fanicon_archive/`) zero Qt / GUI dependency boundary.
  2. PyInstaller `fanicon_archive.spec` AST-verified `hiddenimports` completeness.
  3. Test discovery completeness in `run_tests.py` (bidirectional: no orphans or stale entries).
  4. `BaseWorker` subclasses never reference `self._token` (must use `self.token`).
  5. Subprocess hygiene: no `shell=True`, and reader threads join BEFORE pipe close.
  6. Redaction defense-in-depth: all `format_exc`/`format_exception` wrapped in `redact_text()`,
     plus `RedactingFormatter` wired into both `main.setup_log()` and `install_qt_logging()`.
  7. Poison numeric/timestamp boundary matrix (`bool`, `"0"`, `"²"`, `NaN`, `Inf`, `-0.0`, `10**400`).
"""

from __future__ import annotations

import ast
import io
import logging
import math
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import fanicon_archive.config as cfg_mod  # noqa: E402
import fanicon_archive.live as L  # noqa: E402
import main as cli_main  # noqa: E402
import run_tests  # noqa: E402
from fanicon_archive.util import RedactingFormatter, safe_finite_float, safe_int  # noqa: E402
from gui.logging_bridge import LogEmitter, install_qt_logging  # noqa: E402


def _iter_pkg_py_files(pkg: str) -> list[Path]:
    return sorted(
        p for p in (ROOT / pkg).rglob("*.py") if "__pycache__" not in p.parts
    )


def _iter_prod_py_files() -> list[Path]:
    files = _iter_pkg_py_files("fanicon_archive") + _iter_pkg_py_files("gui")
    for top in ("main.py", "gui_main.py"):
        p = ROOT / top
        if p.is_file():
            files.append(p)
    return files


def _module_name_for(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


class TestArchitectureGuards(unittest.TestCase):
    def test_core_package_has_zero_qt_or_gui_imports(self) -> None:
        violations: list[str] = []
        for path in _iter_pkg_py_files("fanicon_archive"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in {"PySide6", "PyQt5", "PyQt6", "gui"}:
                            violations.append(f"{path.relative_to(ROOT)}:{node.lineno} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".")[0]
                    if mod in {"PySide6", "PyQt5", "PyQt6", "gui"}:
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno} imports from {node.module}")
        self.assertEqual(violations, [], f"Core package must stay Qt/GUI-free: {violations}")

    def test_pyinstaller_spec_hiddenimports_exact_ast_match(self) -> None:
        spec_path = ROOT / "fanicon_archive.spec"
        tree = ast.parse(spec_path.read_text(encoding="utf-8"), filename=str(spec_path))
        hidden: set[str] | None = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Analysis":
                for kw in node.keywords:
                    if kw.arg == "hiddenimports" and isinstance(kw.value, (ast.List, ast.Tuple)):
                        hidden = {
                            el.value
                            for el in kw.value.elts
                            if isinstance(el, ast.Constant) and isinstance(el.value, str)
                        }
                        break
        self.assertIsNotNone(hidden, "Could not locate Analysis(..., hiddenimports=[...]) in fanicon_archive.spec")
        assert hidden is not None

        expected = {
            _module_name_for(p)
            for pkg in ("fanicon_archive", "gui")
            for p in _iter_pkg_py_files(pkg)
            if p.stem != "__init__"
        }
        missing = sorted(expected - hidden)
        stale = sorted(
            m for m in hidden
            if (m.startswith("fanicon_archive.") or m.startswith("gui.")) and m not in expected
        )
        self.assertEqual(missing, [], f"Modules missing from fanicon_archive.spec hiddenimports: {missing}")
        self.assertEqual(stale, [], f"Stale entries in fanicon_archive.spec hiddenimports: {stale}")

    def test_all_test_files_are_bidirectionally_registered_in_run_tests(self) -> None:
        registered = (
            {f"{m}.py" for m in run_tests.UNITTEST_MODULES}
            | set(run_tests.OFFLINE_SCRIPTS)
            | set(run_tests.INTEGRATION_SCRIPTS)
        )
        on_disk = {p.name for p in (ROOT / "tests").glob("test*.py")}
        unregistered = sorted(on_disk - registered)
        missing_on_disk = sorted(registered - on_disk)
        self.assertEqual(unregistered, [], f"Test files on disk not registered in run_tests.py: {unregistered}")
        self.assertEqual(missing_on_disk, [], f"Registered test entries missing on disk: {missing_on_disk}")

    def test_baseworker_subclasses_never_use_private_token_attr(self) -> None:
        workers_path = ROOT / "gui" / "workers.py"
        tree = ast.parse(workers_path.read_text(encoding="utf-8"), filename=str(workers_path))
        violations: list[str] = []
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {
                b.id if isinstance(b, ast.Name) else (b.attr if isinstance(b, ast.Attribute) else "")
                for b in node.bases
            }
            if "BaseWorker" not in bases:
                continue
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Attribute)
                    and sub.attr == "_token"
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == "self"
                ):
                    violations.append(f"{node.name}:{sub.lineno} uses self._token (BaseWorker uses self.token)")
        self.assertEqual(violations, [], f"BaseWorker attribute mismatch: {violations}")

    def test_no_shell_true_and_pipe_reader_joins_before_close(self) -> None:
        shell_violations: list[str] = []
        for path in _iter_prod_py_files():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            shell_violations.append(f"{path.relative_to(ROOT)}:{node.lineno} uses shell=True")
        self.assertEqual(shell_violations, [], f"Disallowed shell=True: {shell_violations}")

        # Verify subprocess stdout/stderr drain threads join BEFORE the pipe is closed
        # in live.py and aria2.py finally blocks (prevents fast-exit output truncation).
        checked = 0
        for rel in ("fanicon_archive/live.py", "fanicon_archive/aria2.py"):
            path = ROOT / rel
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Try) or not node.finalbody:
                    continue
                first_join_line: int | None = None
                first_pipe_close_line: int | None = None
                for stmt in node.finalbody:
                    for sub in ast.walk(stmt):
                        if not isinstance(sub, ast.Call) or not isinstance(sub.func, ast.Attribute):
                            continue
                        if sub.func.attr == "join" and isinstance(sub.func.value, ast.Name):
                            if sub.func.value.id in {"t", "t_err", "t_out"}:
                                if first_join_line is None or sub.lineno < first_join_line:
                                    first_join_line = sub.lineno
                        if sub.func.attr == "close" and isinstance(sub.func.value, ast.Attribute):
                            if sub.func.value.attr in {"stdout", "stderr"}:
                                if first_pipe_close_line is None or sub.lineno < first_pipe_close_line:
                                    first_pipe_close_line = sub.lineno
                if first_join_line is not None and first_pipe_close_line is not None:
                    checked += 1
                    self.assertLess(
                        first_join_line,
                        first_pipe_close_line,
                        f"{rel}:{first_pipe_close_line} closes stdout/stderr before reader thread join at line {first_join_line}",
                    )
        self.assertGreaterEqual(checked, 3, "Expected >=3 guarded subprocess finally blocks in live.py & aria2.py")

    def test_traceback_calls_redacted_and_cli_gui_handlers_install_redacting_formatter(self) -> None:
        # Static guard: every format_exc() / format_exception() call in prod code must be wrapped in redact_text(...)
        violations: list[str] = []
        for path in _iter_prod_py_files():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            parents: dict[ast.AST, ast.AST] = {}
            for parent in ast.walk(tree):
                for child in ast.iter_child_nodes(parent):
                    parents[child] = parent
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                is_tb_call = (
                    (isinstance(fn, ast.Attribute) and fn.attr in {"format_exc", "format_exception"})
                    or (isinstance(fn, ast.Name) and fn.id in {"format_exc", "format_exception"})
                )
                if not is_tb_call:
                    continue
                cur = parents.get(node)
                wrapped = False
                while cur is not None:
                    if isinstance(cur, ast.Call):
                        cfn = cur.func
                        if (isinstance(cfn, ast.Name) and cfn.id == "redact_text") or (
                            isinstance(cfn, ast.Attribute) and cfn.attr == "redact_text"
                        ):
                            wrapped = True
                            break
                    cur = parents.get(cur)
                if not wrapped:
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno} unredacted traceback call")
        self.assertEqual(violations, [], f"Unredacted traceback calls: {violations}")

        # Runtime guard 1: RedactingFormatter strips credentials even on log.exception() tracebacks
        buf = io.StringIO()
        handler = logging.StreamHandler(buf)
        handler.setFormatter(RedactingFormatter("%(levelname)s %(message)s"))
        lg = logging.getLogger("fanicon.test.redacting_guard")
        lg.handlers.clear()
        lg.propagate = False
        lg.setLevel(logging.DEBUG)
        lg.addHandler(handler)
        try:
            try:
                raise RuntimeError(
                    "Proxy https://alice@mail.jp:S3cr3t@127.0.0.1:7890 failed on "
                    "https://cdn.example/live.m3u8?Signature=SIG999&token=TOK888 "
                    "Authorization: Bearer JWT777"
                )
            except RuntimeError:
                lg.exception("boom via https://discord.com/api/webhooks/1/WH_TOK_555")
            out = buf.getvalue()
            for secret in ("alice@mail.jp", "S3cr3t", "SIG999", "TOK888", "JWT777", "WH_TOK_555"):
                self.assertNotIn(secret, out, f"RedactingFormatter leaked {secret}")
            self.assertIn("***@127.0.0.1:7890", out)
            self.assertIn("Signature=***", out)
            self.assertIn("/api/webhooks/1/***", out)
        finally:
            lg.removeHandler(handler)

        # Runtime guard 2: main.setup_log() installs RedactingFormatter without clobbering foreign handlers
        root_lg = logging.getLogger()
        orig_handlers = list(root_lg.handlers)
        orig_level = root_lg.level
        try:
            root_lg.handlers.clear()
            cli_main.setup_log(verbose=False)
            self.assertTrue(any(isinstance(h.formatter, RedactingFormatter) for h in root_lg.handlers))

            # Foreign handler (like unittest.assertLogs) must remain attached and unclosed
            foreign = logging.StreamHandler(io.StringIO())
            root_lg.addHandler(foreign)
            cli_main.setup_log(verbose=True)
            self.assertIn(foreign, root_lg.handlers)

            # Runtime guard 3: install_qt_logging() installs RedactingFormatter on Qt handler
            _app = QApplication.instance() or QApplication([])
            emitter = LogEmitter()
            qt_h, _fp = install_qt_logging(emitter, level=logging.INFO, log_file=None)
            self.assertIsInstance(qt_h.formatter, RedactingFormatter)
        finally:
            for h in list(root_lg.handlers):
                if h not in orig_handlers:
                    root_lg.removeHandler(h)
            root_lg.handlers[:] = orig_handlers
            root_lg.setLevel(orig_level)

    def test_poison_boundary_values_across_parsers(self) -> None:
        # Explicit 0 preserved; bool / NaN / Inf / Unicode digits / overflow rejected cleanly
        self.assertEqual(safe_int(0, 5), 0)
        self.assertEqual(safe_int("0", 5), 0)
        self.assertEqual(safe_int(True, 5), 5)
        self.assertEqual(safe_int(False, 5), 5)
        self.assertEqual(safe_int(float("inf"), 5), 5)
        self.assertEqual(safe_int(float("nan"), 5), 5)
        self.assertEqual(safe_int("²", 5), 5)
        self.assertEqual(safe_int("bad", 5), 5)
        self.assertEqual(safe_int(999, 5, min_val=1, max_val=10), 10)
        self.assertEqual(safe_int(-5, 5, min_val=0, max_val=10), 0)
        # config._safe_int shares the same contract
        self.assertEqual(cfg_mod._safe_int(True, 4, 1, 16), 4)
        self.assertEqual(cfg_mod._safe_int(float("inf"), 4, 1, 16), 4)
        self.assertEqual(cfg_mod._safe_int(0, 4, 0, 16), 0)

        # -0.0 normalizes to +0.0 and huge ints do not raise OverflowError
        neg_zero = safe_finite_float(-0.0, 0.0, min_val=0.0)
        self.assertEqual(neg_zero, 0.0)
        self.assertFalse(math.copysign(1.0, neg_zero) < 0)
        self.assertEqual(safe_finite_float(10**400, 0.0, min_val=0.0), 0.0)

        for poison in (
            None,
            "",
            " ",
            True,
            False,
            "²",
            "bad",
            float("inf"),
            float("-inf"),
            float("nan"),
            -1.0,
            -0.0,
            10**400,
        ):
            val = safe_finite_float(poison, 0.0, min_val=0.0)
            self.assertTrue(math.isfinite(val))
            self.assertEqual(val, 0.0)
            self.assertIsNone(L._parse_card_ts(poison))
            cov = L.evaluate_live_coverage(
                status="completed",
                stop_reason="eof",
                merged=True,
                attempt_seq=1,
                segments_count=2,
                parts_contiguous=True,
                media_duration_sec=poison,  # type: ignore[arg-type]
                started_at_broadcast_open=True,
                stream_confirmed_ended=True,
            )
            self.assertEqual(cov, "unknown", f"poison duration {poison!r} must not yield proven")


if __name__ == "__main__":
    unittest.main()
