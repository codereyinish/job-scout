"""Cheap rule-based filters that run before any AI call.

Every job we can drop here is a job we don't pay Claude to read.
These rules only catch the obvious cases (title says Senior, location
is London, posted last month). The judgment calls, like "does this JD
really want 5 years?", go to the scorer.
"""

import re
from datetime import datetime, timedelta, timezone

from .models import Job, norm

US_STATES = (
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC"
).split()
US_WORDS = [
    "united states", "usa", "u s", "us remote", "remote us", "new york", "san francisco",
    "bay area", "seattle", "austin", "boston", "chicago", "los angeles", "denver",
    "atlanta", "miami", "washington", "palo alto", "mountain view", "menlo park",
    "san jose", "san mateo", "sunnyvale", "redwood city", "brooklyn", "remote north america",
    "americas", "pittsburgh", "philadelphia", "dallas", "houston", "san diego", "portland",
    "salt lake", "raleigh", "nashville", "minneapolis", "detroit", "phoenix", "jersey city",
]
NON_US_WORDS = [
    "london", "uk", "united kingdom", "berlin", "germany", "paris", "france", "toronto",
    "canada", "vancouver", "montreal", "india", "bangalore", "bengaluru", "hyderabad",
    "singapore", "sydney", "australia", "dublin", "ireland", "amsterdam", "netherlands",
    "tel aviv", "israel", "tokyo", "japan", "mexico", "brazil", "sao paulo", "warsaw",
    "poland", "spain", "madrid", "barcelona", "zurich", "switzerland", "stockholm",
    "emea", "apac", "latam", "europe", "lisbon", "portugal", "seoul", "korea", "manila",
]

# Country names, so "Thailand" or "Austria" isn't mistaken for "unclear, maybe US".
# (Georgia and Jordan are left out on purpose: they're also US place names.)
NON_US_WORDS += (
    "afghanistan, albania, algeria, argentina, armenia, austria, azerbaijan, bahrain, bangladesh, "
    "belarus, belgium, bolivia, bosnia, botswana, bulgaria, cambodia, cameroon, chile, china, "
    "colombia, costa rica, croatia, cyprus, czech republic, czechia, denmark, dominican republic, "
    "ecuador, egypt, estonia, ethiopia, finland, greece, guatemala, honduras, hong kong, hungary, "
    "iceland, indonesia, iran, iraq, italy, jamaica, kazakhstan, kenya, kosovo, kuwait, latvia, "
    "lebanon, lithuania, luxembourg, malaysia, malta, mauritius, moldova, mongolia, montenegro, "
    "morocco, nepal, new zealand, nicaragua, nigeria, norway, oman, pakistan, philippines, qatar, "
    "romania, russia, rwanda, saudi arabia, serbia, slovakia, slovenia, south africa, sri lanka, "
    "sweden, taiwan, tanzania, thailand, tunisia, turkey, turkiye, uganda, ukraine, "
    "united arab emirates, uae, uruguay, uzbekistan, venezuela, vietnam, zambia, zimbabwe"
).split(", ")


US_STATE_NAMES = (
    "alabama alaska arizona arkansas california colorado connecticut delaware florida georgia "
    "hawaii idaho illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts "
    "michigan minnesota mississippi missouri montana nebraska nevada ohio oklahoma oregon "
    "pennsylvania tennessee texas utah vermont virginia wisconsin wyoming"
).split() + ["new hampshire", "new jersey", "new mexico", "new york", "north carolina",
             "north dakota", "rhode island", "south carolina", "south dakota", "west virginia"]

# Big non-US cities and regions that show up without a country name.
NON_US_WORDS += (
    "england, scotland, wales, munich, münchen, munchen, zürich, hamburg, frankfurt, cologne, "
    "köln, koln, geneva, lausanne, espoo, helsinki, copenhagen, prague, sofia, malmö, malmo, "
    "göteborg, gothenburg, oslo, vienna, wien, budapest, bucharest, athens, milan, rome, "
    "brussels, antwerp, rotterdam, eindhoven, utrecht, aarhus, belgrade, kraków, krakow, "
    "wrocław, wroclaw, shanghai, beijing, shenzhen, dongguan, hanoi, ho chi minh, jakarta, "
    "kuala lumpur, bangkok, mumbai, pune, gurugram, gurgaon, noida, chennai, delhi, new delhi, "
    "kolkata, colombo, karachi, lahore, dhaka, cairo, lagos, nairobi, cape town, johannesburg, "
    "buenos aires, bogota, bogotá, montevideo, ontario, quebec, british columbia, alberta, "
    "ottawa, calgary, yokohama, osaka, nagoya, busan, taipei, istanbul, dubai, abu dhabi, "
    "riyadh, doha, amman, auckland, wellington, brisbane, perth, adelaide, edinburgh, glasgow, "
    "cardiff, belfast, leeds, bristol, cambridge uk, oxford uk, são paulo, brasil, porto, rabat, "
    "casablanca, kaunas, vilnius, riga, tallinn, delft, the hague, makati, johor, a coruña, "
    "ahmedabad, kerala, duisburg, düsseldorf, dusseldorf, stuttgart, aachen, eching"
).split(", ")


