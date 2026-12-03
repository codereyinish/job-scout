"""Fetch jobs from free public job board APIs.

No API keys and no scraping. Greenhouse, Ashby, Lever, SmartRecruiters,
Workable and Workday all publish a JSON feed for every company that
uses them. Each system gets two functions: one that lists a company's
jobs (light), and one that gets the full description for a single job.
"""

import functools
import html
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from .models import Job

TIMEOUT = 20
HEADERS = {"User-Agent": "job-scout/0.1 (personal job search script)", "Accept": "application/json"}


def _get_json(url: str):
    """GET a JSON feed. If the site says "slow down" (429), wait and try
    again, a little longer each time (up to 4 tries); then give up on this
    board for now. The feed retries those boards slowly at the end."""
    for attempt in range(4):
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        if resp.status_code == 429 and attempt < 3:
            wait = resp.headers.get("Retry-After", "")
            time.sleep(min(int(wait), 60) + 1 if wait.isdigit() else 3 * 3 ** attempt)
            continue
        resp.raise_for_status()
        return resp.json()


def html_to_text(raw: str) -> str:
    """Greenhouse sends HTML (sometimes escaped twice). Turn it into plain text."""
    text = html.unescape(html.unescape(raw or ""))
    text = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def _parse_time(value) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        # Lever uses milliseconds
        seconds = value / 1000 if value > 10**11 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    # some boards send a plain date with no time zone; treat it as UTC
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def fetch_greenhouse(slug: str) -> list[Job]:
    """Light list only: title, location, date. No JD text yet.

    Without ?content=true Greenhouse skips the job descriptions, so the
    response is a fraction of the size. We fetch the JD later, only for
    jobs that pass the filters (see fetch_details).
    """
    data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    jobs = []
    for j in data.get("jobs", []):
        jobs.append(Job(
            source="greenhouse",
            company=j.get("company_name") or slug,
            title=j.get("title", ""),
            location=(j.get("location") or {}).get("name", ""),
            url=j.get("absolute_url", ""),
            # first_published is the real post date; updated_at changes on any edit
            posted_at=_parse_time(j.get("first_published") or j.get("updated_at")),
            board=f"greenhouse:{slug}",
            job_id=str(j.get("id", "")),
        ))
    return jobs


def fetch_details(job: Job) -> None:
    """Second pass: fill in the full JD for a job that survived the filters."""
    if job.description:
        return
    try:
        DETAILS[job.source](job)
    except Exception:
        pass
    if not job.description and job.url:
        job.description = fetch_page_text(job.url)  # last resort: the job page itself


def fetch_ashby(slug: str) -> list[Job]:
    """Ashby has no light mode: one call returns every job with its JD.
    That's still one request per company, so we just keep the text."""
    data = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    jobs = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        comp = j.get("compensation") or {}
        jobs.append(Job(
            source="ashby",
            company=slug,
            title=j.get("title", ""),
            location=j.get("location", ""),
            url=j.get("jobUrl", ""),
            posted_at=_parse_time(j.get("publishedAt")),
            description=j.get("descriptionPlain", ""),
            pay=comp.get("compensationTierSummary") or "",
            remote=bool(j.get("isRemote")),
            board=f"ashby:{slug}",
            employment=j.get("employmentType") or "",
            job_id=str(j.get("id", "")),
        ))
    return jobs


@functools.lru_cache(maxsize=256)
def _ashby_board(slug: str) -> dict:
    return {j.job_id: j.description for j in fetch_ashby(slug)}


def fetch_ashby_details(job: Job) -> None:
    """Ashby has no single-job API, so re-read the company's board (cached)."""
    job.description = _ashby_board(job.board.split(":", 1)[1]).get(job.job_id, "")


def fetch_lever_details(job: Job) -> None:
    slug = job.board.split(":", 1)[1]
    j = _get_json(f"https://api.lever.co/v0/postings/{slug}/{job.job_id}")
    parts = [j.get("descriptionPlain", "")]
    for section in j.get("lists", []):
        parts += [section.get("text", ""), html_to_text(section.get("content", ""))]
    parts.append(j.get("additionalPlain", ""))
    job.description = "\n".join(p for p in parts if p)


def fetch_lever(slug: str) -> list[Job]:
    """Same as Ashby: the list already includes the JD."""
    data = _get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    jobs = []
    for j in data:
        cats = j.get("categories") or {}
        parts = [j.get("descriptionPlain", "")]
        for section in j.get("lists", []):
            parts.append(section.get("text", ""))
            parts.append(html_to_text(section.get("content", "")))
        parts.append(j.get("additionalPlain", ""))
        jobs.append(Job(
            source="lever",
            company=slug,
            title=j.get("text", ""),
            location=cats.get("location", ""),
            url=j.get("hostedUrl", ""),
            posted_at=_parse_time(j.get("createdAt")),
            description="\n".join(p for p in parts if p),
            remote=j.get("workplaceType") == "remote",
            board=f"lever:{slug}",
            employment=cats.get("commitment") or "",
            job_id=str(j.get("id", "")),
        ))
    return jobs


def fetch_page_text(url: str, limit: int = 15000) -> str:
    """Best effort: download a job page and strip it to text.

    Last resort when a board has no single-job API. Pages built with
    JavaScript come back nearly empty; main.py skips those.
    """
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException:
        return ""
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", resp.text, flags=re.S | re.I)
    return html_to_text(body)[:limit]


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "ashby": fetch_ashby,
    "lever": fetch_lever,
}


