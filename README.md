# job-scout

A free daily job search you can fork and make your own. Every morning it collects every job posted in the last week on about 13,000 company career boards, keeps the ones that fit you, has Claude read those job descriptions, and gives you a ranked list.

I built it for my own search as a new grad, and because I wanted to learn how to build real things with LLMs.

## How it works

It has two parts.

**Part A, the shared feed (this repo runs it, you don't have to).** Once a day it asks every company board on Greenhouse, Ashby, Lever and SmartRecruiters for its open jobs, removes duplicates, keeps the last 7 days, and publishes one small file: [`jobs.csv.gz`](https://github.com/codereyinish/job-scout/releases/tag/daily). It holds the company, title, location, date and link for each job. It includes every kind of job, with no filtering.

**Part B, your search (runs in your fork).** It downloads that file and then:

```
shared feed ──► your free filters ──► skip jobs you've seen ──► full JD for survivors ──► Claude Haiku scores ──► your hard rules ──► daily sheet
(~20k jobs)     (title, location,     (data/seen.csv)           (only a few hundred)      (fit 1-10 + facts)     (plain code)       (output/latest.md)
                 company, date)
```

Most jobs are dropped by the free filters, so Claude only reads the few hundred that could fit. A day of scoring costs a few cents.

## Make your own in 5 minutes

1. **Fork** this repo.
2. **Edit `profile.md`:** who you are, what you've built, what you want. Claude scores jobs against this.
3. **Edit `config.yaml`:** the titles you want (`title_include`), the words that rule a job out (`title_exclude`), max years of experience, companies to skip. Examples:
   - Data engineer: set `title_include` to `[data engineer, analytics engineer, etl]`
   - Only yesterday's jobs: set `max_age_hours` to `24`
   - Mid-level instead of new grad: raise `max_years` and remove `senior`/`ii`-style words from `title_exclude`
4. **Add your key:** fork **Settings → Secrets and variables → Actions → New repository secret**, name `ANTHROPIC_API_KEY`, value from [console.anthropic.com](https://console.anthropic.com).
5. **Turn on Actions** in your fork (the Actions tab, then "I understand, enable"). Then **Daily job search (part B) → Run workflow** to try it.

After that it runs every morning and commits your sheet to `output/latest.md`. Delete `data/seen.csv` in your fork first so you start fresh.

No key? It still works as a free filter: without a key it skips scoring and lists the jobs that passed your filters.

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