def _codes(part: str) -> list[str]:
    """Two-letter codes that stand alone: 'Munich, BY, DE' -> ['BY', 'DE'], 'AU - Melbourne' -> ['AU']."""
    pieces = [x.strip(" ()") for x in re.split(r"[,/>]", part)]
    m = re.match(r"\s*([A-Z]{2})\s+-\s", part)
    return [x for x in pieces if re.fullmatch(r"[A-Z]{2}", x)] + ([m.group(1)] if m else [])


def _part_is_us(part: str) -> bool | None:
    """True = US, False = clearly not US, None = can't tell."""
    loc = f" {norm(part)} "
    codes = _codes(part)
    if "US" in codes or re.search(r"\bUSA?\b", part) or any(
            f" {w} " in loc for w in ("united states", "usa", "u s")):
        return True
    if any(f" {norm(w)} " in loc for w in NON_US_WORDS):
        return False
    # "City, Region, CC" (SmartRecruiters, Workday): if the region isn't a US
    # state, the last code is a country, e.g. "Bengaluru, KA, IN" or "Calgary, Alberta, CA".
    pieces = [x.strip() for x in part.split(",")]
    if len(pieces) == 3 and re.fullmatch(r"[A-Z]{2}", pieces[2]):
        region = pieces[1]
        if region not in US_STATES and norm(region) not in US_STATE_NAMES:
            return False
    if any(c not in US_STATES for c in codes):  # a country code like DE, IN, GB, NL
        if not (len(codes) == 1 and codes[0] in ("AI", "ML", "HQ")):
            return False
    if (any(f" {w} " in loc for w in US_WORDS) or any(f" {w} " in loc for w in US_STATE_NAMES)
            or any(c in US_STATES for c in codes) or re.search(r"\b(%s)\b" % "|".join(US_STATES), part)):
        return True
    return None


def is_us(location: str) -> bool:
    """True if the location is in the US, US-remote, or unclear (let the scorer decide).
    A job listed in several places counts if any of them is in the US."""
    if not norm(location):
        return True
    answers = [_part_is_us(p) for p in re.split(r";|\bor\b|\|", location) if norm(p)]
    if any(a is True for a in answers):
        return True
    return not any(a is False for a in answers)


def is_fresh(job: Job, hours: int) -> bool:
    if job.posted_at is None:
        return False
    return job.posted_at >= datetime.now(timezone.utc) - timedelta(hours=hours)


def title_matches(title: str, include: list[str], exclude: list[str]) -> bool:
    return title_problem(title, include, exclude) is None


def title_problem(title: str, include: list[str], exclude: list[str]) -> str | None:
    """Say why a title fails, e.g. "has 'senior'", or None if it passes."""
    t = f" {norm(title)} "
    for x in exclude:
        if f" {norm(x)} " in t:
            return f"has '{x}'"
    if not any(f" {norm(x)} " in t for x in include):
        return "none of the wanted words"
    return None


def company_blocked(job: Job, blocked: list[str]) -> bool:
    """Exact match on the company name or its board name, never a partial
    match, so blocking "notion" can't knock out "Emotion Labs"."""
    names = {norm(job.company).replace(" ", ""), norm(job.board.split(":", 1)[-1]).replace(" ", "")}
    return any(norm(b).replace(" ", "") in names for b in blocked)


def prefilter(job: Job, rnd: dict, cfg: dict) -> str | None:
    """Return a reason to drop the job, or None to keep it."""
    f = cfg["filters"]
    if company_blocked(job, f["blocked_companies"]):
        return "blocked company"
    if job.posted_at is None:
        return "no post date"
    if not is_fresh(job, f["max_age_hours"]):
        return "too old"
    problem = title_problem(job.title, f["title_must_have"], f["title_exclude"])
    if problem:
        return f"title: {problem}"
    if title_problem(job.title, rnd["title_include"], []):
        return "title: not what this round looks for"
    if not is_us(job.location):
        return "not US"
    return None
