"""Offline static HTML & Markdown archive exporter for Fanicon SQLite databases."""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .cancel import CancelToken
from .db import Database
from .search import extract_card_fields, extract_message_fields, parse_ts
from .util import resolve_under_root, safe_name


@dataclass
class ExportOptions:
    out_dir: Path
    fmt: str = "html"  # html | md
    fanclub_ids: list[int] | None = None
    include_timeline: bool = True
    include_group_chat: bool = True
    include_talk: bool = True
    include_topic: bool = True
    include_live: bool = True
    icon_only: bool = False
    page_size: int = 2000


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _quote_rel_path(rel_path: str) -> str:
    """Percent-encode each path segment while preserving '/' and '.'/'..'."""
    return "/".join(
        urllib.parse.quote(seg, safe="") if seg not in ("", ".", "..") else seg
        for seg in str(rel_path or "").split("/")
    )


def _esc_md_html(val: Any) -> str:
    """Escape angle brackets in Markdown prose so raw HTML tags cannot execute."""
    s = "" if val is None else str(val)
    return s.replace("<", "&lt;").replace(">", "&gt;")


def _esc_md_label(val: Any) -> str:
    """Escape Markdown link labels and headings against HTML/bracket injection."""
    return _esc_md_html(val).replace("[", "\\[").replace("]", "\\]")


def _safe_href_url(url: str) -> str:
    s = (url or "").strip()
    low = s.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return s
    return ""


def _rel_media_url(abs_media: Path, from_file: Path) -> str:
    """Return a URL-encoded relative link (falling back to file:// URI across drives)."""
    try:
        rel = os.path.relpath(str(abs_media), str(from_file.parent))
        parts = Path(rel).parts
        return "/".join(urllib.parse.quote(p, safe="") if p not in (".", "..") else p for p in parts)
    except ValueError:
        try:
            return abs_media.resolve().as_uri()
        except Exception:
            return ""


def _group_media_for_render(
    media_rows: list[dict[str, Any]],
    tool_root: Path,
) -> dict[str, Any]:
    """Classify media rows; pair 'thumb' as video poster when video/live exists."""
    images: list[dict[str, Any]] = []
    thumbs: list[dict[str, Any]] = []
    videos: list[dict[str, Any]] = []
    audios: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []

    for mr in media_rows:
        lp = str(mr.get("local_path") or "")
        abs_p = resolve_under_root(lp, tool_root) if lp else None
        exists = bool(abs_p and abs_p.is_file())
        kind = str(mr.get("media_kind") or "").lower()
        item = {
            "kind": kind,
            "local_path": lp,
            "abs_path": abs_p,
            "exists": exists,
            "name": abs_p.name if abs_p is not None else Path(lp).name,
        }
        if kind in ("video", "live"):
            videos.append(item)
        elif kind == "thumb":
            thumbs.append(item)
        elif kind in ("image", "profile", "cover", "avatar"):
            images.append(item)
        elif kind == "voice":
            audios.append(item)
        else:
            others.append(item)

    poster_item: dict[str, Any] | None = None
    if videos and thumbs:
        for th in thumbs:
            if th["exists"]:
                poster_item = th
                break
    elif thumbs:
        # No video row -> treat thumb as a normal image
        images.extend(thumbs)

    return {
        "images": images,
        "videos": videos,
        "audios": audios,
        "others": others,
        "poster": poster_item,
    }


