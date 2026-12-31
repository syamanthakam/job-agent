"""Prepare on its own, approve with you.

prepare  (can run overnight, no questions): search -> eligibility -> score -> tailor documents
         for the best new matches -> status 'ready to approve'
approve  (you, in the morning): go through each ready application; the agent fills the form,
         Claude reviews it, you say yes or no
followups: applications with no news after a week; you record what happened
"""
from __future__ import annotations

import datetime as _dt
import os
import subprocess
import sys
import time

from . import apply, config, eligibility, jobs, profile, resume, tracker
from .llm import BrainError, ollama_up
from .turns import turn
from .util import ask, read_json, say, stamp

READY = "ready to approve"


def ensure_ollama(cfg: dict) -> None:
    """Start the Ollama app if it isn't running (the local model scores jobs)."""
    if ollama_up(cfg):
        return
    app = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama app.exe")
    if os.path.exists(app):
        say("Starting Ollama...")
        subprocess.Popen([app])
        for _ in range(60):
            if ollama_up(cfg):
                break
            time.sleep(2)


ACTIVE = (READY, "tailored", "needs review", "shortlisted")


def repair(cfg: dict) -> None:
    """Tidy the tracker: take in job text left in data/job-text, set aside jobs with no description,
    hide double listings, and rebuild any PDF that a stopped run left half-changed."""
    inbox = config.DATA / "job-text"
    for f in sorted(inbox.glob("*.json")) if inbox.exists() else []:
        item = read_json(f, {})
        if item.get("id") in tracker.load() and not jobs.text_problem(item.get("description", "")):
            tracker.update(item["id"], description=item["description"][:15000], status=jobs.NEEDS_TEXT, read_problem="")
        f.unlink()
    allj = tracker.load()
    for j in allj.values():  # set aside by mistake: it has its text and documents Claude approved
        if j.get("status") == jobs.NEEDS_TEXT and not jobs.text_problem(j.get("description", "")) \
                and read_json(resume.job_folder(j) / "documents.json", {}).get("resume_ok"):
            j["status"] = tracker.update(j["id"], status=READY, read_problem="")["status"]
        if j.get("status") in ACTIVE and jobs.text_problem(j.get("description", "")):
            jobs.mark_unread(j)
    best: dict[str, dict] = {}
    order = {s: i for i, s in enumerate(ACTIVE)}
    for j in sorted((x for x in tracker.load().values() if x.get("status") in ACTIVE + (jobs.NEEDS_TEXT,)),
                    key=lambda x: (order.get(x["status"], 9), x["id"].startswith("sj:"))):
        key = jobs.url_key(j.get("url", ""))
        if key and key in best:
            tracker.update(j["id"], status="duplicate", notes=f"Same posting as: {best[key]['title']}")
        else:
            best[key] = j
    for j in tracker.load().values():
        if j.get("status") not in ACTIVE:
            continue
        pdf, saved = resume.pdf_paths(j)[0], resume.job_folder(j) / "resume.json"
        if pdf.exists() and saved.exists() and pdf.stat().st_mtime > saved.stat().st_mtime + 120 \
                and time.time() - pdf.stat().st_mtime > 300:
            say(f"Restoring the checked resume PDF for {j['company']} (a stopped run had replaced it).")
            resume.fit_one_page(read_json(saved, {}), profile.answers(), pdf)
            os.utime(saved)


def take_text(cfg: dict, j: dict, text: str, draft: bool = True) -> str:
    """A job's description has just been read or pasted: check eligibility, score it, and draft if it fits."""
    j["description"] = text[:15000]
    tracker.update(j["id"], description=j["description"], read_problem="")
    if cfg["job_search"].get("skip_if_no_sponsorship", True):
        ok, reason = eligibility.check(j)
        if not ok:
            tracker.update(j["id"], status="not eligible", notes=reason[:500])
            say(f"  Not eligible: {j['title']} - {j['company']}: {reason[:160]}", "yellow")
            return "not eligible"
    s, status = jobs.score_one(cfg, j)
    say(f"  {s['fit_score']}  {j['title']} - {j['company']} -> {status}")
    if status == "shortlisted" and draft:
        draft_one(cfg, j)
    return tracker.load()[j["id"]]["status"]


def still(j: dict, statuses: tuple) -> bool:
    """Has nothing else (you, the page, another run) moved this job on since we made our list?"""
    return tracker.load().get(j["id"], {}).get("status") in statuses


def draft_one(cfg: dict, j: dict, note: str = "") -> bool:
    docs = resume.tailor(cfg, j, with_letter=bool(cfg["prepare"].get("with_cover_letter", True)), note=note)
    ok = bool(docs and docs.get("resume_ok"))
    if ok:
        tracker.update(j["id"], status=READY)
    return ok


