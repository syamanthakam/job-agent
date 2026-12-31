"""The agent's 'brain': local Qwen through Ollama, or Claude through Claude Code.

Every call asks for JSON that matches a schema, so the rest of the program
never has to guess what the model meant.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import requests

from . import config
from .util import log, say


class BrainError(RuntimeError):
    pass


# --------------------------------------------------------------------------- Claude Code


def find_claude(cfg: dict) -> str | None:
    cmd = cfg["claude"].get("command") or "claude"
    if os.name == "nt" and cmd == "claude":
        # Prefer the native installer's claude.exe: a .cmd wrapper would mangle the JSON arguments.
        native = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".local" / "bin" / "claude.exe"
        if native.exists():
            return str(native)
        found = shutil.which("claude.exe")
        if found:
            return found
    return shutil.which(cmd)


def _json_from_text(text: str):
    """Pull a JSON object out of a text answer (handles ```json fences and stray words)."""
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    if not t.startswith("{"):
        a, b = t.find("{"), t.rfind("}")
        if a == -1 or b <= a:
            return None
        t = t[a:b + 1]
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        return None


def _claude_call(exe: str, cfg: dict, system: str, prompt: str, schema: dict | None, model: str) -> dict:
    args = [exe, "-p", "--output-format", "json"]
    if schema is not None:
        args += ["--json-schema", json.dumps(schema)]
    args += [
        "--tools", "",
        "--disallowedTools", "mcp__*",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--permission-mode", "dontAsk",
        "--max-turns", "4",
        "--model", model,
        "--system-prompt", system,
    ]
    workdir = config.DATA / "claude-sandbox"
    workdir.mkdir(parents=True, exist_ok=True)
    timeout = int(cfg["claude"].get("timeout_seconds", 600))
    t0 = time.time()
    try:
        proc = subprocess.run(args, input=prompt, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", cwd=workdir, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BrainError(f"Claude Code didn't answer within {timeout} seconds.")
    log(f"[claude] schema={'yes' if schema else 'no'} exit={proc.returncode} in {time.time() - t0:.1f}s")
    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise BrainError(f"Claude Code returned something unexpected (exit {proc.returncode}): {out[:400] or proc.stderr[:400]}")
    if data.get("is_error"):
        msg = str(data.get("result") or data.get("errors") or data)[:400]
        if re.search(r"log ?in|logged in|auth", msg, re.I):
            msg += "  -> Open a terminal, run 'claude', and sign in with your Claude account."
        raise BrainError(f"Claude Code reported an error: {msg}")
    return data


def run_claude(cfg: dict, system: str, prompt: str, schema: dict, model: str) -> dict:
    """One-shot Claude Code call with no tools: text in, schema-shaped JSON out.

    Runs in an empty folder with every tool removed, so no project hooks, MCP servers or
    CLAUDE.md load and Claude can only read what we send and answer.
    """
    exe = find_claude(cfg)
    if not exe:
        raise BrainError(
            "Claude Code isn't installed or isn't on PATH. Run setup.bat again, "
            "or install it with:  irm https://claude.ai/install.ps1 | iex  (in PowerShell), then run 'claude' once to sign in."
        )
    data = _claude_call(exe, cfg, system, prompt, schema, model)
    result = data.get("structured_output")
    if isinstance(result, dict):
        return result
    result = _json_from_text(data.get("result", ""))
    if isinstance(result, dict) and all(k in result for k in schema.get("required", [])):
        return result
    # Fallback: ask for the JSON as plain text, without the structured-output tool.
    log("[claude] no structured output; retrying with a plain-text JSON request")
    data = _claude_call(exe, cfg, system + " Reply with only one JSON object and no other text.",
                        prompt + "\n\nReply with ONLY a JSON object that matches this JSON Schema:\n" + json.dumps(schema),
                        None, model)
    result = _json_from_text(data.get("result", ""))
    if isinstance(result, dict) and all(k in result for k in schema.get("required", [])):
        return result
    raise BrainError(f"Claude didn't return the expected structured answer: {str(data.get('result'))[:300]}")


# --------------------------------------------------------------------------- Ollama


def ollama_up(cfg: dict) -> bool:
    try:
        requests.get(cfg["ollama"]["url"].rstrip("/") + "/api/version", timeout=3).raise_for_status()
        return True
    except Exception:
        return False


# Most tokens a local answer may use. Without a cap, a model that gets stuck repeating itself inside the JSON
# keeps going until the timeout; with it, the request ends quickly and is retried.
MAX_TOKENS = {"score": 700}
TIMEOUTS = {"score": 300}


def run_ollama(cfg: dict, system: str, prompt: str, schema: dict, model: str, task: str = "") -> dict:
    """One request at a time: two runs sharing the local model would both slow down until they time out."""
    from .turns import turn

    with turn("local-model", "the local model"):
        return _run_ollama(cfg, system, prompt, schema, model, task)


def _run_ollama(cfg: dict, system: str, prompt: str, schema: dict, model: str, task: str = "") -> dict:
    o = cfg["ollama"]
    if not ollama_up(cfg):
        raise BrainError("Ollama isn't running. Start the Ollama app from the Start menu (the llama icon by the clock), then try again.")
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "stream": False,
        "format": schema,
        "think": False,
        "options": {"num_ctx": int(o.get("num_ctx", 16384)), "temperature": 0.3,
                    "num_predict": int(MAX_TOKENS.get(task, 3000))},
        "keep_alive": "10m",
    }
    url = o["url"].rstrip("/") + "/api/chat"
    timeout = int(TIMEOUTS.get(task, o.get("timeout_seconds", 1200)))
    last_err = None
    for attempt in (1, 2):
        t0 = time.time()
        if attempt == 2:
            body["options"]["temperature"] = 0.6  # a little randomness helps it out of a loop
        try:
            r = requests.post(url, json=body, timeout=timeout)
            if r.status_code == 400 and "think" in r.text:
                body.pop("think", None)
                r = requests.post(url, json=body, timeout=timeout)
            r.raise_for_status()
            content = r.json()["message"]["content"]
            log(f"[ollama] {model} attempt {attempt} in {time.time() - t0:.1f}s, {len(content)} chars")
            return json.loads(content)
        except json.JSONDecodeError as e:
            last_err = f"the model's answer wasn't valid JSON ({e})"
        except requests.RequestException as e:
            last_err = str(e)
    raise BrainError(f"The local model failed twice: {last_err}")


# --------------------------------------------------------------------------- the brain


def uses_claude(cfg: dict, task: str) -> bool:
    brain = cfg.get("brain", "hybrid")
    return brain == "claude" or (brain == "hybrid" and task in cfg.get("hybrid_claude_tasks", []))


def think(cfg: dict, task: str, system: str, prompt: str, schema: dict) -> dict:
    """Ask the brain for a JSON answer.

    brain = "ollama": everything on local Qwen.  "claude": everything on Claude.
    "hybrid" (default): writing that recruiters read goes to Claude, bulk work (scoring) stays local.
    """
    if uses_claude(cfg, task):
        say(f"  (Claude is drafting: {task}...)", "dim")
        return run_claude(cfg, system, prompt, schema, cfg["claude"].get("brain_model", "sonnet"))
    o = cfg["ollama"]
    model = o["smart_model"] if task in o.get("use_smart_model_for", []) else o["fast_model"]
    say(f"  (local {model} is drafting: {task}. This can take a few minutes on this laptop...)", "dim")
    return run_ollama(cfg, system, prompt, schema, model, task)
