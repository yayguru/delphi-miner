from __future__ import annotations

import re
from datetime import datetime, timezone

from ..candidate import Candidate
from ..http import Transport
from ..markets import Market


class Adapter:
    """A primary-source adapter: matches a market type, reads the official record, does the arithmetic."""
    name = "base"

    def __init__(self, t: Transport, now: datetime | None = None, state_dir=None, github_token: str = ""):
        self.t = t
        self.now = now or datetime.now(timezone.utc)
        self.state_dir = state_dir
        self.github_token = github_token

    def match(self, m: Market) -> bool:
        raise NotImplementedError

    def research(self, m: Market) -> list[Candidate]:
        raise NotImplementedError

    def gh_headers(self) -> dict:
        h = {"Accept": "application/vnd.github+json"}
        if self.github_token:
            h["Authorization"] = f"Bearer {self.github_token}"
        return h


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def parse_number(s: str) -> float:
    return float(s.replace(",", "").replace("\u202f", "").replace(" ", ""))


def criteria_time(m: Market, pattern: str) -> datetime | None:
    mt = re.search(pattern, m.criteria)
    if not mt:
        return None
    return datetime.fromisoformat(mt.group(1).replace("Z", "+00:00"))


def semver(s: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", s)
    return tuple(int(x) for x in nums[:3])
