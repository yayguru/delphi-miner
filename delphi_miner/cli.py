"""delphi-miner CLI. Dry-run unless DELPHI_LIVE=1 (or --live) AND a key is set."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .agent import Agent
from .api import ApiError, EvidenceClient
from .config import Config
from .http import Transport
from .leads import find_leads
from .markets import fetch_markets, rank_markets


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="delphi-miner")
    ap.add_argument("--root", default=".", help="folder holding .env, state/, queue/")
    ap.add_argument("--live", action="store_true", help="submit for real (needs DELPHI_API_ACCESS_KEY)")
    ap.add_argument("--dry-run", action="store_true", help="force dry run even if DELPHI_LIVE=1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("config", help="show settings (secrets as set/unset)")
    sub.add_parser("markets", help="rank open competition markets")
    c = sub.add_parser("cycle", help="one mining cycle")
    c.add_argument("--max", type=int, default=3, help="max submissions this cycle")
    sub.add_parser("check", help="GET /limits and /terms with the key")
    sub.add_parser("sync", help="refresh verdicts/rewards for all submissions")
    sub.add_parser("report", help="totals from the local ledger")
    lf = sub.add_parser("leads", help="Firecrawl leads for markets without an adapter")
    lf.add_argument("--top", type=int, default=5)
    fb = sub.add_parser("feedback", help="send one feedback entry (needs key + DELPHI_WALLET)")
    fb.add_argument("--area", required=True, choices=["api", "keys", "markets", "judging", "rewards", "docs", "site", "other"])
    fb.add_argument("--title", default="")
    fb.add_argument("--text-file", required=True)
    fb.add_argument("--market", default="")
    fb.add_argument("--submission", default="")
    fb.add_argument("--send", action="store_true", help="actually send; otherwise print")
    a = ap.parse_args(argv)

    cfg = Config.load(Path(a.root).resolve())
    if a.live:
        cfg.live = True
    if a.dry_run:
        cfg.live = False
    t = Transport(min_interval=1.0)

    if a.cmd == "config":
        print(json.dumps(cfg.describe(), indent=2))
    elif a.cmd == "markets":
        ms = fetch_markets(t, cfg.markets_url)
        for s, m in rank_markets(ms, odds_band=cfg.odds_band, min_hours=cfg.min_hours_to_cutoff):
            print(f"{s:.3f}  yes={m.odds_yes:.2f}  cutoff={m.cutoff_at:%m-%d %H:%M}Z  {m.category:22s} {m.question[:90]}")
    elif a.cmd == "cycle":
        Agent(cfg, t).cycle(max_submissions=a.max)
    elif a.cmd == "check":
        api = EvidenceClient(cfg, t)
        try:
            lim = api.limits()
            print(json.dumps({k: lim.get(k) for k in ("submitsPerHour", "submitsLeftThisHour", "submissionsPerMarket", "dailyCapLeft", "standing")}, indent=2))
            terms = api.terms()
            print(json.dumps({"terms_version": terms.get("version"), "terms_url": terms.get("url"), "acceptedAt": terms.get("acceptedAt")}, indent=2))
            if not terms.get("acceptedAt"):
                print("Terms NOT accepted. The owner must read them and accept (one time) - see README 'Accept terms'.")
        except ApiError as e:
            hint = {401: "key wrong/testnet, or wallet has no Delphi account yet (sign in at delphi.fyi once)",
                    404: "no evidence access yet: register on DoraHacks with the Delphi profile wallet, wait 15 min"}.get(e.status, "")
            print(f"ERROR {e.status} {e.code}: {e.message} {hint}")
            return 2
    elif a.cmd == "sync":
        ag = Agent(cfg, t)
        print(f"updated {ag.sync()} results")
        print(json.dumps(ag.ledger.report(), indent=2))
    elif a.cmd == "report":
        print(json.dumps(Agent(cfg, t).ledger.report(), indent=2))
    elif a.cmd == "leads":
        from .adapters import ALL
        ms = fetch_markets(t, cfg.markets_url)
        ranked = rank_markets(ms, odds_band=cfg.odds_band, min_hours=cfg.min_hours_to_cutoff)
        now = datetime.now(timezone.utc)
        todo = [m for _, m in ranked if not any(A(t, now).match(m) for A in ALL)][: a.top]
        if not cfg.firecrawl_key:
            print("FIRECRAWL_API_KEY unset; markets that need manual research:")
            for m in todo:
                print(f"  {m.address} {m.question[:100]}")
            return 0
        for m in todo:
            leads = find_leads(m, t, cfg.firecrawl_key, Path(a.root) / "leads")
            print(f"{m.question[:80]}: {len(leads)} leads -> leads/{m.address}.json")
    elif a.cmd == "feedback":
        text = Path(a.text_file).read_text()
        if not a.send:
            print(f"[draft] area={a.area} title={a.title!r} market={a.market} submission={a.submission}\n{text}")
            return 0
        print(EvidenceClient(cfg, t).send_feedback(a.area, text, a.title, a.market, a.submission))
    return 0


if __name__ == "__main__":
    sys.exit(main())
