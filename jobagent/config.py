"""Settings and folder layout.

Code lives in the job-agent folder. Your data (profile, outputs, tracker, logs) lives in
`data_home` from config.json, or next to the code if that is blank. Point it at an external drive to keep it off a shared computer.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("JOBAGENT_HOME", Path(__file__).resolve().parent.parent))
CONFIG_PATH = ROOT / "config.json"

DEFAULTS = {
    "brain": "hybrid",
    "hybrid_claude_tasks": ["facts", "resume", "cover letter", "application answers", "linkedin", "portfolio",
                            "readme", "interview prep"],
    "data_home": "",
    "ollama": {
        "url": "http://127.0.0.1:11434",
        "fast_model": "qwen3.5:4b-q4_K_M",
        "smart_model": "qwen3.5:9b-q4_K_M",
        "use_smart_model_for": ["resume", "portfolio", "readme"],
        "num_ctx": 16384,
        "timeout_seconds": 1200,
    },
    "claude": {"command": "claude", "review_model": "sonnet", "brain_model": "sonnet", "timeout_seconds": 600},
    "review": {"max_revision_rounds": 2},
    "job_search": {
        "greenhouse": [], "lever": [], "ashby": [],
        "title_keywords": [], "exclude_title_keywords": [], "locations": [],
        "include_remote": True, "max_age_days": 30, "min_fit_score": 60, "max_jobs_to_score": 40,
        "skip_if_no_sponsorship": True,
    },
    "prepare": {"top_n": 5, "with_cover_letter": True},
    "followup_after_days": 7,
    "github": {"username": "", "portfolio_repo": ""},
}


def _raw() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def _data_home() -> Path:
    env = os.environ.get("JOBAGENT_DATA")
    if env:
        return Path(env)
    home = (_raw().get("data_home") or "").strip()
    if not home:
        return ROOT
    p = Path(home)
    if not p.exists():
        drive = p.drive or str(p)
        print(f"\nYour job-agent data folder {p} isn't available. Is the drive ({drive}) plugged in?\n"
              f"Plug it in and try again. (To keep data on this laptop instead, clear data_home in config.json.)")
        if sys.stdin and sys.stdin.isatty():
            try:
                input("Press Enter to close.")
            except EOFError:
                pass
        sys.exit(1)
    return p


DATA_HOME = _data_home()
PROFILE = DATA_HOME / "profile"
DATA = DATA_HOME / "data"
OUTPUTS = DATA_HOME / "outputs"
LOGS = DATA_HOME / "logs"


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    cfg = _merge(DEFAULTS, _raw())
    for d in (PROFILE, DATA, OUTPUTS, LOGS, LOGS / "reviews"):
        d.mkdir(parents=True, exist_ok=True)
    return cfg
