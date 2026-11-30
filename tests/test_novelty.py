import io
import json
from datetime import datetime
import unittest
from datetime import timedelta

from delphi_miner.agent import Agent
from delphi_miner.candidate import Candidate
from delphi_miner.http import FakeTransport, json_response
from delphi_miner.markets import Market, rank_markets
from delphi_miner.novelty import (NoveltyPolicy, assess_novelty, crowding, duplicates_last_24h, extra_sources,
                                  is_listed_source, judged_history, score, state_key)
from tests.helpers import NOW, SECRET, base_routes, cfg, markets_json, tmpdir
from tests.test_agent import live_routes

MK = "0x921e39354e4bfc18251ad1b1c80eec1a3940ab82"


def market(pot_left=None, listed_hours_ago=None, sources=None, addr=MK):
    return Market(address=addr, question="Will oven-sh/bun publish bun-v1.4.6?", category="releases_standards",
                  odds_yes=0.5, closes_at=NOW + timedelta(days=10), cutoff_at=NOW + timedelta(days=9), criteria="",
                  data_sources=sources if sources is not None else ["https://github.com/oven-sh/bun/releases"],
                  judgement_pot=20_000_000, status="open", pot_left=pot_left,
                  listed_at=None if listed_hours_ago is None else NOW - timedelta(hours=listed_hours_ago))


def cand(adapter="github-releases", links=None, sk="gh:oven-sh/bun:bun-v1.4.5", changed=None, addr=MK):
    return Candidate(market_address=addr, claim="oven-sh/bun latest bun-v1.4.5 median 22.8d", note="n" * 200,
                     links=links if links is not None else ["https://github.com/oven-sh/bun/releases"],
                     direction="no", fact_key=f"{sk}:20261130", adapter=adapter,
                     meta={"state_key": sk, **({"state_changed_at": changed} if changed else {})})


def submit(sid, adapter="github-releases", sk=None, claim="oven-sh/bun latest bun-v1.4.5 median 22.8d", ts=None, addr=MK):
    r = {"kind": "submit", "id": sid, "market": addr, "adapter": adapter, "claim": claim,
         "ts": (ts or NOW - timedelta(hours=2)).isoformat()}
    if sk:
        r["state_key"] = sk
    return r


def result(sid, verdict="duplicate", ts=None, status="judged"):
    return {"kind": "result", "id": sid, "status": status, "verdict": verdict,
            "ts": (ts or NOW - timedelta(hours=1)).isoformat()}


