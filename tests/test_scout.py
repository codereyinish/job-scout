from datetime import datetime, timedelta, timezone

from scout import sources
from scout.filters import is_us, prefilter, title_matches
from scout.models import Job
from scout.scorer import apply_verdict

NOW = datetime.now(timezone.utc)

CFG = {
    "filters": {
        "max_age_hours": 24,
        "blocked_companies": ["globex", "initech"],
        "title_must_have": ["engineer", "developer"],
        "title_exclude": ["senior", "staff", "sales", "2027", "intern", "specialist"],
    }
}
ROUND = {"title_include": ["engineer", "developer"]}


def job(**kw):
    base = dict(source="ashby", company="Acme", title="Software Engineer",
                location="New York, NY", url="https://x/1", posted_at=NOW)
    base.update(kw)
    return Job(**base)


def test_us_locations():
    assert is_us("New York, NY")
    assert is_us("Remote")
    assert is_us("San Francisco, CA; Remote (US)")
    assert not is_us("London, UK")
    assert not is_us("Bengaluru, India")


def test_title_rules():
    assert title_matches("Software Engineer, New Grad", ["engineer"], ["senior"])
    assert not title_matches("Senior Software Engineer", ["engineer"], ["senior"])
    assert not title_matches("Software Engineer, 2027 New Grad", ["engineer"], ["2027"])
    assert not title_matches("Account Executive", ["engineer"], [])


def test_prefilter():
    assert prefilter(job(), ROUND, CFG) is None
    assert prefilter(job(company="Globex"), ROUND, CFG) == "blocked company"
    assert prefilter(job(posted_at=NOW - timedelta(days=3)), ROUND, CFG) == "too old"
    assert prefilter(job(location="Berlin, Germany"), ROUND, CFG) == "not US"
    ai_round = {"title_include": ["ai", "forward deployed"]}
    assert prefilter(job(title="Forward Deployed Engineer"), ai_round, CFG) is None
    # AI word but not an engineering job: dropped for free
    assert prefilter(job(title="Learning Specialist, Forward-Deployed Engineering"), ai_round, CFG).startswith("title")
    assert prefilter(job(title="AI Product Manager"), ai_round, CFG).startswith("title")


VERDICT = dict(role_type="engineering", min_years_required=1, citizenship_or_clearance_required=False,
               travel_25_percent_or_more=False, us_location_ok=True, wrong_graduation_year=False,
               jd_was_readable=True, score=8, reason="Good fit.")


def test_verdict_keeps_good_job():
    j = job()
    apply_verdict(j, VERDICT, max_years=2, min_score=6)
    assert j.keep and j.score == 8


def test_verdict_hard_filters_win_over_score():
    for change, why in [
        ({"citizenship_or_clearance_required": True}, "citizenship"),
        ({"min_years_required": 4}, "years"),
        ({"role_type": "sales_or_presales"}, "role type"),
        ({"travel_25_percent_or_more": True}, "travel"),
        ({"score": 4}, "low score"),
    ]:
        j = job()
        apply_verdict(j, {**VERDICT, "score": 10, **change} if "score" not in change else {**VERDICT, **change},
                      max_years=2, min_score=6)
        assert not j.keep and why in j.drop_reason


def test_greenhouse_two_pass(monkeypatch):
    listing = {"jobs": [{"id": 42, "title": "AI Engineer", "company_name": "Acme",
                         "location": {"name": "Remote"}, "absolute_url": "https://gh/1",
                         "first_published": "2026-12-02T10:00:00-05:00"}]}
    detail = {"content": "&lt;p&gt;Build agents&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;"}
    calls = []

    def fake_get(url):
        calls.append(url)
        return detail if url.endswith("/jobs/42") else listing

    monkeypatch.setattr(sources, "_get_json", fake_get)
    (j,) = sources.fetch_greenhouse("acme")
    assert j.title == "AI Engineer" and j.posted_at.year == 2026
    assert j.description == "" and "content=true" not in calls[0]  # pass 1: no JD
    sources.fetch_details(j)
    assert "Build agents" in j.description and "<" not in j.description  # pass 2


