"""Append-only JSONL ledger of every submission and every result/reward. Also dedup + hedge guard."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .candidate import Candidate

FINAL = {"judged", "rejected", "unmatched"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9.]+", text.lower()) if len(t) > 2 or any(ch.isdigit() for ch in t)}


def similar(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


class Ledger:
    def __init__(self, state_dir: Path):
        self.dir = state_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "ledger.jsonl"

    def append(self, kind: str, **rec) -> dict:
        rec = {"ts": _now(), "kind": kind, **rec}
        with self.path.open("a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]

    def submissions(self, include_dry: bool = False) -> list[dict]:
        kinds = {"submit"} | ({"dry_submit"} if include_dry else set())
        return [r for r in self.records() if r["kind"] in kinds]

    def latest_results(self) -> dict[str, dict]:
        out = {}
        for r in self.records():
            if r["kind"] == "result" and r.get("id"):
                out[r["id"]] = r
        return out

    # --- guards -------------------------------------------------------------
    def seen_fingerprint(self, fp: str) -> bool:
        return any(r.get("fingerprint") == fp for r in self.submissions())

    def direction_on(self, market: str) -> str | None:
        for r in self.submissions():
            if r.get("market", "").lower() == market.lower() and r.get("direction") in ("yes", "no"):
                return r["direction"]
        return None

    def count_on(self, market: str) -> int:
        return sum(1 for r in self.submissions() if r.get("market", "").lower() == market.lower())

    def hours_since_last_on(self, market: str) -> float | None:
        ts = [r["ts"] for r in self.submissions() if r.get("market", "").lower() == market.lower()]
        if not ts:
            return None
        last = datetime.fromisoformat(max(ts))
        return (datetime.now(timezone.utc) - last).total_seconds() / 3600

    def pending_ids(self) -> list[str]:
        res = self.latest_results()
        ids = [r["id"] for r in self.submissions() if r.get("id")]
        return [i for i in ids if res.get(i, {}).get("status") not in FINAL]

    def duplicate_reason(self, c: Candidate, remote_notes: list[str] | None = None, threshold: float = 0.55) -> str | None:
        if self.seen_fingerprint(c.fingerprint()):
            return "same fact_key already submitted"
        for r in self.submissions():
            if r.get("market", "").lower() == c.market_address.lower() and similar(r.get("claim", ""), c.claim) >= threshold:
                return "near-identical claim already submitted on this market"
        for n in remote_notes or []:
            if similar(n, c.note) >= threshold:
                return "near-identical note in account's remote submission list"
        return None

    # --- report -------------------------------------------------------------
    def report(self) -> dict:
        subs = self.submissions()
        res = self.latest_results()
        judged = [res[s["id"]] for s in subs if s.get("id") in res and res[s["id"]].get("status") == "judged"]
        judged_markets = {s["market"] for s in subs if s.get("id") in res and res[s["id"]].get("status") == "judged"}
        jb = sum(int(r.get("bounty_amount") or 0) for r in judged)
        held = sum(int(r.get("bounty_amount") or 0) for r in judged if r.get("bounty_state") == "held")
        paid = sum(int(r.get("bounty_amount") or 0) for r in judged if r.get("bounty_state") == "paid")
        sett = sum(int(r.get("settlement_up_to") or 0) for r in judged)
        verdicts: dict[str, int] = {}
        for r in judged:
            verdicts[r.get("verdict") or "?"] = verdicts.get(r.get("verdict") or "?", 0) + 1
        return {
            "submitted": len(subs),
            "judged": len(judged),
            "judged_markets": len(judged_markets),
            "qualified": len(judged) >= 10 and len(judged_markets) >= 3,
            "judgement_usdc": jb / 1e6,
            "held_usdc": held / 1e6,
            "paid_usdc": paid / 1e6,
            "settlement_up_to_usdc": sett / 1e6,
            "verdicts": verdicts,
            "pending": len(self.pending_ids()),
        }
