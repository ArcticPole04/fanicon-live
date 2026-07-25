from __future__ import annotations

from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.yaml"


def _parse_scalar(s: str) -> Any:
    s = s.strip()
    if s == "":
        return ""
    if s == "[]":
        return []
    if s == "{}":
        return {}
    if len(s) >= 2 and s[0] in {'"', "'"} and s[-1] == s[0]:
        return s[1:-1]
    low = s.lower()
    if low in {"true", "yes", "on"}:
        return True
    if low in {"false", "no", "off"}:
        return False
    if low in {"null", "~", "none"}:
        return None
    try:
        if s.startswith("0") and s != "0" and not s.startswith("0."):
            raise ValueError
        if "." in s:
            return float(s)
        return int(s)
    except ValueError:
        return s


def _simple_yaml_load(text: str) -> dict[str, Any]:
    """Minimal indented YAML loader (maps/lists/scalars) for local config."""

    root: dict[str, Any] = {}
    # stack frames: (indent, container)
    stack: list[tuple[int, Any]] = [( -1, root )]

    def current_container(indent: int) -> Any:
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        return stack[-1][1]

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.lstrip(" ")

        # list item
        if content.startswith("- ") or content == "-":
            container = current_container(indent)
            # if parent dict just created empty dict placeholder for this list, replace it
            # Find owning dict: previous frame
            if isinstance(container, dict):
                # invalid: list under dict without key — ignore
                continue
            value_raw = "" if content == "-" else content[2:].strip()
            if value_raw == "":
                new_map: dict[str, Any] = {}
                container.append(new_map)
                stack.append((indent, new_map))
            elif ":" in value_raw and not value_raw.startswith("http"):
                # inline key: val on list item -> map
                k, rest = value_raw.split(":", 1)
                new_map = {k.strip(): _parse_scalar(rest)}
                container.append(new_map)
                stack.append((indent, new_map))
            else:
                container.append(_parse_scalar(value_raw))
            continue

        if ":" not in content:
            continue
        key, rest = content.split(":", 1)
        key = key.strip()
        rest = rest.strip()
        container = current_container(indent)
        if not isinstance(container, dict):
            continue

        if rest == "":
            # look-ahead not available; create dict first. If next lines are list items
            # with greater indent, list branch may need conversion.
            # Use a special box to allow later conversion.
            box: dict[str, Any] = {}
            container[key] = box
            stack.append((indent, box))
            # mark this frame as convertible by storing sibling ref on a side channel
            # We'll convert when first list child appears via _maybe_convert
            continue

        container[key] = _parse_scalar(rest)

    # second pass not needed if we handle list conversion on the fly:
    # Fix: when list item appears and current container is empty dict created as nested map,
    # convert parent's value to list.
    # Implemented by re-walking with a smarter approach below if tests fail.
    return root


