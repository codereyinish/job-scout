"""Part A: the shared daily jobs feed, for international students.

    python -m scout.feed

Fetches every company board in data/boards.txt, removes duplicates,
keeps the last 7 days and engineering roles only (no leadership titles),
reads each of those JDs and drops what an international student can't
get (US citizens only, defense, export control, clearance). Writes feed/jobs.csv.gz: one row per job with
company, title, location, date and link. No job descriptions, so the
file stays small. Every job ID is kept, even when one role is posted in
five cities; part B groups those. No personal filters either: data engineers, designers
and new grads all start from the same feed.

The main repo publishes this file once a day as a GitHub Release.
Copies of the repo don't need to run this part; they download the file (see main.py).
"""

import argparse
import csv
import gzip
import time
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import coverage, sources
from .filters import title_matches
from .jd_checks import work_authorization_problem
from .models import Job

ROOT = Path(__file__).resolve().parent.parent
FEED_FIELDS = ["first_seen", "company", "title", "location", "posted_at", "url", "board", "job_id",
               "employment", "remote", "pay", "source"]
NOT_FULL_TIME = ("part", "intern", "contract", "temp", "freelance", "seasonal", "volunteer")


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


RATE_LIMITED: set[str] = set()  # boards that said "slow down"; retried at the end
DEAD: set[str] = set()          # boards that no longer exist (404): normal, not a block
MAX_BLOCKED = 0.01              # fail the run if more than 1% of boards stay blocked


def fetch_board(spec: str) -> list[Job] | None:
    """spec looks like 'ashby:retell-ai'. Returns None if the board failed."""
    ats, slug = spec.split(":", 1)
    try:
        return sources.FETCHERS[ats](slug)
    except Exception as e:  # one broken board should not stop the run
        if "429" in str(e):
            RATE_LIMITED.add(spec)
        else:
            if "404" in str(e):
                DEAD.add(spec)
            log(f"  skip {spec}: {str(e)[:80]}")
        return None


def fetch_all(boards: list[str], parallel: dict) -> dict:
    """Fetch boards in parallel, but gently: each system gets its own
    number of workers, because some (Workable) block you if you rush."""
    by_system: dict[str, list[str]] = {}
    for b in boards:
        by_system.setdefault(b.split(":", 1)[0], []).append(b)

    def run(system: str) -> dict:
        with ThreadPoolExecutor(max_workers=parallel.get(system, 16)) as pool:
            return dict(zip(by_system[system], pool.map(fetch_board, by_system[system])))

    results: dict = {}
    with ThreadPoolExecutor(max_workers=len(by_system) or 1) as outer:
        for part in outer.map(run, by_system):
            results.update(part)

    # Some systems rate-limit shared cloud IPs (GitHub Actions). Retry those
    # boards slowly, a few rounds, so a busy server doesn't cost us jobs.
    for round_no in range(1, 4):
        retry = sorted(RATE_LIMITED)
        if not retry:
            break
        RATE_LIMITED.clear()
        log(f"Retry round {round_no}: {len(retry)} boards said 'slow down', waiting 60s, then 2 at a time")
        time.sleep(60)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results.update(zip(retry, pool.map(fetch_board, retry)))
    for spec in sorted(RATE_LIMITED):
        log(f"  skip {spec}: still rate limited (429) after retries")
    return results


def learn_new_boards(board_jobs: dict, boards: list[str], boards_file: Path) -> None:
    """Self-updating list: if a job link points to a board we don't know, remember it."""
    from scripts.discover_boards import board_from_link  # same link rules as discovery

    known = {b.lower() for b in boards}
    new = {b for js in board_jobs.values() for j in js or [] if (b := board_from_link(j.url))
           and b.lower() not in known}
    if new:
        with boards_file.open("a") as f:
            f.write("\n".join(sorted(new)) + "\n")
        log(f"Learned {len(new)} new company boards from job links")


