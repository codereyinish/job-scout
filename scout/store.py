"""Remember which jobs we've already shown, so each day's sheet is only new stuff.

seen.csv lives in the repo. The daily GitHub Action commits it back,
which makes git the database. Simple, free, and you can read the history.

A job is "seen" if:
- its job ID (system + ID) is in the list. This is the normal case.
- or it matches a row copied in from an old spreadsheet. Those rows have
  no job ID, so we match the exact link, or the same company + title
  (you already applied to that role).
"""

import csv
from datetime import date
from pathlib import Path

from .models import Job, norm

FIELDS = ["uid", "key", "url", "company", "title", "first_seen", "status"]


def normalize_url(url: str) -> str:
    # Keep the ?query part: some boards put the job id there (?gh_jid=123),
    # so cutting it would make different jobs look the same.
    return url.strip().rstrip("/").lower()


class SeenStore:
    def __init__(self, path: Path):
        self.path = path
        self.rows: list[dict] = []
        if path.exists():
            with path.open(newline="") as f:
                self.rows = [{k: r.get(k, "") or "" for k in FIELDS} for r in csv.DictReader(f)]
        self.uids = {r["uid"] for r in self.rows if r["uid"]}
        legacy = [r for r in self.rows if not r["uid"]]
        self.legacy_keys = {r["key"] for r in legacy}
        self.legacy_urls = {normalize_url(r["url"]) for r in legacy if r["url"]}

    def why_seen(self, job: Job) -> str | None:
        if job.uid in self.uids:
            return "already seen (same job ID)"
        if normalize_url(job.url) in self.legacy_urls:
            return "already seen (same link in your old sheets)"
        if job.key in self.legacy_keys:
            return "already seen (same company + title in your old sheets)"
        return None

    def has(self, job: Job) -> bool:
        return self.why_seen(job) is not None

    def add(self, job: Job, status: str = "shown") -> None:
        if job.uid in self.uids:
            return
        self.rows.append({
            "uid": job.uid, "key": job.key, "url": job.url, "company": job.company,
            "title": job.title, "first_seen": date.today().isoformat(), "status": status,
        })
        self.uids.add(job.uid)

    def add_raw(self, company: str, title: str, url: str, status: str) -> None:
        """For importing old spreadsheets, which have no job IDs."""
        key = f"{norm(company)}|{norm(title)}"
        if key in self.legacy_keys:
            return
        self.rows.append({"uid": "", "key": key, "url": url, "company": company, "title": title,
                          "first_seen": date.today().isoformat(), "status": status})
        self.legacy_keys.add(key)
        if url:
            self.legacy_urls.add(normalize_url(url))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)
