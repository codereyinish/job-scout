"""Free checks on the job description, before any AI.

Two jobs:
1. Drop jobs whose JD plainly breaks a hard rule: asks for too many years,
   requires US citizenship or a clearance, or heavy travel.
2. Cut the JD down to its requirements section, so the scorer reads
   less text (cheaper) and the part that matters most.

Rule of thumb: only drop when the wording is clear. When unsure, keep the
job and let the scorer decide. Missing a good job is worse than paying
a fraction of a cent to read one more.
"""

import re

# Almost every US JD ends with an equal opportunity paragraph that mentions
# "citizenship status". Skip those paragraphs so they don't trigger anything.
EEO = re.compile(r"equal (employment )?opportunit|without regard to|regardless of|e-verify|"
                 r"protected (veteran|class|characteristic)", re.I)

CITIZEN = re.compile(
    r"must be (a )?u\.?s\.? citizens?|u\.?s\.? citizenship (is )?(required|mandatory)|"
    r"requires? u\.?s\.? citizenship|only u\.?s\.? citizens|united states citizenship (is )?required|"
    r"must (be|hold) (a )?united states citizen", re.I)

CLEARANCE = re.compile(
    r"(active|current) (dod |u\.?s\.? )?(secret|top secret|ts\s*/\s*sci|ts|security) clearance|"
    r"(must|required to) (have|hold|possess|maintain) (an? )?(active |current )?"
    r"(secret|top secret|ts\s*/\s*sci|security) clearance|"
    r"(security|secret|top secret|ts\s*/\s*sci) clearance (is )?required", re.I)

# Defense and export-control work: off-limits even for green card holders here.
DEFENSE = re.compile(
    r"\bitar\b|international traffic in arms|export control|export administration regulations|"
    r"\bu\.?s\.? persons?\b|department of defense|\bdod\b|defense contractor|"
    r"(security|secret|ts\s*/\s*sci) clearance|public trust", re.I)

OR_RESIDENT = re.compile(r"permanent resident|green card|protected individual|asylee|refugee", re.I)
OR_OBTAIN = re.compile(r"\bor\b[^.\n]{0,30}(abilit|eligib|obtain|willing)|preferred", re.I)

TRAVEL = re.compile(r"(\d{2})\s*%\s*(of the time\s*)?travel|travel[^.\n]{0,40}?(\d{2})\s*%", re.I)

# "3+ years", "3-5 years", "at least 4 years", "minimum of 5 years"
YEARS = re.compile(r"(\d{1,2})\s*(\+|plus)?\s*(?:-|–|to)?\s*(\d{1,2})?\s*\+?\s*years?", re.I)
SOFT = re.compile(r"prefer|nice to have|bonus|a plus|ideally|desired|good to have", re.I)

REQ_START = re.compile(
    r"^\s*(minimum |basic |required |preferred )?(qualifications|requirements)|"
    r"^\s*what (you'll|you will|we're looking for|you bring|you need)|^\s*(who you are|about you|"
    r"you have|you might be|must haves?|your background|skills|experience)\b", re.I | re.M)
REQ_END = re.compile(
    r"^\s*(benefits|perks|what we offer|compensation|salary|pay range|about (us|the company)|"
    r"why join|our values|equal opportunity|location)\b", re.I | re.M)


def paragraphs(text: str) -> list[str]:
    return [p for p in re.split(r"\n+", text) if p.strip() and not EEO.search(p)]


def required_years(text: str) -> int | None:
    """The smallest number of years any hard requirement line asks for.
    None if no line mentions years of experience as a requirement."""
    found = []
    for p in paragraphs(text):
        if "experience" not in p.lower() or SOFT.search(p):
            continue
        for m in YEARS.finditer(p):
            low = int(m.group(1))
            if 0 <= low <= 20:
                found.append(low)
    return min(found) if found else None


def work_authorization_problem(text: str) -> str | None:
    """Jobs an international student can't get: US citizens (or green card
    holders) only, defense, export control (ITAR, "U.S. person"), clearance."""
    for m in DEFENSE.finditer(text):  # whole JD: ITAR notices often sit next to the EEO text
        before = text[max(0, m.start() - 40): m.start()].lower()
        if re.search(r"\bno\b|\bnot\b|n't|without", before):
            continue  # "no security clearance required"
        return f"defense or export-control job ('{m.group(0)}')"
    body = "\n".join(paragraphs(text))
    for m in CITIZEN.finditer(body):
        if OR_RESIDENT.search(body[m.end(): m.end() + 120]):
            return "JD says US citizens or green card holders only"
        return "JD says US citizenship required"
    for m in CLEARANCE.finditer(body):
        # "active clearance, or the ability to obtain one" is caught by DEFENSE above.
        return "JD says security clearance required"
    return None


def hard_rule_problem(text: str, max_years: int) -> str | None:
    """Return why the JD clearly breaks a hard rule, or None."""
    problem = work_authorization_problem(text)
    if problem:
        return problem
    body = "\n".join(paragraphs(text))
    for m in TRAVEL.finditer(body):
        pct = int(m.group(1) or m.group(3))
        if 25 <= pct <= 100:
            return f"JD says {pct}% travel"
    years = required_years(text)
    if years is not None and years > max_years:
        return f"JD asks for {years}+ years"
    return None


def requirements_section(text: str, limit: int = 4000) -> str:
    """The requirements part of the JD, or the start of the JD if we can't find it."""
    start = REQ_START.search(text)
    if not start:
        return text[:limit]
    rest = text[start.start():]
    end = REQ_END.search(rest, 20)
    section = rest[: end.start()] if end else rest
    return section[:limit] if len(section) > 200 else text[:limit]
