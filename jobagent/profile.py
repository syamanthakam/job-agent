"""Your profile: the only source of truth the agent may use about you.

profile/facts.md      everything true about you (education, jobs, projects, skills)
profile/answers.json  contact details and your fixed answers to sensitive questions
profile/projects.json projects for the portfolio site
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from . import config, gate
from .llm import think
from .util import read_json, say, write_json

FACTS = config.PROFILE / "facts.md"
ANSWERS = config.PROFILE / "answers.json"
PROJECTS = config.PROFILE / "projects.json"

# Questions the model must never answer on its own.
SENSITIVE = re.compile(
    r"authori[sz]ed|work permit|eligib|sponsor|visa|immigration|citizen|right to work|"
    r"gender|sex\b|pronoun|race|ethnic|hispanic|latin|veteran|disab|"
    r"salary|compensation|pay expectation|desired pay|"
    r"criminal|convict|felony|background check|"
    r"social security|ssn|date of birth|birth ?date|\bage\b|"
    r"sexual orientation|transgender|religio",
    re.I,
)


def facts_text() -> str:
    return FACTS.read_text(encoding="utf-8") if FACTS.exists() else ""


def answers() -> dict:
    return read_json(ANSWERS, {})


def projects() -> list:
    return read_json(PROJECTS, [])


def facts_ready() -> bool:
    t = facts_text()
    return bool(t) and "FILL ME IN" not in t


def contact_block(a: dict | None = None) -> str:
    a = a or answers()
    keys = ["first_name", "last_name", "email", "phone", "location_display", "linkedin_url", "github_url", "portfolio_url"]
    return "\n".join(f"{k}: {a.get(k, '')}" for k in keys if a.get(k))


def full_facts() -> str:
    """Facts plus contact details, for the reviewer and the brain."""
    return f"{facts_text()}\n\n## Contact (from answers.json)\n{contact_block()}"


AUTH_Q = re.compile(r"authori[sz]ed|eligible to work|right to work|work permit", re.I)
SPONSOR_Q = re.compile(r"sponsor|visa", re.I)


def _qkey(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", label.lower()).strip()


def standard_answer(label: str) -> str | None:
    """Return the user's saved answer for a question label, if one matches."""
    items = answers().get("standard_answers", [])
    key = _qkey(label)
    for item in items:  # an answer you gave to this exact question before
        if item.get("answer") and item.get("exact") and item["exact"] == key:
            return item["answer"]
    if AUTH_Q.search(label) and SPONSOR_Q.search(label):
        return None  # e.g. "authorized to work without sponsorship?": the right answer depends on the wording, so ask
    low = label.lower()
    for item in items:
        if item.get("answer") and any(m.lower() in low for m in item.get("match", [])):
            return item["answer"]
    return None


def save_standard_answer(label: str, answer: str) -> None:
    a = answers()
    a.setdefault("standard_answers", []).insert(0, {"exact": _qkey(label), "match": [], "answer": answer})
    write_json(ANSWERS, a)


def open_in_editor(path: Path) -> None:
    try:
        if os.name == "nt":
            subprocess.Popen(["notepad.exe", str(path)])
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass


# --------------------------------------------------------------------------- build facts from a resume

FACTS_SCHEMA = {
    "type": "object",
    "properties": {"facts_markdown": {"type": "string"}},
    "required": ["facts_markdown"],
}

FACTS_SYSTEM = (
    "You turn a resume into a plain, complete facts file. Copy facts exactly: names of schools, employers, job titles, "
    "dates, technologies, project names, links, numbers. Never add anything that isn't in the resume. "
    "Use these markdown sections: ## Education, ## Experience, ## Projects, ## Skills, ## Certifications and awards, "
    "## Other facts. Under each role or project, list every bullet as a separate fact."
)


def resume_text(path: Path) -> str:
    """Text of a resume: PDF or Word (.docx), with link targets from Word files appended."""
    if path.suffix.lower() == ".docx":
        import html as _html
        import zipfile

        z = zipfile.ZipFile(path)
        xml = z.read("word/document.xml").decode("utf-8", "replace")
        lines = []
        for para in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
            para = re.sub(r"<w:tab/>", "\t", para)
            runs = re.findall(r"<w:t(?: [^>]*)?>(.*?)</w:t>|(\t)", para, re.S)
            t = "".join(a or b for a, b in runs)
            t = _html.unescape(t).strip()
            if t:
                lines.append(t)
        links = re.findall(r'Target="(https?://[^"]+)"', z.read("word/_rels/document.xml.rels").decode("utf-8", "replace"))
        return "\n".join(lines) + ("\n\nLinks in the document: " + ", ".join(dict.fromkeys(links)) if links else "")
    from pypdf import PdfReader

    return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages).strip()


def build_facts_from_resume(cfg: dict, pdf_path: str) -> None:
    path = Path(pdf_path.strip().strip('"').strip("'").strip().lstrip("& ").strip("'"))
    if not path.exists():
        say(f"Can't find {path}", "red")
        return
    text = resume_text(path)
    if len(text) < 200:
        say("Couldn't read much text from that file (it may be a scanned image). Fill in profile/facts.md by hand instead.", "red")
        return
    say(f"Read {len(text)} characters from {path.name}.")

    def draft(feedback):
        prompt = f"RESUME TEXT:\n{text}\n"
        if feedback:
            prompt += f"\n{feedback}\n"
        return think(cfg, "facts", FACTS_SYSTEM, prompt, FACTS_SCHEMA)

    plan, verdict = gate.draft_and_review(
        cfg, "facts file", f"facts file from {path.name}", draft, lambda p: p["facts_markdown"],
        facts_text=f"(The resume itself is the source of truth here.)\n{text}",
        extra="Check that the facts file copies the resume faithfully, misses nothing important, and invents nothing.",
    )
    md = plan["facts_markdown"].strip()
    if FACTS.exists():
        shutil.copy(FACTS, FACTS.with_suffix(".md.bak"))
    keep = ""
    if FACTS.exists():
        m = re.search(r"(## Do not mention.*)", FACTS.read_text(encoding="utf-8"), re.S)
        keep = m.group(1) if m else ""
    header = "# Facts about me\n\nThe agent may only use what is written here. Edit anything that's wrong.\n\n"
    if verdict["verdict"] != "approve":
        header += "> NOTE: Claude did not fully approve this draft. Check it carefully.\n\n"
    FACTS.write_text(header + md + ("\n\n" + keep if keep else "\n\n## Do not mention\n- GPA\n"), encoding="utf-8")
    say(f"Saved {FACTS}. Opening it so you can check every line.", "green")
    open_in_editor(FACTS)
