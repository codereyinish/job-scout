"""Remember which jobs we've already shown, so each day's sheet is only new stuff.

seen.csv lives in the repo. The daily GitHub Action commits it back,
which makes git the database. Simple, free, and you can read the history.
"""

import csv
from datetime import date
from pathlib import Path

from .models import Job, norm

FIELDS = ["key", "url", "company", "title", "first_seen", "status"]


def normalize_url(url: str) -> str:
    return url.split("?")[0].rstrip("/").lower()


class SeenStore:
    def __init__(self, path: Path):
        self.path = path
        self.rows: list[dict] = []
        if path.exists():
            with path.open(newline="") as f:
                self.rows = list(csv.DictReader(f))
        self.keys = {r["key"] for r in self.rows}
        self.urls = {normalize_url(r["url"]) for r in self.rows if r["url"]}

    def has(self, job: Job) -> bool:
        return job.key in self.keys or normalize_url(job.url) in self.urls

    def add(self, job: Job, status: str = "shown") -> None:
        if self.has(job):
            return
        self.rows.append({
            "key": job.key, "url": job.url, "company": job.company,
            "title": job.title, "first_seen": date.today().isoformat(), "status": status,
        })
        self.keys.add(job.key)
        self.urls.add(normalize_url(job.url))

    def add_raw(self, company: str, title: str, url: str, status: str) -> None:
        key = f"{norm(company)}|{norm(title)}"
        if key in self.keys:
            return
        self.rows.append({"key": key, "url": url, "company": company, "title": title,
                          "first_seen": date.today().isoformat(), "status": status})
        self.keys.add(key)
        if url:
            self.urls.add(normalize_url(url))

    def save(self) -> None:
        with self.path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)
