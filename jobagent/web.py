"""The approval page: http://127.0.0.1:8766, on this laptop only.

Shows every prepared application with its resume, cover letter and job details, updates itself, and lets you
edit, approve or skip each one. Work (filling a form, drafting, reading a page) runs one at a time in the background.

Approving starts the application: the agent fills the form, Claude checks it, and the page then shows you the exact
answers. Nothing is sent until you press Submit on that last screen.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

from . import apply, config, jobs, profile, resume, tracker, util, workflow
from .turns import turn
from .util import read_json, say, stamp

PORT = 8766
TOKEN = secrets.token_urlsafe(24)
PAGE = Path(__file__).with_name("page.html")
SHOWN = (workflow.READY, "tailored", "needs review")
SENT = ("applied", "submitted", "interview", "rejected", "offer", "not submitted")


class Worker:
    """Runs one task at a time and passes the agent's questions to the page."""

    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.queue: deque = deque()   # {"kind", "id", "label", "args"}
        self.now: dict | None = None
        self.lines: deque = deque(maxlen=60)
        self.question: dict | None = None
        self.answer: str | None = None
        self.results: dict[str, str] = {}  # job id -> last problem to show on its card
        self.n = 0

    def start(self) -> None:
        util.PROMPT_HANDLER = self.ask
        util.SAY_LISTENER = lambda m: m.strip() and self.lines.append(m.strip()[:400])
        threading.Thread(target=self.loop, daemon=True).start()

    def add(self, kind: str, label: str, jid: str = "", first: bool = False, **args) -> None:
        with self.cv:
            for t in list(self.queue) + ([self.now] if self.now else []):
                if t["kind"] == kind and t["id"] == jid:
                    return
            task = {"kind": kind, "id": jid, "label": label, "args": args}
            self.queue.appendleft(task) if first else self.queue.append(task)
            self.cv.notify_all()

    def remove(self, jid: str) -> None:
        with self.cv:
            self.queue = deque(t for t in self.queue if t["id"] != jid)

    def ask(self, prompt: str, options: list, details: str) -> str:
        p = prompt.strip()
        q = {"prompt": re.sub(r",?\s*(then )?press enter( here)?( to continue)?\.?", "", p, flags=re.I).strip() or p,
             "options": options, "details": details, "kind": "text"}
        if p.startswith("Send it?"):
            q.update(kind="submit", prompt=p[len("Send it?"):].strip())
        elif "(yes/no)" in p:
            q.update(kind="yesno", prompt=p.replace("(yes/no)", "").strip())
        elif re.search(r"press enter", p, re.I):
            q["kind"] = "continue"
        elif options:
            q["kind"] = "choice"
        with self.cv:
            self.n += 1
            q["n"] = self.n
            q["id"] = self.now["id"] if self.now else ""
            self.question, self.answer = q, None
            self.cv.wait_for(lambda: self.answer is not None)
            ans, self.question, self.answer = self.answer, None, None
        return ans

    def reply(self, n: int, value: str) -> bool:
        with self.cv:
            if not self.question or self.question["n"] != n:
                return False
            self.answer = value
            self.cv.notify_all()
            return True

    def loop(self) -> None:
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.queue)
                self.now = self.queue.popleft()
            t = self.now
            self.lines.clear()
            self.results.pop(t["id"], None)
            try:
                run_task(t)
            except Exception as e:
                util.log(f"[page] {t['label']} failed: {e!r}")
                if t["id"]:
                    self.results[t["id"]] = str(e).splitlines()[0][:300] or "Something went wrong."
                self.lines.append(f"Stopped: {str(e).splitlines()[0][:300]}")
            finally:
                with self.cv:
                    self.now = None


W = Worker()


def run_task(t: dict) -> None:
    cfg, kind, a = config.load(), t["kind"], t["args"]
    if kind == "repair":
        return workflow.repair(cfg)
    if kind == "prepare":
        workflow.prepare(cfg)
        return None
    if kind == "read":
        return workflow.read_jobs(cfg, [t["id"]] if t["id"] else None)
    with turn("job " + t["id"], "this job's documents"):
        return run_job_task(t, cfg, kind, a)


def run_job_task(t: dict, cfg: dict, kind: str, a: dict) -> None:
    j = tracker.load()[t["id"]]
    if kind == "text":
        workflow.ensure_ollama(cfg)
        workflow.take_text(cfg, j, a["text"])
    elif kind == "draft":
        workflow.draft_one(cfg, j, a.get("note", ""))
    elif kind == "save":
        resume.save_edit(j, a["resume"], a["letter"])
        tracker.update(j["id"], status="needs review")
        docs = resume.check_edit(cfg, j)
        if docs["resume_ok"]:
            tracker.update(j["id"], status=workflow.READY)
        if a.get("approve"):
            if docs["resume_ok"]:
                W.add("apply", f"{j['company']}: filling the application", j["id"], first=True)
            else:
                W.results[j["id"]] = "Saved, but not started: Claude raised something about your edits. Read it below, then approve if you're happy."
    elif kind == "apply":
        if j.get("status") not in SHOWN:  # another run changed it while this waited its turn
            W.results[j["id"]] = "This job changed while it was waiting. Check it and approve again."
            return None
        docs = read_json(resume.job_folder(j) / "documents.json", None)
        with open(config.LOGS / "approvals.log", "a", encoding="utf-8") as f:
            f.write(f"{stamp()}\tdocuments\t{j['title']} at {j['company']}\tapproved by user on the page\n")
        out = apply.apply_to(cfg, j, docs)
        if out not in ("applied", "applied by you"):
            W.results[j["id"]] = f"Result: {out}."
    return None