def _simple_yaml_load_v2(text: str) -> dict[str, Any]:
    """Two-phase-friendly loader: track key path and convert empty dict -> list on '- '."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any, str | None]] = [(-1, root, None)]
    # frame: indent, container, last_key_in_parent_for_empty_dict

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.lstrip(" ")

        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]

        if content.startswith("- ") or content == "-":
            # parent should be a list; if it's empty dict, convert
            if isinstance(parent, dict):
                # convert: find this dict in grandparent
                if len(stack) >= 2:
                    g_indent, grand, _ = stack[-2]
                    # locate key
                    key_found = None
                    if isinstance(grand, dict):
                        for k, v in grand.items():
                            if v is parent:
                                key_found = k
                                break
                    if key_found is not None:
                        new_list: list[Any] = []
                        grand[key_found] = new_list
                        stack[-1] = (stack[-1][0], new_list, None)
                        parent = new_list
            if not isinstance(parent, list):
                continue
            value_raw = "" if content == "-" else content[2:].strip()
            if value_raw == "":
                m: dict[str, Any] = {}
                parent.append(m)
                stack.append((indent, m, None))
            else:
                parent.append(_parse_scalar(value_raw))
            continue

        if ":" not in content:
            continue
        key, rest = content.split(":", 1)
        key, rest = key.strip(), rest.strip()
        if not isinstance(parent, dict):
            continue
        if rest == "":
            node: dict[str, Any] = {}
            parent[key] = node
            stack.append((indent, node, key))
        else:
            parent[key] = _parse_scalar(rest)

    return root


def _load_yaml(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise ValueError("config root must be mapping")
        return data
    except ImportError:
        data = _simple_yaml_load_v2(text)
        if not isinstance(data, dict):
            raise ValueError("config root must be mapping")
        return data


def _rel_or_abs(path: Path | str | None, root: Path) -> str:
    """Prefer path relative to root when possible (portable config)."""
    if path is None:
        return ""
    p = Path(path)
    if not str(p):
        return ""
    try:
        p_res = p.resolve()
        root_res = root.resolve()
        rel = p_res.relative_to(root_res)
        return rel.as_posix()
    except Exception:
        return str(p).replace("\\", "/")


def load_config(
    path: str | Path | None = None,
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Load config.yaml.

    root: tool data root (media/db/session). Defaults to package parent,
    or the config file's directory when path is given. GUI / frozen exe
    should pass the directory next to the executable.
    """
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    tool_root = Path(root).resolve() if root else (cfg_path.resolve().parent if path else ROOT)

    if not cfg_path.exists():
        example = tool_root / "config.example.yaml"
        if not example.exists():
            example = ROOT / "config.example.yaml"
        raise FileNotFoundError(
            f"缺少配置文件: {cfg_path}\n"
            f"请复制 {example.name} 为 config.yaml 并填写账号信息。"
        )
    data = _load_yaml(cfg_path)

    def abspath(p: str | Path) -> Path:
        pp = Path(p)
        return pp if pp.is_absolute() else (tool_root / pp).resolve()

    data["_config_path"] = cfg_path.resolve()
    data["_root"] = tool_root
    data["media_dir"] = abspath(data.get("media_dir") or "./media")
    data["db_path"] = abspath(data.get("db_path") or "./sqlite.db")
    data["session_path"] = abspath(data.get("session_path") or "./session.json")
    cookies = data.get("cookies_path") or ""
    data["cookies_path"] = abspath(cookies) if cookies else None

    proxy = data.get("proxy") or {}
    if not isinstance(proxy, dict):
        proxy = {}
    # 分流：API 可走梯子；大流量媒体默认直连，省代理流量
    data["proxy"] = {
        "enabled": bool(proxy.get("enabled")),
        "url": str(proxy.get("url") or "").strip(),
        "for_api": bool(proxy.get("for_api", True)),
        "for_media": bool(proxy.get("for_media", False)),
        "for_live": bool(proxy.get("for_live", False)),
    }
    sync = data.get("sync") or {}
    if not isinstance(sync, dict):
        sync = {}
    data["sync"] = {
        "timeline": bool(sync.get("timeline", True)),
        # 时间线细分（timeline=true 时生效）
        "timeline_image": bool(sync.get("timeline_image", True)),
        "timeline_video": bool(sync.get("timeline_video", True)),
        "timeline_live": bool(sync.get("timeline_live", True)),
        "timeline_voice": bool(sync.get("timeline_voice", True)),
        "timeline_other": bool(sync.get("timeline_other", True)),
        "group_chat": bool(sync.get("group_chat", True)),
        "talk": bool(sync.get("talk", True)),
        "profiles": bool(sync.get("profiles", True)),
        "topics": bool(sync.get("topics", False)),
    }
    dl = data.get("download") or {}
    if not isinstance(dl, dict):
        dl = {}
    data["download"] = {
        "skip_existing": bool(dl.get("skip_existing", True)),
        "timeout_sec": int(dl.get("timeout_sec") or 60),
        "max_retries": int(dl.get("max_retries") or 3),
        "try_locked_thumbnails": bool(dl.get("try_locked_thumbnails", True)),
        # 普通图片/文件并发
        "workers": int(dl.get("workers") or 8),
        # ffmpeg 拉 HLS 回放并发（太高会抢带宽/代理）
        "live_workers": int(dl.get("live_workers") or 3),
        # 兼容旧字段；优先用 proxy.for_live
        "live_via_proxy": bool(dl.get("live_via_proxy", False)),
    }
    fids = data.get("fanclub_ids") or []
    if not isinstance(fids, list):
        fids = []
    data["fanclub_ids"] = fids
    data["rate_limit_sec"] = float(data.get("rate_limit_sec") or 0.35)
    data["fanicon_id"] = str(data.get("fanicon_id") or "").strip()
    data["password"] = data.get("password") or ""
    ff = str(data.get("ffmpeg_path") or "").strip()
    data["ffmpeg_path"] = ff
    return data


