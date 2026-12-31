"""The approval gate.

    local model drafts  ->  Claude reviews  ->  (revise loop)  ->  you approve  ->  action

Drafts that only save files on this laptop need Claude's check.
Anything that leaves the laptop (submitting an application, pushing to GitHub)
needs Claude's approval AND your typed 'yes'. There is no way around this in the code.
"""
from __future__ import annotations

from typing import Callable

from . import config, reviewer
from .util import ask_yes, log, say, stamp


def draft_and_review(
    cfg: dict,
    kind: str,
    what: str,
    draft: Callable[[str | None], object],
    render: Callable[[object], str],
    facts_text: str = "",
    extra: str = "",
):
    """Draft with the brain, have Claude review, and let the brain revise until approved or out of rounds."""
    max_rounds = int(cfg["review"].get("max_revision_rounds", 2))
    feedback = None
    plan = None
    verdict = {"verdict": "unavailable", "summary": "not reviewed", "issues": []}
    for rnd in range(max_rounds + 1):
        plan = draft(feedback)
        say(f"  Sending to Claude for review (round {rnd + 1})...", "dim")
        verdict = reviewer.review(cfg, kind, what, render(plan), facts_text, extra)
        show_verdict(verdict)
        if verdict["verdict"] != "revise" or rnd == max_rounds:
            break
        say("  Applying Claude's fixes...", "dim")
        feedback = reviewer.issues_as_feedback(verdict)
    return plan, verdict


def show_verdict(verdict: dict) -> None:
    v = verdict.get("verdict")
    color = {"approve": "green", "revise": "yellow", "reject": "red"}.get(v, "red")
    label = {"approve": "Claude approved", "revise": "Claude asked for changes", "reject": "Claude rejected this",
             "unavailable": "Claude couldn't review this"}.get(v, v)
    say(f"  {label}: {verdict.get('summary', '')}", color)
    if verdict.get("issues") and v != "approve":
        say(reviewer.format_issues(verdict))
    elif verdict.get("issues"):
        minor = [i for i in verdict["issues"] if i.get("severity") == "minor"]
        if minor:
            say("  Minor notes: " + "; ".join(i.get("problem", "") for i in minor), "dim")


def approve_outgoing(kind: str, what: str, plan_text: str, verdict: dict) -> bool:
    """Final gate for anything that leaves the laptop."""
    if verdict.get("verdict") != "approve":
        say(f"  Not sending: {what}. Claude has to approve it first, and it didn't.", "red")
        _record(kind, what, "blocked (no Claude approval)")
        return False
    say("")
    say("=" * 70, "cyan")
    say(f"READY TO SEND: {what}", "bold")
    say("=" * 70, "cyan")
    say(plan_text)
    say("-" * 70, "cyan")
    say(f"Claude's check: approved. {verdict.get('summary', '')}", "green")
    ok = ask_yes(f"Send it? {what}", details=plan_text)
    _record(kind, what, "approved by user" if ok else "declined by user")
    if not ok:
        say("  Stopped. Nothing was sent.", "yellow")
    return ok


def _record(kind: str, what: str, outcome: str) -> None:
    log(f"[gate] {kind}: {what} -> {outcome}")
    with open(config.LOGS / "approvals.log", "a", encoding="utf-8") as f:
        f.write(f"{stamp()}\t{kind}\t{what}\t{outcome}\n")
