"""Interview prep for one job: likely questions, answer outlines and STAR stories from your real facts."""
from __future__ import annotations

from . import gate, profile, resume
from .llm import think
from .util import clip, say

SCHEMA = {
    "type": "object",
    "properties": {
        "technical_questions": {"type": "array", "items": {"type": "object", "properties": {
            "question": {"type": "string"}, "how_to_answer": {"type": "string"}}, "required": ["question", "how_to_answer"]},
            "maxItems": 8},
        "behavioral_questions": {"type": "array", "items": {"type": "object", "properties": {
            "question": {"type": "string"}, "story_to_use": {"type": "string"}}, "required": ["question", "story_to_use"]},
            "maxItems": 6},
        "star_stories": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "situation": {"type": "string"}, "task": {"type": "string"},
            "action": {"type": "string"}, "result": {"type": "string"}},
            "required": ["title", "situation", "task", "action", "result"]}, "maxItems": 4},
        "gaps_to_prepare": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
        "questions_to_ask_them": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
    },
    "required": ["technical_questions", "behavioral_questions", "star_stories", "gaps_to_prepare", "questions_to_ask_them"],
}

SYSTEM = (
    "You prepare a student for an interview for one specific job. Use ONLY the candidate facts for stories and "
    "answers: never invent experience, numbers or outcomes. If a result isn't in the facts, say what they could "
    "honestly say instead. Questions should be what this employer would really ask for this role."
)


def prep(cfg: dict, job: dict) -> None:
    facts = profile.full_facts()
    jd = clip(job.get("description", ""), 6000)

    def make(feedback):
        prompt = f"CANDIDATE FACTS:\n{clip(facts, 9000)}\n\nJOB: {job['title']} at {job['company']}\n{jd}\n"
        if feedback:
            prompt += f"\n{feedback}\n"
        return think(cfg, "interview prep", SYSTEM, prompt, SCHEMA)

    d, verdict = gate.draft_and_review(cfg, "interview prep", f"interview prep for {job['title']} at {job['company']}",
                                       make, render, facts_text=facts, extra=f"JOB DESCRIPTION:\n{jd}")
    folder = resume.job_folder(job)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / "interview-prep.md"
    note = "" if verdict["verdict"] == "approve" else "> Claude did not fully approve this; check the stories against your facts.\n\n"
    out.write_text(f"# Interview prep: {job['title']} at {job['company']}\n\n{note}{render(d)}", encoding="utf-8")
    say(f"Saved {out}", "green")
    profile.open_in_editor(out)


def render(d: dict) -> str:
    p = ["## Technical questions"]
    p += [f"**{q['question']}**\n{q['how_to_answer']}\n" for q in d["technical_questions"]]
    p.append("## Behavioral questions")
    p += [f"**{q['question']}**\nUse: {q['story_to_use']}\n" for q in d["behavioral_questions"]]
    p.append("## Your STAR stories")
    for s in d["star_stories"]:
        p.append(f"### {s['title']}\n- Situation: {s['situation']}\n- Task: {s['task']}\n- Action: {s['action']}\n- Result: {s['result']}\n")
    if d["gaps_to_prepare"]:
        p.append("## Gaps to prepare for\n" + "\n".join(f"- {g}" for g in d["gaps_to_prepare"]))
    p.append("\n## Questions to ask them\n" + "\n".join(f"- {q}" for q in d["questions_to_ask_them"]))
    return "\n".join(p)
