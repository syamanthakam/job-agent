"""Fill in a job application in a visible browser, then submit only after Claude approves and you say yes.

Who answers what:
  - your details (name, email, links, school)   -> profile/answers.json, copied exactly
  - sensitive questions (work authorization, sponsorship, visa, demographics, salary,
    criminal history, age) and any terms/consent checkbox -> your saved answers, or you are asked.
    The model NEVER answers these.
  - resume / cover letter uploads               -> the tailored files
  - other questions ("Why do you want to work here?") -> the brain drafts from your facts
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path

from . import gate, profile, reviewer, tracker
from .browser import visible_browser
from .llm import BrainError, think
from .util import ask, clip, say, write_json

CONSENT = re.compile(r"\bi agree|\bagree (to|that)|consent|acknowledg|\bi certify|certify that|terms (of|and)|privacy (policy|notice)|attest|i confirm|i understand|by (selecting|checking|submitting)", re.I)
CHOICE_KINDS = ("single_checkbox", "checkbox", "radio", "select", "combobox")
DECLINE = re.compile(r"decline|prefer not|don'?t wish|do not wish|not to (say|answer|disclose)|choose not", re.I)

PROFILE_MAP = [
    (r"preferred (first )?name", "preferred_name"),
    (r"first name|given name", "first_name"),
    (r"last name|family name|surname", "last_name"),
    (r"^full name|^name\b|your name|legal name", "full_name"),
    (r"e-?mail", "email"),
    (r"phone|mobile", "phone"),
    (r"linkedin", "linkedin_url"),
    (r"github", "github_url"),
    (r"portfolio|personal (web)?site|^website|other website", "portfolio_url"),
    (r"city and country|city, state|city/state", "location_full"),
    (r"current location|^location|^city|city of residence", "location_display"),
    (r"^country\b|country of residence", "country"),
    (r"school|university|college", "school"),
    (r"^degree|degree type", "degree"),
    (r"discipline|major|field of study", "major"),
    (r"graduation|grad date", "graduation_date"),
    (r"current company|current employer|most recent employer", "current_company"),
]

EXTRACT_JS = r"""
() => {
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
                      return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const labelOf = el => {
    let t = '';
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) t = l.innerText; }
    if (!t && el.getAttribute('aria-labelledby'))
      t = el.getAttribute('aria-labelledby').split(/\s+/).map(i => { const n = document.getElementById(i); return n ? n.innerText : ''; }).join(' ');
    if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
    if (!t && el.getAttribute('aria-label')) t = el.getAttribute('aria-label');
    if (!t) { let p = el.parentElement;
      for (let i = 0; i < 4 && p && !t; i++, p = p.parentElement) {
        const c = p.querySelector('label, legend, .application-label, [class*="label"], [class*="Label"]');
        if (c && !c.contains(el)) t = c.innerText; } }
    if (!t) t = el.getAttribute('placeholder') || el.name || '';
    return clean(t).slice(0, 300);
  };
  const questionOf = (el, optLabel) => {
    const fs = el.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg && clean(lg.innerText)) return clean(lg.innerText).slice(0, 300); }
    const grp = el.closest('[role=radiogroup], [role=group]');
    if (grp && grp.getAttribute('aria-labelledby')) {
      const t = clean(grp.getAttribute('aria-labelledby').split(/\s+/).map(i => { const n = document.getElementById(i); return n ? n.innerText : ''; }).join(' '));
      if (t) return t.slice(0, 300);
    }
    for (const sel of ['.application-question', '[class*="question"]', '[class*="Question"]', '[class*="field"]', '[class*="Field"]']) {
      const box = el.closest(sel);
      if (!box) continue;
      const head = box.querySelector('.application-label, legend, [class*="label"]:not(label), [class*="Label"]:not(label), [class*="title"], [class*="Title"]');
      let t = head && !head.contains(el) ? clean(head.innerText) : '';
      if (!t) t = clean((box.innerText || '').split('\n').find(x => clean(x)) || '');
      if (t && t !== clean(optLabel)) return t.slice(0, 300);
    }
    return labelOf(el);
  };
  const out = []; const groups = {}; let n = 0;
  document.querySelectorAll('input, textarea, select').forEach(el => {
    const tag = el.tagName.toLowerCase();
    let type = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;
    if (['hidden', 'submit', 'button', 'image', 'reset', 'password'].includes(type)) return;
    if (/password|passcode|one-time|otp|verification code/i.test((el.name || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('autocomplete') || ''))) return;
    if (type !== 'file' && el.getAttribute('aria-hidden') === 'true') return;  // hidden helper inputs (e.g. react-select)
    const key = 'f' + (n++); el.setAttribute('data-ja-key', key);
    const required = el.required || el.getAttribute('aria-required') === 'true';
    if (type === 'radio' || type === 'checkbox') {
      const lab = el.closest('label') || (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]'));
      if (!vis(el) && !(lab && vis(lab))) return;
      const gname = el.name || key;
      const optLabel = labelOf(el) || el.value;
      if (!groups[gname]) { groups[gname] = { key: 'g_' + key, kind: type === 'radio' ? 'radio' : 'checkbox',
          label: questionOf(el, optLabel), required, options: [], option_keys: [] }; out.push(groups[gname]); }
      groups[gname].options.push(optLabel); groups[gname].option_keys.push(key);
      if (required) groups[gname].required = true;
      return;
    }
    if (type !== 'file' && !vis(el)) return;
    const role = el.getAttribute('role');
    const kind = type === 'file' ? 'file' : tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea'
               : (role === 'combobox' || el.getAttribute('aria-autocomplete')) ? 'combobox' : type;
    const f = { key, kind, label: labelOf(el), required, options: [] };
    if (kind === 'select') f.options = Array.from(el.options).map(o => clean(o.text)).filter(x => x && !/^select/i.test(x));
    if (kind === 'file') {
      f.accept = el.getAttribute('accept') || '';
      const generic = /^(attach|upload|browse|choose|dropbox|google drive|enter manually|select file|couldn|error|accepted file)/i;
      const named = ((el.id || '') + ' ' + (el.name || '')).toLowerCase();
      let lab = el.id ? document.getElementById('upload-label-' + el.id) : null;
      let t = lab ? clean(lab.innerText) : '';
      if (!t && /cover/.test(named)) t = 'Cover letter';
      else if (!t && /resume|\bcv\b/.test(named)) t = 'Resume/CV';
      for (let p = el.parentElement, i = 0; p && i < 7 && (!t || generic.test(t)); p = p.parentElement, i++) {
        const c = Array.from(p.querySelectorAll('label, legend, [class*="label"], [class*="Label"], h3, h4'))
          .map(x => clean(x.innerText)).find(x => x && !generic.test(x) && x.length < 80);
        if (c) t = c;
      }
      if (!t || generic.test(t)) t = (el.id || el.name || '').replace(/[_-]+/g, ' ');
      f.label = t.slice(0, 120);
    }
    out.push(f);
  });
  out.forEach(f => { if (f.kind === 'checkbox' && f.options.length === 1) { f.kind = 'single_checkbox'; f.label = f.options[0] || f.label; } });
  return out;
}
"""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def best_option(options: list[str], want: str) -> str | None:
    if not options or not want:
        return None
    if want.upper() == "DECLINE":
        for o in options:
            if DECLINE.search(o):
                return o
        return None
    w = _norm(want)
    for o in options:
        if _norm(o) == w:
            return o
    for o in options:
        if w and (w in _norm(o) or _norm(o) in w) and _norm(o):
            return o
    return None


SALARY_RANGE = re.compile(
    r"\$\s?(\d{2,3}(?:,\d{3})+|\d{2,3}(?:\.\d)?\s?[kK])\s*(?:-|–|—|to)\s*\$?\s?(\d{2,3}(?:,\d{3})+|\d{2,3}(?:\.\d)?\s?[kK])")


def _dollars(s: str) -> int:
    s = s.replace(",", "").replace(" ", "").lower()
    return int(float(s[:-1]) * 1000) if s.endswith("k") else int(s)


def special_value(saved: str, f: dict, job: dict) -> str | None:
    """Turn the RANGE / DECLINE tokens into a value for this particular field. None = ask the user."""
    kind = f["kind"]
    if saved.upper() == "DECLINE":
        if f.get("options"):
            return "DECLINE" if best_option(f["options"], "DECLINE") else None
        return "Prefer not to say"
    if saved.upper() == "RANGE":
        m = SALARY_RANGE.search(job.get("description", ""))
        lo, hi = (_dollars(m.group(1)), _dollars(m.group(2))) if m else (None, None)
        if kind in ("text", "textarea"):
            return f"Open to the posted range (${lo:,}-${hi:,})" if lo else "Flexible; open to the posted range"
        if kind == "number":
            return str(lo) if lo else None
        return None  # dropdowns and radios: let the user pick
    return saved


def profile_value(label: str, a: dict) -> tuple[str | None, str | None]:
    low = label.lower().strip(" *")
    for pat, field in PROFILE_MAP:
        if re.search(pat, low):
            if field == "full_name":
                return field, " ".join(x for x in [a.get("first_name"), a.get("last_name")] if x)
            return field, a.get(field, "")
    return None, None


# --------------------------------------------------------------------------- reading the form


def open_form(page, job: dict) -> None:
    url = job.get("apply_url") or job["url"]
    page.goto(url, wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(3000)
    if page.locator("input[type=file], textarea, input[type=email]").count() == 0:
        for name in (r"apply for this job", r"apply now", r"^apply$", r"apply"):
            btn = page.get_by_role("button", name=re.compile(name, re.I))
            link = page.get_by_role("link", name=re.compile(name, re.I))
            target = btn if btn.count() else link
            if target.count():
                target.first.click()
                page.wait_for_timeout(3000)
                break


def _clean_label(label: str) -> str:
    return re.sub(r"[\s*\u2731\u2217]+$", "", (label or "").strip()).strip()


def combobox_options(page, loc) -> list[str]:
    """Options of an open dropdown: the list the box points to (aria-controls), else the visible options."""
    lb = loc.get_attribute("aria-controls") or loc.get_attribute("aria-owns")
    opts = page.locator(f'[id="{lb}"] [role="option"]') if lb else page.locator('[role="option"]:visible')
    if lb and opts.count() == 0:
        opts = page.locator('[role="option"]:visible')
    return [t.strip() for t in opts.all_inner_texts()[:120] if t.strip()]


def read_fields(page) -> list[dict]:
    fields = page.evaluate(EXTRACT_JS)
    for f in fields:
        f["label"] = _clean_label(f.get("label", ""))
        if f["kind"] == "combobox" and not f["options"]:
            try:
                loc = page.locator(f'[data-ja-key="{f["key"]}"]')
                loc.click(timeout=3000)
                page.wait_for_timeout(500)
                f["options"] = combobox_options(page, loc)
                page.keyboard.press("Escape")
            except Exception:
                pass
    return [f for f in fields if f.get("label") or f["kind"] == "file"]


# --------------------------------------------------------------------------- deciding values

QA_SCHEMA = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {"type": "object", "properties": {
        "key": {"type": "string"}, "value": {"type": "string"}}, "required": ["key", "value"]}}},
    "required": ["answers"],
}

QA_SYSTEM = (
    "You answer job-application questions for a candidate using ONLY their facts and the job description. "
    "For a choice question, the value must be exactly one of the listed options (or several joined by '; ' for "
    "checkbox lists). For free text, be specific and honest, under 120 words unless the question asks for more. "
    "If the facts don't support an answer, return an empty string and the candidate will fill it in."
)


def plan_values(cfg: dict, fields: list[dict], job: dict, docs: dict, feedback: str | None = None,
                previous: dict | None = None) -> dict:
    """Return {key: {"value", "source", "label", "kind"}}."""
    a = profile.answers()
    plan = dict(previous or {})
    model_q = []
    for f in fields:
        k, label, kind = f["key"], f["label"], f["kind"]
        if k in plan and plan[k]["source"] != "model":
            continue
        entry = {"label": label, "kind": kind, "options": f.get("options", []), "required": f.get("required")}
        if kind == "file":
            low = label.lower()
            if re.search(r"autofill|auto-fill|parse|import", low):
                entry.update(value="", source="skip")  # uploading here would overwrite the answers below
            elif "cover" in low and docs.get("letter_pdf"):
                entry.update(value=docs["letter_pdf"], source="file")
            elif re.search(r"resume|cv|attach", low) or not label:
                entry.update(value=docs.get("resume_pdf", ""), source="file")
            else:
                entry.update(value="", source="skip")
        elif kind in CHOICE_KINDS and CONSENT.search(label):
            opts = ["yes", "no"] if kind == "single_checkbox" else f.get("options", [])
            entry.update(value=_ask_user(label, opts, remember=False), source="you")
        elif profile.SENSITIVE.search(label):
            saved = profile.standard_answer(label)
            val = special_value(saved, f, job) if saved else None
            if val:
                entry.update(value=val, source="your saved answer")
            else:
                entry.update(value=_ask_user(label, f.get("options", []), remember=not saved), source="you")
        elif profile_value(label, a)[0]:
            field, val = profile_value(label, a)
            if not val:
                val = ask(f"  The form asks for '{label}', and answers.json has no {field}. Type it (or leave blank):")
                if val:
                    a[field] = val
                    write_json(profile.ANSWERS, a)
            entry.update(value=val, source="answers.json")
        elif profile.standard_answer(label) and special_value(profile.standard_answer(label), f, job):
            entry.update(value=special_value(profile.standard_answer(label), f, job), source="your saved answer")
        elif kind == "textarea" and "cover letter" in label.lower() and docs.get("letter_text"):
            entry.update(value=docs["letter_text"], source="cover letter")
        else:
            entry.update(value="", source="model")
            model_q.append(f)
        plan[k] = entry

    if model_q:
        qs = "\n".join(
            f"- key={f['key']} | {f['kind']} | {'REQUIRED' if f.get('required') else 'optional'} | {f['label']}"
            + (f" | options: {f['options'][:40]}" if f.get("options") else "")
            for f in model_q
        )
        prompt = (f"CANDIDATE FACTS:\n{clip(profile.full_facts(), 8000)}\n\nJOB: {job['title']} at {job['company']}\n"
                  f"{clip(job.get('description', ''), 4000)}\n\nQUESTIONS:\n{qs}\n")
        if feedback:
            prompt += f"\n{feedback}\nPrevious answers: {json.dumps({k: v['value'] for k, v in plan.items() if v['source'] == 'model'})}\n"
        try:
            got = think(cfg, "application answers", QA_SYSTEM, prompt, QA_SCHEMA)
            for item in got.get("answers", []):
                if item.get("key") in plan and plan[item["key"]]["source"] == "model":
                    plan[item["key"]]["value"] = item.get("value", "")
        except BrainError as e:
            say(f"  The brain couldn't draft answers ({e}). You'll need to fill those in the browser.", "yellow")
    return plan


def _ask_user(label: str, options: list[str], remember: bool) -> str:
    say(f"\n  The form asks: {label}", "yellow")
    if options:
        for i, o in enumerate(options, 1):
            say(f"     {i}. {o}")
        raw = ask("  Your answer (number or text; blank to leave it empty):", options=options, details=label)
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            raw = options[int(raw) - 1]
    else:
        raw = ask("  Your answer (blank to leave it empty):", details=label)
    if raw and remember and ask("  Save this answer for similar questions next time? (yes/no)").lower().startswith("y"):
        profile.save_standard_answer(label, raw)
    return raw


# --------------------------------------------------------------------------- filling and reading back


def fill(page, fields: list[dict], plan: dict) -> list[str]:
    problems = []
    for f in fields:
        p = plan.get(f["key"])
        if not p or not p.get("value") or p["source"] == "skip":
            continue
        val = p["value"]
        try:
            if f["kind"] in ("radio", "checkbox"):
                wanted = [v.strip() for v in val.split(";")] if f["kind"] == "checkbox" else [val]
                for w in wanted:
                    opt = best_option(f["options"], w)
                    if opt is None:
                        problems.append(f"{f['label']}: no option matches '{w}'")
                        continue
                    k = f["option_keys"][f["options"].index(opt)]
                    page.locator(f'[data-ja-key="{k}"]').check(force=True, timeout=5000)
                continue
            loc = page.locator(f'[data-ja-key="{f["key"]}"]')
            if f["kind"] == "file":
                if Path(val).exists():
                    loc.set_input_files(val, timeout=10000)
                else:
                    problems.append(f"{f['label'] or 'file upload'}: file not found")
            elif f["kind"] == "single_checkbox":
                if val.lower().startswith("y"):
                    page.locator(f'[data-ja-key="{f["option_keys"][0]}"]').check(force=True, timeout=5000)
            elif f["kind"] == "select":
                opt = best_option(f["options"], val)
                if opt:
                    loc.select_option(label=opt, timeout=5000)
                else:
                    problems.append(f"{f['label']}: no option matches '{val}'")
            elif f["kind"] == "combobox":
                loc.click(timeout=5000)
                typed = val if val.upper() != "DECLINE" else ""
                loc.fill(typed)
                page.wait_for_timeout(900)
                texts = combobox_options(page, loc)
                if not texts and typed:  # some lists only match the first word typed (a city name, say)
                    loc.fill(typed.split(",")[0])
                    page.wait_for_timeout(900)
                    texts = combobox_options(page, loc)
                opt = best_option(texts, val)
                if not opt and texts and val.upper() != "DECLINE" and (len(texts) == 1 or p["source"] == "answers.json"):
                    opt = texts[0]  # your own details (city, country): the list's top suggestion
                if opt:
                    lb = loc.get_attribute("aria-controls")
                    scope = page.locator(f'[id="{lb}"] [role="option"]') if lb else page.locator('[role="option"]:visible')
                    scope.filter(has_text=opt).first.click(timeout=5000)
                else:
                    loc.fill("")
                    page.keyboard.press("Escape")
                    problems.append(f"{f['label']}: couldn't pick '{val}'")
            else:
                loc.fill(val, timeout=5000)
        except Exception as e:
            problems.append(f"{f['label'] or f['key']}: {str(e).splitlines()[0][:120]}")
    return problems


READBACK_JS = r"""
(keys) => keys.map(k => {
  const el = document.querySelector('[data-ja-key="' + k + '"]');
  if (!el) return [k, null];
  if (el.type === 'file') return [k, el.files && el.files.length ? Array.from(el.files).map(f => f.name).join(', ') : ''];
  if (el.type === 'checkbox' || el.type === 'radio') return [k, el.checked ? 'checked' : ''];
  if (el.tagName === 'SELECT') return [k, el.selectedIndex >= 0 ? el.options[el.selectedIndex].text : ''];
  if (el.getAttribute('role') === 'combobox') {
    for (let p = el.parentElement, i = 0; p && i < 5; p = p.parentElement, i++) {
      const v = p.querySelector('[class*="single-value"], [class*="singleValue"], [class*="multi-value__label"], [class*="multiValue"]');
      if (v) return [k, Array.from(p.querySelectorAll('[class*="single-value"], [class*="singleValue"], [class*="multi-value__label"]')).map(x => x.innerText.trim()).join('; ')];
    }
  }
  return [k, el.value || el.innerText || ''];
})
"""


def read_back(page, fields: list[dict], plan: dict) -> list[dict]:
    keys = []
    for f in fields:
        keys += f.get("option_keys") or [f["key"]]
    vals = dict(page.evaluate(READBACK_JS, keys))
    rows = []
    for f in fields:
        if f["kind"] in ("radio", "checkbox"):
            shown = "; ".join(o for o, k in zip(f["options"], f["option_keys"]) if vals.get(k) == "checked")
        elif f["kind"] == "single_checkbox":
            shown = "yes (ticked)" if vals.get(f["option_keys"][0]) == "checked" else ""
        else:
            shown = vals.get(f["key"]) or ""
        rows.append({"label": (f["label"] or "(file upload)").rstrip(" *"), "value": shown, "required": f.get("required"),
                     "source": plan.get(f["key"], {}).get("source", "")})
    return rows


def rows_text(rows: list[dict], docs: dict) -> str:
    lines = []
    for r in rows:
        req = " *" if r["required"] else ""
        val = r["value"] if len(r["value"]) < 600 else r["value"][:600] + "..."
        lines.append(f"- {r['label']}{req}: {val or '(empty)'}   [{r['source'] or 'not filled'}]")
    lines.append(f"\nResume attached: {docs.get('resume_pdf', '(none)')}")
    if docs.get("letter_pdf"):
        lines.append(f"Cover letter available: {docs['letter_pdf']}")
    return "\n".join(lines)


def find_submit(page):
    for loc in (page.get_by_role("button", name=re.compile(r"submit", re.I)),
                page.locator("input[type=submit]"),
                page.get_by_role("button", name=re.compile(r"^\s*(send application|apply|apply now)\s*$", re.I))):
        if loc.count():
            return loc.first
    return None


# --------------------------------------------------------------------------- the whole flow


AUTO_FILL_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com")


def auto_fill_supported(url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url or "").hostname or "").lower()
    return host in ("127.0.0.1", "localhost") or any(host == h or host.endswith("." + h) for h in AUTO_FILL_HOSTS)


def apply_manually(job: dict, docs: dict) -> str:
    """For sites the agent doesn't fill in (Workday, company sites): open it and let you apply."""
    folder = Path(docs["resume_pdf"]).parent
    say("  This site isn't one the agent fills in (it handles Greenhouse, Lever and Ashby forms).", "yellow")
    say(f"  Your documents are ready in: {folder}")
    if docs.get("letter_text"):
        say("  Cover letter text (also in cover-letter.txt):\n" + docs["letter_text"][:1500], "dim")
    with visible_browser() as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(job.get("apply_url") or job["url"], wait_until="domcontentloaded", timeout=90000)
        except Exception:
            pass
        if ask("Apply in the browser window yourself. Did you submit it? (yes/no)").lower().startswith("y"):
            tracker.update(job["id"], status="applied (by you)", applied_at=_dt.date.today().isoformat())
            return "applied by you"
    tracker.update(job["id"], status="not submitted")
    return "not submitted"