def save_config(cfg: dict[str, Any], path: str | Path | None = None) -> Path:
    """Write user-facing keys back to config.yaml (UTF-8)."""
    cfg_path = Path(path) if path else Path(cfg.get("_config_path") or DEFAULT_CONFIG)
    root = Path(cfg.get("_root") or cfg_path.parent)

    cookies = cfg.get("cookies_path")
    cookies_s = ""
    if cookies:
        cookies_s = _rel_or_abs(cookies, root) or str(cookies)

    media_s = _rel_or_abs(cfg.get("media_dir") or "./media", root) or "./media"
    db_s = _rel_or_abs(cfg.get("db_path") or "./sqlite.db", root) or "./sqlite.db"
    session_s = _rel_or_abs(cfg.get("session_path") or "./session.json", root) or "./session.json"

    proxy = cfg.get("proxy") or {}
    sync = cfg.get("sync") or {}
    dl = cfg.get("download") or {}
    fids = cfg.get("fanclub_ids") or []

    def y_bool(v: Any) -> str:
        return "true" if bool(v) else "false"

    def y_str(v: Any) -> str:
        s = "" if v is None else str(v)
        if s == "":
            return '""'
        # quote if needed
        if any(ch in s for ch in (':', '#', '{', '}', '[', ']', ',', '&', '*', '!', '|', '>', '\'', '"', '%', '@', '`')) or s.strip() != s:
            esc = s.replace('\\', '\\\\').replace('"', '\\"')
            return f'"{esc}"'
        return s

    lines: list[str] = [
        "# Fanicon Archive 配置（GUI/手动编辑）。不要发给别人。",
        "",
        f"fanicon_id: {y_str(cfg.get('fanicon_id') or '')}",
        f"password: {y_str(cfg.get('password') or '')}",
        "",
        f"cookies_path: {y_str(cookies_s)}",
        "",
        "proxy:",
        f"  enabled: {y_bool(proxy.get('enabled'))}",
        f"  url: {y_str(proxy.get('url') or '')}",
        f"  for_api: {y_bool(proxy.get('for_api', True))}",
        f"  for_media: {y_bool(proxy.get('for_media', False))}",
        f"  for_live: {y_bool(proxy.get('for_live', False))}",
        "",
        f"media_dir: {y_str(media_s)}",
        f"db_path: {y_str(db_s)}",
        f"session_path: {y_str(session_s)}",
        "",
        "sync:",
        f"  timeline: {y_bool(sync.get('timeline', True))}",
        f"  timeline_image: {y_bool(sync.get('timeline_image', True))}",
        f"  timeline_video: {y_bool(sync.get('timeline_video', True))}",
        f"  timeline_live: {y_bool(sync.get('timeline_live', True))}",
        f"  timeline_voice: {y_bool(sync.get('timeline_voice', True))}",
        f"  timeline_other: {y_bool(sync.get('timeline_other', True))}",
        f"  group_chat: {y_bool(sync.get('group_chat', True))}",
        f"  talk: {y_bool(sync.get('talk', True))}",
        f"  profiles: {y_bool(sync.get('profiles', True))}",
        f"  topics: {y_bool(sync.get('topics', False))}",
        "",
    ]
    if fids:
        lines.append("fanclub_ids:")
        for fid in fids:
            lines.append(f"  - {fid}")
    else:
        lines.append("fanclub_ids: []")

    lines += [
        "",
        "download:",
        f"  skip_existing: {y_bool(dl.get('skip_existing', True))}",
        f"  timeout_sec: {int(dl.get('timeout_sec') or 60)}",
        f"  max_retries: {int(dl.get('max_retries') or 3)}",
        f"  try_locked_thumbnails: {y_bool(dl.get('try_locked_thumbnails', True))}",
        f"  workers: {int(dl.get('workers') or 8)}",
        f"  live_workers: {int(dl.get('live_workers') or 2)}",
        "",
        f"ffmpeg_path: {y_str(cfg.get('ffmpeg_path') or '')}",
        f"rate_limit_sec: {float(cfg.get('rate_limit_sec') or 0.35)}",
        "",
    ]

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text("\n".join(lines), encoding="utf-8")
    return cfg_path.resolve()
