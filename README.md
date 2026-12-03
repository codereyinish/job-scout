# job-scout

A free daily job search for **international students looking for engineering jobs**. Every morning it collects every engineering job posted in the last week on about 14,000 company career boards, removes the ones you can't get without citizenship (citizens only, defense, export control, clearance), and publishes the rest as one shared file. Copy the repo and it also filters that file for you and has Claude rank the best matches.

I built it for my own search as a new grad, and because I wanted to learn how to build real things with LLMs.

## How it works

```mermaid
flowchart TD
    S0["0. Find companies<br/>open-source board lists + Common Crawl + Simplify links + links we learn<br/>~14,000 boards. Workday and Workable blocked for now"]

    subgraph A["Part A: shared daily feed (this repo, free)"]
        A1["1. Fetch every board<br/>Greenhouse, Ashby, Lever, SmartRecruiters"]
        A2["2. Remove repeats by job ID, keep the last 7 days"]
        A3["3. Engineering titles only, no leadership roles"]
        A3b["Read each JD: drop citizens-only, defense,<br/>export control (ITAR), clearance"]
        A4[("jobs.csv.gz<br/>published as a GitHub Release")]
        A1 --> A2 --> A3 --> A3b --> A4
    end

    subgraph B["Part B: your search (your copy)"]
        B4["4. Free filters<br/>title, US only, blocked companies, already seen"]
        B5["5. Read the JD, free keyword checks<br/>years, travel, citizens only, defense/ITAR/clearance<br/>EEO text ignored"]
        B5b["Same role in many cities: one row, all cities listed"]
        B6["6. Claude Haiku reads the requirements section<br/>fit score 1-10 + facts. The only paid step"]
        B7["7. Ranked sheet + seen list + audit file<br/>every job and why it was kept or dropped"]
        B4 --> B5 --> B5b --> B6 --> B7
    end

    S0 --> A1
    A4 --> B4
    B7 --> YOU["8. You read the sheet and apply"]
```

It has two parts.

**Part A, the shared feed (this repo runs it, you don't have to).** Once a day it asks every company board on Greenhouse, Ashby, Lever and SmartRecruiters for its open jobs, removes repeats by job ID, and keeps the last 7 days. Then, still for free:
- keeps engineering titles only, and drops leadership roles (lead, principal, manager, director, architect) and non-engineering ones (sales, recruiting, marketing)
- reads each remaining job description and drops jobs that need US citizenship or a green card, defense work, export control (ITAR, "U.S. person") or a security clearance

Every level stays in, from new grad to staff, because that's personal: you pick yours in part B. The result is one small file, [`jobs.csv.gz`](https://github.com/codereyinish/job-scout/releases/tag/daily), with the company, title, location, date and link of each job.

**Part B, your search (runs in your copy).** It downloads that file, applies your rules from `config.yaml` for free, reads the full job description only for the jobs that pass, and runs free keyword checks on it. Then Claude Haiku reads just the requirements section of what's left. On a typical day about 36,000 jobs go in and around 800 reach Claude, so scoring costs a few cents.

Nothing is hidden: `output/audit/` lists every job in the feed and what happened to it.

## Use it for your own search

1. Click **Use this template → Create a new repository** at the top of this page. Pick **Private** if you want your profile and seen list hidden.
2. In your copy, edit **`profile.md`** (who you are, what you've built, what you want) and **`config.yaml`** (titles you want, words that rule a job out, max years, companies to skip). For example, a data engineer sets `title_include` to `[data engineer, analytics engineer, etl]`.
3. Add your key: **Settings → Secrets and variables → Actions → New repository secret**, name `ANTHROPIC_API_KEY`, value from [console.anthropic.com](https://console.anthropic.com).
4. **Actions → Daily job search (part B) → Run workflow** to try it.

That's it. Every morning your copy downloads the shared feed from this repo, applies your settings, and commits your ranked sheet to `output/latest.md` plus `data/seen.csv`, so you never see a job twice. You don't run Part A; this repo does it for everyone.

No key? It still works as a free filter: it skips scoring and lists the jobs that passed your filters.

**Want code updates automatically?** A template copy keeps the code as it was on the day you copied it. If you'd rather always run the latest code, make a private repo with only your `config.yaml`, `profile.md` and [this workflow](docs/private-search.yml).

## Run it on your computer

```bash
pip install -r requirements.txt
python -m scout.main --dry-run          # download the feed, filter, no AI
export ANTHROPIC_API_KEY=sk-ant-...
python -m scout.main                    # full run with scoring
pytest                                  # tests
```

## Where the company list comes from

There's no official directory of who uses these job boards, so `scripts/discover_boards.py` merges lists other people already built:

- [storesignalhq/ats-job-boards](https://github.com/storesignalhq/ats-job-boards): about 15,000 boards, each checked against its API
- [veresk06/open-ats-feed](https://github.com/veresk06/open-ats-feed): boards found by searching Common Crawl
- Links in Simplify's open new grad and internship lists

The list refreshes on the 1st of each month. On top of that, any job link that points to a board we don't know yet gets added on the next run.

**How we know nothing is missing.** Every run checks itself two ways. If more than 1% of boards stay blocked after slow retries, the run turns red and lists them (the feed is still published). And it takes every job on Simplify's new grad and internship lists from the last 7 days that lives on Greenhouse, Ashby or Lever, checks that our fetch saw the same job ID, and logs the share found plus each missing job. Boards we didn't know yet are added for the next run.

**Not included yet:** Workable and Workday. The code for both is here, but both start refusing requests partway through a run, so they're switched off in `feed.yaml`.

## Project layout

```
scout/feed.py      part A: build the shared feed
scout/main.py      part B: your daily search
scout/sources.py   one fetcher per job board system
scout/filters.py   free rule-based filters
scout/scorer.py    the Claude call
scout/store.py     the seen list
config.yaml        your filters (part B)
feed.yaml          feed settings (part A)
profile.md         who the scorer is scoring for
```

Want to know how the AI part works? Read [LEARNING.md](LEARNING.md).
