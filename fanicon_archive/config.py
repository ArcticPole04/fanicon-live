from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .secret_store import is_protected, protect_with_status, unprotect_secret, write_private_text

# Sentinel keys (memory-only): raw undecryptable ciphertext preserved by
# load_config so an unrelated save cannot silently erase a foreign/corrupt
# secret. save_config consumes them and never serializes them as yaml keys.
_PASSWORD_CT_KEY = "_password_ciphertext"
_WEBHOOK_CT_KEY = "_webhook_token_ciphertext"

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
        inner = s[1:-1]
        if s[0] == '"':
            return re.sub(r'\\(["\\])', r"\1", inner)
        return inner.replace("''", "'")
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


def _strip_comment(raw: str) -> str:
    """Drop a trailing ``#`` comment without touching ``#`` inside a quoted value.

    A naive ``raw.split("#", 1)[0]`` turns ``password: "p#ss:word"`` into
    ``password: "p`` -- the login then fails with no hint that the password was
    mangled. PyYAML is listed in requirements.txt, but this fallback runs
    whenever the import fails, so it has to be correct on its own.
    """
    quote: str | None = None
    escaped = False
    for i, ch in enumerate(raw):
        if escaped:
            escaped = False
            continue
        if quote:
            if ch == "\\" and quote == '"':
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in {'"', "'"}:
            quote = ch
        elif ch == "#" and (i == 0 or raw[i - 1] in " \t"):
            # YAML only starts a comment at line start or after whitespace,
            # so ``http://h/#frag`` keeps its fragment.
            return raw[:i]
    return raw


