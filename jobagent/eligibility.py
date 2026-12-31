"""Flag jobs you can't take: no visa sponsorship, US citizenship or green card required,
security clearance, or export-control 'US person' rules.

Only applied when your saved sponsorship answer is Yes. Flagged jobs aren't deleted:
they get status 'not eligible' with the exact phrase that triggered it, so you can check.
"""
from __future__ import annotations

import re

from . import profile

RULES = [
    ("doesn't sponsor visas", re.compile(
        r"(?:unable|not able|cannot|can ?not|can't|will not|won't|do(?:es)? not|don't|doesn't|are not|is not)\s+"
        r"(?:to\s+)?(?:currently\s+)?(?:provide|offer|support|consider)?\s*(?:visa\s+|employment\s+|immigration\s+|h-?1b\s+)?sponsor",
        re.I)),
    ("doesn't sponsor visas", re.compile(r"\bno\s+(?:visa\s+|immigration\s+|h-?1b\s+)?sponsorship", re.I)),
    ("doesn't sponsor visas", re.compile(r"sponsorship\s+(?:is\s+|will\s+)?not\s+(?:be\s+)?(?:available|provided|offered|possible)", re.I)),
    ("doesn't sponsor visas", re.compile(r"without\s+(?:the\s+need\s+for\s+)?(?:current\s+or\s+future\s+|future\s+)?(?:visa\s+|employment\s+|employer\s+|company\s+)?sponsorship", re.I)),
    ("US citizenship required", re.compile(r"(?:must|required to)\s+be\s+(?:a\s+)?u\.?\s?s\.?\s+citizen", re.I)),
    ("US citizenship required", re.compile(r"u\.?\s?s\.?\s+citizenship\s+(?:is\s+)?(?:required|needed|mandatory)", re.I)),
    ("US citizenship required", re.compile(r"(?:requires?|requirement)\s+(?:of\s+)?(?:united\s+states|u\.?\s?s\.?)\s+citizenship", re.I)),
    ("US citizen or green card only", re.compile(r"(?:u\.?\s?s\.?\s+citizens?|citizenship)\s+(?:or|and/or)\s+(?:lawful\s+)?permanent\s+resident", re.I)),
    ("US citizen or green card only", re.compile(r"green\s+card\s+holders?\s+(?:only|required)", re.I)),
    ("security clearance", re.compile(r"(?:active|current|ability to obtain|obtain and maintain|eligib\w+ (?:for|to obtain))\s+(?:an?\s+)?(?:u\.?s\.?\s+)?"
                                      r"(?:government\s+)?(?:secret|top\s+secret|ts/sci|ts|dod|security)?\s*clearance", re.I)),
    ("security clearance", re.compile(r"(?:secret|top\s+secret|ts/sci)\s+clearance", re.I)),
    ("security clearance", re.compile(r"clearance\s+(?:is\s+)?required", re.I)),
    ("security clearance", re.compile(r"(?:secret|ts/sci|ts|sci|dod)\s+(?:security\s+)?clearance\b(?!\s+(?:is\s+)?not)", re.I)),
    ("security clearance", re.compile(r"\b(?:current|active|ci|full[- ]scope|lifestyle)\s+(?:ci\s+)?polygraph", re.I)),
    ("export control (US persons only)", re.compile(r"\bU\.?S\.?\s+persons?\b.{0,80}(?:itar|ear|export)|(?:itar|export control).{0,120}\bU\.?S\.?\s+persons?\b", re.I | re.S)),
    ("doesn't sponsor visas", re.compile(r"not\s+eligible\s+for\s+(?:\w+\s+){0,2}sponsorship", re.I)),
    ("US citizen or green card only", re.compile(r"must\s+be\s+(?:an?\s+)?\(i\)\s*(?:an?\s+)?u\.?\s?s\.?\s+citizen", re.I)),
    ("security clearance", re.compile(r"obtain\s+(?:and|or|and/or)\s+maintain\b[^.\n]{0,40}\bclearance", re.I)),
    ("security clearance", re.compile(r"\bts/sci\s*\(?\s*(?:w/|with)\s*(?:a\s+)?poly", re.I)),
]


def needs_sponsorship() -> bool:
    a = (profile.standard_answer("Will you now or in the future require visa sponsorship?") or "").strip().lower()
    return a.startswith("y")


def check(job: dict) -> tuple[bool, str]:
    """Return (eligible, reason). reason quotes the phrase that matched."""
    if not needs_sponsorship():
        return True, ""
    text = f"{job.get('title', '')}\n{job.get('description', '')}"
    for label, pat in RULES:
        m = pat.search(text)
        if m:
            a, b = max(0, m.start() - 60), min(len(text), m.end() + 60)
            snippet = " ".join(text[a:b].split())
            return False, f"{label}: \"...{snippet}...\""
    return True, ""
