"""Fetch jobs from free public job board APIs.

No API keys and no scraping. Greenhouse, Ashby and Lever all publish
a JSON feed for every company that uses them, and Simplify keeps an
open list of new grad roles on GitHub.
"""

import html
import re
from datetime import datetime, timezone

import requests

from .models import Job

TIMEOUT = 20
HEADERS = {"User-Agent": "job-scout/0.1 (personal job search script)"}


def _get_json(url: str):
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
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
        # Lever uses milliseconds, Simplify uses seconds
        seconds = value / 1000 if value > 10**11 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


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
        return  # Ashby and Lever already sent it with the list
    if job.source == "greenhouse" and job.job_id:
        slug = job.board.split(":", 1)[1]
        try:
            data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job.job_id}")
            job.description = html_to_text(data.get("content", ""))
            return
        except Exception:
            pass
    if job.url:
        job.description = fetch_page_text(job.url)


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
            job_id=str(j.get("id", "")),
        ))
    return jobs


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
            job_id=str(j.get("id", "")),
        ))
    return jobs


SIMPLIFY_URL = (
    "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/"
    "dev/.github/scripts/listings.json"
)


def fetch_simplify_newgrad() -> list[Job]:
    """Simplify's open new grad list. No JD text here, so we fetch it later."""
    jobs = []
    for j in _get_json(SIMPLIFY_URL):
        if not j.get("active") or not j.get("is_visible", True):
            continue
        jobs.append(Job(
            source="simplify",
            company=j.get("company_name", ""),
            title=j.get("title", ""),
            location="; ".join(j.get("locations") or []),
            url=j.get("url", ""),
            posted_at=_parse_time(j.get("date_posted")),
            job_id=str(j.get("id", "")),
            extra={"category": j.get("category", ""), "sponsorship": j.get("sponsorship", "")},
        ))
    return jobs


def fetch_page_text(url: str, limit: int = 15000) -> str:
    """Best effort: download a job page and strip it to text.

    Used for Simplify jobs, which only give us a link. Some pages are
    built with JavaScript and come back nearly empty; the scorer is told
    when that happens.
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
