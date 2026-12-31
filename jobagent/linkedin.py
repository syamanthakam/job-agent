"""LinkedIn drafts. The agent writes them; you paste them in yourself.

LinkedIn's rules ban bots on accounts, so nothing here touches LinkedIn.
"""
from __future__ import annotations

import datetime as _dt

from . import config, gate, profile
from .llm import think
from .util import clip, say

SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "maxLength": 220},
        "about": {"type": "string", "maxLength": 2600},
        "experience": {"type": "array", "items": {"type": "object", "properties": {
            "role": {"type": "string"}, "org": {"type": "string"}, "description": {"type": "string"}},
            "required": ["role", "org", "description"]}},
        "projects": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "description": {"type": "string"}}, "required": ["name", "description"]}},
        "top_skills": {"type": "array", "items": {"type": "string"}, "maxItems": 15},
        "open_to_work_titles": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
    },
    "required": ["headline", "about", "experience", "projects", "top_skills", "open_to_work_titles"],
}

SYSTEM = (
    "You write LinkedIn profile sections for a student looking for software engineering or cybersecurity roles. "
    "Use ONLY the facts. Plain, confident, first person, no buzzword soup, no emojis. Headline under 220 characters. "
    "About: 3 short paragraphs, under 1,800 characters. Each experience description: 2-4 lines of what they did and "
    "the tools used. Pick skills recruiters search for that the facts support."
)


def draft(cfg: dict) -> None:
    if not profile.facts_ready():
        say("Fill in profile/facts.md first (menu option 1).", "red")
        return
    current = config.PROFILE / "linkedin-current.txt"
    cur = current.read_text(encoding="utf-8") if current.exists() else ""
    facts = profile.full_facts()

    def make(feedback):
        prompt = f"FACTS:\n{clip(facts, 9000)}\n"
        if cur:
            prompt += f"\nTHEIR CURRENT LINKEDIN TEXT (improve on it):\n{clip(cur, 4000)}\n"
        if feedback:
            prompt += f"\n{feedback}\n"
        return think(cfg, "linkedin", SYSTEM, prompt, SCHEMA)

    d, verdict = gate.draft_and_review(cfg, "LinkedIn draft", "LinkedIn profile sections", make, render, facts_text=facts)
    out = config.OUTPUTS / "linkedin" / f"linkedin-draft-{_dt.date.today():%Y-%m-%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    note = "" if verdict["verdict"] == "approve" else "> Claude did not fully approve this. Check it before pasting.\n\n"
    out.write_text("# LinkedIn draft - paste these in yourself\n\n" + note + render(d), encoding="utf-8")
    say(f"Saved {out}. Opening it now. Copy each section into LinkedIn yourself.", "green")
    profile.open_in_editor(out)


def render(d: dict) -> str:
    parts = [f"## Headline\n{d['headline']}\n", f"## About\n{d['about']}\n", "## Experience"]
    for e in d["experience"]:
        parts.append(f"### {e['role']} - {e['org']}\n{e['description']}\n")
    parts.append("## Projects")
    for p in d["projects"]:
        parts.append(f"### {p['name']}\n{p['description']}\n")
    parts.append("## Top skills\n" + ", ".join(d["top_skills"]))
    parts.append("\n## Open to work (job titles)\n" + ", ".join(d["open_to_work_titles"]))
    return "\n".join(parts)