def read_jobs(cfg: dict, ids: list[str] | None = None) -> None:
    """Open job pages that couldn't be read before in a visible window, and take the text from each.
    A page that shows a security check is left alone for you."""
    from .browser import read_job_page, visible_browser

    todo = [j for j in tracker.load().values() if j.get("status") == jobs.NEEDS_TEXT and (ids is None or j["id"] in ids)]
    todo.sort(key=lambda j: not resume.job_folder(j).exists())  # ones that already had a draft go first
    if not todo:
        say("Every job has its description.")
        return
    waiting = [j for j in todo if not jobs.text_problem(j.get("description", ""))]
    unread = [j for j in todo if j not in waiting]
    if unread:
        say(f"Opening {len(unread)} job page(s) to read them...", "cyan")
        with visible_browser() as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            for i, j in enumerate(unread, 1):
                try:
                    text, _ = read_job_page(page, j["url"], lambda t: not jobs.text_problem(t), 75,
                                             blocked=lambda t: jobs.text_problem(t) in ("blocked", "closed"))
                except Exception as e:
                    # A failed load can break the next one, so carry on in a fresh tab.
                    old, page = page, ctx.new_page()
                    old.close()
                    say(f"  [{i}/{len(unread)}] {j['company']}: the page didn't open ({str(e).splitlines()[0][:90]})", "yellow")
                    continue
                why = jobs.text_problem(text)
                if not why:
                    j["description"] = text[:15000]
                    tracker.update(j["id"], description=j["description"], read_problem="")
                    waiting.append(j)
                    say(f"  [{i}/{len(unread)}] {j['company']}: read ({len(text):,} characters)", "green")
                else:
                    j["description"] = text[:500]
                    tracker.update(j["id"], description=j["description"])
                    jobs.mark_unread(j)
                    say(f"  [{i}/{len(unread)}] {j['company']}: " + {"closed": "the posting is closed",
                        "blocked": "the site showed a security check, left for you"}.get(why, "no description on the page"), "yellow")
    if waiting:
        ensure_ollama(cfg)
    had_draft = {j["id"] for j in waiting if (resume.job_folder(j) / "documents.json").exists()}
    for j in waiting:
        if not still(j, (jobs.NEEDS_TEXT,)):
            continue
        try:
            take_text(cfg, j, j["description"], draft=j["id"] in had_draft or ids is not None)
        except BrainError as e:
            say(f"  {j['company']}: {e}", "red")


def prepare(cfg: dict) -> int:
    with turn("prepare", wait=False) as mine:
        if not mine:
            say("Another run is already finding and preparing jobs, so this one isn't needed.", "yellow")
            return 0
        return _prepare(cfg)


def _prepare(cfg: dict) -> int:
    say(f"=== Preparing applications ({stamp()}) ===", "cyan")
    repair(cfg)
    ensure_ollama(cfg)
    try:
        jobs.search(cfg)
        jobs.score_new(cfg)
    except BrainError as e:
        say(f"Stopped: {e}", "red")
        return 0
    n = int(cfg["prepare"].get("top_n", 5))
    todo = [j for j in tracker.load().values() if j.get("status") == "shortlisted"]
    todo.sort(key=lambda j: -(j.get("fit_score") or 0))
    done = 0
    for j in todo[:n]:
        if not still(j, ("shortlisted",)):
            continue
        try:
            docs = resume.tailor(cfg, j, with_letter=bool(cfg["prepare"].get("with_cover_letter", True)))
        except BrainError as e:
            say(f"Stopped: {e}", "red")
            break
        if docs and docs.get("resume_ok"):
            tracker.update(j["id"], status=READY)
            done += 1
    say(f"Prepared {done} application(s). Run option 'Approve prepared applications' when you're at the laptop.", "green")
    return done


def redo_prepared(cfg: dict) -> int:
    with turn("redo", wait=False) as mine:
        if not mine:
            say("A redo is already running.", "yellow")
            return 0
        return _redo_prepared(cfg)


def _redo_prepared(cfg: dict) -> int:
    """Re-check and rebuild applications that were already prepared (after changing facts or the agent).
    Each job is scored again with the current rules; jobs that still fit get a fresh resume and cover letter."""
    say(f"=== Redoing prepared applications ({stamp()}) ===", "cyan")
    # Re-checking fit is the point here, so let Claude score (faster and better at spotting senior roles)
    # unless the brain is set to local-only.
    if cfg.get("brain", "hybrid") == "hybrid":
        cfg = dict(cfg, hybrid_claude_tasks=list(cfg.get("hybrid_claude_tasks", [])) + ["score"])
    elif cfg.get("brain") == "ollama":
        ensure_ollama(cfg)
    facts_changed = profile.FACTS.stat().st_mtime

    def up_to_date(j: dict) -> bool:  # already rebuilt since the facts last changed
        docs = resume.job_folder(j) / "documents.json"
        return docs.exists() and docs.stat().st_mtime > facts_changed

    statuses = (READY, "tailored", "needs review")
    todo = [j for j in tracker.load().values() if j.get("status") in statuses and not up_to_date(j)]
    todo.sort(key=lambda j: -(j.get("fit_score") or 0))
    if not todo:
        say("Nothing to redo: every prepared application is already up to date with your facts.")
        return 0
    say(f"{len(todo)} prepared application(s) to re-check and rebuild.")
    done = 0
    for j in todo:
        if not still(j, statuses) or up_to_date(j):
            continue
        try:
            s, status = jobs.score_one(cfg, j)
        except BrainError as e:
            say(f"Stopped: {e}", "red")
            break
        if status != "shortlisted":
            say(f"  Dropped {j['title']} at {j['company']}: score {s['fit_score']} ({'; '.join(s['gaps'][:2])})", "yellow")
            continue
        try:
            docs = resume.tailor(cfg, j, with_letter=bool(cfg["prepare"].get("with_cover_letter", True)))
        except BrainError as e:
            say(f"Stopped: {e}", "red")
            break
        if docs and docs.get("resume_ok"):
            tracker.update(j["id"], status=READY)
            done += 1
    say(f"{done} application(s) rebuilt and ready to approve.", "green")
    return done