def apply_to(cfg: dict, job: dict, docs: dict) -> str:
    folder = Path(docs["resume_pdf"]).parent
    if not auto_fill_supported(job.get("apply_url") or job.get("url", "")):
        return apply_manually(job, docs)
    with visible_browser() as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        say(f"Opening the application for {job['title']} at {job['company']}...", "cyan")
        open_form(page, job)
        fields = read_fields(page)
        if not fields:
            say("Couldn't find an application form on that page. You can apply by hand; your documents are in " + str(folder), "yellow")
            ask("Press Enter when you're done with the browser.")
            return "no form found"
        say(f"  Found {len(fields)} questions.")
        plan = plan_values(cfg, fields, job, docs)
        problems = fill(page, fields, plan)
        rows = read_back(page, fields, plan)

        facts = profile.full_facts()
        saved = json.dumps(profile.answers().get("standard_answers", []), ensure_ascii=False)
        extra = (f"JOB: {job['title']} at {job['company']}\nURL: {page.url}\n{clip(job.get('description', ''), 3000)}\n\n"
                 f"CANDIDATE'S OWN SAVED ANSWERS (sensitive questions must match these or what they typed):\n{saved}\n"
                 f"Rows marked [you] or [answers.json] came straight from the candidate; check them for consistency, not truth.")
        verdict = None
        for rnd in range(int(cfg["review"].get("max_revision_rounds", 2)) + 1):
            say(f"  Sending the filled-in form to Claude for review (round {rnd + 1})...", "dim")
            verdict = reviewer.review(cfg, "job application", f"application to {job['title']} at {job['company']}",
                                      rows_text(rows, docs), facts, extra)
            gate.show_verdict(verdict)
            if verdict["verdict"] != "revise" or rnd == int(cfg["review"].get("max_revision_rounds", 2)):
                break
            plan = plan_values(cfg, fields, job, docs, feedback=reviewer.issues_as_feedback(verdict), previous=plan)
            problems = fill(page, fields, plan)
            rows = read_back(page, fields, plan)

        missing = [r["label"] for r in rows if r["required"] and not r["value"]]
        if problems:
            say("  Couldn't fill automatically: " + "; ".join(problems), "yellow")
        if missing:
            say("  Required but still empty: " + "; ".join(missing), "yellow")
        if page.locator("iframe[src*='captcha' i], iframe[title*='captcha' i], iframe[src*='turnstile' i]").count():
            say("  This site uses a 'verify you're human' check. If one pops up after Submit, you complete it.", "dim")
        if missing or problems:
            ask("  Finish those in the browser window yourself, then press Enter here to continue.")
            rows = read_back(page, fields, plan)

        page.screenshot(path=str(folder / "application-before-submit.png"), full_page=True)
        write_json(folder / "application-plan.json", {"rows": rows, "verdict": verdict})

        if not gate.approve_outgoing("job application", f"submit application: {job['title']} at {job['company']}",
                                     rows_text(rows, docs), verdict):
            if ask("If you'd rather submit it yourself, do it in the browser now. Did you submit it? (yes/no)").lower().startswith("y"):
                tracker.update(job["id"], status="applied (by you)", applied_at=_dt.date.today().isoformat())
                return "applied by you"
            tracker.update(job["id"], status="not submitted")
            return "not submitted"

        btn = find_submit(page)
        if btn and not re.search(r"submit|send|apply", (btn.inner_text(timeout=3000) or btn.get_attribute("value") or ""), re.I):
            btn = None
        if not btn:
            ask("Couldn't find the Submit button. Click it yourself in the browser, then press Enter.")
        else:
            btn.click(timeout=10000)
            page.wait_for_timeout(6000)
        page.screenshot(path=str(folder / "application-after-submit.png"), full_page=True)
        done_re = r"thank you|thanks for applying|application (has been )?(submitted|received)|we('ve| have) received"
        confirmed = bool(re.search(done_re, page.inner_text("body")[:5000].lower()))
        if not confirmed:
            say("  No confirmation yet. If a 'verify you're human' check or an error showed up, deal with it in the "
                "browser window (click Submit again if it asks).", "yellow")
            ask("  Press Enter when the page shows it was sent (or if it won't go through).")
            page.wait_for_timeout(2000)
            confirmed = bool(re.search(done_re, page.inner_text("body")[:5000].lower()))
        status = "applied" if confirmed else "submitted? check"
        tracker.update(job["id"], status=status, applied_at=_dt.date.today().isoformat())
        say("  Submitted. The confirmation page is saved as a screenshot." if confirmed
            else "  Clicked Submit, but no confirmation message was found. Check the browser window.", "green" if confirmed else "yellow")
        ask("Press Enter to close the browser.")
        return status
