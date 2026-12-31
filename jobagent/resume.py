"""Tailored resume and cover letter for one job, built only from profile/facts.md."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from . import config, gate, jobs, keywords, profile, reviewer, tracker
from .browser import PdfRenderer, html_to_pdf
from .llm import think
from .turns import turn
from .util import clip, esc, read_json, say, slug, write_json

RESUME_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "education": {"type": "array", "items": {"type": "object", "properties": {
            "school": {"type": "string"}, "degree": {"type": "string"}, "location": {"type": "string"},
            "dates": {"type": "string"}, "details": {"type": "array", "items": {"type": "string"}}},
            "required": ["school", "degree", "dates"]}},
        "experience": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "org": {"type": "string"}, "location": {"type": "string"},
            "dates": {"type": "string"}, "bullets": {"type": "array", "items": {"type": "string"}}},
            "required": ["title", "org", "dates", "bullets"]}},
        "projects": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "tech": {"type": "string"}, "dates": {"type": "string"}, "link": {"type": "string"},
            "bullets": {"type": "array", "items": {"type": "string"}}},
            "required": ["name", "bullets"]}},
        "skills": {"type": "array", "items": {"type": "object", "properties": {
            "category": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}}},
            "required": ["category", "items"]}},
        "certifications": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "education", "experience", "projects", "skills"],
}

RESUME_SYSTEM = (
    "You tailor a one-page resume for one job. Use ONLY the candidate facts: never invent employers, titles, dates, "
    "skills, numbers, links or results. You may reorder, select and reword facts to stress what this job asks for. "
    "Start bullets with strong verbs and keep each bullet under 24 words. It must fit one page: a summary of at most "
    "35 words that says what the candidate is looking for and when they can start (from the facts), at most 3 "
    "experience entries with at most 3 bullets each, at most 3 projects with at most 2 bullets each, and at most 4 "
    "skill groups of related items. List experience newest first. Give each project its dates from the facts. "
    "Keep project names exactly as in the facts. "
    "Follow every rule in the facts' 'Do not mention' section (for example, never include GPA)."
)

LETTER_SCHEMA = {
    "type": "object",
    "properties": {"paragraphs": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 4}},
    "required": ["paragraphs"],
}

LETTER_SYSTEM = (
    "You write a short, specific cover letter (3-4 paragraphs, under 300 words) for one job, using ONLY the candidate "
    "facts. No invented experience, no cliches, no flattery. Open by naming the exact role and company and why it fits "
    "the candidate's goals in the facts. Show why the candidate's real projects and internships fit this role, and "
    "say when they graduate and can start. Do not write the greeting, sign-off, address or date: the agent adds "
    "'Dear <company> hiring team,' and 'Sincerely, <name>' around your paragraphs."
)

# Layout steps from roomy to compact. Body text never goes below 10 pt.
LEVELS = [
    {"font": 10.5, "lh": 1.28, "h2": "9px 0 4px 0", "ul": "2px 0 5px 0", "entry": 4, "margins": None},
    {"font": 10.5, "lh": 1.2, "h2": "7px 0 3px 0", "ul": "1px 0 3px 0", "entry": 3, "margins": None},
    {"font": 10.2, "lh": 1.17, "h2": "6px 0 3px 0", "ul": "1px 0 2px 0", "entry": 2,
     "margins": {"top": "0.45in", "bottom": "0.45in", "left": "0.55in", "right": "0.55in"}},
    {"font": 10.0, "lh": 1.14, "h2": "5px 0 2px 0", "ul": "0 0 2px 0", "entry": 2,
     "margins": {"top": "0.4in", "bottom": "0.4in", "left": "0.5in", "right": "0.5in"}},
]


def css(level: int = 0) -> str:
    L = LEVELS[max(0, min(level, len(LEVELS) - 1))]
    return f"""