_STYLE_CSS = """\
:root {
  --bg: #0f1218;
  --surface: #171b24;
  --surface2: #1e2430;
  --border: #2a3140;
  --text: #e8ecf4;
  --muted: #98a2b3;
  --accent: #3d6df0;
  --accent-soft: rgba(61, 109, 240, 0.16);
  --icon-bg: #1e2d4a;
  --icon-border: #3d6df0;
  --mgr-bg: #2a2438;
  --mgr-border: #8b5cf6;
  --shadow: 0 6px 24px rgba(0, 0, 0, 0.32);
}
html[data-theme="light"] {
  --bg: #f4f6fa;
  --surface: #ffffff;
  --surface2: #eef2f8;
  --border: #d8e0ec;
  --text: #161b26;
  --muted: #5b657a;
  --accent: #2b5ce0;
  --accent-soft: rgba(43, 92, 224, 0.10);
  --icon-bg: #eaf0ff;
  --icon-border: #2b5ce0;
  --mgr-bg: #f4efff;
  --mgr-border: #7c3aed;
  --shadow: 0 4px 16px rgba(15, 23, 42, 0.08);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", "Hiragino Sans", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.6;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 50;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 10px 20px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  box-shadow: var(--shadow);
}
.crumbs { display: flex; align-items: center; gap: 6px; font-weight: 600; font-size: 14px; }
.spacer { flex: 1 1 auto; }
.tools { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.filter-input {
  background: var(--surface2);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 6px 14px;
  font-size: 13px;
  min-width: 190px;
  outline: none;
}
.filter-input:focus { border-color: var(--accent); }
.pill {
  background: var(--surface2);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  cursor: pointer;
}
.pill.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
  font-weight: 600;
}
.container { max-width: 980px; margin: 22px auto 60px; padding: 0 18px; }
.page-head { margin-bottom: 18px; }
.page-head h1 { margin: 0 0 4px; font-size: 22px; }
.muted { color: var(--muted); font-size: 13px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; }
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
  margin-bottom: 14px;
  box-shadow: var(--shadow);
}
.card-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.author { font-weight: 600; font-size: 14px; }
.badge {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.badge.mgr { background: var(--mgr-bg); color: var(--mgr-border); }
.badge.pin { background: rgba(245, 158, 11, 0.16); color: #f59e0b; }
.card-title { font-size: 16px; font-weight: 600; margin: 4px 0 8px; }
.card-body { white-space: pre-wrap; word-break: break-word; font-size: 14px; }
.card-foot { margin-top: 10px; display: flex; gap: 14px; flex-wrap: wrap; font-size: 12px; color: var(--muted); }
.media-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px;
  margin-top: 10px;
}
.media-img {
  width: 100%;
  max-height: 280px;
  object-fit: cover;
  border-radius: 8px;
  border: 1px solid var(--border);
  cursor: zoom-in;
  background: var(--surface2);
}
.media-video {
  width: 100%;
  max-height: 460px;
  border-radius: 8px;
  margin-top: 10px;
  background: #000;
}
.media-audio { width: 100%; margin-top: 8px; }
.missing {
  display: inline-block;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px dashed var(--border);
  color: var(--muted);
  font-size: 12px;
  margin-top: 6px;
}
.date-sep {
  text-align: center;
  margin: 18px 0 10px;
  font-size: 12px;
  color: var(--muted);
}
.date-sep span {
  background: var(--surface2);
  padding: 3px 12px;
  border-radius: 999px;
  border: 1px solid var(--border);
}
.msg-row { display: flex; flex-direction: column; align-items: flex-start; margin-bottom: 10px; }
.msg-row.is-icon { align-items: flex-end; }
.bubble {
  max-width: 82%;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 10px 14px;
}
.msg-row.is-icon .bubble { background: var(--icon-bg); border-color: var(--icon-border); }
.msg-row.is-mgr .bubble { background: var(--mgr-bg); border-color: var(--mgr-border); }
.msg-meta { display: flex; gap: 6px; align-items: center; margin-bottom: 4px; font-size: 12px; color: var(--muted); }
.msg-body { white-space: pre-wrap; word-break: break-word; font-size: 14px; }
.reply-tag { font-size: 11px; color: var(--muted); margin-bottom: 4px; }
.pager { display: flex; align-items: center; justify-content: center; gap: 10px; margin: 20px 0; flex-wrap: wrap; }
.pager a, .pager span.cur {
  padding: 5px 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
  font-size: 13px;
}
.pager span.cur { border-color: var(--accent); background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.lightbox {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.88);
  display: none;
  align-items: center;
  justify-content: center;
  z-index: 1000;
  padding: 24px;
}
.lightbox.open { display: flex; }
.lightbox img { max-width: 92vw; max-height: 88vh; border-radius: 8px; box-shadow: 0 10px 40px rgba(0,0,0,0.6); }
.lb-btn {
  position: fixed;
  top: 50%;
  transform: translateY(-50%);
  background: rgba(255,255,255,0.14);
  color: #fff;
  border: none;
  border-radius: 999px;
  width: 42px;
  height: 42px;
  font-size: 20px;
  cursor: pointer;
}
.lb-prev { left: 18px; }
.lb-next { right: 18px; }
.lb-close { top: 20px; right: 20px; transform: none; }
"""

_APP_JS = """\
(function () {
  var root = document.documentElement;
  var saved = localStorage.getItem("fanicon_archive_theme");
  if (saved === "light" || saved === "dark") {
    root.setAttribute("data-theme", saved);
  }

  var btnTheme = document.getElementById("btnTheme");
  if (btnTheme) {
    btnTheme.addEventListener("click", function () {
      var cur = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      root.setAttribute("data-theme", cur);
      localStorage.setItem("fanicon_archive_theme", cur);
    });
  }

  var kwInput = document.getElementById("filterInput");
  var btnIcon = document.getElementById("btnIconOnly");
  var btnMedia = document.getElementById("btnMediaOnly");
  var iconOnly = false;
  var mediaOnly = false;

  function applyFilters() {
    var kw = (kwInput ? kwInput.value : "").trim().toLowerCase();
    var items = document.querySelectorAll("[data-item]");
    for (var i = 0; i < items.length; i++) {
      var el = items[i];
      var role = el.getAttribute("data-role") || "";
      var hasMedia = el.getAttribute("data-has-media") === "1";
      var txt = (el.getAttribute("data-text") || el.textContent || "").toLowerCase();
      var ok = true;
      if (kw && txt.indexOf(kw) === -1) ok = false;
      if (iconOnly && role !== "icon" && role !== "manager") ok = false;
      if (mediaOnly && !hasMedia) ok = false;
      el.style.display = ok ? "" : "none";
    }
  }

  if (kwInput) kwInput.addEventListener("input", applyFilters);
  if (btnIcon) {
    btnIcon.addEventListener("click", function () {
      iconOnly = !iconOnly;
      btnIcon.classList.toggle("active", iconOnly);
      applyFilters();
    });
  }
  if (btnMedia) {
    btnMedia.addEventListener("click", function () {
      mediaOnly = !mediaOnly;
      btnMedia.classList.toggle("active", mediaOnly);
      applyFilters();
    });
  }

  // Lightbox
  var lb = document.getElementById("lightbox");
  var lbImg = document.getElementById("lbImg");
  var imgs = Array.prototype.slice.call(document.querySelectorAll(".media-img"));
  var lbIdx = -1;

  function showLb(idx) {
    if (!lb || !lbImg || idx < 0 || idx >= imgs.length) return;
    lbIdx = idx;
    lbImg.src = imgs[idx].src;
    lb.classList.add("open");
  }
  function closeLb() {
    if (lb) lb.classList.remove("open");
    lbIdx = -1;
  }
  imgs.forEach(function (img, i) {
    img.addEventListener("click", function () { showLb(i); });
  });
  var prevBtn = document.getElementById("lbPrev");
  var nextBtn = document.getElementById("lbNext");
  var closeBtn = document.getElementById("lbClose");
  if (prevBtn) prevBtn.addEventListener("click", function (e) { e.stopPropagation(); if (imgs.length) showLb((lbIdx - 1 + imgs.length) % imgs.length); });
  if (nextBtn) nextBtn.addEventListener("click", function (e) { e.stopPropagation(); if (imgs.length) showLb((lbIdx + 1) % imgs.length); });
  if (closeBtn) closeBtn.addEventListener("click", closeLb);
  if (lb) lb.addEventListener("click", function (e) { if (e.target === lb) closeLb(); });
  document.addEventListener("keydown", function (e) {
    if (!lb || !lb.classList.contains("open")) return;
    if (e.key === "Escape") closeLb();
    else if (e.key === "ArrowLeft" && imgs.length) showLb((lbIdx - 1 + imgs.length) % imgs.length);
    else if (e.key === "ArrowRight" && imgs.length) showLb((lbIdx + 1) % imgs.length);
  });
})();
"""


