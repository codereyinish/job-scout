# job-scout

A small AI job search agent. Every morning it pulls fresh postings from public job boards, throws out the ones I can't apply to, has Claude read the rest, and writes a sheet of the best matches.

I built it because searching by hand ate my evenings, and because I wanted to learn how to build with LLMs for real, not just call a chatbot.

## What it does

```
job boards ──► cheap rules ──► skip seen jobs ──► Claude Haiku reads each JD ──► hard filters ──► daily sheet
(Greenhouse,    (title, US,     (data/seen.csv)    (facts + 1-10 fit score)      (plain code)     (output/latest.md)
 Ashby, Lever,   last 24h)
 Simplify)
```

1. **Fetch.** Greenhouse, Ashby and Lever all have free public JSON feeds for every company that uses them. Simplify keeps an open list of new grad roles on GitHub. No scraping, no logins.
2. **Prefilter.** Plain code drops anything older than 24 hours, outside the US, from a blocked company, or with a title like Senior, Staff or Sales. Most jobs die here, for free.
3. **Dedupe.** Anything already in `data/seen.csv` is skipped, so each day's sheet is only new jobs.
4. **Score.** Claude Haiku reads each remaining JD and returns structured facts: years required, citizenship or clearance, travel, role type, and a 1-10 fit score with a one-line reason.
5. **Decide.** Plain code applies the hard rules to those facts (max 2 years, no clearance, engineering only) and keeps the rest.
6. **Write.** `output/YYYY-MM-DD.md` and `.csv`, best first, plus `output/latest.md`.

It searches in rounds, narrowest first: voice and speech AI companies, then AI engineering roles, then general new grad SWE. It stops once it has 100 good matches or has scored 300 jobs.

## Cost

Haiku costs $0.10 per million input tokens. A JD is about 1,500 tokens, so a full day of 300 JDs is around 5 cents. GitHub Actions is free for public repos.

## Run it yourself

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...     # from console.anthropic.com
python -m scout.main --dry-run          # fetch and filter only, no AI calls
python -m scout.main                    # full run
pytest                                  # tests
```

## Run it every morning on GitHub

1. Repo **Settings → Secrets and variables → Actions → New repository secret**. Name it `ANTHROPIC_API_KEY`.
2. **Actions → Daily job search → Run workflow** to try it once.
3. After that it runs at 7 AM New York time and commits the new sheet to `output/`.

## Make it yours

Everything lives in [`config.yaml`](config.yaml) and [`profile.md`](profile.md):

- Add a company: find its careers page URL. `jobs.ashbyhq.com/acme` becomes `ashby:acme`, `boards.greenhouse.io/acme` becomes `greenhouse:acme`, `jobs.lever.co/acme` becomes `lever:acme`.
- Change the rules: `max_years`, `min_score`, `blocked_companies`, `title_exclude`.
- Change who it's scoring for: edit `profile.md`.

If a company slug is wrong, the run log says `skip ashby:acme` and moves on.

## Project layout

```
scout/sources.py   fetch jobs from each board
scout/filters.py   free rule-based filters
scout/scorer.py    the Claude call
scout/store.py     the seen list
scout/main.py      ties it together
```

Want to know how the AI part works? Read [LEARNING.md](LEARNING.md).

## Roadmap

- An apply helper that pre-fills Greenhouse and Ashby forms and stops before Submit, so a human always clicks the button.
- A tracker that reads application replies from email and updates `seen.csv`.
