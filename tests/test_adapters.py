import unittest

from delphi_miner.adapters import (GithubReleaseAdapter, GoReleaseAdapter, IetfAdapter, NodeAdapter, PegelAdapter, WikiAdapter)
from delphi_miner.adapters.releases import hazard
from delphi_miner.http import FakeTransport
from delphi_miner.markets import Market
from delphi_miner.quality import assess
from tests.helpers import NOW, base_routes, markets_json, tmpdir


def market(word):
    return Market.from_json(next(m for m in markets_json() if word in m["question"]))


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.t = FakeTransport(routes=base_routes())

    def run_one(self, A, word):
        m = market(word)
        a = A(self.t, NOW, tmpdir())
        self.assertTrue(a.match(m))
        cs = a.research(m)
        self.assertEqual(len(cs), 1)
        q, errs, _ = assess(cs[0], m)
        self.assertEqual(errs, [], cs[0].note)
        return cs[0], q

    def test_pegel_recession_points_no(self):
        c, q = self.run_one(PegelAdapter, "Kaub")
        self.assertEqual(c.direction, "no")
        self.assertGreaterEqual(q, 0.9)
        self.assertLess(c.meta["decay"], 115)
        self.assertGreaterEqual(c.meta["lin"], 56)  # floored at the 15-day minimum

    def test_wiki_rate_calc(self):
        c, q = self.run_one(WikiAdapter, "Wikipedia")
        self.assertEqual(c.meta["count"], 7270185)
        self.assertTrue(440 < c.meta["rate"] < 490)
        self.assertEqual(c.direction, "yes")
        self.assertIn("web.archive.org", c.links[1])

    def test_node_release_pr_is_yes(self):
        c, _ = self.run_one(NodeAdapter, "Node.js")
        self.assertEqual(c.direction, "yes")
        self.assertIn("https://github.com/nodejs/node/pull/67664", c.links)

    def test_github_release_cadence(self):
        c, _ = self.run_one(GithubReleaseAdapter, "oven-sh/bun")
        self.assertIn("335 commits ahead", c.note)

    def test_go_release_history(self):
        c, _ = self.run_one(GoReleaseAdapter, "Go 1.27")
        self.assertIn("go1.27.4", c.note)
        self.assertIn("18 open", c.note)

    def test_ietf_tally(self):
        c, _ = self.run_one(IetfAdapter, "IETF")
        self.assertIsNone(c.direction)
        self.assertEqual(c.meta["telechat"], "2026-12-03")

    def test_non_matching(self):
        self.assertFalse(PegelAdapter(self.t, NOW).match(market("Vox")))

    def test_hazard(self):
        p, k, n = hazard([10, 20, 30, 40], 15, 10)
        self.assertEqual((k, n), (1, 3))
        self.assertAlmostEqual(p, 1 / 3)


if __name__ == "__main__":
    unittest.main()
