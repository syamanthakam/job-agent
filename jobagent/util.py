"""Small helpers: console output, prompts, logging, text clean-up."""
from __future__ import annotations

import datetime as _dt
import html
import json
import os
import re
import sys
from pathlib import Path

from . import config

if os.name == "nt":
    os.system("")  # turns on colored text in the Windows console

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

_COLORS = {"cyan": "\033[96m", "green": "\033[92m", "yellow": "\033[93m", "red": "\033[91m", "bold": "\033[1m", "dim": "\033[2m"}
_RESET = "\033[0m"


# The web page sets these so questions and progress show up there instead of in the console window.
PROMPT_HANDLER = None   # fn(prompt, options, details) -> str
SAY_LISTENER = None     # fn(message)


def say(msg: str = "", color: str | None = None) -> None:
    if SAY_LISTENER:
        SAY_LISTENER(str(msg))
    if color and sys.stdout.isatty():
        print(f"{_COLORS[color]}{msg}{_RESET}")
    else:
        print(msg)
    log(msg)


def ask(prompt: str, default: str = "", options: list[str] | None = None, details: str = "") -> str:
    if PROMPT_HANDLER:
        ans = (PROMPT_HANDLER(prompt, options or [], details) or "").strip()
        log(f"[asked on the page] {prompt} -> {ans!r}")
        return ans or default
    try:
        ans = input(f"{prompt} ").strip()
    except EOFError:
        ans = ""
    log(f"[asked] {prompt} -> {ans!r}")
    return ans or default


def ask_yes(prompt: str, details: str = "") -> bool:
    """Only an explicit 'yes' counts. Anything else is no."""
    if PROMPT_HANDLER:
        return ask(prompt, details=details).lower() == "yes"
    return ask(f"{prompt} Type yes to go ahead, anything else to stop:").lower() in ("yes", "y")


def stamp() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    try:
        path = config.LOGS / f"session-{_dt.date.today():%Y-%m-%d}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{stamp()}  {msg}\n")
    except Exception:
        pass


def slug(text: str, maxlen: int = 60) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")
    return (s[:maxlen].strip("-") or "item").lower()


def html_to_text(s: str) -> str:
    if not s:
        return ""
    s = html.unescape(s)
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


def clip(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "\n[...cut for length...]"


def read_json(path: Path, default):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    tmp.replace(path)


def esc(s) -> str:
    return html.escape(str(s or ""), quote=True)
