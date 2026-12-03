"""Build data/boards.txt: every Greenhouse, Ashby and Lever company we can find.

    python scripts/discover_boards.py

There's no official directory of companies on these job boards. But
Simplify's open job lists on GitHub link to thousands of real postings,
and each link contains the company's board name. We use those links
only to discover companies; jobs still come from the boards themselves.
Re-run this now and then to pick up new companies.
"""

import re
from pathlib import Path

import requests

LISTS = [
    "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
]
PATTERN = re.compile(
    r"(jobs\.ashbyhq\.com|(?:job-)?boards(?:\.eu)?\.greenhouse\.io|jobs\.lever\.co)/([A-Za-z0-9_.-]+)"
)
ATS = {"jobs.ashbyhq.com": "ashby", "jobs.lever.co": "lever"}
OUT = Path(__file__).resolve().parent.parent / "data" / "boards.txt"


def main() -> None:
    found: dict[str, str] = {}  # lowercase -> spelling we keep
    if OUT.exists():
        for line in OUT.read_text().split():
            found[line.lower()] = line
    before = len(found)
    for url in LISTS:
        for job in requests.get(url, timeout=120).json():
            m = PATTERN.search(job.get("url", ""))
            if not m:
                continue
            host, slug = m.groups()
            if slug in ("embed", "v1", "jobs"):
                q = re.search(r"for=([A-Za-z0-9_.-]+)", job["url"])
                if not q:
                    continue
                slug = q.group(1)
            board = f"{ATS.get(host, 'greenhouse')}:{slug}"
            found.setdefault(board.lower(), board)
    OUT.write_text("\n".join(sorted(found.values(), key=str.lower)) + "\n")
    print(f"{len(found)} boards ({len(found) - before} new) -> {OUT}")


if __name__ == "__main__":
    main()
