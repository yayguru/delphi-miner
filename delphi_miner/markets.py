"""Competition market list + market selection."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .http import Transport

# Categories our adapters/primary-source approach cover best get a small boost.
CATEGORY_WEIGHT = {
    "official_statistics": 1.0, "releases_standards": 1.0, "niche_communities": 0.9,
    "weather_energy_crops": 0.9, "local_language": 0.95, "votes_government": 0.85,
    "cities_local": 0.85, "controls": 0.8,
}


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _int_or_none(v) -> int | None:
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


@dataclass
class Market:
    address: str
    question: str
    category: str
    odds_yes: float
    closes_at: datetime | None
    cutoff_at: datetime | None
    criteria: str
    data_sources: list[str]
    judgement_pot: int
    status: str
    url: str = ""
    pot_left: int | None = None          # potsRemaining.judgement (public): drained pot = evidence already rewarded
    listed_at: datetime | None = None
    evidence_open: bool = True

    @classmethod
    def from_json(cls, m: dict) -> "Market":
        return cls(
            address=m["address"].lower(), question=m.get("question", ""), category=m.get("category", ""),
            odds_yes=float((m.get("odds") or {}).get("yes", 0.5)), closes_at=parse_ts(m.get("closesAt")),
            cutoff_at=parse_ts(m.get("evidenceCutoffAt")), criteria=m.get("resolutionCriteria", ""),
            data_sources=list(m.get("dataSources") or []), judgement_pot=int((m.get("pots") or {}).get("judgement", 0) or 0),
            status=m.get("status", ""), url=m.get("delphiUrl", ""),
            pot_left=_int_or_none((m.get("potsRemaining") or {}).get("judgement")), listed_at=parse_ts(m.get("listedAt")),
            evidence_open=m.get("evidenceOpen", True) is not False,
        )

    def hours_to_cutoff(self, now: datetime) -> float:
        return (self.cutoff_at - now).total_seconds() / 3600 if self.cutoff_at else 1e9


def fetch_markets(t: Transport, url: str) -> list[Market]:
    data = t.get_json(url)
    items = data.get("markets", data) if isinstance(data, dict) else data
    return [Market.from_json(m) for m in items]


def score_market(m: Market, now: datetime, odds_band=(0.12, 0.88), min_hours=1.0, pot_left: int | None = None) -> float:
    """0..1. Uncertain markets with time left and judgment pot left score highest."""
    if m.status != "open" or not m.evidence_open:
        return 0.0
    h = m.hours_to_cutoff(now)
    if h < min_hours:
        return 0.0
    p = m.odds_yes
    if not (odds_band[0] <= p <= odds_band[1]):
        return 0.0
    uncertainty = 1 - abs(p - 0.5) * 2              # 1 at 50%, 0 at 0/100%
    if pot_left is None:
        pot_left = m.pot_left if m.pot_left is not None else m.judgement_pot
    if m.status != "open" or pot_left <= 0:
        return 0.0
    pot = pot_left / max(m.judgement_pot, 1)
    # Soon-to-cut-off markets matter (evidence is freshest), but not < min_hours.
    urgency = 1.0 if h <= 72 else 0.8 if h <= 168 else 0.6
    return round(0.45 * uncertainty + 0.30 * pot + 0.15 * urgency + 0.10 * CATEGORY_WEIGHT.get(m.category, 0.8), 4)


def rank_markets(markets: list[Market], now: datetime | None = None, **kw) -> list[tuple[float, Market]]:
    now = now or datetime.now(timezone.utc)
    scored = [(score_market(m, now, **kw), m) for m in markets]
    return sorted([x for x in scored if x[0] > 0], key=lambda x: -x[0])