body{{font-family:Calibri,Arial,Helvetica,sans-serif;font-size:{L['font']}pt;color:#111;line-height:{L['lh']};margin:0}}
h1{{font-size:19pt;margin:0 0 2px 0;letter-spacing:.3px}}
.contact{{font-size:9.5pt;color:#333;margin-bottom:4px}}
h2{{font-size:10.5pt;text-transform:uppercase;letter-spacing:.8px;border-bottom:1px solid #444;margin:{L['h2']};padding-bottom:1px}}
.row{{display:flex;justify-content:space-between;gap:12px}}
.row>span:last-child{{white-space:nowrap}}
.row b{{font-weight:700}}.muted{{color:#444}}
ul{{margin:{L['ul']};padding-left:16px}}li{{margin:0 0 1px 0}}
.entry{{margin-bottom:{L['entry']}px}}p{{margin:0 0 6px 0}}
"""


CSS = css(0)


def _short_link(url: str) -> str:
    return (url or "").replace("https://", "").replace("http://", "").replace("www.", "").rstrip("/")


def contact_line(a: dict) -> str:
    links = [_short_link(a.get(k, "")) for k in ("linkedin_url", "github_url", "portfolio_url")]
    parts = [a.get("email"), a.get("phone"), a.get("location_display"), *links]
    return " | ".join(esc(p) for p in parts if p)


def full_name(a: dict) -> str:
    return " ".join(x for x in [a.get("first_name"), a.get("last_name")] if x) or "Your Name"


def render_resume(r: dict, a: dict, level: int = 0) -> str:
    h = [f"<html><head><meta charset='utf-8'><style>{css(level)}</style></head><body>",
         f"<h1>{esc(full_name(a))}</h1><div class='contact'>{contact_line(a)}</div>"]
    if r.get("summary"):
        h.append(f"<h2>Summary</h2><p>{esc(r['summary'])}</p>")
    if r.get("education"):
        h.append("<h2>Education</h2>")
        for e in r["education"]:
            h.append(f"<div class='entry'><div class='row'><span><b>{esc(e['school'])}</b>"
                     f"{(' - ' + esc(e.get('location'))) if e.get('location') else ''}</span><span class='muted'>{esc(e['dates'])}</span></div>"
                     f"<div>{esc(e['degree'])}</div>")
            if e.get("details"):
                h.append("<ul>" + "".join(f"<li>{esc(d)}</li>" for d in e["details"]) + "</ul>")
            h.append("</div>")
    for key, label in (("experience", "Experience"), ("projects", "Projects")):
        if r.get(key):
            h.append(f"<h2>{label}</h2>")
            for e in r[key]:
                if key == "experience":
                    left = f"<b>{esc(e['title'])}</b>, {esc(e['org'])}{(' - ' + esc(e.get('location'))) if e.get('location') else ''}"
                    right = esc(e.get("dates", ""))
                else:
                    link = _short_link(e.get("link", ""))
                    left = (f"<b>{esc(e['name'])}</b>{(' | ' + esc(e.get('tech'))) if e.get('tech') else ''}"
                            f"{(' | <span class=muted>' + esc(link) + '</span>') if link else ''}")
                    right = esc(e.get("dates", ""))
                h.append(f"<div class='entry'><div class='row'><span>{left}</span><span class='muted'>{right}</span></div>"
                         "<ul>" + "".join(f"<li>{esc(b)}</li>" for b in e.get("bullets", [])) + "</ul></div>")
    if r.get("skills"):
        h.append("<h2>Skills</h2>")
        for s in r["skills"]:
            h.append(f"<div><b>{esc(s['category'])}:</b> {esc(', '.join(s.get('items', [])))}</div>")
    if r.get("certifications"):
        h.append("<h2>Certifications</h2><div>" + esc("; ".join(r["certifications"])) + "</div>")
    h.append("</body></html>")
    return "".join(h)


def render_letter(paragraphs: list[str], a: dict, job: dict) -> str:
    body = "".join(f"<p>{esc(p)}</p>" for p in paragraphs)
    return (f"<html><head><meta charset='utf-8'><style>{css(0)} body{{font-size:11pt;line-height:1.45}}</style></head><body>"
            f"<h1>{esc(full_name(a))}</h1><div class='contact'>{contact_line(a)}</div><br>"
            f"<p>Dear {esc(job.get('company') or 'Hiring')} hiring team,</p>{body}<p>Sincerely,<br>{esc(full_name(a))}</p></body></html>")


def order_like_facts(entries: list[dict], facts: str, key: str) -> list[dict]:
    """Keep experience in the order the facts list it (newest first), whatever order the model chose."""
    low = facts.lower()

    def pos(e: dict) -> int:
        name = (e.get(key) or "").lower()
        words = [w for w in re.findall(r"[a-z0-9]+", name) if len(w) >= 4] or [name]
        hits = [low.find(w) for w in words if low.find(w) >= 0]
        return min(hits) if hits else 10 ** 9

    return sorted(entries, key=pos)


def _trim_once(r: dict) -> str | None:
    """Remove the least important piece of content. Returns a description, or None when nothing more can go."""
    for e in r.get("education", []):
        if e.get("details"):
            return f"education detail '{e['details'].pop()}'"
    # Bullets: take from the entry with the most bullets, projects before experience, later (older) entries first.
    cands = []
    for kind, floor in (("projects", 1), ("experience", 2)):
        for i, e in enumerate(r.get(kind, [])):
            if len(e.get("bullets", [])) > floor:
                cands.append((len(e["bullets"]), kind == "projects", i, kind))
    if cands:
        _, _, i, kind = max(cands)
        e = r[kind][i]
        b = e["bullets"].pop()
        return f"a bullet from {e.get('org') or e.get('name')}: '{b}'"
    if len(r.get("projects", [])) > 2:
        return f"the project '{r['projects'].pop()['name']}'"
    if r.get("summary"):
        r["summary"] = ""
        return "the summary"
    for e in reversed(r.get("experience", [])):
        if len(e.get("bullets", [])) > 1:
            return f"a bullet from {e.get('org')}: '{e['bullets'].pop()}'"
    return None


CAPS = {"projects": 3, "experience_bullets": 4, "project_bullets": 3, "skills": 5}


def enforce_caps(r: dict) -> list[str]:
    """Apply the limits the model was given, in case it went over. The model lists the most relevant items first."""
    cut = []
    while len(r.get("projects", [])) > CAPS["projects"]:
        cut.append(f"the project '{r['projects'].pop()['name']}'")
    for kind, cap in (("experience", CAPS["experience_bullets"]), ("projects", CAPS["project_bullets"])):
        for e in r.get(kind, []):
            while len(e.get("bullets", [])) > cap:
                cut.append(f"a bullet from {e.get('org') or e.get('name')}: '{e['bullets'].pop()}'")
    if len(r.get("skills", [])) > CAPS["skills"]:
        r["skills"] = r["skills"][:CAPS["skills"]]
    return cut


def fit_one_page(r: dict, a: dict, pdf: Path) -> tuple[dict, int, int, list[str]]:
    """Render, tightening the layout and then trimming content until it fits on one page.
    Returns (resume, layout level, pages, what was trimmed)."""
    r = copy.deepcopy(r)
    trimmed: list[str] = enforce_caps(r)
    with PdfRenderer() as R:
        for level, L in enumerate(LEVELS):
            pages = R.render(render_resume(r, a, level), pdf, L["margins"])
            if pages == 1:
                return r, level, pages, trimmed
        level = len(LEVELS) - 1
        while pages > 1:
            what = _trim_once(r)
            if not what:
                break
            trimmed.append(what)
            pages = R.render(render_resume(r, a, level), pdf, LEVELS[level]["margins"])
    return r, level, pages, trimmed


def letter_text(paragraphs: list[str], a: dict, job: dict) -> str:
    return (f"Dear {job.get('company') or 'Hiring'} hiring team,\n\n" + "\n\n".join(paragraphs)
            + f"\n\nSincerely,\n{full_name(a)}")


def render_letter_text(text: str, a: dict) -> str:
    """The letter exactly as typed (used after you edit it)."""
    body = "".join("<p>" + esc(p.strip()).replace("\n", "<br>") + "</p>" for p in re.split(r"\n\s*\n", text) if p.strip())
    return (f"<html><head><meta charset='utf-8'><style>{css(0)} body{{font-size:11pt;line-height:1.45}}</style></head><body>"
            f"<h1>{esc(full_name(a))}</h1><div class='contact'>{contact_line(a)}</div><br>{body}</body></html>")


def pdf_paths(job: dict) -> tuple[Path, Path]:
    name = slug(full_name(profile.answers()))
    return job_folder(job) / f"{name}-resume.pdf", job_folder(job) / f"{name}-cover-letter.pdf"


def save_edit(job: dict, r: dict, letter: str) -> dict:
    """Save what you edited, exactly as written: the layout may tighten, but no words are cut."""
    a = profile.answers()
    folder = job_folder(job)
    rpdf, lpdf = pdf_paths(job)
    with PdfRenderer() as R:
        for level, L in enumerate(LEVELS):
            pages = R.render(render_resume(r, a, level), rpdf, L["margins"])
            if pages == 1:
                break
        if letter.strip():
            R.render(render_letter_text(letter, a), lpdf)
    (folder / "resume.html").write_text(render_resume(r, a, level), encoding="utf-8")
    write_json(folder / "resume.json", r)
    docs = read_json(folder / "documents.json", {})
    kw = keywords.coverage(job.get("description", ""), json.dumps(r, ensure_ascii=False), profile.full_facts())
    (folder / "keywords.txt").write_text(keywords.report(kw) + "\n", encoding="utf-8")
    docs.update(resume_pdf=str(rpdf), pages=pages, resume_ok=False, letter_ok=False, edited=True,
                keyword_coverage=kw["coverage_pct"])
    if letter.strip():
        (folder / "cover-letter.txt").write_text(letter, encoding="utf-8")
        docs.update(letter_pdf=str(lpdf), letter_text=letter)
    write_json(folder / "documents.json", docs)
    return docs


def check_edit(cfg: dict, job: dict) -> dict:
    """Have Claude check your edited documents. It only comments; it never rewrites your words."""
    folder = job_folder(job)
    docs = read_json(folder / "documents.json", {})
    facts, a = profile.full_facts(), profile.answers()
    extra = (f"JOB DESCRIPTION:\n{clip(job.get('description', ''), 6000)}\n\nThe candidate edited this by hand. Their wording "
             "and style choices stand; only raise problems of accuracy, risk or clear mistakes.")
    plan = (f"RESUME HEADER: {full_name(a)} | {contact_line(a)}\n"
            + json.dumps(read_json(folder / "resume.json", {}), indent=1, ensure_ascii=False)
            + f"\n(Rendered length: {docs.get('pages')} page(s).)\n\nCOVER LETTER:\n{docs.get('letter_text', '(none)')}")
    v = reviewer.review(cfg, "edited documents", f"resume and cover letter for {job['title']} at {job['company']}", plan, facts, extra)
    gate.show_verdict(v)
    write_json(folder / "resume-review.json", v)
    ok = v["verdict"] == "approve"
    docs.update(resume_ok=ok and docs.get("pages") == 1, letter_ok=ok)
    write_json(folder / "documents.json", docs)
    return docs


def job_folder(job: dict) -> Path:
    return config.OUTPUTS / "applications" / slug(f"{job.get('company', '')}-{job.get('title', '')}")


def tailor(cfg: dict, job: dict, with_letter: bool = True, note: str = "") -> dict | None:
    with turn("job " + job["id"], f"{job['company']}'s documents"):
        now = str(tracker.load().get(job["id"], {}).get("status", ""))
        if now.startswith(("applied", "submitted")):
            say(f"Not redrafting {job['title']} at {job['company']}: you already applied.", "yellow")
            return None
        return _tailor(cfg, job, with_letter, note)


def _tailor(cfg: dict, job: dict, with_letter: bool = True, note: str = "") -> dict | None:
    if not profile.facts_ready():
        say("Fill in profile/facts.md first (menu option 1).", "red")
        return None
    if jobs.text_problem(job.get("description", "")):
        say(f"Not drafting for {job['title']} at {job['company']}: there's no job description to work from.", "yellow")
        jobs.mark_unread(job)
        return None
    a = profile.answers()
    facts = profile.full_facts()
    wish = f"\nTHE CANDIDATE ASKED FOR THIS CHANGE (follow it as far as the facts allow): {note}\n" if note.strip() else ""
    jd = clip(job.get("description", ""), 6000)
    folder = job_folder(job)
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / f"{slug(full_name(a))}-resume.pdf"
    state = {"pages": 1, "kw": None, "level": 0, "trimmed": [], "fitted": None}
    supported = sorted(keywords.find(job.get("description", "")) & keywords.find(facts))

    def draft(feedback):
        prompt = f"CANDIDATE FACTS:\n{clip(facts, 9000)}\n\nJOB: {job['title']} at {job['company']}\n{jd}\n{wish}"
        if supported:
            prompt += ("\nSkills this job asks for that the facts support (feature them where truthful): "
                       + ", ".join(supported) + "\n")
        if state["trimmed"]:
            prompt += ("\nThe last version was too long for one page, so these had to be cut: "
                       + "; ".join(state["trimmed"]) + ". Write a tighter version.\n")
        if feedback:
            prompt += f"\n{feedback}\n"
        r = think(cfg, "resume", RESUME_SYSTEM, prompt, RESUME_SCHEMA)
        r["experience"] = order_like_facts(r.get("experience", []), facts, "org")
        r, state["level"], state["pages"], state["trimmed"] = fit_one_page(r, a, pdf)
        state["kw"] = keywords.coverage(job.get("description", ""), json.dumps(r, ensure_ascii=False), facts)
        return r

    def review_text(r: dict) -> str:
        layout = LEVELS[state["level"]]
        out = (f"HEADER: {full_name(a)} | {contact_line(a)}\n\n" + json.dumps(r, indent=1, ensure_ascii=False)
               + f"\n\n(Rendered length: {state['pages']} page(s), body text {layout['font']} pt.)\n")
        if state["trimmed"]:
            out += "To fit one page the agent removed: " + "; ".join(state["trimmed"]) + "\n"
        return out + keywords.report(state["kw"])

    say(f"Tailoring your resume for {job['title']} at {job['company']}...", "cyan")
    r, verdict = gate.draft_and_review(
        cfg, "resume", f"resume for {job['title']} at {job['company']}", draft,
        review_text,
        facts_text=facts, extra=f"JOB DESCRIPTION:\n{jd}",
    )
    # The PDF on disk is from the last draft; make sure it's the version that was reviewed.
    r, state["level"], state["pages"], _ = fit_one_page(r, a, pdf)
    (folder / "resume.html").write_text(render_resume(r, a, state["level"]), encoding="utf-8")
    write_json(folder / "resume.json", r)
    write_json(folder / "resume-review.json", verdict)
    (folder / "keywords.txt").write_text(keywords.report(state["kw"]) + "\n", encoding="utf-8")
    result = {"resume_pdf": str(pdf), "resume_ok": verdict["verdict"] == "approve" and state["pages"] == 1,
              "pages": state["pages"], "keyword_coverage": state["kw"]["coverage_pct"], "trimmed_to_fit": state["trimmed"]}

    if with_letter:
        say("Writing the cover letter...", "cyan")

        def draft_letter(feedback):
            prompt = f"CANDIDATE FACTS:\n{clip(facts, 9000)}\n\nJOB: {job['title']} at {job['company']}\n{jd}\n{wish}"
            if feedback:
                prompt += f"\n{feedback}\n"
            return think(cfg, "cover letter", LETTER_SYSTEM, prompt, LETTER_SCHEMA)

        letter, lv = gate.draft_and_review(
            cfg, "cover letter", f"cover letter for {job['title']} at {job['company']}", draft_letter,
            lambda l: letter_text(l["paragraphs"], a, job), facts_text=facts, extra=f"JOB DESCRIPTION:\n{jd}",
        )
        lpdf = folder / f"{slug(full_name(a))}-cover-letter.pdf"
        html_to_pdf(render_letter(letter["paragraphs"], a, job), lpdf)
        full_letter = letter_text(letter["paragraphs"], a, job)
        (folder / "cover-letter.txt").write_text(full_letter, encoding="utf-8")
        result.update({"letter_pdf": str(lpdf), "letter_text": full_letter, "letter_ok": lv["verdict"] == "approve"})
        write_json(folder / "letter-review.json", lv)

    tracker.update(job["id"], resume=str(pdf), status="tailored" if result["resume_ok"] else "needs review")
    flag = "" if result["resume_ok"] else "  (Claude did NOT approve it. Read resume-review.json before using it.)"
    say(f"  {keywords.report(state['kw'])}", "dim")
    say(f"Saved to {folder}{flag}", "green" if result["resume_ok"] else "yellow")
    write_json(folder / "documents.json", result)
    return result
