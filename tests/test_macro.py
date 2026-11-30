import unittest
from datetime import date, datetime, timedelta, timezone

from delphi_miner.adapters.macro import (BLS_CES, IpcaAdapter, NfpAdapter, lean_vs_market, survey_week_end,
                                         target_month)
from delphi_miner.http import FakeTransport, Response, json_response
from delphi_miner.markets import Market
from delphi_miner.quality import assess

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
# BLS CES total nonfarm levels (thousands), Jan 2025 .. Oct 2026; changes chosen so 5 of the last 12 are >= 90k
CHANGES = [60, 30, 150, -20, 80, 100, 40, 70, -140, 41, -17, 160, -156, 214, 148, 63, 31, -10, 186, 60, 165]


def bls_payload():
    lvl, rows, d = 158000.0, [], date(2025, 1, 1)
    rows.append((d, lvl))
    for c in CHANGES:
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        lvl += c
        rows.append((d, lvl))
    data = [{"year": str(x.year), "period": f"M{x.month:02d}", "value": f"{v:.0f}"} for x, v in reversed(rows)]
    return {"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"seriesID": "CES0000000001", "data": data}]}}


def claims_csv(sid="ICSA"):
    lines, d = [f"observation_date,{sid}"], date(2024, 12, 7)
    while d <= date(2026, 11, 21):
        v = 200000 + (7000 if d == date(2026, 11, 14) else 0) if sid == "ICSA" else 1700000
        lines.append(f"{d:%Y-%m-%d},{v}")
        d += timedelta(days=7)
    return Response(200, {"content-type": "text/csv"}, ("\n".join(lines) + "\n").encode())


def nfp_market():
    return Market(address="0x6d14f2291c886a3469e988a7f80d307802a40c0a",
                  question="Will the BLS Employment Situation for Nov 2026 (Dec 4) report a first-print NFP change of +90,000 or more?",
                  category="controls", odds_yes=0.58, closes_at=NOW + timedelta(days=4), cutoff_at=NOW + timedelta(days=3),
                  criteria="first-print total nonfarm payroll (NFP) change of +90,000 or greater",
                  data_sources=["https://www.bls.gov/news.release/empsit.nr0.htm"], judgement_pot=20_000_000, status="open",
                  pot_left=20_000_000)


def ipca_market():
    return Market(address="0x829818f0" + "0" * 32,
                  question="Will IBGE report Brazil's Nov 2026 IPCA monthly change at ≥0.35% (2 decimals) in its Dec 11, 2026 release?",
                  category="official_statistics", odds_yes=0.36, closes_at=NOW + timedelta(days=11), cutoff_at=NOW + timedelta(days=10),
                  criteria="monthly change (variação mensal) of 0.35% or higher", judgement_pot=20_000_000, status="open",
                  data_sources=["https://www.ibge.gov.br/en/statistics/economic/prices-and-costs/17129-extended-national-consumer-price-index.html"])


def sidra(values, var):
    rows = [{"V": "Valor", "D3C": "Mês (Código)"}]
    for (y, m), v in values:
        rows.append({"V": f"{v:.2f}", "D3C": f"{y}{m:02d}", "D2C": str(var)})
    return json_response(rows)


def months_back(n, end=(2026, 11)):
    y, m, out = end[0], end[1], []
    for _ in range(n):
        out.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return list(reversed(out))


class MacroHelpersTest(unittest.TestCase):
    def test_survey_week_is_saturday_ending_week_with_12th(self):
        self.assertEqual(survey_week_end(2026, 11), date(2026, 11, 14))
        self.assertEqual(survey_week_end(2026, 10), date(2026, 10, 17))
        self.assertEqual(survey_week_end(2026, 9), date(2026, 9, 12))   # the 12th is a Saturday

    def test_target_month_and_lean(self):
        self.assertEqual(target_month("Will X for Nov 2026 (Dec 4) ..."), (2026, 11))
        self.assertEqual(lean_vs_market(0.32, 0.58), "no")
        self.assertEqual(lean_vs_market(0.80, 0.58), "yes")
        self.assertIsNone(lean_vs_market(0.62, 0.58))


class NfpAdapterTest(unittest.TestCase):
    def routes(self, adp=False):
        r = {("GET", BLS_CES): json_response(bls_payload()),
             ("GET", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=ICSA"): claims_csv("ICSA"),
             ("GET", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CCSA"): claims_csv("CCSA")}
        lines = ["observation_date,ADPMNUSNERSA"]
        lvl = 130_000_000
        for i, (y, m) in enumerate(months_back(23 if adp else 22, (2026, 11) if adp else (2026, 10))):
            lvl += 60_000 + (i % 3) * 20_000
            lines.append(f"{y}-{m:02d}-01,{lvl}")
        r[("GET", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=ADPMNUSNERSA")] = Response(200, {}, "\n".join(lines).encode())
        return r

    def test_claims_candidate_numbers_and_direction(self):
        cs = NfpAdapter(FakeTransport(routes=self.routes()), NOW).research(nfp_market())
        self.assertEqual(len(cs), 1)                 # no ADP for November yet
        c = cs[0]
        self.assertIn("207,000 in the week ending 2026-11-14", c.note)
        self.assertIn("vs 200,000 in the October reference week ending 2026-10-17 (+7,000)", c.note)
        self.assertIn("Oct 2026 +165k", c.note)
        self.assertIn("5 of 12 were at or above +90k", c.note)
        self.assertEqual(c.direction, "no")          # base rate well under the 58% market price
        self.assertEqual(c.items(), 3)
        self.assertTrue(c.meta["state_key"].startswith("nfp:claims:2026-11-14"))
        q, errs, _ = assess(c, nfp_market())
        self.assertEqual(errs, [])
        self.assertGreaterEqual(q, 0.85)

    def test_adp_candidate_appears_once_published(self):
        cs = NfpAdapter(FakeTransport(routes=self.routes(adp=True)), NOW).research(nfp_market())
        self.assertEqual(len(cs), 2)
        adp = [c for c in cs if c.meta["state_key"].startswith("nfp:adp")][0]
        self.assertIn("ADP National Employment Report", adp.note)
        self.assertEqual(adp.items(), 3)

    def test_skips_when_prior_month_missing(self):
        r = self.routes()
        p = bls_payload()
        p["Results"]["series"][0]["data"] = p["Results"]["series"][0]["data"][1:]   # drop October
        r[("GET", BLS_CES)] = json_response(p)
        self.assertEqual(NfpAdapter(FakeTransport(routes=r), NOW).research(nfp_market()), [])


class IpcaAdapterTest(unittest.TestCase):
    def routes(self, with_nov_ipca=False):
        ms = months_back(26)
        i15 = [(k, 0.30) for k in ms[:-1]] + [(ms[-1], 0.22)]
        gaps = [0.18, -0.23, 0.05, 0.13, 0.44] + [-0.05] * 20
        ipca = [(k, round(0.30 + g, 2)) for k, g in zip(ms[:-1], gaps)]
        if with_nov_ipca:
            ipca.append((ms[-1], 0.30))
        return {("GET", "https://apisidra.ibge.gov.br/values/t/7062/"): sidra(i15, 355),
                ("GET", "https://apisidra.ibge.gov.br/values/t/7060/"): sidra(ipca, 63)}

    def test_gap_base_rate(self):
        cs = IpcaAdapter(FakeTransport(routes=self.routes()), NOW).research(ipca_market())
        self.assertEqual(len(cs), 1)
        c = cs[0]
        self.assertIn("November 2026 = +0.22%", c.note)
        self.assertIn("at least +0.13 pp above", c.note)
        self.assertIn("3 of 25 months (12%)", c.note)
        self.assertEqual(c.direction, "no")
        self.assertEqual(assess(c, ipca_market())[1], [])

    def test_no_candidate_after_ipca_is_out(self):
        self.assertEqual(IpcaAdapter(FakeTransport(routes=self.routes(True)), NOW).research(ipca_market()), [])


if __name__ == "__main__":
    unittest.main()
