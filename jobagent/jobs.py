"""Job search through the public job-board feeds that companies publish
(Greenhouse, Lever, Ashby), plus any job link you paste in.

No scraping of LinkedIn or Indeed: those ban bots, and these feeds are meant to be read.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import re

import requests

from . import eligibility, profile, tracker
from .llm import BrainError, think
from .util import clip, html_to_text, log, say, write_json

UA = {"User-Agent": "job-agent/1.0 (personal job search)"}


def _get(url: str):
    r = requests.get(url, headers=UA, timeout=60)
    r.raise_for_status()
    return r.json()


def _date(s) -> str:
    if not s:
        return ""
    if isinstance(s, (int, float)):
        return _dt.datetime.fromtimestamp(s / 1000, _dt.timezone.utc).date().isoformat()
    return str(s)[:10]


def fetch_greenhouse(token: str) -> list[dict]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    out = []
    for j in data.get("jobs", []):
        offices = ", ".join(o.get("location") or o.get("name", "") for o in j.get("offices", []) if o)
        out.append({
            "id": f"gh:{token}:{j['id']}", "source": "greenhouse", "board": token,
            "company": j.get("company_name") or token, "title": j.get("title", ""),
            "location": " | ".join(x for x in [(j.get("location") or {}).get("name", ""), offices] if x),
            "posted": _date(j.get("first_published") or j.get("updated_at")),
            "url": j.get("absolute_url", ""), "apply_url": j.get("absolute_url", ""),
            "description": html_to_text(j.get("content", "")),
        })
    return out


def fetch_lever(company: str) -> list[dict]:
    data = _get(f"https://api.lever.co/v0/postings/{company}?mode=json")
    out = []
    for j in data:
        cats = j.get("categories") or {}
        desc = "\n\n".join(x for x in [j.get("descriptionPlain", "")] + [
            f"{l.get('text', '')}\n{html_to_text(l.get('content', ''))}" for l in j.get("lists", [])
        ] + [j.get("additionalPlain", "")] if x)
        out.append({
            "id": f"lv:{company}:{j['id']}", "source": "lever", "board": company, "company": company,
            "title": j.get("text", ""),
            "location": " | ".join(x for x in [cats.get("location", ""), f"[{j['country']}]" if j.get("country") else "",
                                               j.get("workplaceType", ""), cats.get("commitment", "")] if x),
            "posted": _date(j.get("createdAt")), "url": j.get("hostedUrl", ""),
            "apply_url": j.get("applyUrl") or (j.get("hostedUrl", "") + "/apply"), "description": desc,
        })
    return out


def fetch_ashby(org: str) -> list[dict]:
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{org}")
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location", "")] + [
            (x.get("location") if isinstance(x, dict) else str(x)) for x in j.get("secondaryLocations", []) or []
        ]
        if j.get("isRemote"):
            locs.append("Remote")
        country = (((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
        if country:
            locs.append(f"[{country}]")
        out.append({
            "id": f"ab:{org}:{j['id']}", "source": "ashby", "board": org, "company": org, "title": j.get("title", ""),
            "location": " | ".join(x for x in locs + [j.get("workplaceType", ""), j.get("employmentType", "")] if x),
            "posted": _date(j.get("publishedAt")), "url": j.get("jobUrl", ""),
            "apply_url": j.get("applyUrl") or (j.get("jobUrl", "") + "/application"),
            "description": j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
        })
    return out


SIMPLIFY = {
    "new_grad": "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "internships": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
}
US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND "
                "OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def _us_tag(locations: list[str]) -> str:
    for loc in locations or []:
        m = re.search(r",\s*([A-Z]{2})\b", loc or "")
        if (m and m.group(1) in US_STATES) or re.search(r"\b(USA|US|United States)\b", loc or ""):
            return "[US]"
    return ""


def apply_url_for(url: str) -> str:
    if "jobs.lever.co" in url and not url.rstrip("/").endswith("/apply"):
        return url.split("?")[0].rstrip("/") + "/apply"
    if "jobs.ashbyhq.com" in url and "/application" not in url:
        return url.split("?")[0].rstrip("/") + "/application"
    return url


def fetch_simplify(which: str) -> list[dict]:
    """The SimplifyJobs community lists of new-grad roles and internships (updated daily on GitHub)."""
    r = requests.get(SIMPLIFY[which], headers=UA, timeout=180)
    r.raise_for_status()
    out = []
    for x in r.json():
        if not x.get("active") or not x.get("is_visible"):
            continue
        locs = x.get("locations") or []
        out.append({
            "id": f"sj:{x['id']}", "source": f"simplify {which}", "board": "", "company": x.get("company_name", ""),
            "title": x.get("title", ""), "category": x.get("category", ""),
            "location": " | ".join(locs + ([_us_tag(locs)] if _us_tag(locs) else [])),
            "posted": _date((x.get("date_posted") or 0) * 1000), "url": x.get("url", ""),
            "apply_url": apply_url_for(x.get("url", "")), "description": "",
        })
    return out


NEEDS_TEXT = "needs job text"
_BLOCKED = re.compile(r"security check|verify you are human|are you a robot|captcha|403 forbidden|access denied|"
                      r"service temporarily unavailable|do not have permission|just a moment", re.I)
_CLOSED = re.compile(r"no longer (?:available|accepting|open|exists?)|(?:position|job|role) (?:has been|is) (?:filled|closed)|"
                     r"job (?:not found|has expired)|page (?:you are looking for )?(?:doesn't|does not) exist", re.I)
_JOB_WORDS = ("responsib", "qualif", "experience", "requirement", "skills", "you will", "you'll", "degree", "team",
              "compensation", "benefits", "about the role", "what you")


def text_problem(text: str) -> str:
    """Why this isn't a usable job description ('' if it is)."""
    t = (text or "").strip().replace("\u2019", "'")
    if len(t) < 2500 and _CLOSED.search(t):
        return "closed"
    if len(t) < 1500 and _BLOCKED.search(t):
        return "blocked"
    if len(t) < 500 or sum(w in t.lower() for w in _JOB_WORDS) < 3:
        return "empty"
    return ""


