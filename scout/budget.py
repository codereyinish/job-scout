"""Hard spending limit for the AI step.

Every Haiku call is paid for with your own API key, so the program keeps
its own ledger in data/spend.json (committed after each run) and refuses
to make a call that could push spending over the limits in config.yaml:

  budget:
    per_run_usd: 0.10   # most one daily run may spend
    total_usd: 4.50     # most this repo may ever spend, all runs together

Before each call we work out the WORST case that call could cost (the
whole prompt at full price plus the maximum reply length), and only make
the call if that worst case still fits. After the call we record what it
really cost, from the token counts the API sends back. So the limits are
never crossed, even by one call.

Prices: Claude Haiku 5.5, prompts under 100K tokens, per million tokens.
Check https://platform.claude.com/docs/en/about-claude/pricing if they change.
"""

import json
from datetime import date
from pathlib import Path

INPUT_PER_M = 0.10
OUTPUT_PER_M = 0.50
CACHE_WRITE_PER_M = INPUT_PER_M * 1.25  # first time the system prompt is cached
CACHE_READ_PER_M = INPUT_PER_M * 0.10   # later reads of the cached system prompt


def usage_cost(usage) -> float:
    """What one API call actually cost, from response.usage."""
    return (
        usage.input_tokens * INPUT_PER_M
        + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * CACHE_WRITE_PER_M
        + (getattr(usage, "cache_read_input_tokens", 0) or 0) * CACHE_READ_PER_M
        + usage.output_tokens * OUTPUT_PER_M
    ) / 1e6


def worst_case_cost(prompt_chars: int, max_output_tokens: int) -> float:
    """An upper bound for one call: assume 1 token per 2 characters (real
    text is closer to 4), all billed at the cache-write price, plus the
    longest reply we allow."""
    return (prompt_chars / 2 * CACHE_WRITE_PER_M + max_output_tokens * OUTPUT_PER_M) / 1e6


class Budget:
    def __init__(self, path: Path, per_run_usd: float, total_usd: float):
        self.path = path
        self.per_run = per_run_usd
        self.total_cap = total_usd
        self.ledger = json.loads(path.read_text()) if path.exists() else {
            "all_time_usd": 0.0, "by_month": {}, "runs": []}
        self.run_usd = 0.0
        self.calls = 0

    @property
    def all_time(self) -> float:
        return self.ledger["all_time_usd"] + self.run_usd

    def allows(self, worst_case: float) -> str | None:
        """None if a call costing up to `worst_case` fits both limits, else why not."""
        if self.run_usd + worst_case > self.per_run:
            return f"today's limit (${self.per_run:.2f}) reached"
        if self.all_time + worst_case > self.total_cap:
            return f"total limit (${self.total_cap:.2f}) reached"
        return None

    def record(self, cost: float) -> None:
        self.run_usd += cost
        self.calls += 1

    def save(self) -> None:
        if not self.calls:
            return
        month = date.today().isoformat()[:7]
        led = self.ledger
        led["all_time_usd"] = round(led["all_time_usd"] + self.run_usd, 6)
        led["by_month"][month] = round(led["by_month"].get(month, 0.0) + self.run_usd, 6)
        led["runs"].append({"date": date.today().isoformat(), "calls": self.calls,
                            "usd": round(self.run_usd, 6)})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(led, indent=2) + "\n")
        self.run_usd, self.calls = 0.0, 0

    def summary(self) -> str:
        return (f"AI spend: ${self.run_usd:.4f} this run ({self.calls} calls, limit ${self.per_run:.2f}), "
                f"${self.all_time:.4f} all time (limit ${self.total_cap:.2f})")
