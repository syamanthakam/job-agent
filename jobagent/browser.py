"""Browser helpers (Playwright + its own Chromium).

The application browser keeps its own profile in data/browser-profile, separate from
your normal Chrome, so sites you sign in to there stay signed in next time.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from pathlib import Path

from . import config

PROFILE_DIR = config.DATA / "browser-profile"


def _launch_args() -> dict:
    exe = os.environ.get("JOBAGENT_CHROME")  # only used for testing
    return {"executable_path": exe} if exe else {}


@contextmanager
def visible_browser():
    """A real, visible browser window you can watch and take over."""
    from playwright.sync_api import sync_playwright

    from .turns import turn

    with turn("agent-browser", "the agent's browser window"), sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE_DIR), headless=bool(os.environ.get("JOBAGENT_HEADLESS")),
            viewport={"width": 1280, "height": 860}, **_launch_args(),
        )
        try:
            yield ctx
        finally:
            ctx.close()


JOB_LD_JS = r"""
() => { for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
  try { const d = JSON.parse(s.textContent); for (const x of [].concat(d['@graph'] || d))
    if (x && [].concat(x['@type']).includes('JobPosting') && x.description) return x.description; } catch (e) {} }
  return ''; }
"""


def read_job_page(page, url: str, good, seconds: int = 20, blocked=None) -> tuple[str, str]:
    """Open a job page and wait until good(text) says the description is there. Returns (best text, title).

    Many career sites load the text a few seconds after the page, or inside a frame. If the site shows a
    security check or refuses, we take that as the answer: nothing here tries to get past it.
    """
    from .util import html_to_text

    # Workable's /apply link shows only the form; the description is one step up.
    url = re.sub(r"(apply\.workable\.com/[^/]+/j/[^/?]+)/apply/?.*$", r"\1/", url)
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    m = re.search(r"greenhouse\.io/embed/job_app\?.*?for=([\w-]+).*?token=(\d+)", page.url)
    if m:  # same for an embedded Greenhouse form
        page.goto(f"https://job-boards.greenhouse.io/{m.group(1)}/jobs/{m.group(2)}", wait_until="domcontentloaded", timeout=60000)
    best, stuck = "", 0
    for n in range(max(1, seconds)):
        if n == 12:  # some sites only load the text once you scroll
            try:
                page.mouse.wheel(0, 2500)
            except Exception:
                pass
        page.wait_for_timeout(1000)
        texts = []
        for fr in page.frames:
            try:
                texts.append(html_to_text(fr.evaluate(JOB_LD_JS)))
                texts.append(fr.inner_text("body", timeout=2000))
            except Exception:
                continue
        for t in texts:
            if good(t):
                return t, page.title()
        now = max(texts or [""], key=len)
        best = max(now, best, key=len)
        stuck = stuck + 1 if blocked and blocked(now) else 0
        if stuck >= 15:  # a check or a refusal that isn't going away: stop and leave it to the user
            return now, page.title()
    return best, page.title()


def page_text(url: str, good=None) -> tuple[str, str]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, **_launch_args())
        try:
            pg = b.new_page()
            if good:
                return read_job_page(pg, url, good)
            pg.goto(url, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(2500)
            return pg.inner_text("body"), pg.title()
        finally:
            b.close()


MARGINS = {"top": "0.5in", "bottom": "0.5in", "left": "0.6in", "right": "0.6in"}


class PdfRenderer:
    """Keeps one headless browser open so a document can be re-rendered several times quickly."""

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True, **_launch_args())
        self._page = self._browser.new_page()
        return self

    def render(self, html: str, out_pdf: Path, margins: dict | None = None) -> int:
        """Write the PDF and return its page count."""
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        self._page.set_content(html, wait_until="load")
        self._page.pdf(path=str(out_pdf), format="Letter", print_background=True, margin=margins or MARGINS)
        return pdf_page_count(out_pdf)

    def __exit__(self, *exc):
        try:
            self._browser.close()
        finally:
            self._pw.stop()


def html_to_pdf(html: str, out_pdf: Path) -> Path:
    with PdfRenderer() as r:
        r.render(html, out_pdf)
    return out_pdf


def pdf_page_count(path: Path) -> int:
    from pypdf import PdfReader

    return len(PdfReader(str(path)).pages)