# --------------------------------------------------------------------------- what the page shows


def _salary(text: str) -> str:
    m = apply.SALARY_RANGE.search(text or "")
    return f"${apply._dollars(m.group(1)):,} to ${apply._dollars(m.group(2)):,}" if m else ""


def card(j: dict) -> dict:
    url = j.get("url", "")
    where = " | ".join(dict.fromkeys(x.strip() for x in re.sub(r"\[[A-Z]{2,}\]", "", j.get("location", "")).split("|") if x.strip()))
    d = {"id": j["id"], "company": j.get("company", ""), "title": j.get("title", ""), "status": j.get("status", ""),
         "fit": j.get("fit_score"), "location": where[:160], "posted": j.get("posted", ""),
         "url": url if re.match(r"https?://", url) else "", "applied_at": j.get("applied_at", ""),
         "auto": apply.auto_fill_supported(j.get("apply_url") or url), "problem": W.results.get(j["id"], ""),
         "read_problem": j.get("read_problem", ""), "has_text": not jobs.text_problem(j.get("description", "")),
         "notes": j.get("notes", "")}
    if j.get("status") in SHOWN:
        f = resume.job_folder(j)
        docs = read_json(f / "documents.json", {})
        rv, lv = read_json(f / "resume-review.json", {}), read_json(f / "letter-review.json", {})
        issues = [i for i in rv.get("issues", []) + ([] if docs.get("letter_ok", True) else lv.get("issues", []))]
        raw = j.get("notes") or ""
        notes = [n for n in (raw + ("..." if len(raw) >= 500 else "")).split("; ") if n]
        d.update(ok=bool(docs.get("resume_ok")), letter_ok=bool(docs.get("letter_ok")), edited=bool(docs.get("edited")),
                 pages=docs.get("pages"), coverage=docs.get("keyword_coverage"), letter=docs.get("letter_text", ""),
                 salary=_salary(j.get("description", "")), review=rv.get("summary", ""), issues=issues[:8],
                 why=[n for n in notes if not n.startswith("gap: ")], gaps=[n[5:] for n in notes if n.startswith("gap: ")],
                 keywords=(f / "keywords.txt").read_text(encoding="utf-8") if (f / "keywords.txt").exists() else "",
                 version=int((f / "documents.json").stat().st_mtime) if docs else 0, drafted=bool(docs))
    return d


def state() -> dict:
    groups = {"ready": [], "review": [], "text": [], "queue": [], "sent": [], "skipped": []}
    for j in tracker.load().values():
        s = str(j.get("status", ""))
        g = ("ready" if s in (workflow.READY, "tailored") else "review" if s == "needs review" else "text" if s == jobs.NEEDS_TEXT
             else "queue" if s == "shortlisted" else "sent" if s.startswith(SENT) else "skipped" if s == "dropped by you" else "")
        if g:
            groups[g].append(card(j))
    for k, v in groups.items():
        v.sort(key=(lambda c: c["applied_at"] or "") if k == "sent" else (lambda c: -(c["fit"] or 0)), reverse=(k == "sent"))
    with W.cv:
        work = {"now": W.now and {"id": W.now["id"], "label": W.now["label"], "kind": W.now["kind"]},
                "queue": [{"id": t["id"], "label": t["label"], "kind": t["kind"]} for t in W.queue],
                "lines": list(W.lines)[-12:], "question": W.question}
    return {"groups": groups, "work": work}


# --------------------------------------------------------------------------- saving edits

S = str


def clean_resume(r: dict) -> dict:
    """Keep only the fields a resume has, as plain text."""
    def lines(v):
        return [S(x).strip() for x in v or [] if S(x).strip()]

    def rows(key, fields, lst):
        out = []
        for e in r.get(key) or []:
            row = {f: S(e.get(f) or "").strip() for f in fields}
            row[lst] = lines(e.get(lst))
            if any(row.values()):
                out.append(row)
        return out

    return {"summary": S(r.get("summary") or "").strip(),
            "education": rows("education", ("school", "degree", "location", "dates"), "details"),
            "experience": rows("experience", ("title", "org", "location", "dates"), "bullets"),
            "projects": rows("projects", ("name", "tech", "dates", "link"), "bullets"),
            "skills": rows("skills", ("category",), "items"), "certifications": lines(r.get("certifications"))}


