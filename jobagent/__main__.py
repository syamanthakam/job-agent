"""Menu and commands.  Run:  run.bat   (or  python -m jobagent [command])"""
from __future__ import annotations

import shutil
import sys

import requests

from . import apply, config, github, interview, jobs, linkedin, portfolio, profile, resume, tracker, web, workflow
from .llm import BrainError, find_claude, ollama_up, run_claude
from .util import ask, ask_yes, read_json, say, write_json
from .workflow import READY

MENU = """
================= JOB AGENT =================
 Brain right now: {brain}
 Data folder: {data}
 Every plan is checked by Claude; anything that gets submitted or pushed also needs your 'yes'.

 Daily
  25  Open the approval page (see, edit and approve applications in your browser)
  16  Prepare applications now (search, score, tailor the best ones; submits nothing)
  17  Approve prepared applications (fill each form, Claude checks, you say yes)
  18  Follow-ups (applications with no news)
  19  Interview prep for a job
  24  Read job pages that came back empty (opens a browser window)
  23  Redo prepared applications (re-check fit, rebuild resumes and letters)

 Step by step
   3  Find jobs on company job boards
   4  Score new jobs for fit
   5  Show my shortlist
   6  Tailor resume + cover letter for one job
   7  Apply to one job
   8  Run the full loop, one job at a time
  22  Show jobs skipped as not eligible

 Profile and online presence
   1  Rebuild my facts from a resume (PDF or Word)
   9  Write LinkedIn drafts (you paste them in)
  10  Build my portfolio website
  11  Publish the portfolio to GitHub Pages
  12  Improve a GitHub repo's README and push it

 Settings
   2  Check that everything is installed
  13  Add a company (paste its careers link)
  14  Add a single job (paste its link)
  15  Switch brain (hybrid -> all Claude -> all local)
  20  Turn on the nightly prepare run
  21  Stop the nightly prepare run
   0  Quit
"""


def brain_label(cfg: dict) -> str:
    b = cfg.get("brain", "hybrid")
    if b == "claude":
        return f"all Claude ({cfg['claude'].get('brain_model')}) via Claude Code - fastest, uses the most Claude usage"
    if b == "ollama":
        return f"all local Qwen ({cfg['ollama']['fast_model']}) - free and private, slower"
    return "hybrid - Claude writes what recruiters read, local Qwen scores jobs"