def url_key(url: str) -> str:
    """The same posting listed twice gets the same key (query, /apply and Workday site or copy suffix ignored)."""
    u = (url or "").split("?")[0].rstrip("/").lower()
    u = re.sub(r"/(application|apply)$", "", u)
    m = re.match(r"https?://([^/]*myworkdayjobs\.com)/.*_((?:jr|req|r)[-_]?\d+(?:_\d+)?)(?:-\d{1,2})?$", u)
    return f"{m.group(1)}#{m.group(2)}" if m else u


_ashby_cache: dict[str, list] = {}


def fill_description(job: dict) -> str:
    """Fetch the full job description for a job that came from a list (they only carry title and link)."""
    url = job.get("url", "")
    try:
        m = re.search(r"(?:boards|job-boards)\.greenhouse\.io/([A-Za-z0-9_-]+)/jobs/(\d+)", url)
        if m:
            j = _get(f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs/{m.group(2)}")
            return html_to_text(j.get("content", ""))
        m = re.search(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)/([0-9a-f-]{36})", url)
        if m:
            j = _get(f"https://api.lever.co/v0/postings/{m.group(1)}/{m.group(2)}")
            return "\n\n".join(x for x in [j.get("descriptionPlain", "")] + [
                f"{l.get('text', '')}\n{html_to_text(l.get('content', ''))}" for l in j.get("lists", [])] + [j.get("additionalPlain", "")] if x)
        m = re.search(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)/([0-9a-f-]{36})", url)
        if m:
            org = m.group(1)
            if org not in _ashby_cache:
                _ashby_cache[org] = _get(f"https://api.ashbyhq.com/posting-api/job-board/{org}").get("jobs", [])
            for j in _ashby_cache[org]:
                if j.get("id") == m.group(2):
                    return j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", ""))
        from .browser import page_text
        return page_text(url, good=lambda t: not text_problem(t))[0]
    except Exception as e:
        log(f"[jobs] couldn't read description for {url}: {e}")
        return ""


def _matches(job: dict, js: dict) -> bool:
    title = job["title"].lower()
    kws = [k.lower() for k in js.get("title_keywords", [])]
    if kws and not any(k in title for k in kws):
        return False
    if any(k.lower() in title for k in js.get("exclude_title_keywords", [])):
        return False
    locs = [l.lower() for l in js.get("locations", [])]
    loc = job.get("location", "").lower()
    if locs or js.get("include_remote"):
        foreign = re.search(r"canada|united kingdom|\buk\b|india|germany|europe|emea|apac|mexico|brazil|australia|"
                            r"ireland|netherlands|singapore|japan|france|spain|poland|israel|philippines", loc)
        us_remote = "remote" in loc and (not foreign or "[us]" in loc)
        ok = any(l in loc for l in locs) or (js.get("include_remote") and us_remote)
        if not ok:
            return False
    days = int(js.get("max_age_days") or 0)
    if days and job.get("posted"):
        try:
            age = (_dt.date.today() - _dt.date.fromisoformat(job["posted"])).days
            if age > days:
                return False
        except ValueError:
            pass
    return True


def search(cfg: dict) -> list[dict]:
    js = cfg["job_search"]
    found = []
    for kind, fn in (("greenhouse", fetch_greenhouse), ("lever", fetch_lever), ("ashby", fetch_ashby)):
        for board in js.get(kind, []):
            try:
                jobs = fn(board)
                keep = [j for j in jobs if _matches(j, js)]
                say(f"  {kind}/{board}: {len(jobs)} open roles, {len(keep)} match your filters")
                found.extend(keep)
            except requests.HTTPError as e:
                say(f"  {kind}/{board}: couldn't read the board ({e.response.status_code}). Check the company name in config.json.", "yellow")
            except Exception as e:
                say(f"  {kind}/{board}: failed ({e})", "yellow")
    for which in ("new_grad", "internships"):
        if not js.get(f"simplify_{which}"):
            continue
        try:
            listed = fetch_simplify(which)
            cats = set(js.get("simplify_categories", ["Software", "AI/ML/Data"]))
            keep = [j for j in listed if j.get("category") in cats and _matches(j, js)]
            say(f"  SimplifyJobs {which.replace('_', '-')} list: {len(listed)} open roles, {len(keep)} match your filters")
            found.extend(keep)
        except Exception as e:
            say(f"  SimplifyJobs {which} list: couldn't read it ({e})", "yellow")
    with tracker.locked():
        return _merge_found(found)


def _merge_found(found: list[dict]) -> list[dict]:
    existing = tracker.load()
    known_urls = {url_key(j.get("url", "")) for j in existing.values()}
    seen = set()
    deduped = []
    for j in found:
        key = url_key(j.get("url", ""))
        if key and key in seen:
            continue
        seen.add(key)
        if j["id"].startswith("sj:") and key in known_urls and j["id"] not in existing:
            continue
        deduped.append(j)
    found = deduped
    new = 0
    for j in found:
        if j["id"] not in existing:
            j["status"] = "new"
            existing[j["id"]] = j
            new += 1
        else:
            # Lists carry no description: don't wipe one we already read.
            existing[j["id"]].update({k: v for k, v in j.items() if k != "status" and not (k == "description" and not v)})
    tracker.save(existing)
    say(f"Found {len(found)} matching jobs, {new} new. Saved to data/tracker.csv.", "green")
    return found


# --------------------------------------------------------------------------- fit scoring

SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "fit_score": {"type": "integer", "minimum": 0, "maximum": 100},
        "level": {"type": "string", "enum": ["intern", "entry", "mid", "senior", "unclear"]},
        "reasons": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        "gaps": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
    },
    "required": ["fit_score", "level", "reasons", "gaps"],
}