def act(b: dict) -> dict:
    a, jid = b.get("action"), b.get("id", "")
    if a == "answer":
        return {"ok": W.reply(int(b.get("n", 0)), S(b.get("value", ""))), "error": "That question has already been answered."}
    if a == "prepare":
        W.add("prepare", "Finding and preparing new jobs")
        return {"ok": True}
    if a == "read_all":
        W.add("read", "Reading job pages")
        return {"ok": True}
    j = tracker.load().get(jid)
    if not j:
        return {"ok": False, "error": "That job isn't in the tracker any more."}
    name = j["company"]
    if a == "approve":
        docs = read_json(resume.job_folder(j) / "documents.json", {})
        if j.get("status") not in SHOWN or not docs or not Path(docs.get("resume_pdf", "")).exists():
            return {"ok": False, "error": "There's no resume for this job yet."}
        if not docs.get("resume_ok") and not b.get("anyway"):
            return {"ok": False, "error": "Claude hasn't approved these documents."}
        W.add("apply", f"{name}: filling the application", jid)
    elif a == "unqueue":
        W.remove(jid)
    elif a == "drop":
        W.remove(jid)
        tracker.update(jid, status="dropped by you", before_drop=j.get("status"))
    elif a == "restore":
        tracker.update(jid, status=j.get("before_drop") or "shortlisted")
    elif a == "retry":
        tracker.update(jid, status="needs review")
    elif a == "draft":
        W.add("draft", f"{name}: Claude is writing the resume and letter", jid, note=S(b.get("note", ""))[:1000])
    elif a == "read":
        W.add("read", f"{name}: reading the job page", jid)
    elif a == "text":
        text = S(b.get("text", "")).strip()
        if len(text) < 300:
            return {"ok": False, "error": "That's too short to be the full job description."}
        W.add("text", f"{name}: scoring and drafting", jid, text=text)
    elif a == "save":
        W.add("save", f"{name}: saving your edits, then Claude checks them", jid, resume=clean_resume(b.get("resume") or {}),
              letter=S(b.get("letter", "")).strip(), approve=bool(b.get("approve")))
    else:
        return {"ok": False, "error": "Unknown action."}
    return {"ok": True}


# --------------------------------------------------------------------------- the server


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a) -> None:
        pass

    def trusted(self) -> bool:
        """Only this laptop's own page may talk to us (blocks other websites and look-alike host names)."""
        mine = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in mine and (not origin or origin.split("://")[-1] in mine)

    def send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        self.wfile.write(body)

    def js(self, data, code: int = 200) -> None:
        self.send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        if not self.trusted():
            return self.js({"error": "no"}, 403)
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self.send(200, PAGE.read_text(encoding="utf-8").replace("__TOKEN__", TOKEN).encode(), "text/html; charset=utf-8")
            if u.path == "/ping":
                return self.send(200, b"job-agent", "text/plain")
            if u.path == "/api/state":
                return self.js(state())
            j = tracker.load().get(q.get("id", ""))
            if not j:
                return self.js({"error": "not found"}, 404)
            f = resume.job_folder(j)
            if u.path == "/api/job":
                return self.js({"description": j.get("description", ""), "resume": read_json(f / "resume.json", {}),
                                "letter": read_json(f / "documents.json", {}).get("letter_text", "")})
            if u.path == "/resume":
                body = (f / "resume.html").read_text(encoding="utf-8")
                return self.send(200, body.replace("</style>", "html{background:#fff}body{padding:.5in .6in;width:7.3in}</style>", 1).encode(),
                                 "text/html; charset=utf-8")
            if u.path == "/pdf":
                return self.send(200, resume.pdf_paths(j)[q.get("kind") == "letter"].read_bytes(), "application/pdf")
            if u.path == "/shot":
                return self.send(200, (f / "application-before-submit.png").read_bytes(), "image/png")
        except FileNotFoundError:
            pass
        except (BrokenPipeError, ConnectionError):
            return None
        return self.js({"error": "not found"}, 404)

    def do_POST(self) -> None:
        if not self.trusted() or not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self.js({"ok": False, "error": "This page is out of date. Reload it."}, 403)
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            return self.js({"ok": False, "error": "Too much text."}, 413)
        try:
            return self.js(act(json.loads(self.rfile.read(n) or b"{}")))
        except Exception as e:
            util.log(f"[page] {e!r}")
            return self.js({"ok": False, "error": f"That didn't work: {e}"}, 500)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows this would let two copies share the port


def serve(cfg: dict, open_browser: bool = True) -> None:
    url = f"http://127.0.0.1:{PORT}/"
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        try:
            if requests.get(url + "ping", timeout=3).text == "job-agent":
                say("The page is already running. Opening it.")
                webbrowser.open(url)
                return
        except requests.RequestException:
            pass
        say(f"Port {PORT} is in use by another program, so the page can't start.", "red")
        return
    if not profile.facts_ready():
        say("Your facts file isn't filled in yet (menu option 1).", "yellow")
    say(f"Your approval page: {url}\nKeep this window open while you use it. Close it to stop.", "green")
    say("Other runs can work at the same time: they take turns with this page.", "dim")
    W.start()
    W.add("repair", "Tidying up")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        say("Page closed.")
