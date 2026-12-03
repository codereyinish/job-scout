"""Daily run, in this order:

    1. fetch light job lists from every company board
    2. drop jobs we've already seen          (free)
    3. drop by title, date, location, company (free)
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
import csv
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import yaml

from . import sources
from .filters import prefilter
from .models import Job
from .scorer import Scorer, apply_verdict
from .store import SeenStore

ROOT = Path(__file__).resolve().parent.parent


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def fetch_board(spec: str) -> list[Job]:
    """spec looks like 'ashby:retell-ai'."""
    ats, slug = spec.split(":", 1)
    try:
        return sources.FETCHERS[ats](slug)
    except Exception as e:  # one broken board should not stop the run
        log(f"  skip {spec}: {str(e)[:80]}")
        return None


def collect(cfg: dict, seen: SeenStore) -> list[Job]:
    """Fetch every board once, then sort each job into the first round that wants it."""
    all_list = (ROOT / cfg["boards_file"]).read_text().split()
    boards = sorted({b for r in cfg["rounds"] for b in r.get("boards", [])} | set(all_list))
    log(f"Fetching {len(boards)} company boards...")
    with ThreadPoolExecutor(max_workers=32) as pool:
        board_jobs = dict(zip(boards, pool.map(fetch_board, boards)))

    simplify = []
    if any(r.get("include_simplify") for r in cfg["rounds"]):
        try:
            simplify = sources.fetch_simplify_newgrad()
        except Exception as e:
            log(f"  skip simplify: {e}")

    picked: dict[str, Job] = {}
    dropped: dict[str, str] = {}  # job key -> reason, so each job counts once
    total = sum(len(js) for js in board_jobs.values() if js) + len(simplify)
    for i, rnd in enumerate(cfg["rounds"], start=1):
        pool_jobs = [j for b in rnd.get("boards", []) for j in board_jobs.get(b) or []]
        if rnd.get("all_boards"):  # every company in data/boards.txt
            pool_jobs = [j for js in board_jobs.values() if js for j in js]
        if rnd.get("include_simplify"):
            pool_jobs += simplify
        for job in pool_jobs:
            if job.key in picked:
                continue
            if seen.has(job):
                dropped[job.key] = "already seen"
                continue
            why = prefilter(job, rnd, cfg)
            if why:
                dropped[job.key] = why
                continue
            job.round = i
            picked[job.key] = job
    drops: dict[str, int] = {}
    for key, why in dropped.items():
        if key not in picked:
            drops[why] = drops.get(why, 0) + 1

    # Full accounting, so every fetched job shows up in exactly one bucket.
    ok = sum(1 for js in board_jobs.values() if js is not None)
    failed = [b for b, js in board_jobs.items() if js is None]
    all_jobs = [j for js in board_jobs.values() if js for j in js] + simplify
    unique = {j.key for j in all_jobs}
    in_no_round = len(unique) - len(picked) - sum(drops.values())
    log(f"Boards: {len(boards)} tried, {ok} worked, {len(failed)} failed (wrong name or no board)")
    log(f"Jobs fetched: {total}")
    log(f"  same company + same title posted more than once (counted once): {total - len(unique)}")
    log(f"  unique jobs: {len(unique)}")
    for why, n in sorted(drops.items(), key=lambda x: -x[1]):
        log(f"    dropped, {why}: {n}")
    if in_no_round:
        log(f"    not checked by any round: {in_no_round}")
    log(f"    kept for the next step: {len(picked)}")
    log(f"{total} jobs fetched. Free filters kept {len(picked)}. Dropped: {drops}")
    return list(picked.values())


def write_outputs(jobs: list[Job], out_dir: Path, scored: bool) -> Path:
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
    args = ap.parse_args()

    cfg = yaml.safe_load(args.config.read_text())
    seen = SeenStore(ROOT / cfg["seen_file"])

    candidates = sorted(collect(cfg, seen), key=lambda j: j.round)

    if args.dry_run or not os.environ.get("ANTHROPIC_API_KEY"):
        if not args.dry_run:
            log("ANTHROPIC_API_KEY not set, so this is a dry run")
        path = write_outputs(candidates[: cfg["max_to_score"]], ROOT / "output", scored=False)
        log(f"Wrote {path}")
        return

    scorer = Scorer(ROOT / cfg["profile_file"])
    f = cfg["filters"]
    kept: list[Job] = []
    unread: list[Job] = []  # passed the free filters, but no JD text to score
    for n, job in enumerate(candidates[: cfg["max_to_score"]], start=1):
        if len(kept) >= cfg["target_matches"]:
            break
        sources.fetch_details(job)  # second pass: full JD, survivors only
        if len(job.description) < 300:
            # Page built with JavaScript or blocked. Don't pay the model to guess from a title.
            job.reason = "Couldn't read the JD automatically. Check it yourself."
            unread.append(job)
            seen.add(job, status="unread JD")
            continue
        try:
            verdict = scorer.score(job)
        except Exception as e:
            log(f"  could not score {job.company} / {job.title}: {e}")
            continue
        apply_verdict(job, verdict, f["max_years"], f["min_score"])
        seen.add(job, status="kept" if job.keep else f"dropped: {job.drop_reason}")
        if job.keep:
            kept.append(job)
        log(f"  [{n}] {job.score:>2} {'KEEP' if job.keep else 'drop'} {job.company} / {job.title}"
            f"{'' if job.keep else ' (' + job.drop_reason + ')'}")

    path = write_outputs(kept + unread, ROOT / "output", scored=True)
    seen.save()
    log(f"Kept {len(kept)}. Wrote {path}. AI cost about ${scorer.cost_usd():.3f}")


if __name__ == "__main__":
    main()
