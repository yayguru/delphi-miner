"""Novelty gate: only spend a slot on evidence the forecaster does not already have.

What Delphi calls a duplicate (reference/evidence.md, evidence-api.md):
  "The same fact was already accepted on this market" - from ANY entrant, not only us. The judge's reason reads
  "We already have this information." A new angle is not a new fact, and neither is a new calculation on data
  that is already on the market. The forecaster has also read the market's listed sources, so a fresh reading of
  the resolution feed (a live public number everyone can poll) is presumed priced.

The Evidence API cannot list other entrants' evidence. The public signals we do have:
  * markets.json `potsRemaining.judgement` vs `pots.judgement`: every rewarded submission takes up to half of what
    is left, so a drained pot means strong evidence is already on the market (crowding).
  * `listedAt`: freshly listed markets have had the least evidence.
  * our own ledger: which (market, adapter, state) already came back duplicate / judged.
  * GET /submissions?market= (our own account's notes) - checked again right before submitting.

Rules implemented here (pure functions, no network - unit tested offline):
  1. burned: a judged result already exists on this market for the same adapter + same underlying state
     (e.g. same latest release tag, same ballot tally) -> hold. Only a state change (new release, new ballot
     position) is a new fact.
  2. live feeds (a continuous public reading such as a gauge level or an article counter): once one came back
     duplicate on a market, the source is burned there for good; on a crowded market they are held up front.
  3. listed-source-only evidence on a crowded market (pot already drained by >= crowded_at) -> hold.
  4. duplicate brake: an evidence class (adapter) that produced a duplicate in the last 24 h, or 5+ duplicates in total,
     needs a high novelty score; at 8 duplicates in 24 h (refunds stop at 10) -> nothing.
  5. novelty score (0..1) for ranking: untouched pot, fresh listing, a source outside the listed ones, a
     recently changed state.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from .candidate import Candidate
from .markets import Market

LIVE_FEED_ADAPTERS = {"pegelonline", "wikipedia"}
DUP_REFUND_LIMIT = 10      # duplicates refund their slot at most 10x per account per 24 h


@dataclass
class NoveltyPolicy:
    crowded_at: float = 0.15          # share of the judgment pot already paid out
    min_score: float = 0.40
    brake_dups_24h: int = 3           # after this many duplicates in 24 h, demand a higher score
    brake_min_score: float = 0.70
    stop_dups_24h: int = 8            # stay clear of the 10/24 h refund limit
    fresh_listing_hours: float = 72.0
    fresh_state_hours: float = 48.0


def state_key(c: Candidate) -> str:
    """The underlying fact without the read date: same state on another day is the same fact."""
    sk = c.meta.get("state_key")
    if sk:
        return str(sk)
    return re.sub(r":(20\d{6})(?=:|$)", "", c.fact_key)


def _norm(url: str) -> str:
    p = urlparse(url)
    return ((p.hostname or "").lower().removeprefix("www.") + p.path.rstrip("/")).lower()


def is_listed_source(url: str, m: Market) -> bool:
    """True if the link is one of the market's listed data sources (or a page under one of them)."""
    n = _norm(url)
    for s in m.data_sources:
        ls = _norm(s)
        if ls and (n == ls or n.startswith(ls + "/")):
            return True
    return False


def extra_sources(c: Candidate, m: Market) -> list[str]:
    return [l for l in c.links if not is_listed_source(l, m)] + list(c.files)


def crowding(m: Market) -> float:
    """0 = nobody has been paid on this market yet, 1 = judgment pot fully drained."""
    if m.pot_left is None or m.judgement_pot <= 0:
        return 0.0
    return max(0.0, min(1.0, 1 - m.pot_left / m.judgement_pot))


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def judged_history(records: list[dict]) -> list[dict]:
    """Join submit records with their latest result: [{market, adapter, state_key, claim, verdict, ts}]."""
    subs = {r["id"]: r for r in records if r.get("kind") == "submit" and r.get("id")}
    latest: dict[str, dict] = {}
    for r in records:
        if r.get("kind") == "result" and r.get("id") in subs:
            latest[r["id"]] = r
    out = []
    for sid, s in subs.items():
        res = latest.get(sid, {})
        out.append({"id": sid, "market": (s.get("market") or "").lower(), "adapter": s.get("adapter"),
                    "state_key": s.get("state_key"), "claim": s.get("claim") or "", "ts": s.get("ts"),
                    "status": res.get("status"), "verdict": res.get("verdict"), "result_ts": res.get("ts")})
    return out


