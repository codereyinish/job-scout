"""The one data shape every source turns its jobs into."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Job:
    source: str          # "greenhouse", "ashby", "lever", ...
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
    employment: str = ""    # "FullTime", "Intern", "Contract"... when the board says
    first_seen: str = ""    # date the feed first saw this job ID

    # filled in later by the scorer
    score: int = 0
    keep: bool = False
    reason: str = ""
    drop_reason: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def uid(self) -> str:
        """The job's real identity: its system plus the system's own job ID.
        IDs are unique inside each system, so this never mixes up two jobs,
        even when the same company is listed under two board names."""
        return f"{self.board.split(':', 1)[0]}#{self.job_id}"

    @property
    def key(self) -> str:
        """Same company + same title. Used only to group look-alike postings
        (one role posted in five cities) into one row; never to drop a job."""
        return f"{norm(self.company)}|{norm(self.title)}"


def norm(text: str) -> str:
    return " ".join("".join(c.lower() if c.isalnum() else " " for c in text).split())
