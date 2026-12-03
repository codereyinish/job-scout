"""One-time helper: load jobs from old tracking CSVs into data/seen.csv.

    python scripts/seed_seen.py path/to/round1.csv path/to/round2.csv ...

It looks for company, title and link columns, whatever they're called.
A .txt file is read as one "Company|Title" per line.
"""

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scout.store import SeenStore  # noqa: E402

LINK_COLS = ("link", "apply_link", "url")


def main(paths: list[str]) -> None:
    store = SeenStore(Path(__file__).resolve().parent.parent / "data" / "seen.csv")
    before = len(store.rows)
    for p in paths:
        if p.endswith(".txt"):  # "Company|Title" per line
            for line in open(p):
                if "|" in line and not line.startswith("#"):
                    company, title = line.strip().split("|", 1)
                    store.add_raw(company, title, "", status="seeded: applied")
            continue
        with open(p, newline="") as f:
            for row in csv.DictReader(f):
                company, title = row.get("company", ""), row.get("title", "")
                if not company or not title:
                    continue
                url = next((row[c] for c in LINK_COLS if row.get(c)), "")
                store.add_raw(company, title, url, status=f"seeded: {row.get('status', '')}".strip())
    store.save()
    print(f"Added {len(store.rows) - before} jobs to seen.csv")


if __name__ == "__main__":
    main(sys.argv[1:])