def test_lever_parsing(monkeypatch):
    fake = [{"text": "Forward Deployed Engineer", "categories": {"location": "New York"},
             "hostedUrl": "https://lever/1", "createdAt": 1796263536000, "descriptionPlain": "About us",
             "lists": [{"text": "Requirements", "content": "<li>0-2 years</li>"}], "workplaceType": "hybrid"}]
    monkeypatch.setattr(sources, "_get_json", lambda url: fake)
    (j,) = sources.fetch_lever("acme")
    assert "0-2 years" in j.description and j.posted_at.year == 2026


def test_urls_with_job_id_in_query_stay_different():
    from scout.store import normalize_url
    assert normalize_url("https://x.com/careers?gh_jid=1") != normalize_url("https://x.com/careers?gh_jid=2")


def test_jd_keyword_checks():
    from scout.jd_checks import hard_rule_problem
    eeo = "We are an equal opportunity employer and consider applicants without regard to citizenship status."
    assert hard_rule_problem("Requirements\nPython.\n" + eeo, 2) is None  # EEO text is ignored
    assert "citizenship" in hard_rule_problem("You must be a U.S. citizen.", 2)
    assert "defense" in hard_rule_problem("Must hold an active Top Secret clearance.", 2)
    assert "30% travel" in hard_rule_problem("This role requires up to 30% travel.", 2)
    assert "5+ years" in hard_rule_problem("5+ years of experience building backends.", 2)
    assert hard_rule_problem("1-3 years of experience. 5+ years experience preferred.", 2) is None
    # defense work is dropped, even when green card holders may apply
    assert "defense" in hard_rule_problem("Applicants must be U.S. citizens or lawful permanent residents (ITAR).", 2)
    assert "defense" in hard_rule_problem("Must be a U.S. person as defined by export control rules.", 2)
    assert hard_rule_problem("We build tools for the hospital and dodgeball industries.", 2) is None
    assert hard_rule_problem("This role does not require a security clearance.", 2) is None


def test_is_us_country_codes():
    from scout.filters import is_us
    us = ["Austin, TX", "Remote, New York, NY", "Indianapolis, IN, US", "Remote - US",
          "United States or Ontario, Canada", "Golden, CO, Houston, TX, Oakland, CA", "Remote"]
    not_us = ["Saskatoon, Saskatchewan, CA", "Aachen, NRW, DE", "Bengaluru, KA, IN",
              "Montreal, QC, CA", "AU - Melbourne", "München, BY, DE", "London", "Rotterdam, NL",
              "Hanoi, VN; Thành phố Hồ Chí Minh, Hồ Chí Minh, VN"]
    assert all(is_us(x) for x in us)
    assert not any(is_us(x) for x in not_us)


def test_budget_never_crosses_limits(tmp_path):
    from types import SimpleNamespace
    from scout.budget import Budget, usage_cost, worst_case_cost
    path = tmp_path / "spend.json"
    b = Budget(path, per_run_usd=0.01, total_usd=0.015)
    worst = worst_case_cost(12000, 1024)
    calls = 0
    while not b.allows(worst):
        b.record(worst)  # pretend every call hits the worst case
        calls += 1
    assert b.run_usd <= 0.01 and calls > 0
    b.save()
    b2 = Budget(path, per_run_usd=0.01, total_usd=0.015)  # next day
    while not b2.allows(worst):
        b2.record(worst)
    assert b2.all_time <= 0.015
    b2.save()
    assert Budget(path, 1, 0.015).allows(worst)  # total limit holds across runs
    # real cost from usage: 1M input + 1M output tokens = $0.60
    u = SimpleNamespace(input_tokens=1_000_000, output_tokens=1_000_000,
                        cache_creation_input_tokens=0, cache_read_input_tokens=0)
    assert abs(usage_cost(u) - 0.60) < 1e-9