def _same_state(h: dict, c: Candidate) -> bool:
    sk = state_key(c)
    if h.get("state_key"):
        return h["state_key"] == sk
    # legacy records (before state_key was logged): match on the state's last component inside the claim
    parts = [x.split("=", 1)[0] for x in sk.split(":")[1:]]
    return any(len(x) > 3 and x in h["claim"] for x in parts)


def duplicates_last_24h(hist: list[dict], now: datetime, adapter: str | None = None) -> int:
    n = 0
    for h in hist:
        if adapter is not None and h.get("adapter") != adapter:
            continue
        t = _ts(h.get("result_ts")) or _ts(h.get("ts"))
        if h.get("verdict") == "duplicate" and t and now - t <= timedelta(hours=24):
            n += 1
    return n


def score(c: Candidate, m: Market, now: datetime, p: NoveltyPolicy | None = None) -> float:
    p = p or NoveltyPolicy()
    s = 0.40 * (1 - crowding(m))
    if m.listed_at:
        age = (now - m.listed_at).total_seconds() / 3600
        s += 0.15 if age <= p.fresh_listing_hours else 0.075 if age <= 2 * p.fresh_listing_hours else 0.0
    else:
        s += 0.075
    if extra_sources(c, m):
        s += 0.25
    changed = _ts(c.meta.get("state_changed_at"))
    if changed:
        hrs = (now - changed).total_seconds() / 3600
        s += 0.20 if hrs <= p.fresh_state_hours else 0.0
    elif c.adapter not in LIVE_FEED_ADAPTERS:
        s += 0.05
    return round(min(s, 1.0), 3)


def assess_novelty(c: Candidate, m: Market, records: list[dict], now: datetime,
                   p: NoveltyPolicy | None = None) -> tuple[float, str | None]:
    """Return (novelty score, hold reason or None)."""
    p = p or NoveltyPolicy()
    hist = judged_history(records)
    mk = m.address.lower()
    on_market = [h for h in hist if h["market"] == mk and h["adapter"] == c.adapter]
    for h in on_market:
        if h.get("verdict") == "duplicate" and c.adapter in LIVE_FEED_ADAPTERS:
            return 0.0, "live feed already judged duplicate on this market (a new reading is not a new fact)"
        if h.get("status") == "judged" and _same_state(h, c):
            return 0.0, f"same fact ({state_key(c)}) already judged {h.get('verdict')} on this market"
        if h.get("status") not in ("judged", "rejected", "unmatched") and _same_state(h, c):
            return 0.0, "same fact still being judged on this market"
    crowd = crowding(m)
    if crowd >= p.crowded_at:
        if c.adapter in LIVE_FEED_ADAPTERS:
            return 0.0, f"live public feed on a crowded market ({crowd:.0%} of judgment pot paid): presumed priced"
        if not extra_sources(c, m):
            return 0.0, f"only the market's listed sources and {crowd:.0%} of judgment pot already paid: presumed priced"
    sc = score(c, m, now, p)
    dups = duplicates_last_24h(hist, now)
    if dups >= p.stop_dups_24h:
        return sc, f"{dups} duplicates in 24 h (refund limit {DUP_REFUND_LIMIT}): pausing"
    own = duplicates_last_24h(hist, now, c.adapter)      # brake the evidence class that keeps duplicating
    need = p.brake_min_score if (own >= 1 or dups >= p.brake_dups_24h + 2) else p.min_score
    if sc < need:
        return sc, f"novelty {sc:.2f} < {need:.2f} ({own} duplicates from {c.adapter}, {dups} in total in 24 h)"
    return sc, None
