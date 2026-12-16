"""Archive health check & per-fanclub storage breakdown panel."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.db import Database
from fanicon_archive.doctor import (
    DoctorReport,
    clean_residuals,
    export_diagnostic_report,
    mark_missing_for_retry,
)
from fanicon_archive.errors import error_meta

from .widgets import make_card, make_hint, make_section_title
from .workers import DoctorScanWorker

log = logging.getLogger("fanicon.gui")
_ORPHAN_SCAN_WORKERS: set[DoctorScanWorker] = set()


def _fmt_bytes(n: int) -> str:
    if n <= 0:
        return "0 B"
    b = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or u == "TB":
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}"
        b /= 1024
    return f"{b:.1f} TB"


class DoctorPanel(QWidget):
    """归档体检与空间分析面板。"""

    def __init__(self, owner: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.owner = owner
        self._report: DoctorReport | None = None
        self._busy: bool = False
        self._active_workers: set[DoctorScanWorker] = set()
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        inner.setObjectName("SettingsScrollInner")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        # ---- Storage card ------------------------------------------------
        card_st = make_card()
        cs = QVBoxLayout(card_st)
        cs.setContentsMargins(16, 12, 16, 12)
        cs.setSpacing(10)

        head = QHBoxLayout()
        head.addWidget(make_section_title("社区空间占用分析"))
        head.addStretch(1)
        self.btn_export_diag = QPushButton("导出诊断摘要")
        self.btn_export_diag.setObjectName("GhostBtn")
        self.btn_export_diag.setToolTip(
            "导出脱敏后的结构化诊断清单（JSON/Markdown），不含原始日志、数据库、账号密码或 Cookie"
        )
        self.btn_export_diag.clicked.connect(self.on_export_diagnostic)
        head.addWidget(self.btn_export_diag)
        self.btn_scan = QPushButton("开始体检扫描")
        self.btn_scan.setObjectName("PrimaryBtn")
        self.btn_scan.clicked.connect(self.on_scan)
        head.addWidget(self.btn_scan)
        cs.addLayout(head)
        self.lbl_summary = make_hint("点击「开始体检扫描」统计各社区磁盘占用与文件健康状态。")
        cs.addWidget(self.lbl_summary)

        self.tbl_storage = QTableWidget(0, 8)
        self.tbl_storage.setHorizontalHeaderLabels(["社区", "图片", "视频", "直播", "语音", "文件数", "磁盘占用", "占比"])
        hh = self.tbl_storage.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, 8):
            hh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.tbl_storage.verticalHeader().setVisible(False)
        self.tbl_storage.setAlternatingRowColors(True)
        self.tbl_storage.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_storage.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_storage.setShowGrid(False)
        self.tbl_storage.setMinimumHeight(110)
        self.tbl_storage.setMaximumHeight(220)
        cs.addWidget(self.tbl_storage)
        lay.addWidget(card_st)

        # ---- Maintenance card --------------------------------------------
        card_m = make_card()
        cm = QVBoxLayout(card_m)
        cm.setContentsMargins(16, 12, 16, 12)
        cm.setSpacing(10)
        cm.addWidget(make_section_title("残留清理与缺失补拉"))

        r1 = QHBoxLayout()
        r1.setSpacing(10)
        self.lbl_residual = QLabel("残留临时文件 / 空分片目录：尚未扫描")
        r1.addWidget(self.lbl_residual, 1)
        self.btn_clean = QPushButton("一键清理残留")
        self.btn_clean.setObjectName("GhostBtn")
        self.btn_clean.setEnabled(False)
        self.btn_clean.clicked.connect(self.on_clean_residuals)
        r1.addWidget(self.btn_clean)
        cm.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(10)
        self.lbl_missing = QLabel("本地缺失文件（库中记录为 ok）：尚未扫描")
        r2.addWidget(self.lbl_missing, 1)
        self.btn_mark_missing = QPushButton("标记为待补拉")
        self.btn_mark_missing.setObjectName("DangerBtn")
        self.btn_mark_missing.setEnabled(False)
        self.btn_mark_missing.clicked.connect(self.on_mark_missing)
        r2.addWidget(self.btn_mark_missing)
        cm.addLayout(r2)

        self.tbl_missing = QTableWidget(0, 4)
        self.tbl_missing.setHorizontalHeaderLabels(["社区", "来源", "类型", "原本地路径"])
        mh = self.tbl_missing.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        mh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        mh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        mh.setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl_missing.verticalHeader().setVisible(False)
        self.tbl_missing.setAlternatingRowColors(True)
        self.tbl_missing.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_missing.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_missing.setShowGrid(False)
        self.tbl_missing.setMinimumHeight(110)
        cm.addWidget(self.tbl_missing, 1)

        lay.addWidget(card_m, 1)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._sync_action_buttons()

    def _sync_action_buttons(self) -> None:
        rep = self._report
        has_res = bool(rep and rep.residuals)
        has_miss = bool(rep and rep.missing)
        self.btn_clean.setEnabled(not self._busy and has_res)
        self.btn_mark_missing.setEnabled(not self._busy and has_miss)

    @Slot()
    def on_scan(self) -> None:
        root = Path(getattr(self.owner, "root", "."))
        cfg = dict(getattr(self.owner, "cfg", None) or {})
        cfg.setdefault("_root", str(root))
        cfg.setdefault("db_path", str(root / "sqlite.db"))
        cfg.setdefault("media_dir", str(root / "media"))
        self.btn_scan.setEnabled(False)
        self.lbl_summary.setText("正在扫描媒体目录与数据库…")

        w = DoctorScanWorker(cfg)
        self._active_workers.add(w)
        w.done.connect(self._on_scan_done)
        w.failed.connect(self._on_scan_failed)

        def _cleanup() -> None:
            self._active_workers.discard(w)
            try:
                self.btn_scan.setEnabled(True)
            except RuntimeError:
                pass
            w.deleteLater()

        w.finished.connect(_cleanup)
        w.start()

    @Slot(object)
    def _on_scan_done(self, report_obj: object) -> None:
        if not isinstance(report_obj, DoctorReport):
            return
        self._report = report_obj
        summary_txt = (
            f"共 {len(report_obj.storage)} 个社区 · {report_obj.total_files} 个文件 · "
            f"总占用 {_fmt_bytes(report_obj.total_bytes)}"
        )
        if report_obj.error_counts:
            err_parts = [
                f"{error_meta(code)['label']} {cnt}"
                for code, cnt in list(report_obj.error_counts.items())[:4]
            ]
            summary_txt += f" · 异常分布：{' / '.join(err_parts)}"
        self.lbl_summary.setText(summary_txt)

        self.tbl_storage.setRowCount(0)
        total_b = max(1, report_obj.total_bytes)
        for st in report_obj.storage:
            row = self.tbl_storage.rowCount()
            self.tbl_storage.insertRow(row)
            pct = 100.0 * st.total_bytes / total_b if report_obj.total_bytes > 0 else 0.0
            vals = [
                st.name,
                _fmt_bytes(st.image_bytes),
                _fmt_bytes(st.video_bytes),
                _fmt_bytes(st.live_bytes),
                _fmt_bytes(st.voice_bytes),
                str(st.file_count),
                _fmt_bytes(st.total_bytes),
                f"{pct:.1f}%",
            ]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c > 0:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tbl_storage.setItem(row, c, it)

        part_n = sum(1 for x in report_obj.residuals if x.kind == "part_file")
        dir_n = sum(1 for x in report_obj.residuals if x.kind == "empty_live_dir")
        if report_obj.residuals:
            self.lbl_residual.setText(
                f"发现 {part_n} 个残留临时文件（{_fmt_bytes(report_obj.residual_bytes)}）、{dir_n} 个空分片目录"
            )
        else:
            self.lbl_residual.setText("残留临时文件 / 空分片目录：未发现残留（很干净）")

        if report_obj.missing:
            self.lbl_missing.setText(
                f"发现 {len(report_obj.missing)} 个本地文件缺失（数据库中仍记录为 ok）"
            )
        else:
            self.lbl_missing.setText("本地缺失文件：0 个（全部完整）")

        self.tbl_missing.setRowCount(0)
        for m in report_obj.missing[:200]:
            row = self.tbl_missing.rowCount()
            self.tbl_missing.insertRow(row)
            self.tbl_missing.setItem(row, 0, QTableWidgetItem(m.fanclub_name))
            self.tbl_missing.setItem(row, 1, QTableWidgetItem(m.source))
            self.tbl_missing.setItem(row, 2, QTableWidgetItem(m.media_kind or "—"))
            self.tbl_missing.setItem(row, 3, QTableWidgetItem(m.local_path))

        self._sync_action_buttons()

    @Slot(str)
    def _on_scan_failed(self, msg: str) -> None:
        self.lbl_summary.setText(f"扫描失败：{msg}")

    @Slot()
    def on_clean_residuals(self) -> None:
        if not self._report or not self._report.residuals:
            return
        n = len(self._report.residuals)
        sz = _fmt_bytes(self._report.residual_bytes)
        r = QMessageBox.question(
            self,
            "清理残留",
            f"确定删除 {n} 项残留临时文件/空分片目录？\n预计释放空间：{sz}\n（正在录制的直播目录已自动保护）",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        res = clean_residuals(self._report.residuals, self._report.media_root)
        QMessageBox.information(
            self,
            "清理完成",
            f"已删除 {res['removed_files']} 个临时文件、{res['removed_dirs']} 个空目录，"
            f"释放 {_fmt_bytes(res['freed_bytes'])}。",
        )
        self.on_scan()

    @Slot()
    def on_mark_missing(self) -> None:
        if not self._report or not self._report.missing:
            return
        ids = [m.id for m in self._report.missing]
        r = QMessageBox.question(
            self,
            "标记待补拉",
            f"将这 {len(ids)} 条缺失文件的状态标记为「失败」？\n之后可在「最近同步」页点「重试失败项」一键补拉。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        root = Path(getattr(self.owner, "root", "."))
        cfg = getattr(self.owner, "cfg", None) or {}
        db_path = Path(cfg.get("db_path") or (root / "sqlite.db"))
        db = Database(db_path, tool_root=root)
        try:
            n = mark_missing_for_retry(db, ids)
        finally:
            db.close()
        if hasattr(self.owner, "refresh_local_status"):
            self.owner.refresh_local_status()
        if hasattr(self.owner, "recent_tab"):
            self.owner.recent_tab.refresh(force=True)
        QMessageBox.information(self, "已标记", f"已将 {n} 条记录标记为待补拉。")
        self.on_scan()

    @Slot()
    def on_export_diagnostic(self) -> None:
        root = Path(getattr(self.owner, "root", "."))
        cfg = dict(getattr(self.owner, "cfg", None) or {})
        cfg.setdefault("_root", str(root))
        db_path = Path(cfg.get("db_path") or (root / "sqlite.db"))
        if not db_path.exists():
            QMessageBox.information(self, "导出诊断摘要", "尚无本地数据库，请先执行一次同步或录制。")
            return
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        default_dir = root / "exports"
        default_path = default_dir / f"diagnostic_{stamp}.json"
        chosen, flt = QFileDialog.getSaveFileName(
            self,
            "导出脱敏诊断摘要",
            str(default_path),
            "JSON 诊断清单 (*.json);;Markdown 诊断报告 (*.md)",
        )
        if not chosen:
            return
        target = Path(chosen)
        fmt: str | None = None
        if not target.suffix and "markdown" in str(flt or "").lower():
            target = target.with_suffix(".md")
            fmt = "md"
        db: Database | None = None
        try:
            db = Database(db_path, tool_root=root)
            written = export_diagnostic_report(db, cfg, target, fmt=fmt)
        except Exception as e:  # noqa: BLE001
            log.warning("export diagnostic failed: %s", e)
            QMessageBox.warning(self, "导出失败", f"导出诊断摘要失败：{e}")
            return
        finally:
            if db is not None:
                try:
                    db.close()
                except Exception:  # noqa: BLE001
                    pass
        QMessageBox.information(
            self,
            "导出完成",
            f"已导出脱敏诊断摘要：\n{written}\n\n（已排除原始日志、sqlite.db、config.yaml、session.json 与 cookies.txt）",
        )

    def shutdown(self) -> None:
        still_running: set[DoctorScanWorker] = set()
        for w in list(self._active_workers):
            for sig in (w.done, w.failed):
                try:
                    sig.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            try:
                if w.isRunning() and not w.wait(1500):
                    still_running.add(w)
            except RuntimeError:
                pass
        self._active_workers.clear()
        if still_running:
            _ORPHAN_SCAN_WORKERS.update(still_running)
