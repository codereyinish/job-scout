"""Build data/boards.txt: every company board we can find.

    python scripts/discover_boards.py

There's no official directory of companies on Greenhouse, Ashby, Lever or
Workday. Other people have already built big lists, so we reuse them
instead of starting from zero:

- storesignalhq/ats-job-boards: ~15k boards on Greenhouse, Ashby,
  Lever, SmartRecruiters and Workable, each checked against its API.
- veresk06/open-ats-feed: boards found by searching Common Crawl (a
  public copy of billions of web pages) for job board addresses.
- Simplify's open job lists: every job link names a company board,
  including Workday sites, which the other two lists don't cover.

The script only ever adds. It runs before every daily search, so new
companies show up on their own as these lists grow.
"""

import csv
import io
import re
from pathlib import Path

import requests

RAW = "https://raw.githubusercontent.com"
COMMUNITY_CSV = f"{RAW}/storesignalhq/ats-job-boards/main/boards.csv"
COMMON_CRAWL_JSON = f"{RAW}/veresk06/open-ats-feed/main/actor/data/companies.json"
JOB_LISTS = [
    f"{RAW}/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    f"{RAW}/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
]
SYSTEMS = ("greenhouse", "ashby", "lever", "workday", "smartrecruiters", "workable")
OUT = Path(__file__).resolve().parent.parent / "data" / "boards.txt"

ATS_LINK = re.compile(
    r"(jobs\.ashbyhq\.com|(?:job-)?boards(?:\.eu)?\.greenhouse\.io|jobs\.lever\.co"
    r"|jobs\.smartrecruiters\.com|apply\.workable\.com)/([A-Za-z0-9_.-]+)"
)
WORKDAY_LINK = re.compile(
    r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"
)
HOSTS = {"jobs.ashbyhq.com": "ashby", "jobs.lever.co": "lever",
         "jobs.smartrecruiters.com": "smartrecruiters", "apply.workable.com": "workable"}


def board_from_link(url: str) -> str | None:
    """Turn any job link into a board name like 'ashby:acme', if it's one we can fetch."""
    m = WORKDAY_LINK.search(url)
    if m:
        tenant, wd, site = m.groups()
        if site.lower() not in ("job", "details", "login"):
            return f"workday:{tenant}.{wd}.{site}"
    m = ATS_LINK.search(url)
    if not m:
        return None
    host, slug = m.groups()
    if slug in ("embed", "v1", "jobs", "api", "j"):
        q = re.search(r"for=([A-Za-z0-9_.-]+)", url)
        if not q:
            return None
        slug = q.group(1)
    return f"{HOSTS.get(host, 'greenhouse')}:{slug}"


def from_community_csv() -> list[str]:
    text = requests.get(COMMUNITY_CSV, timeout=120).text
    return [f"{r['ats']}:{r['slug']}" for r in csv.DictReader(io.StringIO(text)) if r["ats"] in SYSTEMS]


def from_common_crawl() -> list[str]:
    data = requests.get(COMMON_CRAWL_JSON, timeout=120).json()["providers"]
    return [f"{ats}:{row[0]}" for ats in SYSTEMS if ats in data for row in data[ats].get("live", [])]


def from_job_lists() -> list[str]:
    boards = []
    for url in JOB_LISTS:
        for job in requests.get(url, timeout=120).json():
            b = board_from_link(job.get("url", ""))
            if b:
                boards.append(b)
    return boards


def main() -> None:
    found: dict[str, str] = {}  # lowercase -> spelling we keep
    if OUT.exists():
        for line in OUT.read_text().split():
            found[line.lower()] = line
    print(f"already had {len(found)}")
    for name, source in [("community list", from_community_csv),
                         ("Common Crawl list", from_common_crawl),
                         ("Simplify job links", from_job_lists)]:
        try:
            boards = source()
        except Exception as e:  # one source down shouldn't stop the others
            print(f"  {name}: failed ({e})")
            continue
        before = len(found)
        for b in boards:
            found.setdefault(b.lower(), b)
        print(f"  {name}: {len(set(b.lower() for b in boards))} boards, {len(found) - before} new")
    OUT.write_text("\n".join(sorted(found.values(), key=str.lower)) + "\n")
    counts = {s: sum(1 for b in found if b.startswith(s + ":")) for s in SYSTEMS}
    print(f"total {len(found)}: {counts}")


if __name__ == "__main__":
    main()
