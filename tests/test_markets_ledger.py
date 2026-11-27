import unittest
from datetime import timedelta

from delphi_miner.candidate import Candidate
from delphi_miner.ledger import Ledger, similar
from delphi_miner.markets import Market, rank_markets, score_market
from tests.helpers import NOW, markets_json, tmpdir


class MarketsTest(unittest.TestCase):
    def test_rank_filters_cutoff_and_odds(self):
        ms = [Market.from_json(m) for m in markets_json()]
        ranked = rank_markets(ms, NOW)
        addrs = {m.address for _, m in ranked}
        vox = next(m for m in ms if "Vox" in m.question)
        self.assertIn(vox.address, addrs)
        # 1 hour after Vox's cutoff it must drop out
        later = rank_markets(ms, vox.cutoff_at + timedelta(hours=1))
        self.assertNotIn(vox.address, {m.address for _, m in later})

    def test_extreme_odds_zero(self):
        m = Market.from_json(markets_json()[0])
        m.odds_yes = 0.97
        self.assertEqual(score_market(m, NOW), 0.0)

    def test_empty_pot_scores_lower(self):
        m = Market.from_json(markets_json()[0])
        self.assertGreater(score_market(m, NOW, pot_left=m.judgement_pot), score_market(m, NOW, pot_left=0))


def cand(market="0xabc", claim="Destatis CPI Nov 2026 2.9% yoy", direction="yes", key="k1"):
    return Candidate(market, claim, claim + " note", ["https://x.gov"], direction, key)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.l = Ledger(tmpdir())

    def test_hedge_guard_and_counts(self):
        c = cand()
        self.l.append("submit", id="s1", market="0xabc", direction="yes", claim=c.claim, fingerprint=c.fingerprint())
        self.assertEqual(self.l.direction_on("0xABC"), "yes")
        self.assertEqual(self.l.count_on("0xabc"), 1)
        self.assertIsNotNone(self.l.hours_since_last_on("0xabc"))

    def test_dedup(self):
        c = cand()
        self.l.append("submit", id="s1", market="0xabc", direction="yes", claim=c.claim, fingerprint=c.fingerprint())
        self.assertEqual(self.l.duplicate_reason(c), "same fact_key already submitted")
        c2 = cand(claim="Destatis CPI Nov 2026 2.9% yoy flash", key="k2")
        self.assertIn("near-identical", self.l.duplicate_reason(c2))
        c3 = cand(claim="Bundesbank survey shows wage growth 5.1% in Q3 2026", key="k3")
        self.assertIsNone(self.l.duplicate_reason(c3))
        self.assertIsNotNone(self.l.duplicate_reason(c3, remote_notes=[c3.note]))

    def test_dry_runs_do_not_block_live(self):
        c = cand()
        self.l.append("dry_submit", market="0xabc", direction="yes", claim=c.claim, fingerprint=c.fingerprint())
        self.assertIsNone(self.l.duplicate_reason(c))
        self.assertIsNone(self.l.direction_on("0xabc"))

    def test_report_qualification(self):
        for i in range(10):
            mk = f"0xm{i % 3}"
            self.l.append("submit", id=f"s{i}", market=mk, direction="yes", claim=f"c{i}", fingerprint=f"f{i}")
            self.l.append("result", id=f"s{i}", status="judged", verdict="accepted", bounty_amount="1500000", bounty_state="held", settlement_up_to="500000")
        r = self.l.report()
        self.assertTrue(r["qualified"])
        self.assertAlmostEqual(r["judgement_usdc"], 15.0)
        self.assertAlmostEqual(r["settlement_up_to_usdc"], 5.0)
        self.assertEqual(r["pending"], 0)

    def test_similarity(self):
        self.assertGreater(similar("CPI 2.9% Nov 2026", "Nov 2026 CPI 2.9%"), 0.9)
        self.assertLess(similar("CPI 2.9%", "turnout 48%"), 0.2)


if __name__ == "__main__":
    unittest.main()