def _html_shell(
    *,
    title: str,
    crumbs: list[tuple[str, str]],
    assets_rel: str,
    body_html: str,
    show_filters: bool = False,
    show_icon_toggle: bool = False,
) -> str:
    crumb_parts = []
    for i, (label, href) in enumerate(crumbs):
        if i > 0:
            crumb_parts.append('<span class="muted">/</span>')
        if href:
            crumb_parts.append(f'<a href="{_esc(href)}">{_esc(label)}</a>')
        else:
            crumb_parts.append(f"<span>{_esc(label)}</span>")

    filter_html = ""
    if show_filters:
        icon_btn = (
            '<button type="button" class="pill" id="btnIconOnly">只看艺人 / 运营</button>'
            if show_icon_toggle
            else ""
        )
        filter_html = (
            '<input id="filterInput" class="filter-input" type="search" placeholder="页内筛选关键词…">'
            f"{icon_btn}"
            '<button type="button" class="pill" id="btnMediaOnly">只看含媒体</button>'
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)}</title>
<link rel="stylesheet" href="{_esc(assets_rel)}/style.css">
</head>
<body>
<header class="topbar">
  <nav class="crumbs">{"".join(crumb_parts)}</nav>
  <div class="spacer"></div>
  <div class="tools">
    {filter_html}
    <button type="button" class="pill" id="btnTheme">深色 / 浅色</button>
  </div>
</header>
<main class="container">
{body_html}
</main>
<div class="lightbox" id="lightbox">
  <button type="button" class="lb-btn lb-close" id="lbClose">×</button>
  <button type="button" class="lb-btn lb-prev" id="lbPrev">‹</button>
  <img id="lbImg" src="" alt="preview">
  <button type="button" class="lb-btn lb-next" id="lbNext">›</button>