class NoveltyUnitTest(unittest.TestCase):
    def test_state_key_drops_read_date(self):
        c = Candidate(MK, "x", "n", [], "yes", fact_key="gh:oven-sh/bun:bun-v1.4.5:20261130")
        self.assertEqual(state_key(c), "gh:oven-sh/bun:bun-v1.4.5")
        c.meta["state_key"] = "explicit"
        self.assertEqual(state_key(c), "explicit")

    def test_listed_source_matching_by_url_prefix(self):
        m = market(sources=["https://github.com/nodejs/node/releases", "https://nodejs.org/dist/index.json"])
        self.assertTrue(is_listed_source("https://nodejs.org/dist/index.json", m))
        self.assertTrue(is_listed_source("https://www.github.com/nodejs/node/releases/tag/v26.13.1", m))
        self.assertFalse(is_listed_source("https://github.com/nodejs/node/pull/67664", m))
        c = cand(links=["https://nodejs.org/dist/index.json", "https://github.com/nodejs/node/pull/67664"])
        self.assertEqual(extra_sources(c, m), ["https://github.com/nodejs/node/pull/67664"])

    def test_crowding_from_public_pot(self):
        self.assertEqual(crowding(market(pot_left=None)), 0.0)
        self.assertAlmostEqual(crowding(market(pot_left=15_000_000)), 0.25)
        self.assertEqual(crowding(market(pot_left=0)), 1.0)

    def test_same_state_already_judged_duplicate_is_held(self):
        recs = [submit("a", sk="gh:oven-sh/bun:bun-v1.4.5"), result("a")]
        _, why = assess_novelty(cand(), market(), recs, NOW)
        self.assertIn("already judged duplicate", why)

    def test_legacy_record_without_state_key_matches_on_claim(self):
        recs = [submit("a"), result("a")]   # old ledger line: no state_key, claim mentions the tag
        _, why = assess_novelty(cand(), market(), recs, NOW)
        self.assertIn("already judged", why)

    def test_new_state_is_a_new_fact(self):
        recs = [submit("a", sk="gh:oven-sh/bun:bun-v1.4.5"), result("a", ts=NOW - timedelta(days=2))]
        c = cand(sk="gh:oven-sh/bun:bun-v1.4.6", changed=(NOW - timedelta(hours=3)).isoformat(),
                 links=["https://github.com/oven-sh/bun/releases", "https://github.com/oven-sh/bun/pull/1"])
        c.claim = "oven-sh/bun latest bun-v1.4.6"
        sc, why = assess_novelty(c, market(), recs, NOW)
        self.assertIsNone(why)
        self.assertGreaterEqual(sc, 0.6)

    def test_pending_same_state_is_held(self):
        recs = [submit("a", sk="gh:oven-sh/bun:bun-v1.4.5"), result("a", verdict=None, status="queued")]
        _, why = assess_novelty(cand(), market(), recs, NOW)
        self.assertIn("still being judged", why)

    def test_live_feed_burned_after_duplicate_even_with_new_reading(self):
        recs = [submit("a", adapter="pegelonline", sk="pegel:x", claim="gauge 143cm"), result("a")]
        c = cand(adapter="pegelonline", sk="pegel:y", links=["https://example.org/other"])
        _, why = assess_novelty(c, market(), recs, NOW)
        self.assertIn("live feed already judged duplicate", why)

    def test_live_feed_on_crowded_market_held_up_front(self):
        c = cand(adapter="wikipedia", sk="wiki:x", links=["https://web.archive.org/x"])
        _, why = assess_novelty(c, market(pot_left=14_000_000), [], NOW)
        self.assertIn("live public feed on a crowded market", why)

    def test_listed_source_only_on_crowded_market_held(self):
        _, why = assess_novelty(cand(), market(pot_left=13_700_000), [], NOW)
        self.assertIn("only the market's listed sources", why)
        # the same evidence on an untouched market may go
        sc, why = assess_novelty(cand(), market(pot_left=20_000_000, listed_hours_ago=10), [], NOW)
        self.assertIsNone(why)

    def test_extra_source_passes_crowded_market_without_dup_streak(self):
        c = cand(links=["https://github.com/oven-sh/bun/releases", "https://github.com/oven-sh/bun/pull/9"])
        sc, why = assess_novelty(c, market(pot_left=16_000_000), [], NOW)
        self.assertIsNone(why, sc)

    def test_duplicate_brake_and_stop(self):
        other = "0x" + "11" * 20
        recs = []
        for i in range(3):
            recs += [submit(f"d{i}", adapter="github-releases" if i == 0 else "x", sk=f"x:{i}", addr=other), result(f"d{i}")]
        hist = judged_history(recs)
        self.assertEqual(duplicates_last_24h(hist, NOW), 3)
        self.assertEqual(duplicates_last_24h(hist, NOW, "github-releases"), 1)
        # crowded market, listed + extra source: decent score but below the braked bar
        c = cand(links=["https://github.com/oven-sh/bun/releases", "https://github.com/oven-sh/bun/pull/9"])
        sc, why = assess_novelty(c, market(pot_left=12_000_000), recs, NOW)
        self.assertLess(sc, NoveltyPolicy().brake_min_score)
        self.assertIn("duplicates from github-releases", why)
        # a different evidence class is not braked by those duplicates
        c3 = cand(adapter="nfp", links=c.links)
        _, why_other = assess_novelty(c3, market(pot_left=12_000_000), recs, NOW)
        self.assertIsNone(why_other)
        # untouched, freshly listed market with a fresh state still passes the brake
        c2 = cand(links=c.links, changed=(NOW - timedelta(hours=5)).isoformat())
        _, why2 = assess_novelty(c2, market(pot_left=20_000_000, listed_hours_ago=20), recs, NOW)
        self.assertIsNone(why2)
        for i in range(3, 8):
            recs += [submit(f"d{i}", adapter="x", sk=f"x:{i}", addr=other), result(f"d{i}")]
        _, why3 = assess_novelty(c2, market(pot_left=20_000_000, listed_hours_ago=20), recs, NOW)
        self.assertIn("pausing", why3)

    def test_old_duplicates_fall_out_of_24h_window(self):
        recs = [submit("a", ts=NOW - timedelta(days=3)), result("a", ts=NOW - timedelta(days=3))]
        self.assertEqual(duplicates_last_24h(judged_history(recs), NOW), 0)

    def test_score_prefers_untouched_fresh_markets(self):
        fresh = score(cand(), market(pot_left=20_000_000, listed_hours_ago=5), NOW)
        stale = score(cand(), market(pot_left=12_000_000, listed_hours_ago=300), NOW)
        self.assertGreater(fresh, stale)

    def test_rank_uses_pots_remaining_and_evidence_open(self):
        ms = [Market.from_json(m) for m in markets_json()]
        base = rank_markets(ms, NOW)
        target = base[0][1]
        target.pot_left = 1_000_000
        drained = {m.address: s for s, m in rank_markets(ms, NOW)}
        self.assertLess(drained[target.address], base[0][0])
        target.evidence_open = False
        self.assertNotIn(target.address, {m.address for _, m in rank_markets(ms, NOW)})


