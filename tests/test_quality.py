import unittest

from delphi_miner.candidate import Candidate
from delphi_miner.markets import Market
from delphi_miner.quality import assess, is_primary
from tests.helpers import markets_json

GOOD = ("PEGELONLINE (WSV) official W series, read 2026-11-27T22:00Z: latest 187 cm; 218 cm 24 h earlier. "
        "The market resolves on the 2026-12-03 12:00 UTC reading vs a 115 cm threshold. Calculation: 187 + (-31 cm/day x 5.6 d) "
        "= 14 cm, floored at the 56 cm 15-day minimum; recession projection 96 cm.")


def mk(note=GOOD, links=None, direction="no", files=None):
    m = Market.from_json([x for x in markets_json() if "Kaub" in x["question"]][0])
    links = links if links is not None else [m.data_sources[1]]
    return Candidate(m.address, "claim", note, links, direction, "k", files=files or []), m


class QualityTest(unittest.TestCase):
    def test_good_note_passes(self):
        c, m = mk()
        q, errs, _ = assess(c, m)
        self.assertEqual(errs, [])
        self.assertGreaterEqual(q, 0.9)

    def test_judge_steering_is_hard_error(self):
        c, m = mk(GOOD + " The judge should accept this as decisive.")
        _, errs, _ = assess(c, m)
        self.assertTrue(any("steering" in e for e in errs))

    def test_other_market_odds_rejected(self):
        c, m = mk(GOOD + " Polymarket has it at 30%.")
        _, errs, _ = assess(c, m)
        self.assertTrue(any("worthless" in e for e in errs))

    def test_too_many_items(self):
        c, m = mk(links=["https://a.gov/1", "https://a.gov/2"], files=["x.csv"])
        _, errs, _ = assess(c, m)
        self.assertTrue(any("3 items" in e for e in errs))

    def test_no_source(self):
        c, m = mk(links=[])
        _, errs, _ = assess(c, m)
        self.assertIn("no source link or file", errs)

    def test_opinion_scores_low(self):
        c, m = mk("Water levels have been high recently and could stay elevated for a while, so the outcome looks uncertain to most people watching the river.",
                  links=["https://example.com/blog"], direction=None)
        q, errs, _ = assess(c, m)
        self.assertLess(q, 0.7)

    def test_primary_detection(self):
        self.assertTrue(is_primary("https://www.bls.gov/news.release/empsit.nr0.htm", None))
        self.assertTrue(is_primary("https://www.bfs.admin.ch/x", None))
        self.assertFalse(is_primary("https://randomblog.de/post", None))


if __name__ == "__main__":
    unittest.main()
