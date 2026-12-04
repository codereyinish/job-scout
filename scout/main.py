"""Part B: your personal daily search, in this order:

    1. download the shared jobs feed (made by feed.py, part A)
    2. drop jobs you've already seen          (free)
    3. drop by title, date, location, company (free, rules in config.yaml)
    4. fetch the full JD, only for survivors
    5. Claude Haiku reads each JD             (the only paid step)
    6. write the ranked sheet, save everything to the seen list


    python -m scout.main              # full run (needs ANTHROPIC_API_KEY)
    python -m scout.main --dry-run    # no AI calls; shows what would be scored

Rounds: round 1 is the narrowest search (voice AI), round 3 the widest
(general new grad SWE). We score round 1 first and only move on while
we still have fewer than `target_matches` good jobs. That keeps the
sheet focused and the AI bill small.
"""

import argparse
import atexit
import csv
import gzip
import os
import sys
from datetime import date
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from . import sources
from .feed import read_feed
from .filters import prefilter
from .jd_checks import hard_rule_problem
from .models import Job
from .budget import Budget, worst_case_cost
from .scorer import MAX_OUTPUT_TOKENS, Scorer, apply_verdict
from .store import SeenStore

ROOT = Path(__file__).resolve().parent.parent


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def collect(cfg: dict, seen: SeenStore, jobs: list[Job], audit: dict) -> list[Job]:
    """Put each feed job into the first round that wants it, or drop it for free.
    Every job gets a line in `audit` saying what happened to it."""
    picked: dict[str, Job] = {}
    for i, rnd in enumerate(cfg["rounds"], start=1):
        wanted = {b.lower() for b in rnd.get("boards", [])}
        pool = jobs if rnd.get("all_boards") else [j for j in jobs if j.board.lower() in wanted]
        for job in pool:
            if job.uid in picked:
                continue
            why = seen.why_seen(job) or prefilter(job, rnd, cfg)
            if why:
                audit[job.uid] = (job, why)
                continue
            job.round = i
            picked[job.uid] = job
            audit[job.uid] = (job, "passed free filters")
    for job in jobs:
        audit.setdefault(job.uid, (job, "not in any round"))
    return list(picked.values())


def same_role(a: Job, b: Job) -> bool:
    """Two postings with the same company and title: one role in two cities,
    or two different roles? Compare the job descriptions (free, no AI)."""
    if not a.description or not b.description:
        return False  # can't tell, so keep both
    return SequenceMatcher(None, a.description[:4000], b.description[:4000]).quick_ratio() > 0.9


def group_lookalikes(jobs: list[Job], audit: dict) -> list[Job]:
    """One row per real role: merge postings that are the same role in
    several places, and list all their locations and links on that row."""
    by_key: dict[str, list[Job]] = {}
    for j in jobs:
        by_key.setdefault(j.key, []).append(j)
    rows: list[Job] = []
    for group in by_key.values():
        clusters: list[list[Job]] = []
        for j in group:
            home = next((c for c in clusters if same_role(c[0], j)), None)
            home.append(j) if home else clusters.append([j])
        for c in clusters:
            lead = c[0]
            if len(c) > 1:
                lead.location = "; ".join(dict.fromkeys(x.location for x in c if x.location))
                lead.extra["also_posted"] = [x.url for x in c[1:]]
                for x in c[1:]:
                    audit[x.uid] = (x, f"same role as {lead.uid}, shown on one row")
            lead.extra["group"] = c
            rows.append(lead)
    return rows


def write_audit(audit: dict, out_dir: Path) -> Path:
    """Every job in the feed and what happened to it, so nothing is hidden."""
    path = out_dir / "audit" / f"{date.today().isoformat()}.csv.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["result", "company", "title", "location", "posted_at", "link", "job_id"])
        for job, result in sorted(audit.values(), key=lambda x: x[1]):
            w.writerow([result, job.company, job.title, job.location,
                        job.posted_at.isoformat() if job.posted_at else "", job.url, job.uid])
    counts: dict[str, int] = {}
    for _, result in audit.values():
        bucket = result.split(":")[0].split(" (")[0] if not result.startswith("same role") else "same role, merged"
        counts[bucket] = counts.get(bucket, 0) + 1
    log(f"Every job, counted once ({len(audit)} total):")
    for bucket, n in sorted(counts.items(), key=lambda x: -x[1]):
        log(f"  {bucket}: {n}")
    return path


