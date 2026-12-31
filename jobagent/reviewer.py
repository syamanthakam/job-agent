"""Claude's check: every plan the local model makes is reviewed before it's used."""
from __future__ import annotations

import datetime as _dt
import json

from . import config
from .llm import BrainError, run_claude
from .util import slug, write_json

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["approve", "revise", "reject"]},
        "summary": {"type": "string", "description": "One or two sentences for the user."},
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": ["blocker", "major", "minor"]},
                    "where": {"type": "string"},
                    "problem": {"type": "string"},
                    "fix": {"type": "string"},
                },
                "required": ["severity", "problem", "fix"],
            },
        },
    },
    "required": ["verdict", "summary", "issues"],
}

REVIEWER_SYSTEM = (
    "You are the reviewer in a job-search agent run by a student. A small local model drafts plans; "
    "you check them before anything is used, submitted or pushed. You have no tools: judge only the text you are given. "
    "Be strict about honesty: every claim about the candidate must be supported by the FACTS section. Invented skills, "
    "employers, dates, metrics, degrees, links or credentials are blockers. Sensitive answers (work authorization, "
    "sponsorship, visa, demographic, salary, criminal history) must match the candidate's own saved answers exactly; "
    "anything else is a blocker. Flag anything that could embarrass the candidate, break a site's rules, leak private data, "
    "or submit to the wrong place. Approve only when it is accurate and ready. Use 'revise' when fixable, 'reject' when the "
    "whole approach is wrong. Keep fixes concrete so the local model can apply them."
)


def review(cfg: dict, kind: str, what: str, plan_text: str, facts_text: str = "", extra: str = "") -> dict:
    """Send a plan to Claude. Returns the verdict dict and saves it under logs/reviews."""
    prompt = (
        f"TASK TYPE: {kind}\nWHAT THE AGENT WANTS TO DO: {what}\n\n"
        f"=== FACTS (the only true information about the candidate) ===\n{facts_text or '(none given)'}\n\n"
        f"=== CONTEXT ===\n{extra or '(none)'}\n\n"
        f"=== PLAN TO REVIEW ===\n{plan_text}\n"
    )
    try:
        verdict = run_claude(cfg, REVIEWER_SYSTEM, prompt, VERDICT_SCHEMA, cfg["claude"].get("review_model", "sonnet"))
    except BrainError as e:
        verdict = {"verdict": "unavailable", "summary": str(e), "issues": []}
    verdict.setdefault("issues", [])
    name = f"{_dt.datetime.now():%Y%m%d-%H%M%S}-{slug(kind)}-{slug(what, 40)}.json"
    write_json(config.LOGS / "reviews" / name, {"kind": kind, "what": what, "plan": plan_text, "verdict": verdict})
    return verdict


def format_issues(verdict: dict) -> str:
    lines = []
    for i, it in enumerate(verdict.get("issues", []), 1):
        where = f" [{it.get('where')}]" if it.get("where") else ""
        lines.append(f"{i}. ({it.get('severity', '?')}){where} {it.get('problem')}\n   Fix: {it.get('fix')}")
    return "\n".join(lines) or "(no issues listed)"


def issues_as_feedback(verdict: dict) -> str:
    return "The reviewer asked for these changes. Apply every one of them:\n" + format_issues(verdict)


def as_text(obj) -> str:
    return obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False)