class NoveltyAgentTest(unittest.TestCase):
    def test_agent_does_not_resubmit_after_duplicate(self):
        d = tmpdir()
        c = cfg(d, key=SECRET, live=True)
        t = FakeTransport(routes=live_routes())
        Agent(c, t, NOW, out=lambda s: None).cycle(max_submissions=5)
        a = Agent(c, t, NOW, out=lambda s: None)
        # the fake API answers every POST with id "sub-1": give each submission its own id, and age the ledger by
        # two days so the 12 h spacing rule is no longer what holds them; novelty must be
        lines = [json.loads(l) for l in a.ledger.path.read_text().splitlines()]
        n = 0
        for l in lines:
            l["ts"] = (datetime.fromisoformat(l["ts"]) - timedelta(days=2)).isoformat()
            if l["kind"] == "submit":
                n += 1
                l["id"] = f"s{n}"
        a.ledger.path.write_text("".join(json.dumps(l) + "\n" for l in lines))
        sent = [r for r in a.ledger.records() if r["kind"] == "submit"]
        self.assertEqual(len(sent), 3)
        self.assertTrue(all(r.get("state_key") for r in sent))
        for r in sent:   # every one came back duplicate
            a.ledger.append("result", id=r["id"], status="judged", verdict="duplicate", market=r["market"])
        out = io.StringIO()
        t2 = FakeTransport(routes=live_routes())
        Agent(c, t2, NOW + timedelta(days=2), out=lambda s: out.write(s + "\n")).cycle(max_submissions=5)
        self.assertEqual(sum(1 for x in t2.calls if x[0] == "POST"), 0)
        self.assertEqual(out.getvalue().count("novelty: "), 3)   # each burned fact is held by the novelty gate
        self.assertRegex(out.getvalue(), r"already judged duplicate")

    def test_entry_state_pot_refreshes_crowding(self):
        d = tmpdir()
        r = live_routes()
        r[("GET", "https://delphi.fyi/v1/markets/")] = json_response(
            {"canSubmit": True, "remainingOnMarket": 3, "judgementPotRemainingBaseUnits": "9000000"})
        out = io.StringIO()
        t = FakeTransport(routes=r)
        Agent(cfg(d, key=SECRET, live=True), t, NOW, out=lambda s: out.write(s + "\n")).cycle(max_submissions=5)
        posts = sum(1 for x in t.calls if x[0] == "POST")
        self.assertIn("crowded market", out.getvalue())
        # live-feed adapters (gauge, article counter) are held once the pot shows other entrants were paid
        self.assertLess(posts, 3)


if __name__ == "__main__":
    unittest.main()
