"""What Wingman's Claude calls cost: prices, a running total for the session, and a log of every call.

Each Claude reply reports the tokens it used. Wingman turns that into dollars, writes a line to
session.log ("cost" lines), and appends the numbers to usage.csv (numbers only: no text, no
screenshots) so costs can be compared across days. To see the totals:

    uv run python costs.py

Prices are Anthropic's list prices in US dollars per million tokens, as of November 2026
(https://platform.claude.com/docs/en/about-claude/pricing). A model missing from PRICES is logged
with its tokens but no dollar figure.
"""

from __future__ import annotations

import csv
import datetime as dt
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

USAGE_CSV = Path(__file__).with_name("usage.csv")

PRICES = {  # model: (input, output, 5-minute cache write, cache read), $ per million tokens
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),  # prompts up to 100K tokens, which is all of Wingman's
    # Models a declined request can be retried on (server-side fallback)
    "claude-opus-5": (5.00, 25.00, 6.25, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 6.25, 0.50),
    "claude-sonnet-5": (2.00, 10.00, 2.50, 0.20),
}
SEARCH_PRICE = 0.01  # $10 per 1,000 web searches
FIELDS = ["time", "kind", "model", "input", "cache_read", "cache_write", "output", "searches", "dollars"]


@dataclass
class Usage:
    input: int = 0        # uncached input tokens, including the screenshot
    cache_read: int = 0   # input served from the prompt cache (cheap)
    cache_write: int = 0  # input written to the prompt cache (a little dearer than plain input)
    output: int = 0       # what it wrote, thinking included
    searches: int = 0     # web searches

    def add(self, u) -> None:
        """Add an API response's `usage` object (a turn can take several requests)."""
        self.input += getattr(u, "input_tokens", 0) or 0
        self.cache_read += getattr(u, "cache_read_input_tokens", 0) or 0
        self.cache_write += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.output += getattr(u, "output_tokens", 0) or 0
        stu = getattr(u, "server_tool_use", None)
        self.searches += (getattr(stu, "web_search_requests", 0) or 0) if stu else 0


def _rates(model: str):
    # Longest name first, so "claude-opus-5-5" isn't priced as "claude-opus-5".
    return next((PRICES[k] for k in sorted(PRICES, key=len, reverse=True) if model.startswith(k)), None)


def price(model: str, u: Usage) -> float | None:
    r = _rates(model)
    if r is None:
        return None
    return (u.input * r[0] + u.output * r[1] + u.cache_write * r[2] + u.cache_read * r[3]) / 1e6 + u.searches * SEARCH_PRICE


def short(model: str) -> str:
    return model.removeprefix("claude-")


class Ledger:
    """Running totals for one session. Thread-safe: notes are written on a background thread."""

    def __init__(self, csv_path: Path | None = USAGE_CSV) -> None:
        self.csv_path = csv_path
        self.lock = threading.Lock()
        self.total = 0.0
        self.calls = 0
        self.by_kind: dict[str, list] = defaultdict(lambda: [0, 0.0])  # kind: [calls, dollars]

    def record(self, kind: str, model: str, u: Usage) -> str:
        """Add one call; return a line for the log."""
        dollars = price(model, u)
        with self.lock:
            self.calls += 1
            self.total += dollars or 0.0
            self.by_kind[kind][0] += 1
            self.by_kind[kind][1] += dollars or 0.0
            total, calls = self.total, self.calls
            if self.csv_path:
                try:
                    new = not self.csv_path.exists()
                    with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
                        w = csv.writer(f)
                        if new:
                            w.writerow(FIELDS)
                        w.writerow([dt.datetime.now().isoformat(timespec="seconds"), kind, model, u.input,
                                    u.cache_read, u.cache_write, u.output, u.searches,
                                    "" if dollars is None else f"{dollars:.6f}"])
                except OSError:
                    pass  # a locked or read-only file must never break a conversation
        cost = "price unknown" if dollars is None else f"${dollars:.4f}"
        extras = "".join([
            f" + {u.cache_read:,} cached" if u.cache_read else "",
            f" + {u.cache_write:,} cache write" if u.cache_write else "",
        ])
        search = f", {u.searches} search{'es' if u.searches != 1 else ''}" if u.searches else ""
        return (f"{kind:<5} {short(model)}: in {u.input:,}{extras}, out {u.output:,}{search} = {cost}"
                f" | session ${total:.3f} over {calls} call{'s' if calls != 1 else ''}")

    def summary(self) -> str:
        with self.lock:
            if not self.calls:
                return "no Claude calls this session"
            parts = ", ".join(f"{k} ${v[1]:.3f} ({v[0]})" for k, v in sorted(self.by_kind.items()))
            return f"session total ${self.total:.3f}: {parts}"


def report(path: Path = USAGE_CSV) -> None:
    """Print spending per day and per kind of call from usage.csv."""
    if not path.exists():
        print(f"No {path.name} yet. It fills in as Wingman uses Claude.")
        return
    days: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0]))
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            d = days[row["time"][:10]][f"{row['kind']} ({short(row['model'])})"]
            d[0] += 1
            d[1] += float(row["dollars"] or 0)
            d[2] += int(row["input"]) + int(row["cache_read"]) + int(row["cache_write"])
    for day in sorted(days):
        rows = days[day]
        print(f"\n{day}   total ${sum(v[1] for v in rows.values()):.3f}")
        for k, (n, dollars, tokens_in) in sorted(rows.items(), key=lambda kv: -kv[1][1]):
            print(f"  {k:<28} {n:>5} calls  ${dollars:>8.3f}  avg ${dollars / n:.4f}/call, {tokens_in // n:,} tokens in")


if __name__ == "__main__":
    report()
