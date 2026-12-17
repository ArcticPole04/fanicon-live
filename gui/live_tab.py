from __future__ import annotations

"""Live watching / recording tab.

Two things the CLI already did, now reachable without a terminal:

  守望   long-running poller: notice a stream going on air, toast, auto-record
  录制   one-shot: scan the selected communities now, record whatever is live

The tab never touches the network itself; ``WatcherWorker`` / ``RecordNowWorker``
own the FaniconClient. This widget only starts/stops them and reads the
``live_recordings`` table for display.
"""

import datetime as dt
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fanicon_archive.db import Database
from fanicon_archive.live import find_parts_dir_for_recording
from fanicon_archive.util import safe_finite_float

from .icons import ui_icon
from .styles import tokens_for
from .widgets import ElidedLabel, StatusDelegate, make_card, make_hint, make_section_title

log = logging.getLogger("fanicon.gui")

# status -> label
_STATUS_TEXT = {
    "recording": "录制中",
    "completed": "完成",
    "partial": "部分",
    "stopped": "已停止",
    "failed": "失败",
}

# coverage -> label (orthogonal to task completion status)
_COVERAGE_TEXT = {
    "proven": "已证实完整",
    "partial": "部分片段",
    "unknown": "未证实",
}

_STOP_REASON_TEXT = {
    "eof": "流正常结束 (EOF)",
    "manual_stop": "手动停止",
    "limit_seconds": "达到录制时长上限",
    "limit_bytes": "达到录制大小上限",
    "error_exit": "录制进程异常退出",
    "stall_timeout": "拉流超时卡顿",
    "startup_timeout": "起播无数据超时",
    "interrupted": "异常退出中断",
    "manual_merge": "手动补合并中断分片",
    "legacy": "旧版本历史记录",
}


def _safe_finite_dur(val: Any) -> float:
    return safe_finite_float(val, 0.0, min_val=0.0)


def _fmt_coverage_tooltip(row: dict[str, Any]) -> str:
    st = str(row.get("status") or "").strip().lower()
    if st == "recording":
        seq = int(row.get("attempt_seq") or 1)
        lines = ["状态：录制进行中", "完整度将在录制结束并完成分片校验后评估。"]
        if seq > 1:
            lines.append(f"录制尝试：第 {seq} 次（存在重连/补录）")
        return "\n".join(lines)
    cov = str(row.get("coverage") or "unknown").lower()
    cov_lbl = _COVERAGE_TEXT.get(cov, cov or "未证实")
    reason = str(row.get("stop_reason") or "").strip().lower()
    reason_lbl = _STOP_REASON_TEXT.get(reason, reason or "无")
    segs = int(row.get("segments_count") or 0)
    dur = _safe_finite_dur(row.get("media_duration_sec"))
    seq = int(row.get("attempt_seq") or 1)
    lines = [
        f"完整度：{cov_lbl}（{cov.upper()}）",
        f"结束原因：{reason_lbl}",
    ]
    if seq > 1:
        lines.append(f"录制尝试：第 {seq} 次（存在重连/补录）")
    if segs > 0:
        lines.append(f"已写分片：{segs} 个 TS 分片")
    if dur > 0:
        mins, secs = divmod(int(round(dur)), 60)
        hrs, mins = divmod(mins, 60)
        dur_txt = f"{hrs} 时 {mins} 分 {secs} 秒" if hrs else (f"{mins} 分 {secs} 秒" if mins else f"{secs} 秒")
        lines.append(f"实测媒体时长：{dur_txt}")
    if cov == "unknown":
        lines.append("说明：MP4 封装完成不等于已证实整场无缺口。")
    elif cov == "partial":
        lines.append("说明：已知存在中断、重连、限额或手动补合并，仅包含部分片段。")
    err = str(row.get("error") or "").strip()
    if err:
        lines.append(f"备注/错误：{err}")
    return "\n".join(lines)


def _open_path(path: Path) -> None:
    path = Path(path)
    if not path.exists():
        return
    target = path if path.is_dir() else path.parent
    if sys.platform.startswith("win"):
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def _fmt_size(n: Any) -> str:
    try:
        b = float(n or 0)
    except (TypeError, ValueError):
        return "—"
    if b <= 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024 or unit == "GB":
            return f"{b:.0f} {unit}" if unit == "B" else f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} GB"


