"""Portfolio website: a one-page static site built from profile/projects.json and your facts,
ready for GitHub Pages at https://<username>.github.io
"""
from __future__ import annotations

import webbrowser

from . import config, gate, github, profile
from .llm import think
import json

from .util import ask, clip, esc, say, write_json

SITE = config.OUTPUTS / "portfolio_site"

SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "tagline": {"type": "string"},
        "about": {"type": "string"},
        "projects": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "blurb": {"type": "string"},
            "highlights": {"type": "array", "items": {"type": "string"}, "maxItems": 3}},
            "required": ["name", "blurb", "highlights"]}},
        "skills": {"type": "array", "items": {"type": "string"}, "maxItems": 18},
    },
    "required": ["headline", "tagline", "about", "projects", "skills"],
}

SYSTEM = (
    "You write the text for a student's one-page portfolio website, aimed at recruiters for software engineering and "
    "cybersecurity roles. Use ONLY the facts and the project list; never invent results, users or features. "
    "Headline: their name and focus. Tagline under 20 words. About: under 90 words, first person. For each project in "
    "the list, a 1-2 sentence blurb and up to 3 highlights. Keep the project names exactly as given."
)

CSS = """
:root{--bg:#0f1115;--card:#171a21;--text:#e8eaed;--muted:#a3a8b3;--accent:#6aa9ff}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;background:var(--bg);color:var(--text);line-height:1.6}
main{max-width:920px;margin:0 auto;padding:56px 22px}h1{font-size:2.2rem;margin:0}.tag{color:var(--muted);font-size:1.15rem;margin:6px 0 22px}
.links a{color:var(--accent);margin-right:16px;text-decoration:none}.links a:hover{text-decoration:underline}
h2{margin:44px 0 14px;font-size:1.2rem;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}
.card{background:var(--card);border:1px solid #232733;border-radius:12px;padding:18px}.card h3{margin:0 0 6px}
.card p{margin:0 0 8px;color:#cfd3da}.card ul{margin:0;padding-left:18px;color:var(--muted)}
.tech{font-size:.85rem;color:var(--accent);margin-top:10px}.card a{color:var(--accent);font-size:.9rem;margin-right:12px}
.skills span{display:inline-block;background:#1f2430;border:1px solid #2a3040;border-radius:999px;padding:4px 12px;margin:0 8px 8px 0;font-size:.9rem}
footer{color:var(--muted);font-size:.85rem;margin-top:56px}
"""


def render(copy: dict, projects: list, a: dict) -> str:
    copy_by_name = {c.get("name", "").strip().lower(): c for c in copy.get("projects", [])}
    links = [(a.get("github_url"), "GitHub"), (a.get("linkedin_url"), "LinkedIn"), (f"mailto:{a['email']}" if a.get("email") else "", "Email")]
    if (config.OUTPUTS / "portfolio_site" / "resume.pdf").exists():
        links.append(("resume.pdf", "Resume"))
    cards = []
    for p in projects:
        if not p.get("name") or p.get("name") == "FILL ME IN":
            continue
        c = copy_by_name.get(p["name"].strip().lower()) or {"name": p["name"], "blurb": p.get("description", ""),
                                                             "highlights": p.get("highlights", [])}
        c = dict(c, name=p["name"])
        tech = ", ".join(p.get("tech", []))
        plinks = "".join(f"<a href='{esc(u)}'>{t}</a>" for u, t in ((p.get("repo_url"), "Code"), (p.get("live_url"), "Live")) if u)
        cards.append(
            f"<div class='card'><h3>{esc(c['name'])}</h3><p>{esc(c['blurb'])}</p>"
            + ("<ul>" + "".join(f"<li>{esc(h)}</li>" for h in c.get("highlights", [])) + "</ul>" if c.get("highlights") else "")
            + (f"<div class='tech'>{esc(tech)}</div>" if tech else "") + (f"<div style='margin-top:8px'>{plinks}</div>" if plinks else "")
            + "</div>")
    name = " ".join(x for x in [a.get("first_name"), a.get("last_name")] if x)
    links_html = "".join(f"<a href='{esc(u)}'>{t}</a>" for u, t in links if u)
    skills_html = "".join(f"<span>{esc(s)}</span>" for s in copy["skills"])
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{esc(name or copy['headline'])}</title><meta name='description' content='{esc(copy['tagline'])}'><style>{CSS}</style></head>"
            f"<body><main><h1>{esc(copy['headline'])}</h1><p class='tag'>{esc(copy['tagline'])}</p>"
            f"<div class='links'>{links_html}</div>"
            f"<h2>About</h2><p>{esc(copy['about'])}</p><h2>Projects</h2><div class='grid'>{''.join(cards)}</div>"
            f"<h2>Skills</h2><div class='skills'>{skills_html}</div>"
            f"<footer>&copy; {esc(name)}</footer></main></body></html>")


def build(cfg: dict) -> bool:
    if not profile.facts_ready():
        say("Fill in profile/facts.md first (menu option 1).", "red")
        return False
    projects = profile.projects()
    if not projects or all(not p.get("name") or p.get("name") == "FILL ME IN" for p in projects):
        say("Add your projects to profile/projects.json first (name, description, tech, repo_url).", "red")
        profile.open_in_editor(profile.PROJECTS)
        return False
    a = profile.answers()
    facts = profile.full_facts()
    plist = "\n".join(f"- {p.get('name')}: {p.get('description', '')} | tech: {', '.join(p.get('tech', []))} | "
                      f"highlights: {'; '.join(p.get('highlights', []))}" for p in projects)

    def make(feedback):
        prompt = f"FACTS:\n{clip(facts, 7000)}\n\nPROJECTS:\n{plist}\n"
        if feedback:
            prompt += f"\n{feedback}\n"
        return think(cfg, "portfolio", SYSTEM, prompt, SCHEMA)

    copy, verdict = gate.draft_and_review(cfg, "portfolio site", "portfolio website text",
                                          make, lambda c: json.dumps(c, indent=1, ensure_ascii=False),
                                          facts_text=facts + "\n\n## Projects (from projects.json)\n" + plist)
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / "index.html").write_text(render(copy, projects, a), encoding="utf-8")
    write_json(config.DATA / "portfolio-copy.json", copy)
    if not (SITE / ".gitignore").exists():
        (SITE / ".gitignore").write_text("*.bak\n", encoding="utf-8")
    say(f"Built {SITE / 'index.html'}" + ("" if verdict["verdict"] == "approve" else "  (Claude did NOT approve the text; check it.)"),
        "green" if verdict["verdict"] == "approve" else "yellow")
    webbrowser.open((SITE / "index.html").as_uri())
    return verdict["verdict"] == "approve"


def publish(cfg: dict) -> None:
    if not (SITE / "index.html").exists():
        say("Build the site first.", "red")
        return
    user = cfg["github"].get("username") or ""
    repo = cfg["github"].get("portfolio_repo") or (f"{user}.github.io" if user else "")
    if not repo:
        user = ask("Your GitHub username:")
        repo = f"{user}.github.io"
        cfg = dict(cfg, github=dict(cfg["github"], username=user))
    if github.publish(cfg, SITE, repo, "Update portfolio site", f"portfolio site to {repo}", create_public=True):
        say(f"Your site will be live in a minute or two at https://{repo if repo.endswith('.github.io') else user + '.github.io/' + repo}", "green")