def doctor(cfg: dict, test_claude: bool = True) -> None:
    say("Checking setup...", "cyan")
    if ollama_up(cfg):
        tags = requests.get(cfg["ollama"]["url"].rstrip("/") + "/api/tags", timeout=10).json().get("models", [])
        names = {m["name"] for m in tags}
        for m in (cfg["ollama"]["fast_model"], cfg["ollama"]["smart_model"]):
            say(f"  Ollama model {m}: {'OK' if m in names else 'MISSING (run: ollama pull <model>)'}", "green" if m in names else "red")
    else:
        say("  Ollama: not running. Start the Ollama app.", "red")
    exe = find_claude(cfg)
    say(f"  Claude Code: {'found at ' + exe if exe else 'NOT installed (needed for the review step)'}", "green" if exe else "red")
    if exe and test_claude:
        try:
            r = run_claude(cfg, "Answer briefly.", "Reply with ok=true.",
                           {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                           cfg["claude"].get("review_model", "sonnet"))
            say(f"  Claude review test: {'OK' if r.get('ok') else r}", "green")
        except BrainError as e:
            say(f"  Claude review test failed: {e}", "red")
    for tool, why in (("git", "for GitHub pushes"), ("gh", "optional, to create new GitHub repos")):
        say(f"  {tool}: {'OK' if shutil.which(tool) else 'not found (' + why + ')'}", "green" if shutil.which(tool) else "yellow")
    try:
        from playwright.sync_api import sync_playwright

        from .browser import _launch_args
        with sync_playwright() as p:
            p.chromium.launch(headless=True, **_launch_args()).close()
        say("  Browser for applications: OK", "green")
    except Exception as e:
        say(f"  Browser for applications: not ready ({str(e).splitlines()[0][:120]}). Run setup.bat again.", "red")
    say(f"  Facts file: {'OK' if profile.facts_ready() else 'not filled in yet (option 1)'}", "green" if profile.facts_ready() else "yellow")
    a = profile.answers()
    missing = [k for k in ("first_name", "last_name", "email", "phone") if not a.get(k)]
    say(f"  answers.json: {'OK' if not missing else 'missing ' + ', '.join(missing)}", "green" if not missing else "yellow")


def shortlist() -> list[dict]:
    js = [j for j in tracker.load().values() if j.get("status") in ("shortlisted", "tailored", "needs review", "new", READY)]
    js.sort(key=lambda j: (-(j.get("fit_score") or 0), j.get("company", "")))
    return js


def pick_job() -> dict | None:
    js = shortlist()
    if not js:
        say("No jobs yet. Use 3 (find jobs) or 14 (add a job by link).")
        return None
    for i, j in enumerate(js[:30], 1):
        score = j.get("fit_score")
        say(f"  {i:>2}. [{score if score is not None else '--':>3}] {j['title']} - {j['company']}  ({j.get('status')})")
    raw = ask("Pick a number (blank to cancel):")
    if raw.isdigit() and 1 <= int(raw) <= min(30, len(js)):
        return js[int(raw) - 1]
    return None


def documents_for(cfg: dict, job: dict) -> dict | None:
    folder = resume.job_folder(job)
    docs = read_json(folder / "documents.json", None)
    if docs and ask("Use the resume already tailored for this job? (yes/no)").lower().startswith("y"):
        return docs
    return resume.tailor(cfg, job)


def do_apply(cfg: dict, job: dict) -> None:
    if not job.get("apply_url") and not job.get("url"):
        say("This job has no link.", "red")
        return
    docs = documents_for(cfg, job)
    if not docs:
        return
    if not docs.get("resume_ok") and not ask_yes("Claude didn't approve the resume for this job. Apply with it anyway?"):
        return
    apply.apply_to(cfg, job, docs)


def full_loop(cfg: dict) -> None:
    say("Step 1: searching job boards...", "cyan")
    jobs.search(cfg)
    say("Step 2: scoring new jobs...", "cyan")
    jobs.score_new(cfg)
    js = [j for j in shortlist() if j.get("status") in ("shortlisted", "tailored", "needs review")]
    if not js:
        say("No good matches this time. Add more companies with option 13.")
        return
    say(f"Step 3: {len(js)} jobs on your shortlist. Going through them one at a time.", "cyan")
    for j in js:
        say(f"\n>> {j['title']} - {j['company']}  (fit {j.get('fit_score')})\n   {j.get('url')}\n   {j.get('notes', '')[:300]}")
        choice = ask("Work on this one? (yes / skip / stop):").lower()
        if choice.startswith("stop"):
            break
        if not choice.startswith("y"):
            tracker.update(j["id"], status="skipped by you")
            continue
        do_apply(cfg, j)


def switch_brain() -> None:
    raw = read_json(config.CONFIG_PATH, {})
    order = ["hybrid", "claude", "ollama"]
    now = raw.get("brain", "hybrid")
    raw["brain"] = order[(order.index(now) + 1) % 3] if now in order else "hybrid"
    write_json(config.CONFIG_PATH, raw)
    say(f"Brain switched to: {brain_label(raw | {'claude': config.load()['claude'], 'ollama': config.load()['ollama']})}", "green")


def pick_from(statuses: tuple[str, ...]) -> dict | None:
    js = [j for j in tracker.load().values() if str(j.get("status", "")).startswith(statuses)]
    js.sort(key=lambda j: j.get("applied_at") or "", reverse=True)
    if not js:
        say("No matching jobs.")
        return None
    for i, j in enumerate(js[:30], 1):
        say(f"  {i:>2}. {j['title']} - {j['company']}  ({j.get('status')})")
    raw = ask("Pick a number (blank to cancel):")
    return js[int(raw) - 1] if raw.isdigit() and 1 <= int(raw) <= min(30, len(js)) else None


def show_ineligible() -> None:
    js = [j for j in tracker.load().values() if j.get("status") == "not eligible"]
    if not js:
        say("No jobs were skipped for eligibility.")
        return
    for j in js:
        say(f"  {j['title']} - {j['company']}\n     {j.get('notes', '')[:220]}\n     {j.get('url', '')}")
    say("If one of these was skipped by mistake, use option 14 to add it by link.", "dim")


def main(argv: list[str]) -> None:
    cfg = config.load()
    actions = {
        "1": lambda: profile.build_facts_from_resume(cfg, ask("Drag your resume (PDF or Word) into this window, then press Enter:")),
        "2": lambda: doctor(cfg),
        "3": lambda: jobs.search(cfg),
        "4": lambda: jobs.score_new(cfg),
        "5": lambda: [say(f"  [{j.get('fit_score', '--')}] {j['title']} - {j['company']} ({j.get('status')})  {j.get('url')}") for j in shortlist()[:40]],
        "6": lambda: (lambda j: j and resume.tailor(cfg, j))(pick_job()),
        "7": lambda: (lambda j: j and do_apply(cfg, j))(pick_job()),
        "8": lambda: full_loop(cfg),
        "9": lambda: linkedin.draft(cfg),
        "10": lambda: portfolio.build(cfg),
        "11": lambda: portfolio.publish(cfg),
        "12": lambda: github.improve_readme(cfg, ask("Drag the repo folder into this window (or type its path):")),
        "13": lambda: jobs.add_company(config.CONFIG_PATH, ask("Paste the careers page link:")),
        "14": lambda: jobs.add_job_by_url(ask("Paste the job link:")),
        "15": switch_brain,
        "16": lambda: workflow.prepare(cfg),
        "17": lambda: workflow.approve_session(cfg),
        "18": lambda: workflow.followups(cfg),
        "19": lambda: (lambda j: j and interview.prep(cfg, j))(pick_from(("applied", "interview", READY, "tailored"))),
        "20": lambda: workflow.schedule(),
        "21": lambda: workflow.unschedule(),
        "22": show_ineligible,
        "23": lambda: workflow.redo_prepared(cfg),
        "24": lambda: (workflow.repair(cfg), workflow.read_jobs(cfg)),
        "25": lambda: web.serve(cfg),
    }
    names = {"facts": "1", "doctor": "2", "search": "3", "score": "4", "list": "5", "tailor": "6", "apply": "7",
             "loop": "8", "linkedin": "9", "portfolio": "10", "publish": "11", "readme": "12",
             "prepare": "16", "approve": "17", "followups": "18", "interview": "19", "schedule": "20", "unschedule": "21",
             "redo": "23", "read": "24", "web": "25"}
    if argv:
        key = names.get(argv[0], argv[0])
        if key in actions:
            actions[key]()
            return
        say(f"Unknown command {argv[0]}. Commands: {', '.join(names)}", "red")
        return
    while True:
        cfg = config.load()
        say(MENU.format(brain=brain_label(cfg), data=config.DATA_HOME))
        choice = ask("Choose:")
        if choice in ("0", "q", "quit", "exit"):
            return
        fn = actions.get(choice)
        if not fn:
            continue
        try:
            fn()
        except KeyboardInterrupt:
            say("\nStopped.", "yellow")
        except BrainError as e:
            say(f"Stopped: {e}", "red")
        except Exception as e:
            say(f"Something went wrong: {e}", "red")
            say("The details are in the logs folder.", "dim")
            import traceback
            from .util import log
            log(traceback.format_exc())


if __name__ == "__main__":
    main(sys.argv[1:])