def build_feed(cfg: dict) -> tuple[list[Job], dict]:
    """Returns the feed jobs, plus what the health and coverage checks need."""
    boards_file = ROOT / cfg["boards_file"]
    on = set(cfg["systems"])
    boards: dict[str, str] = {}  # one entry per board, ignoring upper/lower case
    for b in boards_file.read_text().split():
        if b.split(":", 1)[0] in on:
            boards.setdefault(b.lower(), b)
    boards_list = sorted(boards.values())
    log(f"Fetching {len(boards_list)} company boards ({', '.join(sorted(on))})...")
    board_jobs = fetch_all(boards_list, cfg.get("parallel", {}))
    learn_new_boards(board_jobs, boards_list, boards_file)

    all_jobs = [j for js in board_jobs.values() if js for j in js]
    unique: dict[str, Job] = {}
    for j in all_jobs:  # the exact same job ID seen twice (company under two board names)
        unique.setdefault(j.uid, j)
    cutoff = datetime.now(timezone.utc) - timedelta(days=cfg["days"])
    no_date = [j for j in unique.values() if j.posted_at is None]
    old = [j for j in unique.values() if j.posted_at and j.posted_at < cutoff]
    fresh = [j for j in unique.values() if j.posted_at and j.posted_at >= cutoff]

    # Step 2: engineering titles only, no leadership roles (free, title only).
    f = cfg["filters"]
    recent = fresh + no_date
    engineering = [j for j in recent if title_matches(j.title, f["title_must_have"], f["title_exclude"])]
    not_full_time = [j for j in engineering
                     if any(w in j.employment.lower().replace("-", "") for w in NOT_FULL_TIME)]
    engineering = [j for j in engineering if j not in not_full_time]

    # Step 3: read the JD of those jobs only, and drop the ones an
    # international student can't get (citizens only, defense, clearance).
    log(f"Reading {len(engineering)} job descriptions...")
    fetch_descriptions(engineering, cfg.get("parallel", {}))
    blocked: dict[str, int] = {}
    unreadable = 0
    keep = []
    for j in engineering:
        if len(j.description) < 300:
            unreadable += 1
        problem = work_authorization_problem(j.description)
        if problem:
            kind = problem.split(" (")[0]
            blocked[kind] = blocked.get(kind, 0) + 1
        else:
            keep.append(j)
        j.description = ""  # the feed doesn't carry JDs; keeps the file small

    # Every fetched job lands in exactly one line below.
    ok = sum(1 for js in board_jobs.values() if js is not None)
    log(f"Boards: {len(boards_list)} tried, {ok} worked, {len(boards_list) - ok} failed")
    log(f"Jobs fetched: {len(all_jobs)}")
    log(f"  same job ID fetched twice: {len(all_jobs) - len(unique)}")
    log(f"  unique jobs: {len(unique)}")
    log(f"    older than {cfg['days']} days: {len(old)}")
    log(f"    not an engineering title, or a leadership title: {len(recent) - len(engineering) - len(not_full_time)}")
    log(f"    not full-time (intern, part-time, contract): {len(not_full_time)}")
    for kind, n in sorted(blocked.items(), key=lambda x: -x[1]):
        log(f"    {kind}: {n}")
    log(f"    in the feed: {len(keep)} (JD unreadable, kept anyway: {unreadable})")
    info = {"board_jobs": board_jobs, "fetched_uids": set(unique),
            "blocked": sorted(b for b, r in board_jobs.items() if r is None and b not in DEAD)}
    log(f"    of the failed boards: {len(DEAD)} no longer exist (404), "
        f"{len(info['blocked'])} blocked or erroring")
    return sorted(keep, key=lambda j: j.posted_at or cutoff, reverse=True), info


def fetch_descriptions(jobs: list[Job], parallel: dict) -> None:
    """Get JDs, gently: each system gets its own number of workers."""
    by_system: dict[str, list[Job]] = {}
    for j in jobs:
        by_system.setdefault(j.source, []).append(j)

    def run(system: str) -> None:
        with ThreadPoolExecutor(max_workers=parallel.get(system, 16)) as pool:
            list(pool.map(sources.fetch_details, by_system[system]))

    with ThreadPoolExecutor(max_workers=len(by_system) or 1) as outer:
        list(outer.map(run, by_system))


def mark_first_seen(jobs: list[Job], previous: str) -> None:
    """Carry over the date each job ID first appeared, from yesterday's feed.
    A job that wasn't in yesterday's feed gets today's date: that's "new today"."""
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        before = {j.uid: j.first_seen for j in read_feed(previous)}
    except Exception as e:  # first run, or the release isn't there yet
        log(f"No previous feed ({str(e)[:60]}); every job counts as new today")
        before = {}
    for j in jobs:
        j.first_seen = before.get(j.uid) or today
    new = sum(1 for j in jobs if j.first_seen == today)
    log(f"New today (job ID not in yesterday's feed): {new} of {len(jobs)}")


def write_feed(jobs: list[Job], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FEED_FIELDS)
        w.writeheader()
        for j in jobs:
            w.writerow({
                "first_seen": j.first_seen, "employment": j.employment,
                "company": j.company, "title": j.title, "location": j.location,
                "posted_at": j.posted_at.isoformat(timespec="seconds") if j.posted_at else "",
                "url": j.url,
                "board": j.board, "job_id": j.job_id, "remote": int(j.remote),
                "pay": j.pay, "source": j.source,
            })


def read_feed(where: str) -> list[Job]:
    """Load the feed from a local path or a URL (the published GitHub Release)."""
    if where.startswith("http"):
        data = sources.requests.get(where, timeout=120)
        data.raise_for_status()
        text = gzip.decompress(data.content).decode()
    else:
        text = gzip.open(where, "rt").read()
    jobs = []
    for r in csv.DictReader(text.splitlines()):
        jobs.append(Job(
            source=r["source"], company=r["company"], title=r["title"], location=r["location"],
            url=r["url"], posted_at=datetime.fromisoformat(r["posted_at"]) if r["posted_at"] else None,
            pay=r["pay"],
            remote=r["remote"] == "1", board=r["board"], job_id=r["job_id"],
            employment=r.get("employment", ""), first_seen=r.get("first_seen", ""),
        ))
    return jobs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=ROOT / "feed.yaml", type=Path)
    args = ap.parse_args()
    cfg = yaml.safe_load(args.config.read_text())
    jobs, info = build_feed(cfg)
    coverage.check(info["fetched_uids"], info["board_jobs"], ROOT / cfg["boards_file"], cfg["days"], log)
    mark_first_seen(jobs, cfg["previous_feed"])
    out = ROOT / cfg["output"]
    write_feed(jobs, out)
    log(f"Wrote {len(jobs)} jobs to {out} ({out.stat().st_size // 1024} KB)")

    # Health check: the feed is still published, but the workflow turns red
    # if too many boards were blocked, so a partial feed never looks fine.
    blocked, tried = info["blocked"], len(info["board_jobs"])
    report = out.parent / "blocked.txt"
    report.unlink(missing_ok=True)
    if tried and len(blocked) > MAX_BLOCKED * tried:
        report.write_text("\n".join(blocked) + "\n")
        log(f"TOO MANY BLOCKED: {len(blocked)} of {tried} boards ({100 * len(blocked) / tried:.1f}%), "
            f"limit {MAX_BLOCKED:.0%}. List in {report}")


if __name__ == "__main__":
    main()
