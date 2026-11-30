"""One mining cycle: markets -> candidates -> gates -> submit (or dry-run) -> poll results -> report."""
from __future__ import annotations

import mimetypes
from datetime import datetime, timezone
from pathlib import Path

from .adapters import ALL as ADAPTERS
from .api import ApiError, EvidenceClient, Submission
from .candidate import Candidate, load_queue
from .config import Config, redact
from .http import Transport
from .ledger import Ledger
from .markets import Market, fetch_markets, rank_markets
from .novelty import NoveltyPolicy, assess_novelty, crowding, state_key
from .quality import assess


class Agent:
    def __init__(self, cfg: Config, transport: Transport | None = None, now: datetime | None = None, out=print):
        self.cfg = cfg
        self.t = transport or Transport(min_interval=1.0)
        self.now = now or datetime.now(timezone.utc)
        self.api = EvidenceClient(cfg, self.t)
        self.ledger = Ledger(cfg.state_dir)
        self.out = lambda s: out(redact(str(s), cfg))
        self.novelty = NoveltyPolicy()

    @property
    def live(self) -> bool:
        return bool(self.cfg.live and self.cfg.api_key)

    def gather(self, markets: list[Market]) -> list[Candidate]:
        cands: list[Candidate] = []
        for m in markets:
            for A in ADAPTERS:
                a = A(self.t, self.now, self.cfg.state_dir, self.cfg.github_token)
                try:
                    if a.match(m):
                        cands.extend(a.research(m))
                except Exception as e:  # one broken source must not stop the cycle
                    self.out(f"[adapter {a.name}] {m.address[:10]} error: {type(e).__name__}: {e}")
        for path, c in load_queue(self.cfg.queue_dir):
            c.meta.setdefault("queue_file", str(path))
            cands.append(c)
        return cands

    def _files(self, c: Candidate):
        out = []
        for f in c.files:
            p = Path(f)
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            out.append((p.name, p.read_bytes(), ctype))
        return out

    def cycle(self, max_submissions: int = 3) -> dict:
        mode = "LIVE" if self.live else "DRY-RUN"
        self.out(f"== delphi-miner cycle {self.now:%Y-%m-%d %H:%M}Z mode={mode}")
        tier_cap, hourly_left = 3, max_submissions
        if self.live:
            try:
                lim = self.api.limits()
                st = lim.get("standing") or {}
                tier_cap = int(st.get("submissionsPerMarket", 3))
                if st.get("tier") == "blocked" or tier_cap == 0:
                    self.out("account blocked; stopping")
                    return {"stopped": "blocked"}
                if st.get("tier") == "restricted":
                    self.out(f"RESTRICTED tier: {st.get('restrictedReasons')}")
                hourly_left = min(max_submissions, int(lim.get("submitsLeftThisHour", max_submissions) or 0))
                self.ledger.append("limits", data=lim)
            except ApiError as e:
                self.out(f"limits failed: {e.code} {e.message}")
                return {"stopped": e.code}

        markets = fetch_markets(self.t, self.cfg.markets_url)
        ranked = rank_markets(markets, self.now, odds_band=self.cfg.odds_band, min_hours=self.cfg.min_hours_to_cutoff)
        by_addr = {m.address: (s, m) for s, m in ranked}
        self.out(f"markets: {len(markets)} listed, {len(ranked)} eligible")
        cands = self.gather([m for _, m in ranked])
        scored = []
        records = self.ledger.records()
        for c in cands:
            s_m = by_addr.get(c.market_address.lower())
            if not s_m:
                self.out(f"skip {c.market_address[:10]}: market not eligible (closed/cutoff/odds)")
                continue
            q, errs, warns = assess(c, s_m[1])
            nov, _ = assess_novelty(c, s_m[1], records, self.now, self.novelty)
            c.meta["novelty"] = nov
            scored.append((s_m[0] * q * (0.25 + nov), q, errs, warns, c, s_m[1]))
        scored.sort(key=lambda x: -x[0])

        sent = 0
        for prio, q, errs, warns, c, m in scored:
            tag = f"[{c.adapter}] {m.question[:90]}"
            why = self._gate(c, m, q, errs, tier_cap)
            if why:
                self.out(f"HOLD {tag}\n     reason: {why}")
                self.ledger.append("hold", market=m.address, adapter=c.adapter, reason=why, claim=c.claim)
                continue
            if sent >= hourly_left:
                self.out("hourly budget used; stopping submissions this cycle")
                break
            if not self.live:
                self._print(c, m, q, warns, "WOULD SUBMIT")
                self.ledger.append("dry_submit", market=m.address, adapter=c.adapter, claim=c.claim, direction=c.direction,
                                   fingerprint=c.fingerprint(), quality=q, state_key=state_key(c), novelty=c.meta.get("novelty"))
                sent += 1
                continue
            if self._submit_live(c, m, q, warns):
                sent += 1
        if self.live:
            self.sync()
        rep = self.ledger.report()
        self.out(f"report: {rep}")
        return {"mode": mode, "candidates": len(cands), "sent": sent, "report": rep}

    def _gate(self, c: Candidate, m: Market, q: float, errs: list[str], tier_cap: int) -> str | None:
        if errs:
            return "; ".join(errs)
        if q < self.cfg.min_quality:
            return f"quality {q:.2f} < {self.cfg.min_quality}"
        if c.direction not in ("yes", "no"):
            return "no clear direction from the data (not worth a slot)"
        _, why = assess_novelty(c, m, self.ledger.records(), self.now, self.novelty)
        if why:
            return f"novelty: {why}"
        prior = self.ledger.direction_on(m.address)
        if prior and prior != c.direction:
            return f"hedge guard: already submitted {prior} on this market"
        cap = min(self.cfg.max_per_market, tier_cap)
        if self.ledger.count_on(m.address) >= cap:
            return f"local per-market cap {cap} reached"
        h = self.ledger.hours_since_last_on(m.address)
        if h is not None and h < self.cfg.min_hours_between_same_market:
            return f"last submission on this market {h:.1f}h ago (< {self.cfg.min_hours_between_same_market}h)"
        dup = self.ledger.duplicate_reason(c)
        if dup:
            return dup
        return None

    def _print(self, c, m, q, warns, head):
        self.out(f"{head} q={q:.2f} novelty={c.meta.get('novelty', 0):.2f} crowd={crowding(m):.0%} dir={c.direction} items={c.items()} market={m.address} cutoff={m.cutoff_at:%m-%d %H:%M}Z odds_yes={m.odds_yes:.2f}")
        self.out(f"  Q: {m.question}")
        for line in c.note.splitlines():
            self.out(f"  | {line}")
        for l in c.links:
            self.out(f"  link: {l}")
        if warns:
            self.out(f"  warnings: {'; '.join(warns)}")

    def _submit_live(self, c: Candidate, m: Market, q: float, warns) -> bool:
        try:
            es = self.api.entry_state(m.address)
            if not es.get("canSubmit"):
                self.out(f"HOLD {m.question[:80]}: entry-state {es.get('reason')}")
                return False
            if int(es.get("judgementPotRemainingBaseUnits") or 0) == 0:
                self.out(f"HOLD {m.question[:80]}: judgment pot empty")
                return False
            m.pot_left = int(es.get("judgementPotRemainingBaseUnits"))  # fresher than markets.json
            _, why = assess_novelty(c, m, self.ledger.records(), self.now, self.novelty)
            if why:
                self.out(f"HOLD {m.question[:80]}: {why}")
                self.ledger.append("hold", market=m.address, adapter=c.adapter, reason=why, claim=c.claim)
                return False
            remote = [s.get("note") or "" for s in self.api.list_submissions(m.address)]
            dup = self.ledger.duplicate_reason(c, remote)
            if dup:
                self.out(f"HOLD {m.question[:80]}: {dup}")
                return False
            sub = Submission(c.note, c.links, m.address, self._files(c))
            self._print(c, m, q, warns, "SUBMIT")
            status, data = self.api.submit(sub)
            self.ledger.append("submit", id=data.get("id"), http=status, status=data.get("status"), code=data.get("code"),
                               market=m.address, adapter=c.adapter, claim=c.claim, direction=c.direction,
                               fingerprint=c.fingerprint(), quality=q, idempotency_key=sub.idempotency_key(),
                               state_key=state_key(c), novelty=c.meta.get("novelty"), crowding=round(crowding(m), 3),
                               links=c.links, note=c.note)
            self.out(f"  -> HTTP {status} id={data.get('id')} status={data.get('status')} code={data.get('code')}")
            qf = c.meta.get("queue_file")
            if qf and Path(qf).exists():
                Path(qf).rename(Path(qf).with_suffix(".sent"))
            return True
        except ApiError as e:
            self.ledger.append("error", market=m.address, code=e.code, status=e.status, message=e.message, limit=e.limit)
            self.out(f"  !! {e.code} ({e.status}) {e.message} limit={e.limit} retry_after={e.retry_after}")
            return False

    def sync(self) -> int:
        """Re-read every submission of the account and log its latest verdict/bounty state."""
        try:
            items = self.api.list_submissions()
        except ApiError as e:
            self.out(f"sync failed: {e.code}")
            return 0
        prev = self.ledger.latest_results()
        n = 0
        for r in items:
            mk = (r.get("markets") or [{}])[0]
            b = mk.get("bounty") or {}
            key = (r.get("status"), mk.get("verdict"), b.get("amount"), b.get("state"), mk.get("settlementUpTo"))
            p = prev.get(r.get("id"), {})
            if key == (p.get("status"), p.get("verdict"), p.get("bounty_amount"), p.get("bounty_state"), p.get("settlement_up_to")):
                continue
            self.ledger.append("result", id=r.get("id"), status=r.get("status"), verdict=mk.get("verdict"),
                               reason=mk.get("reason"), bounty_amount=b.get("amount"), bounty_state=b.get("state"),
                               zero_pay=mk.get("zeroPayReason"), settlement_up_to=mk.get("settlementUpTo"),
                               market=mk.get("marketAddress"))
            self.out(f"result {r.get('id')}: {r.get('status')} {mk.get('verdict')} bounty={b.get('amount')} {b.get('state')} {mk.get('zeroPayReason') or ''}")
            n += 1
        return n

    def poll(self) -> list[dict]:
        out = []
        for sid in self.ledger.pending_ids():
            try:
                r = self.api.get_submission(sid)
            except ApiError as e:
                self.out(f"poll {sid}: {e.code}")
                continue
            mk = (r.get("markets") or [{}])[0]
            b = mk.get("bounty") or {}
            rec = self.ledger.append("result", id=sid, status=r.get("status"), verdict=mk.get("verdict"),
                                     reason=mk.get("reason"), bounty_amount=b.get("amount"), bounty_state=b.get("state"),
                                     zero_pay=mk.get("zeroPayReason"), settlement_up_to=mk.get("settlementUpTo"),
                                     market=mk.get("marketAddress"))
            self.out(f"result {sid}: {r.get('status')} {mk.get('verdict')} bounty={b.get('amount')} {b.get('state')} {mk.get('zeroPayReason') or ''}")
            out.append(rec)
        return out
