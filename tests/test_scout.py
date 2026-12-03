from datetime import datetime, timedelta, timezone

from scout import sources
from scout.filters import is_us, prefilter, title_matches
from scout.models import Job
from scout.scorer import apply_verdict

NOW = datetime.now(timezone.utc)

CFG = {
    "filters": {
        "max_age_hours": 24,
        "blocked_companies": ["deepgram", "notion"],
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
    assert prefilter(job(company="Deepgram"), ROUND, CFG) == "blocked company"
    assert prefilter(job(posted_at=NOW - timedelta(days=3)), ROUND, CFG) == "too old"
    assert prefilter(job(location="Berlin, Germany"), ROUND, CFG) == "not US"
    ai_round = {"title_include": ["ai", "forward deployed"]}
    assert prefilter(job(title="Forward Deployed Engineer"), ai_round, CFG) is None
    # AI word but not an engineering job: dropped for free
    assert prefilter(job(title="Learning Specialist, Forward-Deployed Engineering"), ai_round, CFG) == "title"
    assert prefilter(job(title="AI Product Manager"), ai_round, CFG) == "title"


VERDICT = dict(role_type="engineering", min_years_required=1, citizenship_or_clearance_required=False,
               travel_25_percent_or_more=False, us_location_ok=True, class_of_2027_only=False,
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