SCORE_SYSTEM = (
    "You rate how well a job fits the candidate, using only the candidate's facts. The candidate is early-career: "
    "a student or new graduate with internships but no full-time experience. Score 0-100. "
    "Entry-level, new-grad, early-career and internship roles in software, data, IT or security that match the "
    "candidate's skills score high. Set level to 'mid' or 'senior' (and score at most 45) when the posting asks for "
    "2 or more years of full-time experience, a track record of owning production systems, founding-engineer scope, "
    "or leading others, unless it explicitly welcomes new grads. Ignore GPA cutoffs entirely."
)

_YEARS = re.compile(
    r"(?:at least|minimum(?: of)?|min\.?)?\s*(\d{1,2})\s*(?:\+|\s*or more|\s*-\s*\d{1,2})?\s*\+?\s*years?\b"
    r"(?:\s+of)?(?:\s+(?:professional|industry|relevant|hands-on|full[- ]time|software|engineering|work))*"
    r"\s+(?:experience|exp\b)", re.I)


def years_required(text: str) -> int:
    """The smallest 'N years of experience' the posting asks for (0 if none). Ranges count from their low end."""
    found = [int(m.group(1)) for m in _YEARS.finditer(text or "")]
    found = [n for n in found if n <= 20]
    return min(found) if found else 0


def apply_level_rules(s: dict, description: str) -> dict:
    """Hard rules on top of the model's score, so senior roles can't slip onto the shortlist."""
    years = years_required(description)
    notes = []
    if years >= 3:
        s["fit_score"] = min(s["fit_score"], 40)
        s["level"] = "senior" if years >= 5 else "mid"
        notes.append(f"asks for {years}+ years of experience")
    elif s.get("level") in ("mid", "senior"):
        s["fit_score"] = min(s["fit_score"], 45)
        notes.append(f"reads as a {s['level']}-level role")
    if notes:
        s["gaps"] = notes + [g for g in s.get("gaps", []) if g not in notes]
    return s


