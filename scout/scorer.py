"""Ask Claude Haiku to read one JD and judge it against your profile.md.

This is the only place the program uses AI. Everything else is plain code.

Why Haiku: it costs $0.10 per million input tokens and $0.50 per million
output tokens. A job is about 1,500 tokens in, so one call is well under a
tenth of a cent. scout/budget.py keeps a hard limit on total spend.

Why a JSON schema: we need the answer as data we can sort and filter,
not as a paragraph. `output_config.format` makes the API return JSON
that matches the schema, so we never have to parse free text.
"""

import json
from pathlib import Path

import anthropic

from .budget import usage_cost
from .jd_checks import requirements_section
from .models import Job

MODEL = "claude-haiku-5-5"
MAX_JD_CHARS = 4000  # requirements section only
MAX_OUTPUT_TOKENS = 1024

SCHEMA = {
    "type": "object",
    "properties": {
        "role_type": {
            "type": "string",
            "enum": ["engineering", "devrel", "sales_or_presales", "support", "research", "other"],
        },
        "min_years_required": {"type": "integer", "description": "0 if not stated"},
        "citizenship_or_clearance_required": {"type": "boolean"},
        "travel_25_percent_or_more": {"type": "boolean"},
        "us_location_ok": {"type": "boolean"},
        "wrong_graduation_year": {"type": "boolean"},
        "jd_was_readable": {"type": "boolean"},
        "score": {"type": "integer", "description": "1-10 fit for this candidate"},
        "reason": {"type": "string", "description": "one or two plain sentences"},
    },
    "required": [
        "role_type", "min_years_required", "citizenship_or_clearance_required",
        "travel_25_percent_or_more", "us_location_ok", "wrong_graduation_year",
        "jd_was_readable", "score", "reason",
    ],
    "additionalProperties": False,
}

INSTRUCTIONS = """You screen job postings for one candidate. Read the posting and fill in the fields.

Be literal about the hard facts:
- min_years_required: the smallest number of years the posting asks for. "3+ years" is 3. "1-3 years" is 1. If it says new grads are welcome, use 0.
- citizenship_or_clearance_required: true only if the posting requires US citizenship (citizens only) or an active security clearance. ITAR roles open to "citizens or permanent residents" are false. Visa sponsorship questions do not count here.
- role_type: "engineering" if the main job is building software. Forward deployed, solutions and applied AI engineers count as engineering when they write code. "sales_or_presales" if the job is mainly demos, quotas or closing deals.
- wrong_graduation_year: true if the role is only for people graduating in a year that doesn't match the candidate's graduation date in the profile.
- jd_was_readable: false if the text is missing, a login page, or mostly page chrome.

Then score fit from 1 to 10 for this candidate, using the profile below. 8+ means "apply today". Keep the reason short and plain, like a friend texting, and name the candidate's project or experience that matches if one does.

Candidate profile:
{profile}"""


class Scorer:
    def __init__(self, profile_path: Path):
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
        self.system = INSTRUCTIONS.format(profile=profile_path.read_text())
        self.last_cost = 0.0

    def posting(self, job: Job) -> str:
        return (
            f"Company: {job.company}\nTitle: {job.title}\nLocation: {job.location}\n"
            f"Pay: {job.pay or 'not listed'}\n\n"
            # Only the requirements part: less to read, and it's what decides fit.
            f"{requirements_section(job.description, MAX_JD_CHARS) or '(no description)'}"
        )

    def prompt_chars(self, job: Job) -> int:
        """Size of everything we'd send for this job, for the worst-case cost check."""
        return len(self.system) + len(self.posting(job)) + 2000  # + schema and overhead

    def score(self, job: Job) -> dict:
        posting = self.posting(job)
        response = self.client.messages.create(
            model=MODEL,
            max_tokens=MAX_OUTPUT_TOKENS,
            # The system prompt is the same for every job. Marking it for caching
            # makes repeat reads cheaper once the prompt is long enough to qualify.
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": posting}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
        self.last_cost = usage_cost(response.usage)  # paid even if the answer is unusable
        if response.stop_reason == "refusal":
            raise RuntimeError("model declined to score this posting")
        text = next(b.text for b in response.content if b.type == "text")
        return json.loads(text)


def apply_verdict(job: Job, verdict: dict, max_years: int, min_score: int) -> None:
    """Turn the model's facts into keep/drop with plain code.

    The model reports facts; our code makes the rule decisions. That way
    the hard filters are exact and easy to change, and the model can't
    talk itself into keeping a job that needs a clearance.
    """
    job.extra.update(verdict)
    job.score = verdict["score"]
    job.reason = verdict["reason"]
    if verdict["role_type"] != "engineering":
        job.drop_reason = f"role type: {verdict['role_type']}"
    elif verdict["citizenship_or_clearance_required"]:
        job.drop_reason = "citizenship or clearance"
    elif verdict["min_years_required"] > max_years:
        job.drop_reason = f"wants {verdict['min_years_required']}+ years"
    elif verdict["travel_25_percent_or_more"]:
        job.drop_reason = "heavy travel"
    elif not verdict["us_location_ok"]:
        job.drop_reason = "not US"
    elif verdict["wrong_graduation_year"]:
        job.drop_reason = "wrong graduation year"
    elif job.score < min_score:
        job.drop_reason = f"low score ({job.score})"
    job.keep = not job.drop_reason