# ---------------------------------------------------------------- Workday
# Big companies (banks, Fortune 500) mostly use Workday. Every Workday
# careers site has a hidden JSON search API that the site itself calls:
#   POST https://<tenant>.<wdN>.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs
# A board here looks like "workday:<tenant>.<wdN>.<site>".
# Workday only says "Posted 3 Days Ago", so we turn that into a date.

WORKDAY_SEARCH = "engineer"
WORKDAY_PAGES = 3  # 20 jobs per page, newest first


def _workday_base(spec: str) -> tuple[str, str]:
    tenant, wd, site = spec.split(".", 2)
    host = f"https://{tenant}.{wd}.myworkdayjobs.com"
    return host, f"{host}/wday/cxs/{tenant}/{site}"


def _workday_posted(text: str) -> datetime | None:
    now = datetime.now(timezone.utc)
    t = (text or "").lower()
    if "today" in t:
        return now
    if "yesterday" in t:
        return now - timedelta(days=1)
    m = re.search(r"(\d+)\+? days? ago", t)
    if m:
        return now - timedelta(days=int(m.group(1)) + (1 if "+" in t else 0))
    return None


def fetch_workday(spec: str) -> list[Job]:
    host, api = _workday_base(spec)
    site = spec.split(".", 2)[2]
    jobs = []
    for page in range(WORKDAY_PAGES):
        body = {"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": WORKDAY_SEARCH}
        resp = requests.post(f"{api}/jobs", json=body, headers=HEADERS, timeout=TIMEOUT)
        resp.raise_for_status()
        postings = resp.json().get("jobPostings", [])
        for p in postings:
            path = p.get("externalPath", "")
            jobs.append(Job(
                source="workday",
                company=spec.split(".", 1)[0],
                title=p.get("title", ""),
                location=p.get("locationsText", ""),
                url=f"{host}/{site}{path}",
                posted_at=_workday_posted(p.get("postedOn", "")),
                board=f"workday:{spec}",
                job_id=path,
            ))
        # stop early once we reach old jobs or the end of the list
        if len(postings) < 20 or any("30+" in (p.get("postedOn") or "") for p in postings):
            break
    return jobs


def fetch_workday_details(job: Job) -> None:
    _, api = _workday_base(job.board.split(":", 1)[1])
    data = _get_json(f"{api}{job.job_id}")
    info = data.get("jobPostingInfo", {})
    job.description = html_to_text(info.get("jobDescription", ""))
    if info.get("startDate"):
        job.posted_at = _parse_time(info["startDate"] + "T00:00:00+00:00") or job.posted_at


FETCHERS["workday"] = fetch_workday


# ---------------------------------------------------------------- SmartRecruiters
# Big companies with thousands of jobs, so we ask the API to search for
# "engineer" instead of downloading everything.

SR_API = "https://api.smartrecruiters.com/v1/companies"


def fetch_smartrecruiters(slug: str) -> list[Job]:
    jobs = []
    for page in range(3):
        data = _get_json(f"{SR_API}/{slug}/postings?q=engineer&limit=100&offset={page * 100}")
        for p in data.get("content", []):
            loc = p.get("location") or {}
            jobs.append(Job(
                source="smartrecruiters",
                company=(p.get("company") or {}).get("name") or slug,
                title=p.get("name", ""),
                location=", ".join(x for x in (loc.get("city"), loc.get("region"), (loc.get("country") or "").upper()) if x),
                url=f"https://jobs.smartrecruiters.com/{slug}/{p.get('id')}",
                posted_at=_parse_time(p.get("releasedDate")),
                remote=bool(loc.get("remote")),
                board=f"smartrecruiters:{slug}",
                employment=(p.get("typeOfEmployment") or {}).get("label", ""),
                job_id=str(p.get("id", "")),
            ))
        if data.get("offset", 0) + data.get("limit", 100) >= data.get("totalFound", 0):
            break
    return jobs


def fetch_smartrecruiters_details(job: Job) -> None:
    slug = job.board.split(":", 1)[1]
    sections = _get_json(f"{SR_API}/{slug}/postings/{job.job_id}").get("jobAd", {}).get("sections", {})
    job.description = "\n".join(html_to_text((sections.get(k) or {}).get("text", ""))
                                for k in ("jobDescription", "qualifications", "additionalInformation"))


# ---------------------------------------------------------------- Workable

def fetch_workable(slug: str) -> list[Job]:
    data = _get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
    jobs = []
    for p in data.get("jobs", []):
        jobs.append(Job(
            source="workable",
            company=data.get("name") or slug,
            title=p.get("title", ""),
            location=", ".join(x for x in (p.get("city"), p.get("state"), p.get("country")) if x),
            url=p.get("url") or f"https://apply.workable.com/{slug}/j/{p.get('shortcode')}/",
            posted_at=_parse_time(p.get("published_on")),
            remote=bool(p.get("telecommuting")),
            board=f"workable:{slug}",
            job_id=str(p.get("shortcode", "")),
        ))
    return jobs


def fetch_workable_details(job: Job) -> None:
    slug = job.board.split(":", 1)[1]
    data = _get_json(f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{job.job_id}")
    job.description = "\n".join(html_to_text(data.get(k, "")) for k in ("description", "requirements"))


FETCHERS["smartrecruiters"] = fetch_smartrecruiters
FETCHERS["workable"] = fetch_workable
def fetch_greenhouse_details(job: Job) -> None:
    slug = job.board.split(":", 1)[1]
    data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job.job_id}")
    job.description = html_to_text(data.get("content", ""))


DETAILS = {
    "greenhouse": fetch_greenhouse_details,
    "ashby": fetch_ashby_details,
    "lever": fetch_lever_details,
    "workday": fetch_workday_details,
    "smartrecruiters": fetch_smartrecruiters_details,
    "workable": fetch_workable_details,
}