def score_new(cfg: dict) -> None:
    if not profile.facts_ready():
        say("Fill in profile/facts.md first (menu option 1).", "red")
        return
    jobs = tracker.load()
    todo = [j for j in jobs.values() if j.get("status") == "new"][: int(cfg["job_search"].get("max_jobs_to_score", 40))]
    if not todo:
        say("No new jobs to score. Run a search first.")
        return
    missing = [j for j in todo if text_problem(j.get("description", ""))]
    if missing:
        say(f"  Reading the full description for {len(missing)} job(s) from list sources...")
        for j in missing:
            j["description"] = clip(fill_description(j), 15000)
            tracker.update(j["id"], description=j["description"])
    unread = [j for j in todo if text_problem(j.get("description", ""))]
    for j in unread:
        mark_unread(j)
    if unread:
        say(f"  {len(unread)} job page(s) couldn't be read. They're on your page under 'Needs job text'.", "yellow")
        todo = [j for j in todo if j not in unread]
    if cfg["job_search"].get("skip_if_no_sponsorship", True):
        kept = []
        for j in todo:
            ok, reason = eligibility.check(j)
            if ok:
                kept.append(j)
            else:
                tracker.update(j["id"], status="not eligible", notes=reason[:500])
                say(f"  skipped (not eligible) {j['title']} - {j['company']}: {reason[:140]}", "dim")
        if len(kept) < len(todo):
            say(f"  {len(todo) - len(kept)} jobs skipped because they don't sponsor or need citizenship/clearance.", "yellow")
        todo = kept
        if not todo:
            return
    facts = clip(profile.facts_text(), 6000)
    say(f"Scoring {len(todo)} jobs against your facts...")
    for i, j in enumerate(todo, 1):
        try:
            s, status = score_one(cfg, j, facts)
        except BrainError as e:
            say(f"  Stopped scoring: {e}", "red")
            break
        say(f"  [{i}/{len(todo)}] {s['fit_score']:>3}  {j['title']} - {j['company']}  -> {status}")


def mark_unread(j: dict) -> None:
    why = text_problem(j.get("description", ""))
    if why == "closed":
        tracker.update(j["id"], status="closed", notes="The posting says it's closed or gone.")
    else:
        tracker.update(j["id"], status=NEEDS_TEXT, fit_score=None, read_problem=why)


def score_one(cfg: dict, j: dict, facts: str | None = None) -> tuple[dict, str]:
    """Score one job, save the result in the tracker and return (score, new status)."""
    facts = facts or clip(profile.facts_text(), 6000)
    prompt = f"CANDIDATE FACTS:\n{facts}\n\nJOB: {j['title']} at {j['company']} ({j['location']})\n{clip(j['description'], 5000)}"
    s = apply_level_rules(think(cfg, "score", SCORE_SYSTEM, prompt, SCORE_SCHEMA), j.get("description", ""))
    status = "shortlisted" if s["fit_score"] >= int(cfg["job_search"].get("min_fit_score", 60)) else "skipped"
    tracker.update(j["id"], fit_score=s["fit_score"], level=s["level"], status=status,
                   notes="; ".join(s["reasons"] + [f"gap: {g}" for g in s["gaps"]])[:500])
    return s, status


# --------------------------------------------------------------------------- add things by URL

BOARD_PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)")),
    ("lever", re.compile(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")),
]


def board_from_url(url: str):
    for kind, pat in BOARD_PATTERNS:
        m = pat.search(url)
        if m:
            return kind, m.group(1)
    return None, None


def add_company(cfg_path, url: str) -> None:
    import json

    kind, token = board_from_url(url)
    if not kind:
        say("That link isn't a Greenhouse, Lever or Ashby careers page, so it can't be followed automatically. "
            "You can still add single jobs from it with 'Add a job by link'.", "yellow")
        return
    with open(cfg_path, encoding="utf-8") as f:
        raw = json.load(f)
    lst = raw.setdefault("job_search", {}).setdefault(kind, [])
    if token not in lst:
        lst.append(token)
        write_json(cfg_path, raw)
        say(f"Added {token} ({kind}) to config.json.", "green")
    else:
        say(f"{token} is already in config.json.")


def add_job_by_url(url: str) -> dict | None:
    """Read any job page with the browser and add it to the tracker."""
    from .browser import page_text

    url = url.strip()
    text, title = page_text(url, good=lambda t: not text_problem(t))
    if len(text) < 300:
        say("Couldn't read the job description from that page (it may need you to sign in).", "red")
        return None
    kind, token = board_from_url(url)
    job_id = "url:" + hashlib.sha1(url.encode()).hexdigest()[:12]
    job = tracker.update(job_id, source=kind or "link", board=token or "", company=token or "", title=title[:120],
                         location="", posted=_dt.date.today().isoformat(), url=url, apply_url=url,
                         description=clip(text, 15000), status="new")
    say(f"Added: {title[:80]}", "green")
    return job