</div>
<script src="{_esc(assets_rel)}/app.js"></script>
</body>
</html>
"""


def _render_media_html(grouped: dict[str, Any], out_file: Path) -> str:
    parts: list[str] = []
    imgs = grouped["images"]
    if imgs:
        parts.append('<div class="media-grid">')
        for im in imgs:
            if im["exists"] and im["abs_path"] is not None:
                url = _rel_media_url(im["abs_path"], out_file)
                parts.append(f'<img class="media-img" loading="lazy" src="{_esc(url)}" alt="{_esc(im["name"])}">')
            else:
                parts.append(f'<div class="missing">本地文件缺失：{_esc(im["name"])}</div>')
        parts.append("</div>")

    poster = grouped.get("poster")
    poster_url = (
        _rel_media_url(poster["abs_path"], out_file)
        if poster and poster.get("exists") and poster.get("abs_path") is not None
        else ""
    )
    for idx, vid in enumerate(grouped["videos"]):
        if vid["exists"] and vid["abs_path"] is not None:
            url = _rel_media_url(vid["abs_path"], out_file)
            p_attr = f' poster="{_esc(poster_url)}"' if idx == 0 and poster_url else ""
            parts.append(f'<video class="media-video" controls preload="metadata"{p_attr} src="{_esc(url)}"></video>')
        else:
            parts.append(f'<div class="missing">本地视频缺失：{_esc(vid["name"])}</div>')

    for aud in grouped["audios"]:
        if aud["exists"] and aud["abs_path"] is not None:
            url = _rel_media_url(aud["abs_path"], out_file)
            parts.append(f'<audio class="media-audio" controls src="{_esc(url)}"></audio>')
        else:
            parts.append(f'<div class="missing">本地音频缺失：{_esc(aud["name"])}</div>')

    for oth in grouped["others"]:
        if oth["exists"] and oth["abs_path"] is not None:
            url = _rel_media_url(oth["abs_path"], out_file)
            parts.append(f'<div class="missing"><a href="{_esc(url)}">{_esc(oth["name"])}</a></div>')
        else:
            parts.append(f'<div class="missing">本地文件缺失：{_esc(oth["name"])}</div>')

    return "\n".join(parts)


def _render_media_md(grouped: dict[str, Any], out_file: Path) -> list[str]:
    lines: list[str] = []
    for im in grouped["images"]:
        if im["exists"] and im["abs_path"] is not None:
            lines.append(f"![{_esc_md_label(im['name'])}]({_rel_media_url(im['abs_path'], out_file)})")
        else:
            lines.append(f"- [本地文件缺失] `{_esc_md_html(im['name'])}`")
    for vid in grouped["videos"]:
        if vid["exists"] and vid["abs_path"] is not None:
            lines.append(f"- [视频: {_esc_md_label(vid['name'])}]({_rel_media_url(vid['abs_path'], out_file)})")
        else:
            lines.append(f"- [本地视频缺失] `{_esc_md_html(vid['name'])}`")
    for aud in grouped["audios"]:
        if aud["exists"] and aud["abs_path"] is not None:
            lines.append(f"- [语音: {_esc_md_label(aud['name'])}]({_rel_media_url(aud['abs_path'], out_file)})")
        else:
            lines.append(f"- [本地音频缺失] `{_esc_md_html(aud['name'])}`")
    for oth in grouped["others"]:
        if oth["exists"] and oth["abs_path"] is not None:
            lines.append(f"- [附件: {_esc_md_label(oth['name'])}]({_rel_media_url(oth['abs_path'], out_file)})")
        else:
            lines.append(f"- [本地文件缺失] `{_esc_md_html(oth['name'])}`")
    return lines


def _pager_html(files: list[str], cur_idx: int) -> str:
    if len(files) <= 1:
        return ""
    links: list[str] = ['<div class="pager">']
    if cur_idx > 0:
        links.append(f'<a href="{_esc(files[cur_idx - 1])}">« 上一页</a>')
    for i, fname in enumerate(files):
        if i == cur_idx:
            links.append(f'<span class="cur">第 {i + 1} 页</span>')
        else:
            links.append(f'<a href="{_esc(fname)}">{i + 1}</a>')
    if cur_idx + 1 < len(files):
        links.append(f'<a href="{_esc(files[cur_idx + 1])}">下一页 »</a>')
    links.append("</div>")
    return "".join(links)


class ArchiveExporter:
    """Export local SQLite archive into portable HTML or Markdown bundles."""

    def __init__(
        self,
        db: Database,
        tool_root: Path,
        *,
        cancel: CancelToken | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.db = db
        self.tool_root = Path(tool_root).resolve()
        self.cancel = cancel
        self.on_progress = on_progress

    def _check_cancel(self) -> None:
        if self.cancel is not None and self.cancel.is_cancelled():
            raise InterruptedError("用户取消")

    def _emit(self, percent: int, message: str) -> None:
        if self.on_progress is None:
            return
        try:
            self.on_progress({"percent": percent, "message": message})
        except Exception:
            pass

    def _load_fanclubs(self, fanclub_ids: list[int] | None) -> list[dict[str, Any]]:
        rows = self.db.fetchall("SELECT fanclub_id, name FROM fanclubs ORDER BY name COLLATE NOCASE, fanclub_id")
        allowed = {int(x) for x in fanclub_ids} if fanclub_ids else None
        out: list[dict[str, Any]] = []
        used_dirs: set[str] = set()
        for r in rows:
            fid = int(r["fanclub_id"])
            if allowed is not None and fid not in allowed:
                continue
            name = str(r["name"] or f"fanclub_{fid}")
            base_dir = safe_name(name)
            if base_dir in used_dirs:
                base_dir = safe_name(f"{name}_{fid}")
            used_dirs.add(base_dir)
            out.append({"id": fid, "name": name, "dir": base_dir})
        return out

    def _preload_media(self) -> dict[tuple[int, str, str], list[dict[str, Any]]]:
        m_map: dict[tuple[int, str, str], list[dict[str, Any]]] = {}
        rows = self.db.fetchall(
            "SELECT fanclub_id, source, ref_id, media_kind, local_path "
            "FROM media_files WHERE status='ok' ORDER BY id ASC"
        )
        for r in rows:
            key = (int(r["fanclub_id"]), str(r["source"]), str(r["ref_id"]))
            m_map.setdefault(key, []).append(dict(r))
        return m_map

    def export(self, opts: ExportOptions) -> dict[str, Any]:
        self._check_cancel()
        out_dir = Path(opts.out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        fmt = "md" if str(opts.fmt).lower() == "md" else "html"
        page_size = max(1, int(opts.page_size or 2000))

        self._emit(2, "正在读取本地社区与媒体索引…")
        fanclubs = self._load_fanclubs(opts.fanclub_ids)
        media_map = self._preload_media()

        if fmt == "html":
            assets_dir = out_dir / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)
            (assets_dir / "style.css").write_text(_STYLE_CSS, encoding="utf-8")
            (assets_dir / "app.js").write_text(_APP_JS, encoding="utf-8")

        totals = {"fanclubs": len(fanclubs), "cards": 0, "messages": 0, "live": 0, "files": 0}
        fc_summaries: list[dict[str, Any]] = []
        total_fcs = max(1, len(fanclubs))

        for idx, fc in enumerate(fanclubs):
            self._check_cancel()
            fid = fc["id"]
            fc_name = fc["name"]
            fc_dir = out_dir / fc["dir"]
            fc_dir.mkdir(parents=True, exist_ok=True)
            pct = 5 + int(90 * idx / total_fcs)
            self._emit(pct, f"正在导出社区：{fc_name} ({idx + 1}/{len(fanclubs)})")

            fc_stat: dict[str, Any] = {
                "id": fid,
                "name": fc_name,
                "dir": fc["dir"],
                "cards": 0,
                "messages": 0,
                "live": 0,
                "timeline_links": [],
                "group_links": [],
                "talk_links": [],
                "topic_links": [],
                "live_link": "",
            }

            if opts.include_timeline:
                c_count, links, f_written = self._export_timeline(
                    fid, fc_name, fc_dir, media_map, fmt=fmt, page_size=page_size
                )
                fc_stat["cards"] = c_count
                fc_stat["timeline_links"] = links
                totals["cards"] += c_count
                totals["files"] += f_written

            for src, enabled, sub_name, label in (
                ("group_chat", opts.include_group_chat, "group_chat", "群聊"),
                ("talk", opts.include_talk, "talk", "Talk"),
                ("topic", opts.include_topic, "topic", "话题板"),
            ):
                if not enabled:
                    continue
                self._check_cancel()
                apply_icon_only = bool(opts.icon_only and src in ("group_chat", "topic"))
                m_count, links, f_written = self._export_messages(
                    fid,
                    fc_name,
                    fc_dir,
                    src,
                    sub_name,
                    label,
                    media_map,
                    fmt=fmt,
                    page_size=page_size,
                    icon_only=apply_icon_only,
                )
                fc_stat["messages"] += m_count
                totals["messages"] += m_count
                totals["files"] += f_written
                if src == "group_chat":
                    fc_stat["group_links"] = links
                elif src == "talk":
                    fc_stat["talk_links"] = links
                else:
                    fc_stat["topic_links"] = links

            if opts.include_live:
                self._check_cancel()
                l_count, l_link, f_written = self._export_live(fid, fc_name, fc_dir, media_map, fmt=fmt)
                fc_stat["live"] = l_count
                fc_stat["live_link"] = l_link
                totals["live"] += l_count
                totals["files"] += f_written

            if fmt == "html":
                self._write_fanclub_index_html(fc_dir, fc_stat)
                totals["files"] += 1
            fc_summaries.append(fc_stat)

        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if fmt == "html":
            entry = out_dir / "index.html"
            self._write_root_index_html(entry, fc_summaries, totals, now_str)
            totals["files"] += 1
        else:
            entry = out_dir / "README.md"
            self._write_root_readme_md(entry, fc_summaries, totals, now_str)
            totals["files"] += 1

        self._emit(100, "离线归档导出完成")
        return {
            "format": fmt,
            "out_dir": str(out_dir),
            "entry": str(entry),
            **totals,
        }

    # ------------------------------------------------------------------ timeline
    def _export_timeline(
        self,
        fid: int,
        fc_name: str,
        fc_dir: Path,
        media_map: dict[tuple[int, str, str], list[dict[str, Any]]],
        *,
        fmt: str,
        page_size: int,
    ) -> tuple[int, list[tuple[str, str, int]], int]:
        rows = self.db.fetchall(
            "SELECT id, created_at, raw_json FROM cards WHERE fanclub_id=? ORDER BY created_at DESC, id DESC",
            (fid,),
        )
        if not rows:
            return 0, [], 0

        months: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            self._check_cancel()
            try:
                raw = json.loads(r["raw_json"] or "{}")
                if not isinstance(raw, dict):
                    raw = {}
            except Exception:
                raw = {}
            fields = extract_card_fields(raw)
            ts_val, ts_str, ym = parse_ts(r["created_at"] or raw.get("createdAt"))
            m_rows = media_map.get((fid, "timeline", str(r["id"])), [])
            months.setdefault(ym, []).append(
                {
                    "id": str(r["id"]),
                    "ts_val": ts_val,
                    "ts_str": ts_str,
                    "fields": fields,
                    "grouped_media": _group_media_for_render(m_rows, self.tool_root),
                }
            )

        sub_dir = fc_dir / "timeline"
        sub_dir.mkdir(parents=True, exist_ok=True)
        links: list[tuple[str, str, int]] = []
        written = 0
        total_cnt = 0

        for ym in sorted(months.keys(), reverse=True):
            items = sorted(months[ym], key=lambda x: (x["ts_val"], x["id"]), reverse=True)
            total_cnt += len(items)
            if fmt == "md":
                md_file = sub_dir / f"{ym}.md"
                lines = [f"# {_esc_md_html(fc_name)} · 时间线 ({_esc_md_html(ym)})\n"]
                for it in items:
                    f = it["fields"]
                    author = _esc_md_html(f["author"] or fc_name)
                    badges = []
                    if f["is_fixed"]:
                        badges.append("置顶")
                    if f["is_manager"]:
                        badges.append("运营")
                    b_str = f" [{' / '.join(badges)}]" if badges else ""
                    lines.append(f"## {_esc_md_html(it['ts_str'])} · {author}{b_str} (#{_esc_md_html(it['id'])})\n")
                    if f["title"]:
                        lines.append(f"**{_esc_md_html(f['title'])}**\n")
                    if f["body"]:
                        lines.append(f"{_esc_md_html(f['body'])}\n")
                    ext = _safe_href_url(f["ext_url"])
                    if ext:
                        lines.append(f"外链：<{_esc_md_html(ext)}>\n")
                    lines.extend(_render_media_md(it["grouped_media"], md_file))
                    lines.append(f"\n赞 {f['like_count']} · 评论 {f['comment_count']}\n\n---\n")
                md_file.write_text("\n".join(lines), encoding="utf-8")
                links.append((ym, f"timeline/{md_file.name}", len(items)))
                written += 1
                continue

            pages = [items[i : i + page_size] for i in range(0, len(items), page_size)]
            fnames = [
                f"{ym}.html" if len(pages) == 1 else f"{ym}-p{pi + 1}.html"
                for pi in range(len(pages))
            ]
            for pi, chunk in enumerate(pages):
                self._check_cancel()
                out_file = sub_dir / fnames[pi]
                cards_html: list[str] = [
                    f'<div class="page-head"><h1>{_esc(fc_name)} · 时间线 ({_esc(ym)})</h1>'
                    f'<div class="muted">共 {len(items)} 条帖子</div></div>'
                ]
                pager = _pager_html(fnames, pi)
                if pager:
                    cards_html.append(pager)
                for it in chunk:
                    f = it["fields"]
                    author = f["author"] or fc_name
                    gm = it["grouped_media"]
                    has_media = "1" if (gm["images"] or gm["videos"] or gm["audios"] or gm["others"]) else "0"
                    role = "manager" if f["is_manager"] else "icon"
                    badges = []
                    if f["is_fixed"]:
                        badges.append('<span class="badge pin">置顶</span>')
                    if f["is_manager"]:
                        badges.append('<span class="badge mgr">运营</span>')
                    title_html = f'<div class="card-title">{_esc(f["title"])}</div>' if f["title"] else ""
                    body_html = f'<div class="card-body">{_esc(f["body"])}</div>' if f["body"] else ""
                    ext = _safe_href_url(f["ext_url"])
                    ext_html = (
                        f'<div class="muted" style="margin-top:6px">外链：<a href="{_esc(ext)}" target="_blank" rel="noopener noreferrer">{_esc(ext)}</a></div>'
                        if ext
                        else ""
                    )
                    media_html = _render_media_html(gm, out_file)
                    tags_html = (
                        " · " + " ".join(f"#{_esc(t)}" for t in f["tags"])
                        if f["tags"]
                        else ""
                    )
                    cards_html.append(
                        f'<article class="card" data-item="1" data-role="{role}" data-has-media="{has_media}">'
                        f'<div class="card-head"><span class="author">{_esc(author)}</span>{"".join(badges)}'
                        f'<span class="muted">{_esc(it["ts_str"])}</span></div>'
                        f"{title_html}{body_html}{ext_html}{media_html}"
                        f'<div class="card-foot"><span>赞 {f["like_count"]}</span><span>评论 {f["comment_count"]}</span>'
                        f'<span>#{_esc(it["id"])}{tags_html}</span></div></article>'
                    )
                if pager:
                    cards_html.append(pager)
                html_doc = _html_shell(
                    title=f"{fc_name} - 时间线 {ym}",
                    crumbs=[("档案馆", "../../index.html"), (fc_name, "../index.html"), (f"时间线 {ym}", "")],
                    assets_rel="../../assets",
                    body_html="\n".join(cards_html),
                    show_filters=True,
                    show_icon_toggle=False,
                )
                out_file.write_text(html_doc, encoding="utf-8")
                written += 1
            links.append((ym, f"timeline/{fnames[0]}", len(items)))

        return total_cnt, links, written

    # ------------------------------------------------------------------ messages
    def _export_messages(
        self,
        fid: int,
        fc_name: str,
        fc_dir: Path,
        source: str,
        sub_name: str,
        label: str,
        media_map: dict[tuple[int, str, str], list[dict[str, Any]]],
        *,
        fmt: str,
        page_size: int,
        icon_only: bool,
    ) -> tuple[int, list[tuple[str, str, int]], int]:
        rows = self.db.fetchall(
            "SELECT id, created_at, raw_json FROM messages WHERE fanclub_id=? AND source=? ORDER BY created_at ASC, id ASC",
            (fid, source),
        )
        if not rows:
            return 0, [], 0

        parsed: list[dict[str, Any]] = []
        for r in rows:
            self._check_cancel()
            try:
                raw = json.loads(r["raw_json"] or "{}")
                if not isinstance(raw, dict):
                    raw = {}
            except Exception:
                raw = {}
            fields = extract_message_fields(raw)
            if icon_only and not (fields["is_icon"] or fields["is_manager"]):
                continue
            ts_val, ts_str, ym = parse_ts(r["created_at"] or raw.get("createdAt"))
            m_rows = media_map.get((fid, source, str(r["id"])), [])
            parsed.append(
                {
                    "id": str(r["id"]),
                    "ts_val": ts_val,
                    "ts_str": ts_str,
                    "ym": ym,
                    "date": ts_str[:10] if len(ts_str) >= 10 else "",
                    "fields": fields,
                    "grouped_media": _group_media_for_render(m_rows, self.tool_root),
                }
            )

        if not parsed:
            return 0, [], 0

        sub_dir = fc_dir / sub_name
        sub_dir.mkdir(parents=True, exist_ok=True)
        links: list[tuple[str, str, int]] = []
        written = 0

        # Talk usually fits in one page; split by month when larger than page_size.
        if source == "talk" and len(parsed) <= page_size:
            buckets: dict[str, list[dict[str, Any]]] = {"all": parsed}
        else:
            buckets = {}
            for it in parsed:
                buckets.setdefault(it["ym"], []).append(it)

        for key in sorted(buckets.keys()):
            items = sorted(buckets[key], key=lambda x: (x["ts_val"], x["id"]))
            title_tag = "全部对话" if key == "all" else key
            if fmt == "md":
                md_name = f"{sub_name}.md" if key == "all" else f"{key}.md"
                md_file = sub_dir / md_name
                lines = [f"# {_esc_md_html(fc_name)} · {_esc_md_html(label)} ({_esc_md_html(title_tag)})\n"]
                last_day = ""
                for it in items:
                    if it["date"] and it["date"] != last_day:
                        last_day = it["date"]
                        lines.append(f"\n### {_esc_md_html(last_day)}\n")
                    f = it["fields"]
                    role_tag = " [艺人]" if f["is_icon"] else (" [运营]" if f["is_manager"] else "")
                    author = _esc_md_html(f["author"] or "成员")
                    lines.append(f"- **{_esc_md_html(it['ts_str'])} {author}{role_tag}**：{_esc_md_html(f['body'])}")
                    for ml in _render_media_md(it["grouped_media"], md_file):
                        lines.append(f"  {ml}")
                md_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
                links.append((title_tag, f"{sub_name}/{md_file.name}", len(items)))
                written += 1
                continue

            pages = [items[i : i + page_size] for i in range(0, len(items), page_size)]
            base_stem = "index" if key == "all" else key
            fnames = [
                f"{base_stem}.html" if len(pages) == 1 else f"{base_stem}-p{pi + 1}.html"
                for pi in range(len(pages))
            ]
            for pi, chunk in enumerate(pages):
                self._check_cancel()
                out_file = sub_dir / fnames[pi]
                body_parts: list[str] = [
                    f'<div class="page-head"><h1>{_esc(fc_name)} · {_esc(label)} ({_esc(title_tag)})</h1>'
                    f'<div class="muted">本段共 {len(items)} 条消息</div></div>'
                ]
                pager = _pager_html(fnames, pi)
                if pager:
                    body_parts.append(pager)
                last_day = ""
                for it in chunk:
                    if it["date"] and it["date"] != last_day:
                        last_day = it["date"]
                        body_parts.append(f'<div class="date-sep"><span>{_esc(last_day)}</span></div>')
                    f = it["fields"]
                    gm = it["grouped_media"]
                    has_media = "1" if (gm["images"] or gm["videos"] or gm["audios"] or gm["others"]) else "0"
                    row_cls = "msg-row"
                    role = "fan"
                    badge = ""
                    if f["is_icon"]:
                        row_cls += " is-icon"
                        role = "icon"
                        badge = '<span class="badge">艺人</span>'
                    elif f["is_manager"]:
                        row_cls += " is-mgr"
                        role = "manager"
                        badge = '<span class="badge mgr">运营</span>'
                    author = f["author"] or "成员"
                    reply_html = (
                        f'<div class="reply-tag">回复 #{_esc(f["reply_to"])}</div>'
                        if f["reply_to"] is not None
                        else ""
                    )
                    media_html = _render_media_html(gm, out_file)
                    body_parts.append(
                        f'<div class="{row_cls}" data-item="1" data-role="{role}" data-has-media="{has_media}">'
                        f'<div class="bubble">'
                        f'<div class="msg-meta"><span class="author">{_esc(author)}</span>{badge}'
                        f'<span>{_esc(it["ts_str"])}</span></div>'
                        f"{reply_html}"
                        f'<div class="msg-body">{_esc(f["body"])}</div>'
                        f"{media_html}"
                        f"</div></div>"
                    )
                if pager:
                    body_parts.append(pager)
                html_doc = _html_shell(
                    title=f"{fc_name} - {label} {title_tag}",
                    crumbs=[("档案馆", "../../index.html"), (fc_name, "../index.html"), (f"{label} {title_tag}", "")],
                    assets_rel="../../assets",
                    body_html="\n".join(body_parts),
                    show_filters=True,
                    show_icon_toggle=True,
                )
                out_file.write_text(html_doc, encoding="utf-8")
                written += 1
            links.append((title_tag, f"{sub_name}/{fnames[0]}", len(items)))

        return len(parsed), links, written

    # ------------------------------------------------------------------ live
    def _export_live(
        self,
        fid: int,
        fc_name: str,
        fc_dir: Path,
        media_map: dict[tuple[int, str, str], list[dict[str, Any]]],
        *,
        fmt: str,
    ) -> tuple[int, str, int]:
        entries: list[dict[str, Any]] = []
        rec_rows = self.db.fetchall(
            "SELECT id, card_id, title, local_path, bytes, started_at, finished_at "
            "FROM live_recordings WHERE fanclub_id=? AND status='completed' ORDER BY started_at DESC, id DESC",
            (fid,),
        )
        for rr in rec_rows:
            lp = str(rr["local_path"] or "")
            abs_p = resolve_under_root(lp, self.tool_root) if lp else None
            ts_val, ts_str, _ = parse_ts(rr["started_at"])
            entries.append(
                {
                    "title": str(rr["title"] or f"直播 #{rr['card_id']}"),
                    "ts_val": ts_val,
                    "ts_str": ts_str or "—",
                    "source": "实时录播",
                    "abs_path": abs_p,
                    "exists": bool(abs_p and abs_p.is_file()),
                    "name": abs_p.name if abs_p is not None else Path(lp).name,
                    "poster": None,
                }
            )

        for (mfid, msrc, mref), mrows in media_map.items():
            if mfid != fid or msrc != "timeline":
                continue
            lives = [m for m in mrows if str(m.get("media_kind") or "").lower() == "live"]
            if not lives:
                continue
            gm = _group_media_for_render(mrows, self.tool_root)
            for lv in lives:
                lp = str(lv.get("local_path") or "")
                abs_p = resolve_under_root(lp, self.tool_root) if lp else None
                entries.append(
                    {
                        "title": f"时间线直播回放 #{mref}",
                        "ts_val": 0.0,
                        "ts_str": "时间线归档",
                        "source": "时间线回放",
                        "abs_path": abs_p,
                        "exists": bool(abs_p and abs_p.is_file()),
                        "name": abs_p.name if abs_p is not None else Path(lp).name,
                        "poster": gm.get("poster"),
                    }
                )

        if not entries:
            return 0, "", 0

        sub_dir = fc_dir / "live"
        sub_dir.mkdir(parents=True, exist_ok=True)
        if fmt == "md":
            out_file = sub_dir / "live.md"
            lines = [f"# {_esc_md_html(fc_name)} · 直播录播与回放\n"]
            for en in entries:
                t_md = _esc_md_html(en["title"])
                s_md = _esc_md_html(en["source"])
                ts_md = _esc_md_html(en["ts_str"])
                if en["exists"] and en["abs_path"] is not None:
                    lines.append(f"- **{t_md}** ({s_md} · {ts_md})：[{_esc_md_label(en['name'])}]({_rel_media_url(en['abs_path'], out_file)})")
                else:
                    lines.append(f"- **{t_md}** ({s_md} · {ts_md})：[本地文件缺失] `{_esc_md_html(en['name'])}`")
            out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return len(entries), f"live/{out_file.name}", 1

        out_file = sub_dir / "index.html"
        parts: list[str] = [
            f'<div class="page-head"><h1>{_esc(fc_name)} · 直播录播与回放</h1>'
            f'<div class="muted">共 {len(entries)} 场</div></div>'
        ]
        for en in entries:
            if en["exists"] and en["abs_path"] is not None:
                url = _rel_media_url(en["abs_path"], out_file)
                poster = en.get("poster")
                p_attr = ""
                if poster and poster.get("exists") and poster.get("abs_path") is not None:
                    p_attr = f' poster="{_esc(_rel_media_url(poster["abs_path"], out_file))}"'
                media_html = f'<video class="media-video" controls preload="metadata"{p_attr} src="{_esc(url)}"></video>'
            else:
                media_html = f'<div class="missing">本地视频缺失：{_esc(en["name"])}</div>'
            parts.append(
                f'<article class="card" data-item="1" data-role="icon" data-has-media="1">'
                f'<div class="card-head"><span class="badge">{_esc(en["source"])}</span>'
                f'<span class="author">{_esc(en["title"])}</span>'
                f'<span class="muted">{_esc(en["ts_str"])}</span></div>'
                f"{media_html}</article>"
            )
        html_doc = _html_shell(
            title=f"{fc_name} - 直播录播",
            crumbs=[("档案馆", "../../index.html"), (fc_name, "../index.html"), ("直播录播", "")],
            assets_rel="../../assets",
            body_html="\n".join(parts),
            show_filters=True,
            show_icon_toggle=False,
        )
        out_file.write_text(html_doc, encoding="utf-8")
        return len(entries), "live/index.html", 1

    # ------------------------------------------------------------------ indices
    def _write_fanclub_index_html(self, fc_dir: Path, st: dict[str, Any]) -> None:
        parts = [
            f'<div class="page-head"><h1>{_esc(st["name"])}</h1>'
            f'<div class="muted">帖子 {st["cards"]} 条 · 消息 {st["messages"]} 条 · 直播 {st["live"]} 场</div></div>'
        ]
        for title, links in (
            ("时间线", st["timeline_links"]),
            ("群聊", st["group_links"]),
            ("Talk", st["talk_links"]),
            ("话题板", st["topic_links"]),
        ):
            if not links:
                continue
            items_html = "".join(
                f'<div style="margin:6px 0"><a href="{_esc(_quote_rel_path(href))}">{_esc(label)}</a> '
                f'<span class="muted">({cnt} 条)</span></div>'
                for label, href, cnt in links
            )
            parts.append(f'<section class="card"><h2>{_esc(title)}</h2>{items_html}</section>')
        if st["live_link"]:
            parts.append(
                f'<section class="card"><h2>直播录播</h2>'
                f'<a href="{_esc(_quote_rel_path(st["live_link"]))}">查看全部直播 ({st["live"]} 场)</a></section>'
            )
        doc = _html_shell(
            title=f"{st['name']} - 归档目录",
            crumbs=[("档案馆", "../index.html"), (st["name"], "")],
            assets_rel="../assets",
            body_html="\n".join(parts),
        )
        (fc_dir / "index.html").write_text(doc, encoding="utf-8")

    def _write_root_index_html(
        self,
        out_file: Path,
        fc_summaries: list[dict[str, Any]],
        totals: dict[str, int],
        now_str: str,
    ) -> None:
        cards = []
        for st in fc_summaries:
            card_href = _quote_rel_path(f"{st['dir']}/index.html")
            cards.append(
                f'<a class="card" href="{_esc(card_href)}" style="display:block;color:inherit;text-decoration:none">'
                f'<h2 style="margin:0 0 6px;font-size:18px">{_esc(st["name"])}</h2>'
                f'<div class="muted">帖子 {st["cards"]} · 消息 {st["messages"]} · 直播 {st["live"]}</div>'
                f"</a>"
            )
        body = (
            f'<div class="page-head"><h1>Fanicon 离线档案馆</h1>'
            f'<div class="muted">导出时间：{_esc(now_str)} · 社区 {totals["fanclubs"]} 个 · '
            f'帖子 {totals["cards"]} 条 · 消息 {totals["messages"]} 条 · 直播 {totals["live"]} 场</div></div>'
            f'<div class="grid">{"".join(cards) if cards else "<div class=card>暂无可导出内容</div>"}</div>'
        )
        doc = _html_shell(
            title="Fanicon 离线档案馆",
            crumbs=[("档案馆首页", "")],
            assets_rel="assets",
            body_html=body,
        )
        out_file.write_text(doc, encoding="utf-8")

    def _write_root_readme_md(
        self,
        out_file: Path,
        fc_summaries: list[dict[str, Any]],
        totals: dict[str, int],
        now_str: str,
    ) -> None:
        lines = [
            "# Fanicon 离线档案馆 (Markdown)\n",
            f"- 导出时间：{now_str}",
            f"- 社区：{totals['fanclubs']} 个 · 帖子：{totals['cards']} 条 · 消息：{totals['messages']} 条 · 直播：{totals['live']} 场\n",
        ]
        for st in fc_summaries:
            lines.append(f"## {_esc_md_html(st['name'])} (ID: {st['id']})\n")
            for title, links in (
                ("时间线", st["timeline_links"]),
                ("群聊", st["group_links"]),
                ("Talk", st["talk_links"]),
                ("话题板", st["topic_links"]),
            ):
                if links:
                    lines.append(f"### {title}")
                    for label, href, cnt in links:
                        md_href = _quote_rel_path(f"{st['dir']}/{href}")
                        lines.append(f"- [{_esc_md_label(label)}]({md_href}) ({cnt} 条)")
            if st["live_link"]:
                live_href = _quote_rel_path(f"{st['dir']}/{st['live_link']}")
                lines.append(f"### 直播\n- [直播录播 ({st['live']} 场)]({live_href})")
            lines.append("")
        out_file.write_text("\n".join(lines), encoding="utf-8")
