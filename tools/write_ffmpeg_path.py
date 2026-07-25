"""Write detected ffmpeg path into config.yaml if ffmpeg_path is empty."""
from __future__ import annotations

import re
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: write_ffmpeg_path.py <ffmpeg.exe>")
        return 2
    ff = Path(sys.argv[1]).resolve()
    if not ff.exists():
        print("ffmpeg not found:", ff)
        return 1
    root = Path(__file__).resolve().parent.parent
    cfg = root / "config.yaml"
    if not cfg.exists():
        print("config.yaml missing")
        return 1
    text = cfg.read_text(encoding="utf-8")
    ff_s = str(ff).replace("\\", "/")
    new_line = f'ffmpeg_path: "{ff_s}"'
    if re.search(r"(?m)^ffmpeg_path:\s*", text):
        text2, n = re.subn(r"(?m)^ffmpeg_path:\s*.*$", new_line, text, count=1)
        if n == 0:
            text2 = text.rstrip() + "\n" + new_line + "\n"
    else:
        text2 = text.rstrip() + "\n" + new_line + "\n"
    # only overwrite if empty / blank
    m = re.search(r'(?m)^ffmpeg_path:\s*["\']?([^"\'\n]*)["\']?\s*$', text)
    if m and m.group(1).strip():
        print("ffmpeg_path already set, keep:", m.group(1).strip())
        return 0
    cfg.write_text(text2, encoding="utf-8")
    print("wrote", new_line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