def _fmt_time(ts: Any) -> str:
    try:
        v = int(ts or 0)
    except (TypeError, ValueError):
        return "—"
    if v <= 0:
        return "—"
    try:
        return dt.datetime.fromtimestamp(v).strftime("%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "—"


def _fmt_duration(start: Any, end: Any) -> str:
    try:
        s, e = int(start or 0), int(end or 0)
    except (TypeError, ValueError):
        return "—"
    if s <= 0 or e <= 0 or e < s:
        return "—"
    secs = e - s
    if secs < 60:
        return f"{secs} 秒"
    if secs < 3600:
        return f"{secs // 60} 分 {secs % 60} 秒"
    return f"{secs // 3600} 时 {(secs % 3600) // 60} 分"


def _build_live_snapshot(db: Database, cfg: dict[str, Any]) -> dict[str, Any]:
    rows = db.list_live_recordings(limit=200)
    stats = db.live_stats()
    fc_names: dict[int, str] = {}
    try:
        for fc_row in db.fetchall("SELECT fanclub_id, name FROM fanclubs"):
            if fc_row["name"]:
                fc_names[int(fc_row["fanclub_id"])] = str(fc_row["name"])
    except Exception:  # noqa: BLE001
        pass

    now_ts = int(time.time())
    live_metrics: dict[int, tuple[int, int]] = {}
    partial_bytes: dict[int, int] = {}
    has_recording_rows = False
    for r in rows:
        st_r = str(r.get("status") or "")
        rid = int(r.get("id") or 0)
        if st_r == "recording":
            has_recording_rows = True
            live_b = int(r.get("bytes") or 0)
            try:
                pdir = find_parts_dir_for_recording(cfg, r, db=db)
                if pdir is not None and pdir.is_dir():
                    live_b = sum(p.stat().st_size for p in pdir.glob("part_*.ts") if p.exists())
            except OSError:
                pass
            started = int(r.get("started_at") or 0)
            live_end = now_ts if started > 0 else 0
            live_metrics[rid] = (live_b, live_end)
        elif st_r == "partial" and int(r.get("bytes") or 0) <= 0:
            try:
                pdir = find_parts_dir_for_recording(cfg, r, db=db)
                if pdir is not None and pdir.is_dir():
                    pb = sum(p.stat().st_size for p in pdir.glob("part_*.ts") if p.exists())
                    if pb > 0:
                        partial_bytes[rid] = pb
            except OSError:
                pass

    return {
        "rows": rows,
        "stats": stats,
        "fc_names": fc_names,
        "live_metrics": live_metrics,
        "partial_bytes": partial_bytes,
        "has_recording_rows": has_recording_rows,
    }


class _LiveTableSnapshotWorker(QThread):
    ready = Signal(object)

    def __init__(self, db_path: Path, tool_root: Path, cfg: dict[str, Any], parent=None) -> None:
        super().__init__(parent)
        self._db_path = db_path
        self._tool_root = tool_root
        self._cfg = dict(cfg)

    def run(self) -> None:
        if not self._db_path.exists():
            return
        db: Database | None = None
        try:
            db = Database(self._db_path, tool_root=self._tool_root)
            snap = _build_live_snapshot(db, self._cfg)
            self.ready.emit(snap)
        except Exception as e:  # noqa: BLE001
            log.debug("live table async refresh failed: %s", e)
        finally:
            if db is not None:
                try:
                    db.close()
                except Exception:  # noqa: BLE001
                    pass


class _LiveProbeConfirmDialog(QDialog):
    """Pre-flight target selector shown before launching manual recording."""

    def __init__(self, targets: list[dict[str, Any]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("预检在播直播 — 确认录制目标")
        self.setMinimumWidth(460)
        self.resize(580, min(520, 230 + 54 * len(targets)))
        owner = getattr(parent, "owner", parent)
        tok = tokens_for(getattr(owner, "theme", "dark"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(ui_icon("broadcast", tok["seg_active_fg"], 24).pixmap(24, 24))
        header.addWidget(logo)
        title = QLabel("选择录制目标")
        title.setObjectName("PageTitle")
        header.addWidget(title)
        header.addStretch()
        self.lbl_selected = QLabel()
        self.lbl_selected.setObjectName("MetaBadge")
        header.addWidget(self.lbl_selected)
        lay.addLayout(header)
        lay.addWidget(make_hint(
            "以下为预检时正在直播的场次。开录前会重新获取播放地址，"
            "若目标已下播会明确报错，不会自动换成其他场次。"
        ))
        self.list_widget = QListWidget(self)
        self.list_widget.setObjectName("ProbeTargets")
        self.list_widget.setAccessibleName("选择需要录制的场次")
        self.list_widget.setAlternatingRowColors(False)
        self.list_widget.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        now = time.time()
        for t in targets:
            st_ts = t.get("started_at")
            if isinstance(st_ts, (int, float)) and st_ts > 0:
                mins = max(0, int((now - float(st_ts)) // 60))
                age = f"已播约 {mins} 分钟"
            else:
                age = "开播时间未知"
            label = (f"{t.get('title') or t.get('card_id')}\n"
                     f"{t.get('fanclub_name') or t.get('fanclub_id')}   ·   "
                     f"ID {t.get('card_id')}   ·   {age}")
            it = QListWidgetItem(label, self.list_widget)
            it.setToolTip(label)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            it.setData(Qt.UserRole, dict(t))
        lay.addWidget(self.list_widget, 1)

        btns = QDialogButtonBox(self)
        self.btn_ok = QPushButton("确认并开始录制")
        self.btn_ok.setObjectName("PrimaryBtn")
        self.btn_ok.setIcon(ui_icon("broadcast", tok["ink_on_accent"], 16))
        btns.addButton(self.btn_ok, QDialogButtonBox.AcceptRole)
        btns.addButton("取消", QDialogButtonBox.RejectRole)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self.list_widget.itemChanged.connect(self._sync_count)
        self._sync_count()

    def _sync_count(self) -> None:
        count = len(self.selected_targets())
        self.lbl_selected.setText(f"已选 {count} / {self.list_widget.count()}")
        self.btn_ok.setEnabled(count > 0)

    def selected_targets(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i in range(self.list_widget.count()):
            it = self.list_widget.item(i)
            if it is not None and it.checkState() == Qt.Checked:
                data = it.data(Qt.UserRole)
                if isinstance(data, dict):
                    out.append(data)
        return out


class LiveTab(QWidget):
    """直播守望 + 录制。持有 MainWindow 引用以复用配置与勾选。"""

    def __init__(self, owner) -> None:
        super().__init__(owner)
        self.owner = owner
        self.watcher = None  # type: ignore[assignment]
        self.recorder = None  # type: ignore[assignment]
        self.prober = None  # type: ignore[assignment]
        self._probe_cfg: dict[str, Any] | None = None
        self._shutting_down: bool = False
        self._db: Database | None = None
        self._db_path: Path | None = None
        self._last_table_sig: Any = None
        self._auth_expired_flag: bool = False
        self._active_rec_flag: bool = False
        self._has_recording_rows: bool = False
        self._refresh_worker: _LiveTableSnapshotWorker | None = None
        self._build()

        self._timer = QTimer(self)
        self._timer.setInterval(4000)
        self._timer.timeout.connect(self._on_poll_timer)
        self._timer.start()

        # 上次异常退出留下的 'recording' 行会在 DB 里永远挂着，启动时收尾
        QTimer.singleShot(600, self._mark_interrupted)

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 8, 16, 10)
        lay.setSpacing(9)

        ctl = make_card()
        cg = QVBoxLayout(ctl)
        cg.setContentsMargins(14, 10, 14, 10)
        cg.setSpacing(8)
        watch = QHBoxLayout()
        watch.addWidget(make_section_title("直播守望"))
        watch.addSpacing(8)
        self.lbl_state = ElidedLabel("未启动")
        self.lbl_state.setObjectName("MetaBadge")
        watch.addWidget(self.lbl_state, 1)
        self.btn_start = QPushButton("启动守望")
        self.btn_start.setObjectName("SuccessBtn")
        self.btn_start.clicked.connect(self.on_start_watch)
        self.btn_stop = QPushButton("停止守望 / 录制")
        self.btn_stop.setObjectName("DangerBtn")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.on_stop)
        self.btn_record = QPushButton("立即录制在播")
        self.btn_record.setToolTip("立即扫描已勾选社区并录制当前在播；如需选择，使用预检录制")
        self.btn_record.clicked.connect(self.on_record_now)
        self.btn_probe = QPushButton("预检录制")
        self.btn_probe.setObjectName("GhostBtn")
        self.btn_probe.setToolTip("先只读预检当前在播直播并勾选确认，开录前重新刷新最新播放地址")
        self.btn_probe.clicked.connect(self.on_probe_and_record)
        self.btn_open_live = QPushButton("打开录制目录")
        self.btn_open_live.setObjectName("GhostBtn")
        self.btn_open_live.clicked.connect(self.on_open_live_dir)
        self.btn_merge_partial = QPushButton("合并选中分片")
        self.btn_merge_partial.setObjectName("GhostBtn")
        self.btn_merge_partial.setEnabled(False)
        self.btn_merge_partial.setToolTip("把状态为「部分」的中断录像一键合并为 MP4")
        self.btn_merge_partial.clicked.connect(self._on_merge_selected)
        self.btn_refresh = QPushButton("刷新列表")
        self.btn_refresh.setObjectName("GhostBtn")
        self.btn_refresh.clicked.connect(lambda: self.refresh_table(force=True))
        watch.addWidget(self.btn_start)
        watch.addWidget(self.btn_stop)
        watch.addSpacing(16)
        watch.addWidget(self.btn_probe)
        watch.addWidget(self.btn_record)
        cg.addLayout(watch)

        opts = QHBoxLayout()
        opts.setSpacing(18)
        opts.addWidget(QLabel("轮询间隔"))
        self.sp_interval = QSpinBox()
        self.sp_interval.setRange(20, 600)
        self.sp_interval.setSuffix(" 秒")
        self.sp_interval.setValue(30)
        self.sp_interval.setMinimumWidth(110)
        opts.addWidget(self.sp_interval)
        self.chk_auto_record = QCheckBox("发现直播自动录制")
        self.chk_auto_record.setChecked(True)
        opts.addWidget(self.chk_auto_record)
        self.chk_toast = QCheckBox("弹系统通知")
        self.chk_toast.setChecked(True)
        opts.addWidget(self.chk_toast)
        opts.addStretch(1)
        cg.addLayout(opts)

        cg.addWidget(make_hint("守望检查「同步」页勾选的社区。预检可先选择场次，立即录制会直接开始。文件保存到 media/_live。"))
        lay.addWidget(ctl)

        head = QHBoxLayout()
        head.addWidget(make_section_title("录制记录"))
        self.lbl_summary = QLabel("")
        self.lbl_summary.setObjectName("PageHint")
        head.addWidget(self.lbl_summary)
        head.addStretch(1)
        head.addWidget(self.btn_merge_partial)
        head.addSpacing(12)
        head.addWidget(self.btn_open_live)
        head.addWidget(self.btn_refresh)
        lay.addLayout(head)

        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels(
            ["状态", "标题", "社区", "大小", "时长", "开始", "完整度"]
        )
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        # The program title gets the flexible column. Bound unusually long
        # community names so neither the title nor coverage is pushed away.
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        hh.resizeSection(2, 146)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(36)
        self.tbl.setIconSize(QSize(14, 14))
        self.tbl.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tbl.setItemDelegateForColumn(0, StatusDelegate(self.tbl, self.owner, {
            "录制中": ("broadcast", "seg_active_fg"), "完成": ("done", "success"),
            "部分": ("pending", "warning"), "已停止": ("skip", "ink_muted"), "失败": ("error", "danger"),
        }))
        self.tbl.setItemDelegateForColumn(6, StatusDelegate(self.tbl, self.owner, {
            "已证实完整": ("done", "success"), "部分片段": ("pending", "warning"),
            "未证实": ("info", "ink_muted"),
        }))
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setShowGrid(False)
        self.tbl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tbl.doubleClicked.connect(self._on_row_activated)
        self.tbl.itemSelectionChanged.connect(self._sync_merge_btn)
        self.tbl.customContextMenuRequested.connect(self._on_table_context_menu)
        lay.addWidget(self.tbl, 1)

        lay.addWidget(
            make_hint(
                "双击某行打开所在文件夹。「完成」仅表示 MP4 封装可播放，是否整场录全以「完整度」列为准。"
                "录制中异常退出会留下「部分」记录，选中后点「合并选中分片」或右键即可合并为 MP4。"
            )
        )
        self.refresh_table()

    # ------------------------------------------------------------------ db
    def _ensure_db(self) -> Database | None:
        root = Path(getattr(self.owner, "root", "."))
        try:
            cfg = self.owner.cfg or {}
            db_path = Path(cfg.get("db_path") or (root / "sqlite.db"))
            try:
                resolved = db_path.resolve()
            except OSError:
                resolved = db_path
            if self._db is not None and self._db_path == resolved:
                return self._db
            if self._db is not None:
                try:
                    self._db.close()
                except Exception:  # noqa: BLE001
                    pass
                self._db = None
                self._db_path = None
            if not db_path.exists():
                return None
            self._db = Database(db_path, tool_root=root)
            self._db_path = resolved
            return self._db
        except Exception as e:  # noqa: BLE001
            log.debug("live tab db open failed: %s", e)
            return None

    def sync_from_cfg(self, cfg: dict[str, Any]) -> None:
        live = cfg.get("live") or {}
        ntf = cfg.get("notify") or {}
        try:
            self.sp_interval.setValue(max(20, min(600, int(live.get("poll_seconds") or 30))))
        except (TypeError, ValueError):
            pass
        self.chk_auto_record.setChecked(bool(live.get("auto_record", True)))
        self.chk_toast.setChecked(bool(ntf.get("toast", True)))

    def _mark_interrupted(self) -> None:
        db = self._ensure_db()
        if db is None:
            return
        try:
            n = db.mark_live_interrupted()
            if n:
                log.info("live: %s 条上次未收尾的录制已标记为「部分」", n)
        except Exception as e:  # noqa: BLE001
            log.debug("mark_live_interrupted failed: %s", e)

    @Slot()
    def _on_poll_timer(self) -> None:
        if self.isVisible():
            self.refresh_table_async()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_table_async()

    def refresh_table_async(self, *, force: bool = False) -> None:
        if self._alive(self._refresh_worker):
            return
        root = Path(getattr(self.owner, "root", "."))
        cfg = getattr(self.owner, "cfg", None) or {}
        db_path = Path(cfg.get("db_path") or (root / "sqlite.db"))
        if not db_path.exists():
            return
        w = _LiveTableSnapshotWorker(db_path, root, cfg)
        self._refresh_worker = w
        w.ready.connect(lambda snap, f=force: self._apply_table_snapshot(snap, force=f))

        def _cleanup() -> None:
            if self._refresh_worker is w:
                self._refresh_worker = None
            w.deleteLater()

        w.finished.connect(_cleanup)
        w.start()

    @Slot()
    def refresh_table(self, *, force: bool = False) -> None:
        db = self._ensure_db()
        if db is None:
            return
        cfg = getattr(self.owner, "cfg", None) or {}
        try:
            snap = _build_live_snapshot(db, cfg)
        except Exception as e:  # noqa: BLE001
            log.debug("live table refresh failed: %s", e)
            return
        self._apply_table_snapshot(snap, force=force)

    def _apply_table_snapshot(self, snap: Any, *, force: bool = False) -> None:
        if not isinstance(snap, dict):
            return
        rows = snap["rows"]
        stats = snap["stats"]
        fc_names = snap["fc_names"]
        live_metrics = snap["live_metrics"]
        partial_bytes = snap["partial_bytes"]
        self._has_recording_rows = bool(snap.get("has_recording_rows"))

        sig = (
            tuple(
                (
                    r.get("id"),
                    r.get("status"),
                    live_metrics[int(r.get("id") or 0)][0]
                    if int(r.get("id") or 0) in live_metrics
                    else partial_bytes.get(int(r.get("id") or 0), r.get("bytes")),
                    (live_metrics[int(r.get("id") or 0)][1] // 4)
                    if int(r.get("id") or 0) in live_metrics
                    else r.get("finished_at"),
                    r.get("error"),
                    r.get("local_path"),
                    r.get("coverage"),
                    r.get("stop_reason"),
                    r.get("segments_count"),
                    round(_safe_finite_dur(r.get("media_duration_sec")), 1),
                    fc_names.get(int(r["fanclub_id"]), "") if r.get("fanclub_id") is not None else "",
                )
                for r in rows
            ),
            tuple(sorted(stats.items())),
        )
        if not force and sig == self._last_table_sig:
            return
        self._last_table_sig = sig

        prev_rec_id = self._selected_rec_id()
        self.tbl.setRowCount(0)
        selected_row = -1
        for r in rows:
            row = self.tbl.rowCount()
            self.tbl.insertRow(row)
            rid = int(r.get("id") or 0)
            if prev_rec_id is not None and rid == prev_rec_id:
                selected_row = row
            st = str(r.get("status") or "")
            tip = _fmt_coverage_tooltip(r)
            status_item = QTableWidgetItem(_STATUS_TEXT.get(st, st or "—"))
            status_item.setToolTip(tip)
            self.tbl.setItem(row, 0, status_item)
            title = str(r.get("title") or "") or str(r.get("card_id") or "")
            if st == "failed" and r.get("error"):
                title = f"{title}  ({str(r.get('error'))[:60]})"
            title_item = QTableWidgetItem(title)
            title_item.setToolTip(title)
            self.tbl.setItem(row, 1, title_item)
            fid = r.get("fanclub_id")
            fc_label = fc_names.get(int(fid), str(fid)) if fid is not None else ""
            community = QTableWidgetItem(fc_label)
            community.setToolTip(fc_label)
            self.tbl.setItem(row, 2, community)
            disp_bytes = live_metrics[rid][0] if rid in live_metrics else partial_bytes.get(rid, r.get("bytes"))
            disp_end = live_metrics[rid][1] if rid in live_metrics else r.get("finished_at")
            self.tbl.setItem(row, 3, QTableWidgetItem(_fmt_size(disp_bytes)))
            self.tbl.setItem(
                row,
                4,
                QTableWidgetItem(_fmt_duration(r.get("started_at"), disp_end)),
            )
            self.tbl.setItem(row, 5, QTableWidgetItem(_fmt_time(r.get("started_at"))))
            cov = str(r.get("coverage") or "unknown").lower()
            cov_text = "—" if st == "recording" else _COVERAGE_TEXT.get(cov, cov or "未证实")
            cov_item = QTableWidgetItem(cov_text)
            cov_item.setToolTip(tip)
            self.tbl.setItem(row, 6, cov_item)
            # stash local_path on UserRole and full row dict on UserRole+1
            status_item.setData(Qt.UserRole, str(r.get("local_path") or ""))
            status_item.setData(Qt.UserRole + 1, dict(r))

        if selected_row >= 0:
            self.tbl.selectRow(selected_row)
        self._sync_merge_btn()

        total = sum(v for k, v in stats.items() if k != "bytes")
        total_bytes = (
            int(stats.get("bytes") or 0)
            + sum(v[0] for v in live_metrics.values())
            + sum(partial_bytes.values())
        )
        self.lbl_summary.setText(f"共 {total} 条 · {_fmt_size(total_bytes)}")

    def _selected_rec_row(self) -> dict[str, Any] | None:
        row = self.tbl.currentRow()
        if row < 0:
            return None
        it = self.tbl.item(row, 0)
        data = it.data(Qt.UserRole + 1) if it is not None else None
        return data if isinstance(data, dict) else None

    def _selected_rec_id(self) -> int | None:
        data = self._selected_rec_row()
        if not data or data.get("id") is None:
            return None
        return int(data["id"])

    @Slot()
    def _sync_merge_btn(self) -> None:
        rec = self._selected_rec_row()
        busy = bool(getattr(self.owner, "_busy", False))
        self.btn_merge_partial.setEnabled(bool(not busy and rec and rec.get("status") == "partial"))

    @Slot()
    def _on_merge_selected(self) -> None:
        rec = self._selected_rec_row()
        if not rec or rec.get("status") != "partial":
            return
        if hasattr(self.owner, "on_merge_live_partial"):
            self.owner.on_merge_live_partial(rec)

    def _open_rel_path(self, rel: str) -> None:
        if not rel:
            return
        try:
            p = Path(rel)
            if not p.is_absolute():
                p = Path(getattr(self.owner, "root", ".")) / p
            _open_path(p)
        except Exception as e:  # noqa: BLE001
            log.debug("open live file failed: %s", e)

    def _on_table_context_menu(self, pos) -> None:
        idx = self.tbl.indexAt(pos)
        if not idx.isValid():
            return
        self.tbl.selectRow(idx.row())
        rec = self._selected_rec_row()
        if not rec:
            return
        busy = bool(getattr(self.owner, "_busy", False))
        rel_path = str(rec.get("local_path") or "")
        menu = QMenu(self)
        act_merge = QAction("合并分片为 MP4", self)
        act_merge.setEnabled(not busy and rec.get("status") == "partial")
        act_merge.triggered.connect(self._on_merge_selected)
        act_open = QAction("打开所在目录", self)
        act_open.setEnabled(bool(rel_path))
        act_open.triggered.connect(lambda: self._open_rel_path(rel_path))
        menu.addAction(act_merge)
        menu.addAction(act_open)
        menu.exec(self.tbl.viewport().mapToGlobal(pos))

    @Slot()
    def _on_row_activated(self, index) -> None:
        try:
            item = self.tbl.item(index.row(), 0)
            rel = item.data(Qt.UserRole) if item else ""
            if not rel:
                return
            p = Path(rel)
            if not p.is_absolute():
                p = Path(getattr(self.owner, "root", ".")) / p
            _open_path(p)
        except Exception as e:  # noqa: BLE001
            log.debug("open live file failed: %s", e)

    # ------------------------------------------------------------------ cfg
    def _job_cfg(self) -> dict[str, Any] | None:
        try:
            cfg = self.owner._persist_cfg()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "配置", str(e))
            return None
        cfg["live"] = {
            "poll_seconds": int(self.sp_interval.value()),
            "page_limit": int((cfg.get("live") or {}).get("page_limit") or 1),
            "auto_record": self.chk_auto_record.isChecked(),
            "segment_seconds": int((cfg.get("live") or {}).get("segment_seconds") or 10),
            "max_bytes": int((cfg.get("live") or {}).get("max_bytes") or 0),
            "max_record_seconds": int((cfg.get("live") or {}).get("max_record_seconds") or 0),
        }
        cfg["notify"] = dict(cfg.get("notify") or {})
        cfg["notify"]["toast"] = self.chk_toast.isChecked()

        fids = self.owner._selected_fanclub_ids()
        if fids:
            cfg["fanclub_ids"] = fids
        return cfg

    def _running(self) -> bool:
        for w in (self.watcher, self.recorder, self.prober):
            if w is not None:
                try:
                    if w.isRunning():
                        return True
                except RuntimeError:
                    pass
        return False

    def _notify_owner_tray(self) -> None:
        fn = getattr(self.owner, "_refresh_tray_state", None)
        if callable(fn):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def is_watching(self) -> bool:
        return self._alive(self.watcher)

    def is_auth_expired(self) -> bool:
        return bool(self._auth_expired_flag)

    def has_active_recording(self) -> bool:
        if self._alive(self.recorder):
            return True
        if not self._alive(self.watcher):
            return False
        return bool(self._active_rec_flag or self._has_recording_rows)

    # ------------------------------------------------------------------ actions
    @Slot()
    def on_start_watch(self) -> None:
        if self._running():
            QMessageBox.information(self, "直播", "守望或录制已在运行。")
            return
        cfg = self._job_cfg()
        if cfg is None:
            return
        from .workers import WatcherWorker

        w = WatcherWorker(cfg)
        w.event.connect(self._on_event)
        w.done.connect(self._on_watch_done)
        w.failed.connect(self._on_failed)
        w.finished.connect(lambda w_ref=w: self._clear_worker("watcher", w_ref))
        w.finished.connect(w.deleteLater)
        self.watcher = w
        self._auth_expired_flag = False
        self._active_rec_flag = False
        self.btn_start.setEnabled(False)
        self.btn_record.setEnabled(False)
        self.btn_probe.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.lbl_state.setText(f"守望中 · 每 {self.sp_interval.value()} 秒轮询")
        self.owner._set_status("直播守望已启动")
        log.info("live watch started")
        self._notify_owner_tray()
        w.start()

    def _start_record_worker(
        self,
        cfg: dict[str, Any],
        *,
        selected_targets: list[dict[str, Any]] | None = None,
        verify_targets: bool = False,
    ) -> None:
        from .workers import RecordNowWorker

        w = RecordNowWorker(
            cfg,
            selected_targets=selected_targets,
            verify_targets=verify_targets,
        )
        w.event.connect(self._on_event)
        w.done.connect(self._on_record_done)
        w.failed.connect(self._on_failed)
        w.finished.connect(lambda w_ref=w: self._clear_worker("recorder", w_ref))
        w.finished.connect(w.deleteLater)
        self.recorder = w
        self._active_rec_flag = True
        self.btn_start.setEnabled(False)
        self.btn_record.setEnabled(False)
        self.btn_probe.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.lbl_state.setText("正在刷新目标并启动录制…" if verify_targets else "扫描在播直播…")
        self.owner._set_status("正在刷新目标并启动录制" if verify_targets else "正在扫描在播直播")
        log.info("live record-now started (verify_targets=%s)", verify_targets)
        self._notify_owner_tray()
        w.start()

    @Slot()
    def on_record_now(self) -> None:
        if self._running():
            QMessageBox.information(self, "直播", "守望或录制已在运行。")
            return
        cfg = self._job_cfg()
        if cfg is None:
            return
        self._start_record_worker(cfg)

    @Slot()
    def on_probe_and_record(self) -> None:
        if self._running():
            QMessageBox.information(self, "直播", "守望、预检或录制已在运行。")
            return
        cfg = self._job_cfg()
        if cfg is None:
            return
        from .workers import LiveProbeWorker

        self._probe_cfg = cfg
        w = LiveProbeWorker(cfg)
        w.done.connect(self._on_probe_done)
        w.failed.connect(self._on_probe_failed)
        w.finished.connect(lambda w_ref=w: self._clear_worker("prober", w_ref))
        w.finished.connect(w.deleteLater)
        self.prober = w
        self.btn_start.setEnabled(False)
        self.btn_record.setEnabled(False)
        self.btn_probe.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.lbl_state.setText("正在预检在播直播…")
        self.owner._set_status("正在预检在播直播")
        log.info("live pre-flight probe started")
        w.start()

    @Slot(object)
    def _on_probe_done(self, targets_obj: object) -> None:
        self.prober = None
        cfg = self._probe_cfg
        self._probe_cfg = None
        if self._shutting_down:
            return
        if isinstance(targets_obj, dict):
            cancelled = bool(targets_obj.get("cancelled", False))
            raw_targets = targets_obj.get("targets")
            targets = raw_targets if isinstance(raw_targets, list) else []
        else:
            cancelled = False
            targets = targets_obj if isinstance(targets_obj, list) else []
        if cancelled:
            self._reset_buttons("预检已取消")
            return
        self._reset_buttons("预检完成")
        if not targets:
            self.lbl_state.setText("当前没有在播的直播")
            QMessageBox.information(self, "预检结果", "预检完成：当前没有正在直播的流。")
            return
        dlg = _LiveProbeConfirmDialog(targets, self)
        if dlg.exec() != QDialog.Accepted or self._shutting_down:
            self.lbl_state.setText("已取消录制")
            return
        chosen = dlg.selected_targets()
        if not chosen:
            self.lbl_state.setText("未勾选任何录制目标")
            return
        if self._running():
            QMessageBox.information(self, "直播", "守望或录制已在运行，请先停止后再启动。")
            return
        if cfg is None:
            cfg = self._job_cfg()
            if cfg is None:
                return
        self._start_record_worker(cfg, selected_targets=chosen, verify_targets=True)

    @Slot(str)
    def _on_probe_failed(self, msg: str) -> None:
        self.prober = None
        self._probe_cfg = None
        self._reset_buttons("未启动")
        self.owner._set_status(f"直播预检失败: {msg}")
        log.error("live probe failed: %s", msg)
        QMessageBox.warning(self, "直播预检失败", msg)

    @Slot()
    def on_stop(self) -> None:
        w = self.watcher if self._alive(self.watcher) else (self.recorder if self._alive(self.recorder) else self.prober)
        if w is None:
            return
        try:
            w.request_cancel()
        except Exception:  # noqa: BLE001
            pass
        self.lbl_state.setText("正在停止…")
        self.owner._set_status("正在停止直播任务…")
        self.btn_stop.setEnabled(False)

    @staticmethod
    def _alive(w) -> bool:
        if w is None:
            return False
        try:
            return bool(w.isRunning())
        except RuntimeError:
            return False

    @Slot(str, object)
    def _on_event(self, kind: str, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        if kind == "watch_start":
            names = data.get("fanclubs") or []
            self.lbl_state.setText(f"守望中 · {len(names)} 个社区")
            log.info("watch: %s 个社区 %s", len(names), names)
        elif kind == "live_start":
            fc = data.get("fanclub") or ""
            title = data.get("title") or ""
            self.lbl_state.setText(f"检测到直播：{fc} / {title}")
            self.owner._set_status(f"直播开播：{fc}")
            log.info("LIVE: %s / %s", fc, title)
            self.refresh_table()
            self._notify_owner_tray()
        elif kind == "record_start":
            title = data.get("title") or data.get("card_id") or ""
            self._active_rec_flag = True
            self.lbl_state.setText(f"录制中：{title}")
            log.info("recording: %s", title)
            self.refresh_table()
            self._notify_owner_tray()
        elif kind == "login":
            log.info("live worker logged in as %s", data.get("user"))
        elif kind == "live_error":
            err = str(data.get("error") or "直播录制异常")
            self._active_rec_flag = False
            self.lbl_state.setText(f"自动录制已停用：{err[:60]}")
            self.owner._set_status(f"直播录制错误：{err[:60]}")
            self._notify_owner_tray()
            QMessageBox.warning(self, "直播录制错误", err)
        elif kind == "record_partial_warning":
            err = str(data.get("error") or "部分录制目标已失效")
            log.warning("live partial record warning: %s", err)
            self.owner._set_status("部分目标已失效，其余目标继续录制")
            QMessageBox.warning(self, "部分目标未启动", err)
        elif kind == "auth_expired":
            self._auth_expired_flag = True
            self.lbl_state.setText("告警：登录会话已过期，请到「账号登录」重新登录或更新 Cookie")
            self.owner._set_status("守望告警：登录会话已过期")
            self._notify_owner_tray()
        elif kind == "auth_recovered":
            self._auth_expired_flag = False
            self.lbl_state.setText("守望中（会话已恢复正常）")
            self.owner._set_status("守望会话已恢复")
            self._notify_owner_tray()

    @Slot(object)
    def _on_watch_done(self, summary: object) -> None:
        self.watcher = None
        self._auth_expired_flag = False
        self._active_rec_flag = False
        self._reset_buttons("守望已停止")
        log.info("live watch stopped: %s", summary)
        self.refresh_table()
        self._notify_owner_tray()

    @Slot(object)
    def _on_record_done(self, summary: object) -> None:
        data = summary if isinstance(summary, dict) else {}
        self.recorder = None
        self._active_rec_flag = False
        if data.get("empty"):
            self._reset_buttons("当前没有在播的直播")
            QMessageBox.information(self, "直播", "扫描完成：当前没有正在直播的流。")
        else:
            self._reset_buttons("录制已结束")
        self.refresh_table()
        self._notify_owner_tray()

    @Slot(str)
    def _on_failed(self, msg: str) -> None:
        self.watcher = None
        self.recorder = None
        self._auth_expired_flag = False
        self._active_rec_flag = False
        self._reset_buttons("未启动")
        self.owner._set_status(f"直播任务失败: {msg}")
        log.error("live worker failed: %s", msg)
        QMessageBox.warning(self, "直播任务失败", msg)
        self.refresh_table()
        self._notify_owner_tray()

    def _reset_buttons(self, state: str) -> None:
        self.btn_start.setEnabled(True)
        self.btn_record.setEnabled(True)
        self.btn_probe.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.lbl_state.setText(state)
        self.owner._set_status(state)

    @Slot()
    def on_open_live_dir(self) -> None:
        try:
            cfg = self.owner.cfg or {}
            media = Path(cfg.get("media_dir") or (Path(self.owner.root) / "media"))
            target = media / "_live"
            target.mkdir(parents=True, exist_ok=True)
            _open_path(target)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "打开失败", str(e))

    def _clear_worker(self, attr: str, worker: object) -> None:
        if getattr(self, attr, None) is worker:
            setattr(self, attr, None)

    # ------------------------------------------------------------------ lifecycle
    def shutdown(self) -> None:
        """Called from MainWindow.closeEvent so ffmpeg children are not orphaned."""
        from .workers import retain_orphan_worker

        self._shutting_down = True
        try:
            self._timer.stop()
        except Exception:  # noqa: BLE001
            pass
        for attr in ("watcher", "recorder", "prober"):
            w = getattr(self, attr, None)
            if w is None:
                continue
            if attr == "prober":
                for sig in (getattr(w, "done", None), getattr(w, "failed", None)):
                    if sig is not None:
                        try:
                            sig.disconnect()
                        except Exception:  # noqa: BLE001
                            pass
            try:
                w.request_cancel()
                if w.isRunning() and not w.wait(5000):
                    retain_orphan_worker(w)
            except Exception:  # noqa: BLE001
                pass
            setattr(self, attr, None)
        rw = self._refresh_worker
        if rw is not None:
            try:
                rw.ready.disconnect()
            except Exception:  # noqa: BLE001
                pass
            try:
                if rw.isRunning() and not rw.wait(1500):
                    retain_orphan_worker(rw)
            except Exception:  # noqa: BLE001
                pass
            self._refresh_worker = None
        if self._db is not None:
            try:
                self._db.close()
            except Exception:  # noqa: BLE001
                pass
            self._db = None