def approve_session(cfg: dict) -> None:
    ready = [j for j in tracker.load().values() if j.get("status") == READY]
    ready.sort(key=lambda j: -(j.get("fit_score") or 0))
    if not ready:
        say("Nothing is waiting. Run 'Prepare applications' first (or wait for the nightly run).")
        return
    say(f"{len(ready)} application(s) ready.", "cyan")
    for i, j in enumerate(ready, 1):
        docs = read_json(resume.job_folder(j) / "documents.json", None)
        say(f"\n[{i}/{len(ready)}] {j['title']} - {j['company']}  (fit {j.get('fit_score')}, "
            f"keywords {docs.get('keyword_coverage', '?') if docs else '?'}%)")
        say(f"   {j.get('url')}")
        say(f"   Why it fits: {j.get('notes', '')[:300]}")
        if docs:
            say(f"   Resume: {docs['resume_pdf']}")
        choice = ask("Open the application now? (yes / skip / drop / stop):").lower()
        if choice.startswith("stop"):
            break
        if choice.startswith("drop"):
            tracker.update(j["id"], status="dropped by you")
            continue
        if not choice.startswith("y") or not docs:
            continue
        apply.apply_to(cfg, j, docs)


def followups(cfg: dict) -> None:
    days = int(cfg.get("followup_after_days", 7))
    today = _dt.date.today()
    due = []
    for j in tracker.load().values():
        if not str(j.get("status", "")).startswith("applied") or not j.get("applied_at"):
            continue
        try:
            age = (today - _dt.date.fromisoformat(j["applied_at"])).days
        except ValueError:
            continue
        if age >= days:
            due.append((age, j))
    if not due:
        say(f"No applications older than {days} days without news.")
        return
    due.sort(key=lambda x: -x[0])
    say(f"{len(due)} application(s) with no update for {days}+ days:", "cyan")
    for age, j in due:
        say(f"\n  {j['title']} - {j['company']}: applied {age} days ago  {j.get('url', '')}")
        c = ask("  What happened? (i = interview, r = rejected, o = offer, n = no news yet, Enter = skip):").lower()
        status = {"i": "interview", "r": "rejected", "o": "offer", "n": "applied (followed up)"}.get(c[:1])
        if status:
            tracker.update(j["id"], status=status, notes=(j.get("notes", "") + f" | {status} on {today}")[:500])
            if status == "interview":
                say("  Good luck! Use 'Interview prep' for this job.", "green")


# --------------------------------------------------------------------------- Windows scheduled task

TASK = "Job agent - nightly prepare"


def schedule(at: str = "02:07") -> None:
    if os.name != "nt":
        say("Scheduling only works on Windows.")
        return
    bat = config.ROOT / "prepare.bat"
    ps = (
        f"$a = New-ScheduledTaskAction -Execute '{bat}' -WorkingDirectory '{config.ROOT}'; "
        f"$t = New-ScheduledTaskTrigger -Daily -At '{at}'; "
        "$s = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -DontStopIfGoingOnBatteries "
        "-ExecutionTimeLimit (New-TimeSpan -Hours 3); "
        f"Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s "
        "-Description 'Prepares job applications overnight. Nothing is submitted without you.' -Force | Out-Null"
    )
    p = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    if p.returncode == 0:
        say(f"Scheduled: every night at {at} the agent prepares applications (nothing is submitted).", "green")
        say("To stop it: run.bat -> 'Stop the nightly run', or delete it in Task Scheduler.")
    else:
        say(f"Couldn't create the scheduled task: {p.stderr.strip()[:300]}", "red")


def unschedule() -> None:
    p = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false"], capture_output=True, text=True)
    say("Nightly run removed." if p.returncode == 0 else f"No nightly run was set up ({p.stderr.strip()[:120]}).")


if __name__ == "__main__":
    prepare(config.load())
    sys.exit(0)
