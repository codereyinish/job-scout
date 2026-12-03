"""The one data shape every source turns its jobs into."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Job:
    source: str          # "greenhouse", "ashby", "lever", "simplify"
    company: str
    title: str
    location: str
    url: str
    posted_at: datetime | None
    description: str = ""   # plain text JD, may be empty
    pay: str = ""
    remote: bool = False
    round: int = 0          # which search round found it (1, 2, 3)
    board: str = ""         # "greenhouse:acme", used to fetch the full JD later
    job_id: str = ""        # the board's own id for this job

    # filled in later by the scorer
    score: int = 0
    keep: bool = False
    reason: str = ""
    drop_reason: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        """Dedupe key: same company + same title counts as the same job."""
        return f"{norm(self.company)}|{norm(self.title)}"


def norm(text: str) -> str:
    return " ".join("".join(c.lower() if c.isalnum() else " " for c in text).split())