def write_outputs(jobs: list[Job], out_dir: Path, scored: bool, note: str = "") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    jobs = sorted(jobs, key=lambda j: (-j.score, j.round, j.company.lower()))

    csv_path = out_dir / f"{today}.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["score", "round", "company", "title", "location", "pay", "reason", "link", "source"])
        for j in jobs:
            w.writerow([j.score, j.round, j.company, j.title, j.location, j.pay, j.reason, j.url, j.source])

    lines = [f"# Jobs for {today}", "", f"{len(jobs)} new matches, best first.", ""]
    if not scored:
        lines.insert(2, "_Dry run: not scored yet._\n")
    if note:
        lines.insert(2, f"_{note}_\n")
    lines += ["| Score | Company | Role | Location | Why |", "|---|---|---|---|---|"]
    for j in jobs:
        why = j.reason.replace("|", "/").replace("\n", " ")
        lines.append(f"| {j.score} | {j.company} | [{j.title}]({j.url}) | {j.location} | {why} |")
    md_path = out_dir / f"{today}.md"
    md_path.write_text("\n".join(lines) + "\n")
    (out_dir / "latest.md").write_text(md_path.read_text())
    return md_path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=ROOT / "config.yaml", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="skip AI scoring")
    ap.add_argument("--feed", help="local feed file or URL (default: the one in config.yaml)")
    args = ap.parse_args()

    cfg = yaml.safe_load(args.config.read_text())
    base = args.config.resolve().parent  # paths in the config are relative to it
    seen = SeenStore(base / cfg["seen_file"])

    jobs = read_feed(args.feed or cfg["feed"])
    log(f"Feed: {len(jobs)} jobs")
    audit: dict = {}
    survivors = sorted(collect(cfg, seen, jobs, audit), key=lambda j: j.round)

    log(f"Reading full job descriptions for {len(survivors)} jobs (free)...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(sources.fetch_details, survivors))
    rows = group_lookalikes(survivors, audit)
    rows.sort(key=lambda j: j.round)

    # Free keyword checks on the JD before any AI (see jd_checks.py).
    f = cfg["filters"]
    checked = []
    for row in rows:
        problem = hard_rule_problem(row.description, f["max_years"]) if len(row.description) >= 300 else None
        if problem:
            for j in row.extra["group"]:
                audit[j.uid] = (j, f"JD keyword: {problem}")
                if not args.dry_run:
                    seen.add(j, status=f"dropped: {problem}")
        else:
            checked.append(row)
    log(f"JD keyword checks dropped {len(rows) - len(checked)} of {len(rows)} rows")
    rows = checked

    out = base / "output"
    if args.dry_run or not os.environ.get("ANTHROPIC_API_KEY"):
        if not args.dry_run:
            log("ANTHROPIC_API_KEY not set, so this is a dry run")
        for j in rows:
            if len(j.description) < 300:
                j.reason = "Couldn't read the JD automatically. Check it yourself."
        log(f"Wrote {write_audit(audit, out)}")
        log(f"Wrote {write_outputs(rows, out, scored=False)} ({len(rows)} rows)")
        return

    scorer = Scorer(base / cfg["profile_file"])
    b = cfg.get("budget", {})
    budget = Budget(base / "data" / "spend.json", b.get("per_run_usd", 0.10), b.get("total_usd", 4.50))
    log(budget.summary())
    stopped = ""
    atexit.register(budget.save)  # even if the run crashes, record what was spent
    kept: list[Job] = []
    unread: list[Job] = []  # passed the free filters, but no JD text to score
    for n, job in enumerate(rows, start=1):
        too_costly = budget.allows(worst_case_cost(scorer.prompt_chars(job), MAX_OUTPUT_TOKENS))
        if too_costly and len(job.description) >= 300 and not stopped:
            stopped = too_costly
            log(f"Stopping AI scoring: {too_costly}")
        if stopped or n > cfg["max_to_score"] or len(kept) >= cfg["target_matches"]:
            for j in job.extra["group"]:
                audit[j.uid] = (j, "not scored: hit today's limit, comes back tomorrow")
            continue
        if len(job.description) < 300:
            # Page built with JavaScript or blocked. Don't pay the model to guess from a title.
            job.reason = "Couldn't read the JD automatically. Check it yourself."
            unread.append(job)
            result = "shown: JD unreadable"
        else:
            scorer.last_cost = 0.0
            try:
                verdict = scorer.score(job)
            except Exception as e:
                budget.record(scorer.last_cost)
                log(f"  could not score {job.company} / {job.title}: {e}")
                continue  # not added to seen, so it's tried again tomorrow
            budget.record(scorer.last_cost)
            apply_verdict(job, verdict, f["max_years"], f["min_score"])
            result = f"shown: score {job.score}" if job.keep else f"dropped after reading JD: {job.drop_reason}"
            if job.keep:
                kept.append(job)
            log(f"  [{n}] {job.score:>2} {'KEEP' if job.keep else 'drop'} {job.company} / {job.title}"
                f"{'' if job.keep else ' (' + job.drop_reason + ')'}")
        for j in job.extra["group"]:
            seen.add(j, status=result)
            if j is job:
                audit[j.uid] = (j, result)

    log(f"Wrote {write_audit(audit, out)}")
    spend = budget.summary() + (f". Stopped early: {stopped}" if stopped else "")
    path = write_outputs(kept + unread, out, scored=True, note=spend)
    seen.save()
    budget.save()
    log(f"Kept {len(kept)}. Wrote {path}. {spend}")


if __name__ == "__main__":
    main()