def _simple_yaml_load_v2(text: str) -> dict[str, Any]:
    """Two-phase-friendly loader: track key path and convert empty dict -> list on '- '."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any, str | None]] = [(-1, root, None)]
    # frame: indent, container, last_key_in_parent_for_empty_dict

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        line = _strip_comment(raw).rstrip()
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


def _safe_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(val) if val not in (None, "") else default
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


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
    a2_raw = dl.get("aria2") or {}
    if not isinstance(a2_raw, dict):
        a2_raw = {}
    a2_mode_obj = a2_raw.get("mode")
    a2_mode_raw = "off" if a2_mode_obj is False else str(a2_mode_obj or "auto").strip().lower()
    a2_enabled = bool(a2_raw.get("enabled", False))
    # Normalize legacy/hand-edited mode="off" (including YAML 1.1 unquoted `off` -> False)
    # into enabled=False, mode="auto" so GUI saves cannot accidentally activate aria2.
    if a2_mode_raw in {"off", "false"}:
        a2_enabled = False
        a2_mode = "auto"
    elif a2_mode_raw in {"auto", "always"}:
        a2_mode = a2_mode_raw
    else:
        a2_mode = "auto"
    data["download"] = {
        "skip_existing": bool(dl.get("skip_existing", True)),
        "timeout_sec": int(dl.get("timeout_sec") or 60),
        "max_retries": int(dl.get("max_retries") or 3),
        "try_locked_thumbnails": bool(dl.get("try_locked_thumbnails", True)),
        # 普通图片/文件并发
        "workers": int(dl.get("workers") or 4),
        # ffmpeg 拉 HLS 回放并发（太高会抢带宽/代理）
        "live_workers": int(dl.get("live_workers") or 2),
        # 兼容旧字段；优先用 proxy.for_live
        "live_via_proxy": bool(dl.get("live_via_proxy", False)),
        # 可选 aria2c 加速（仅非直播 HTTP 媒体）
        "aria2": {
            "enabled": a2_enabled,
            "path": str(a2_raw.get("path") or "").strip(),
            "mode": a2_mode,
            "max_concurrent": _safe_int(a2_raw.get("max_concurrent"), 2, 1, 8),
            "split": _safe_int(a2_raw.get("split"), 4, 1, 16),
            "max_connection_per_server": _safe_int(a2_raw.get("max_connection_per_server"), 4, 1, 16),
            "min_split_size": str(a2_raw.get("min_split_size") or "1M").strip() or "1M",
            "max_overall_download_limit": str(a2_raw.get("max_overall_download_limit") or "0").strip() or "0",
        },
    }
    live = data.get("live") or {}
    if not isinstance(live, dict):
        live = {}
    data["live"] = {
        "poll_seconds": max(20, int(live.get("poll_seconds") or 30)),
        "page_limit": max(1, int(live.get("page_limit") or 1)),
        "auto_record": bool(live.get("auto_record", True)),
        "segment_seconds": max(2, int(live.get("segment_seconds") or 10)),
        "max_bytes": int(live.get("max_bytes") or 0),
        "max_record_seconds": int(live.get("max_record_seconds") or 0),
    }
    notify = data.get("notify") or {}
    if not isinstance(notify, dict):
        notify = {}
    raw_token = str(notify.get("webhook_token") or "")
    plain_token = unprotect_secret(raw_token)
    if raw_token and is_protected(raw_token) and plain_token == "":
        # Foreign/corrupt ciphertext: stash the raw value as a sentinel so
        # save_config can write it back verbatim while untouched.
        data[_WEBHOOK_CT_KEY] = raw_token
    data["notify"] = {
        "toast": bool(notify.get("toast", True)),
        "webhook_url": str(notify.get("webhook_url") or "").strip(),
        # Secrets at rest are DPAPI ciphertext (dpapi:v1:...); decrypt for
        # in-memory use. Legacy plaintext passes through untouched.
        "webhook_token": plain_token,
        "webhook_chat_id": str(notify.get("webhook_chat_id") or ""),
    }
    auto_sync = data.get("auto_sync") or {}
    if not isinstance(auto_sync, dict):
        auto_sync = {}
    raw_iv = auto_sync.get("interval_minutes")
    try:
        iv_min = int(raw_iv) if raw_iv not in (None, "") else 120
    except (TypeError, ValueError):
        iv_min = 120
    data["auto_sync"] = {
        "enabled": bool(auto_sync.get("enabled", False)),
        "interval_minutes": max(15, min(1440, iv_min)),
        "pause_when_recording": bool(auto_sync.get("pause_when_recording", True)),
        "notify_on_new": bool(auto_sync.get("notify_on_new", True)),
    }
    logging_cfg = data.get("logging") or {}
    if not isinstance(logging_cfg, dict):
        logging_cfg = {}
    raw_max_mb = logging_cfg.get("max_mb")
    max_mb = 8 if (raw_max_mb is None or raw_max_mb == "") else max(0, int(raw_max_mb))
    data["logging"] = {
        # 保留多少次真实会话的日志文件（碎片另算，见 gui/logging_bridge.py）
        "keep_sessions": max(1, int(logging_cfg.get("keep_sessions") or 20)),
        # 单个会话日志超过这个大小就轮转，0 = 不限制
        "max_mb": max_mb,
    }
    fids = data.get("fanclub_ids") or []
    if not isinstance(fids, list):
        fids = []
    data["fanclub_ids"] = fids
    raw_rate = data.get("rate_limit_sec")
    data["rate_limit_sec"] = 0.35 if (raw_rate is None or raw_rate == "") else max(0.0, float(raw_rate))
    data["fanicon_id"] = str(data.get("fanicon_id") or "").strip()
    raw_pw = data.get("password")
    plain_pw = "" if raw_pw is None else unprotect_secret(str(raw_pw))
    if raw_pw is not None and str(raw_pw) and is_protected(str(raw_pw)) and plain_pw == "":
        data[_PASSWORD_CT_KEY] = str(raw_pw)
    data["password"] = plain_pw
    ff = str(data.get("ffmpeg_path") or "").strip()
    data["ffmpeg_path"] = ff
    return data


def save_config(
    cfg: dict[str, Any], path: str | Path | None = None, *, plaintext_fields: list[str] | None = None
) -> Path:
    """Write user-facing keys back to config.yaml (UTF-8).

    Sentinel keys (``_password_ciphertext`` / ``_webhook_token_ciphertext``)
    are memory-only: they are consumed here (an untouched empty field
    writes the raw ciphertext back verbatim; a new non-empty value is
    protected normally and the sentinel is discarded) and are never
    serialized into the yaml.
    """
    fallback = []

    def stored_secret(name: str, value: Any, sentinel: str) -> str:
        text = "" if value is None else str(value)
        if not text and cfg.get(sentinel):
            return str(cfg[sentinel])
        stored, plaintext = protect_with_status(text)
        if plaintext:
            fallback.append(name)
        return stored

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
    live = cfg.get("live") or {}
    notify = cfg.get("notify") or {}
    auto_sync = cfg.get("auto_sync") or {}
    logging_cfg = cfg.get("logging") or {}
    fids = cfg.get("fanclub_ids") or []

    def y_bool(v: Any) -> str:
        return "true" if bool(v) else "false"

    def y_str(v: Any) -> str:
        s = "" if v is None else str(v)
        if s == "":
            return '""'
        low = s.lower()
        looks_scalar = low in {"true", "false", "yes", "no", "on", "off", "null", "~", "none"} or bool(
            re.fullmatch(r"[+-]?\d+(?:\.\d+)?", s)
        )
        # quote if needed (including numeric/bool/null-like strings so leading zeros survive YAML)
        if (
            looks_scalar
            or any(ch in s for ch in (':', '#', '{', '}', '[', ']', ',', '&', '*', '!', '|', '>', '\'', '"', '%', '@', '`'))
            or s.strip() != s
        ):
            esc = s.replace('\\', '\\\\').replace('"', '\\"')
            return f'"{esc}"'
        return s

    lines: list[str] = [
        "# Fanicon Archive 配置（GUI/手动编辑）。不要发给别人。",
        "",
        f"fanicon_id: {y_str(cfg.get('fanicon_id') or '')}",
        # DPAPI ciphertext at rest (dpapi:v1:...); plaintext only when DPAPI
        # is unavailable on this machine. load_config decrypts transparently.
        # Sentinel (foreign/corrupt ciphertext, untouched) goes back verbatim.
        f"password: {y_str(stored_secret('password', cfg.get('password'), _PASSWORD_CT_KEY))}",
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

    a2 = dl.get("aria2") if isinstance(dl.get("aria2"), dict) else {}
    lines += [
        "",
        "download:",
        f"  skip_existing: {y_bool(dl.get('skip_existing', True))}",
        f"  timeout_sec: {int(dl.get('timeout_sec') or 60)}",
        f"  max_retries: {int(dl.get('max_retries') or 3)}",
        f"  try_locked_thumbnails: {y_bool(dl.get('try_locked_thumbnails', True))}",
        f"  workers: {int(dl.get('workers') or 4)}",
        f"  live_workers: {int(dl.get('live_workers') or 2)}",
        # Written back so a hand-edited legacy flag survives one GUI save.
        f"  live_via_proxy: {y_bool(dl.get('live_via_proxy', False))}",
        "  aria2:",
        f"    enabled: {y_bool(a2.get('enabled', False))}",
        f"    path: {y_str(a2.get('path') or '')}",
        f"    mode: {y_str(a2.get('mode') or 'auto')}",
        f"    max_concurrent: {_safe_int(a2.get('max_concurrent'), 2, 1, 8)}",
        f"    split: {_safe_int(a2.get('split'), 4, 1, 16)}",
        f"    max_connection_per_server: {_safe_int(a2.get('max_connection_per_server'), 4, 1, 16)}",
        f"    min_split_size: {y_str(a2.get('min_split_size') or '1M')}",
        f"    max_overall_download_limit: {y_str(a2.get('max_overall_download_limit') or '0')}",
        "",
        "live:",
        f"  poll_seconds: {int(live.get('poll_seconds') or 30)}",
        f"  page_limit: {int(live.get('page_limit') or 1)}",
        f"  auto_record: {y_bool(live.get('auto_record', True))}",
        f"  segment_seconds: {int(live.get('segment_seconds') or 10)}",
        f"  max_bytes: {int(live.get('max_bytes') or 0)}",
        f"  max_record_seconds: {int(live.get('max_record_seconds') or 0)}",
        "",
        "notify:",
        f"  toast: {y_bool(notify.get('toast', True))}",
        f"  webhook_url: {y_str(notify.get('webhook_url') or '')}",
        f"  webhook_token: {y_str(stored_secret('webhook_token', notify.get('webhook_token'), _WEBHOOK_CT_KEY))}",
        f"  webhook_chat_id: {y_str(notify.get('webhook_chat_id') or '')}",
        "",
        "auto_sync:",
        f"  enabled: {y_bool(auto_sync.get('enabled', False))}",
        f"  interval_minutes: {max(15, min(1440, int(auto_sync.get('interval_minutes') or 120)))}",
        f"  pause_when_recording: {y_bool(auto_sync.get('pause_when_recording', True))}",
        f"  notify_on_new: {y_bool(auto_sync.get('notify_on_new', True))}",
        "",
        # Must be written back here: save_config is a per-section whitelist, so a
        # section that is not emitted is silently erased on the next GUI save.
        "logging:",
        f"  keep_sessions: {int(logging_cfg.get('keep_sessions') or 20)}",
        f"  max_mb: {8 if (logging_cfg.get('max_mb') is None or logging_cfg.get('max_mb') == '') else max(0, int(logging_cfg.get('max_mb')))}",
        "",
        f"ffmpeg_path: {y_str(cfg.get('ffmpeg_path') or '')}",
        f"rate_limit_sec: {0.35 if (cfg.get('rate_limit_sec') is None or cfg.get('rate_limit_sec') == '') else max(0.0, float(cfg.get('rate_limit_sec')))}",
        "",
    ]

    write_private_text(cfg_path, "\n".join(lines))
    if plaintext_fields is not None:
        plaintext_fields[:] = fallback
    return cfg_path.resolve()
