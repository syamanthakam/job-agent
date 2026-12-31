"""GitHub work: commit and push only after Claude reviews the change and you say yes.

Uses your own git and GitHub sign-in (Git Credential Manager or the GitHub CLI 'gh').
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from . import gate, profile, reviewer
from .llm import think
from .util import ask, clip, say

SECRET = re.compile(
    r"(sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|xox[abp]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,}|"
    r"(?i:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"]{6,}['\"])"
)
NEVER_PUSH = re.compile(r"(^|/)(\.env(\..*)?|id_rsa|id_ed25519|.*\.pem|.*\.key|credentials\.json|facts\.md|answers\.json)$", re.I)


def git(args: list[str], cwd: Path, check: bool = True) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(p.stderr or p.stdout).strip()[:400]}")
    return (p.stdout or "").strip()


def have_git() -> bool:
    return shutil.which("git") is not None


def remote_exists(url: str, cwd: Path) -> bool:
    p = subprocess.run(["git", "ls-remote", url], cwd=cwd, capture_output=True, text=True)
    return p.returncode == 0


def publish(cfg: dict, folder: Path, repo: str, message: str, what: str, create_public: bool = False,
            paths: list[str] | None = None) -> bool:
    """Commit everything in `folder` and push it to github.com/<username>/<repo> through the gate."""
    if not have_git():
        say("git isn't installed. Install Git for Windows from git-scm.com, then try again.", "red")
        return False
    user = cfg["github"].get("username")
    if not user:
        user = ask("Your GitHub username:")
        if not user:
            return False
    url = f"https://github.com/{user}/{repo}.git"
    folder = folder.resolve()
    if not (folder / ".git").exists():
        git(["init", "-b", "main"], folder)
    if not git(["config", "user.name"], folder, check=False):
        name = " ".join(x for x in [profile.answers().get("first_name"), profile.answers().get("last_name")] if x) or user
        git(["config", "user.name", name], folder)
    if not git(["config", "user.email"], folder, check=False):
        git(["config", "user.email", f"{user}@users.noreply.github.com"], folder)
    git(["add", *(paths or ["-A"])], folder)
    branch = git(["rev-parse", "--abbrev-ref", "HEAD"], folder, check=False) or "main"
    if branch == "HEAD":
        branch = "main"
    staged = [l for l in git(["diff", "--cached", "--name-only"], folder).splitlines() if l]
    if not staged and not git(["log", "--oneline", "-1"], folder, check=False):
        say("Nothing to commit.", "yellow")
        return False

    blocked = [f for f in staged if NEVER_PUSH.search(f)]
    diff = git(["diff", "--cached"], folder) if staged else ""
    secrets = sorted(set(m.group(0)[:12] + "..." for m in SECRET.finditer(diff)))
    if blocked or secrets:
        say("Stopped: this change includes files or text that must never be pushed:", "red")
        for f in blocked:
            say(f"  file: {f}")
        for s in secrets:
            say(f"  looks like a password or key: {s}")
        say("Remove them (and add them to .gitignore), then try again.")
        git(["reset"], folder, check=False)
        return False

    has_remote = "origin" in git(["remote"], folder, check=False).split()
    if not has_remote:
        git(["remote", "add", "origin", url], folder)
    else:
        url = git(["config", "--get", "remote.origin.url"], folder, check=False) or url
    exists = remote_exists(url, folder)
    stat = git(["diff", "--cached", "--stat"], folder, check=False) or "(no new changes; pushing existing commits)"
    plan = (f"Repository: {url} ({'exists' if exists else 'WILL BE CREATED as a PUBLIC repo'})\nBranch: {branch}\n"
            f"Commit message: {message}\n\nFiles in this commit:\n{stat}\n\nChange (first part):\n{clip(diff, 12000)}")
    verdict = reviewer.review(cfg, "github push", what, plan, profile.full_facts(),
                              "Check the change for private data (phone numbers, home address, student ID), secrets, "
                              "broken or embarrassing content, and claims about the candidate that the facts don't support.")
    gate.show_verdict(verdict)
    if not gate.approve_outgoing("github push", f"push to {url}", plan, verdict):
        git(["reset"], folder, check=False)
        return False
    if staged:
        git(["commit", "-m", message], folder)
    if not exists:
        if not create_public or not shutil.which("gh"):
            say(f"The repo {user}/{repo} doesn't exist yet. Create it at https://github.com/new (name: {repo}, public), then run this again.", "yellow")
            return False
        p = subprocess.run(["gh", "repo", "create", f"{user}/{repo}", "--public"], cwd=folder, capture_output=True, text=True)
        if p.returncode != 0:
            say(f"Couldn't create the repo: {p.stderr.strip()[:300]}  (Run 'gh auth login' once to sign in.)", "red")
            return False
    p = subprocess.run(["git", "push", "-u", "origin", branch], cwd=folder, capture_output=True, text=True)
    if p.returncode != 0:
        say(f"Push failed: {(p.stderr or p.stdout).strip()[:400]}", "red")
        say("If it's a sign-in problem, run 'gh auth login' once, or sign in when Git asks.", "yellow")
        return False
    say(f"Pushed to {url}", "green")
    return True


# --------------------------------------------------------------------------- README improvement

README_SCHEMA = {"type": "object", "properties": {"readme_markdown": {"type": "string"}}, "required": ["readme_markdown"]}
README_SYSTEM = (
    "You write a clear README.md for a student's GitHub project so recruiters understand it in 30 seconds. "
    "Describe only what the code actually shows: no invented features, results or users. Sections: title and "
    "one-line summary, what it does, tech used, how to run it, what the student learned or built themselves "
    "(only if the facts or code support it). Plain markdown, no badges you can't verify."
)

KEY_FILES = ("package.json", "requirements.txt", "pyproject.toml", "setup.py", "pom.xml", "build.gradle", "Cargo.toml",
             "go.mod", "Dockerfile", "README.md", "readme.md", "main.py", "app.py", "index.js", "index.html", "Main.java")


def repo_snapshot(path: Path, limit: int = 14000) -> str:
    files = [p for p in path.rglob("*") if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts
             and ".venv" not in p.parts and p.stat().st_size < 200_000]
    tree = "\n".join(str(p.relative_to(path)) for p in files[:250])
    parts = [f"FILE TREE:\n{tree}"]
    picked = [p for p in files if p.name in KEY_FILES] + [p for p in files if p.suffix in (".py", ".js", ".ts", ".java", ".cpp", ".c", ".go")][:6]
    for p in picked:
        try:
            parts.append(f"\n--- {p.relative_to(path)} ---\n" + "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[:120]))
        except Exception:
            pass
    return clip("\n".join(parts), limit)


def improve_readme(cfg: dict, repo_path: str) -> None:
    path = Path(repo_path.strip().strip('"'))
    if not (path / ".git").exists():
        say("That folder isn't a git repository (no .git folder).", "red")
        return
    snap = repo_snapshot(path)

    def make(feedback):
        prompt = f"CANDIDATE FACTS:\n{clip(profile.facts_text(), 4000)}\n\nREPOSITORY:\n{snap}\n"
        if feedback:
            prompt += f"\n{feedback}\n"
        return think(cfg, "readme", README_SYSTEM, prompt, README_SCHEMA)

    d, verdict = gate.draft_and_review(cfg, "README", f"README for {path.name}", make, lambda d: d["readme_markdown"],
                                       facts_text=profile.facts_text(), extra=f"REPOSITORY:\n{snap}")
    if verdict["verdict"] != "approve":
        say("Claude didn't approve the README, so it wasn't written. The draft is in logs/reviews.", "yellow")
        return
    (path / "README.md").write_text(d["readme_markdown"].strip() + "\n", encoding="utf-8")
    say(f"Wrote {path / 'README.md'} on your laptop.", "green")
    remote = git(["config", "--get", "remote.origin.url"], path, check=False)
    if not remote:
        say("This repo has no GitHub remote, so there's nothing to push.")
        return
    m = re.search(r"github\.com[:/]([^/]+)/([^/.]+)", remote)
    if not m:
        say(f"The remote isn't on GitHub ({remote}).")
        return
    cfg = dict(cfg, github=dict(cfg["github"], username=m.group(1)))
    publish(cfg, path, m.group(2), "Improve README", f"README update for {m.group(2)}", paths=["README.md"])
