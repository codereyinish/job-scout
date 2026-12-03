"""Cheap rule-based filters that run before any AI call.

Every job we can drop here is a job we don't pay Claude to read.
These rules only catch the obvious cases (title says Senior, location
is London, posted last month). The judgment calls, like "does this JD
really want 5 years?", go to the scorer.
"""

import re
from datetime import datetime, timedelta, timezone

from .models import Job, norm

US_STATES = (
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC"
).split()
US_WORDS = [
    "united states", "usa", "u s", "us remote", "remote us", "new york", "san francisco",
    "bay area", "seattle", "austin", "boston", "chicago", "los angeles", "denver",
    "atlanta", "miami", "washington", "palo alto", "mountain view", "menlo park",
    "san jose", "san mateo", "sunnyvale", "redwood city", "brooklyn", "remote north america",
    "americas", "pittsburgh", "philadelphia", "dallas", "houston", "san diego", "portland",
    "salt lake", "raleigh", "nashville", "minneapolis", "detroit", "phoenix", "jersey city",
]
NON_US_WORDS = [
    "london", "uk", "united kingdom", "berlin", "germany", "paris", "france", "toronto",
    "canada", "vancouver", "montreal", "india", "bangalore", "bengaluru", "hyderabad",
    "singapore", "sydney", "australia", "dublin", "ireland", "amsterdam", "netherlands",
    "tel aviv", "israel", "tokyo", "japan", "mexico", "brazil", "sao paulo", "warsaw",
    "poland", "spain", "madrid", "barcelona", "zurich", "switzerland", "stockholm",
    "emea", "apac", "latam", "europe", "lisbon", "portugal", "seoul", "korea", "manila",
]


def is_us(location: str) -> bool:
    """True if the location is in the US, US-remote, or unclear (let the scorer decide)."""
    loc = norm(location)
    if not loc or loc in ("remote", "hybrid", "anywhere", "multiple locations"):
        return True
    words = set(loc.split())
    if any(w in loc for w in US_WORDS) or any(s.lower() in words for s in US_STATES):
        return True
    raw_states = re.findall(r"\b([A-Z]{2})\b", location)
    if any(s in US_STATES for s in raw_states):
        return True
    return not any(re.search(rf"\b{w}\b", loc) for w in NON_US_WORDS)


def is_fresh(job: Job, hours: int) -> bool:
    if job.posted_at is None:
        return False
    return job.posted_at >= datetime.now(timezone.utc) - timedelta(hours=hours)


def title_matches(title: str, include: list[str], exclude: list[str]) -> bool:
    t = f" {norm(title)} "
    if any(f" {norm(x)} " in t for x in exclude):
        return False
    return any(f" {norm(x)} " in t for x in include)


def company_blocked(company: str, blocked: list[str]) -> bool:
    c = norm(company).replace(" ", "")
    return any(norm(b).replace(" ", "") in c for b in blocked)


def prefilter(job: Job, rnd: dict, cfg: dict) -> str | None:
    """Return a reason to drop the job, or None to keep it."""
    f = cfg["filters"]
    if company_blocked(job.company, f["blocked_companies"]):
        return "blocked company"
    if job.posted_at is None:
        return "no post date"
    if not is_fresh(job, f["max_age_hours"]):
        return "too old"
    if not title_matches(job.title, f["title_must_have"], f["title_exclude"]):
        return "title"
    if not title_matches(job.title, rnd["title_include"], []):
        return "title"
    if not is_us(job.location):
        return "not US"
    return None
