"""Daily coverage check: are we missing jobs that other people found?

Simplify's public new grad and internship lists are built by hand and by
their own crawler, separately from us. So we take every job they list from
the last 7 days that lives on Greenhouse, Ashby or Lever, and check whether
our fetch saw the same job ID. Anything missing is named in the log, and
boards we didn't know yet are added to the company list for tomorrow.

We compare against everything we fetched, before our title filters, so a
job we dropped on purpose (say, a sales role) doesn't count as missing.
"""

import re
import time

import requests

from scripts.discover_boards import JOB_LISTS, board_from_link

CHECKED = ("greenhouse", "ashby", "lever")
JOB_ID = {
    "greenhouse": re.compile(r"/jobs/(\d+)|gh_jid=(\d+)"),
    "ashby": re.compile(r"ashbyhq\.com/[^/]+/([0-9a-f-]{36})"),
    "lever": re.compile(r"lever\.co/[^/]+/([0-9a-f-]{36})"),
}


def reference_jobs(days: int) -> list[dict]:
    """Simplify jobs from the last `days` days on a system we can check."""
    cutoff = time.time() - days * 86400
    out, seen = [], set()
    for url in JOB_LISTS:
        for job in requests.get(url, timeout=120).json():
            if not job.get("active") or job.get("date_posted", 0) < cutoff:
                continue
            board = board_from_link(job.get("url", ""))
            if not board or board.split(":", 1)[0] not in CHECKED:
                continue
            m = JOB_ID[board.split(":", 1)[0]].search(job["url"])
            if not m:
                continue
            uid = f"{board.split(':', 1)[0]}#{m.group(1) or m.group(m.lastindex)}"
            if uid not in seen:
                seen.add(uid)
                out.append({"uid": uid, "board": board, "company": job.get("company_name", ""),
                            "title": job.get("title", ""), "url": job["url"]})
    return out


def check(fetched_uids: set[str], board_results: dict, boards_file, days: int, log) -> None:
    """Log how many reference jobs we have, name the missing ones, and add
    unknown boards to the company list."""
    try:
        ref = reference_jobs(days)
    except Exception as e:  # the check is a bonus; never break the feed over it
        log(f"Coverage check skipped: {e}")
        return
    if not ref:
        log("Coverage check: no reference jobs today")
        return
    known = {b.lower(): r for b, r in board_results.items()}
    missing = [j for j in ref if j["uid"] not in fetched_uids]
    unknown = sorted({j["board"] for j in missing if j["board"].lower() not in known})
    failed = [j for j in missing if j["board"].lower() in known and known[j["board"].lower()] is None]
    gone = [j for j in missing if j["board"].lower() in known and known[j["board"].lower()] is not None]

    have = len(ref) - len(missing)
    log(f"Coverage check vs Simplify lists (last {days} days, Greenhouse/Ashby/Lever): "
        f"{have} of {len(ref)} jobs found ({100 * have / len(ref):.1f}%)")
    log(f"  missing, company board not in our list (added for tomorrow): {len(unknown)} boards")
    log(f"  missing, company board failed today: {len(failed)}")
    log(f"  missing, board answered but job not on it (likely closed): {len(gone)}")
    for j in missing:
        log(f"    missing: {j['company']} | {j['title']} | {j['url']}")
    if unknown:
        with boards_file.open("a") as f:
            f.write("\n".join(unknown) + "\n")
