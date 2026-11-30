"""Macro-release markets, evidence from sources OUTSIDE the market's listed feeds.

nfp   BLS Employment Situation NFP threshold. Inputs: DOL weekly jobless claims in the CES survey reference weeks
      (ICSA/CCSA via FRED), the BLS payroll series (CES0000000001, BLS Public Data API), and - once published (Wed before the jobs report) - the ADP
      National Employment Report (ADPMNUSNERSA). Read from FRED's CSV endpoint, which republishes the agencies'
      series unchanged and is fetchable with a basic GET. Working: conditional base rates from the same series.
ipca  IBGE IPCA monthly-change threshold. Input: the IPCA-15 of the same month (IBGE SIDRA table 7062), a separate
      IBGE release two weeks before the IPCA. Working: historical IPCA - IPCA-15 gap distribution (SIDRA 7060/7062).

Direction is set only when the computed base rate is clearly away from the market price (>= 10 points); otherwise
the candidate is held. All numbers in the note come from the linked records."""
from __future__ import annotations

import csv
import io
import re
import statistics
from datetime import date, datetime, timedelta, timezone

from ..candidate import Candidate
from .base import Adapter, iso

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={cosd}"
BLS_CES = "https://api.bls.gov/publicAPI/v2/timeseries/data/CES0000000001"
SIDRA = "https://apisidra.ibge.gov.br/values/t/{t}/n1/all/v/{v}/p/{p}/c315/7169"
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MIN_EDGE = 0.10


def lean_vs_market(p: float | None, odds_yes: float, edge: float = MIN_EDGE) -> str | None:
    if p is None:
        return None
    if p >= odds_yes + edge:
        return "yes"
    if p <= odds_yes - edge:
        return "no"
    return None


def target_month(question: str) -> tuple[int, int] | None:
    m = re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (20\d\d)\b", question)
    if not m:
        return None
    return int(m.group(2)), MONTHS[m.group(1).lower()[:3]]


def prev_month(y: int, m: int) -> tuple[int, int]:
    return (y, m - 1) if m > 1 else (y - 1, 12)


def survey_week_end(y: int, m: int) -> date:
    """CES reference period = pay period including the 12th; DOL claims weeks end on Saturday."""
    d = date(y, m, 12)
    return d + timedelta(days=(5 - d.weekday()) % 7)


class FredMixin:
    def fred(self, sid: str, cosd: str) -> list[tuple[date, float]]:
        r = self.t.get(FRED.format(sid=sid, cosd=cosd))
        if r.status >= 400:
            raise RuntimeError(f"FRED {sid} HTTP {r.status}")
        out = []
        for row in list(csv.reader(io.StringIO(r.text)))[1:]:
            if len(row) >= 2 and row[1] not in ("", "."):
                out.append((date.fromisoformat(row[0]), float(row[1])))
        return out


def bls_series(t, url: str = BLS_CES) -> list[tuple[date, float]]:
    """BLS Public Data API (no key: last ~3 years). Returns [(month, level in thousands)] oldest first."""
    d = t.get_json(url)
    if d.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError(f"BLS API: {d.get('status')} {d.get('message')}")
    out = []
    for x in d["Results"]["series"][0]["data"]:
        if x.get("period", "").startswith("M") and x["period"] != "M13" and x.get("value") not in (None, "", "-"):
            out.append((date(int(x["year"]), int(x["period"][1:]), 1), float(x["value"])))
    return sorted(out)


def monthly_changes(series: list[tuple[date, float]], scale: float = 1.0) -> dict[tuple[int, int], float]:
    return {(b[0].year, b[0].month): (b[1] - a[1]) * scale for a, b in zip(series, series[1:])}


def _covid(y: int, m: int) -> bool:
    return (2020, 3) <= (y, m) <= (2021, 12)


class NfpAdapter(FredMixin, Adapter):
    name = "nfp"

    def match(self, m):
        q = m.question.lower()
        return "employment situation" in q and ("nfp" in q or "nonfarm" in q)

    def _threshold(self, m) -> float | None:
        t = re.search(r"\+?([\d,]+)(?:,000| thousand)? or more", m.question)
        t = t or re.search(r"\+([\d,]+)", m.question)
        if not t:
            return None
        v = float(t.group(1).replace(",", ""))
        return v / 1000 if v >= 1000 else v          # in thousands

    def research(self, m):
        ym, thr = target_month(m.question), self._threshold(m)
        if not ym or thr is None:
            return []
        y, mo = ym
        pay = bls_series(self.t)
        ch = monthly_changes(pay)                                    # thousands
        last12 = [k for k in sorted(ch) if k < (y, mo)][-12:]
        if len(last12) < 12 or last12[-1] != prev_month(y, mo):
            return []                                                # need the prior month's print
        vals = [ch[k] for k in last12]
        hits12 = sum(1 for v in vals if v >= thr)
        out = []
        out += self._claims(m, y, mo, thr, ch, vals, hits12, last12)
        out += self._adp(m, y, mo, thr, ch)
        return out

    def _claims(self, m, y, mo, thr, ch, vals, hits12, last12):
        ic = dict(self.fred("ICSA", "2023-12-01"))
        cc = dict(self.fred("CCSA", "2023-12-01"))
        a, b = survey_week_end(y, mo), survey_week_end(*prev_month(y, mo))
        if a not in ic or b not in ic:
            return []
        d_ic = ic[a] - ic[b]
        cond, allm = [], []
        for (yy, mm), v in ch.items():
            if (yy, mm) >= (y, mo):
                continue
            sa, sb = survey_week_end(yy, mm), survey_week_end(*prev_month(yy, mm))
            if sa in ic and sb in ic:
                allm.append(v)
                if abs((ic[sa] - ic[sb]) - d_ic) <= 10000:
                    cond.append(v)
        if len(cond) < 8:
            return []
        k = sum(1 for v in cond if v >= thr)
        p = k / len(cond)
        kall = sum(1 for v in allm if v >= thr)
        direction = lean_vs_market(p, m.odds_yes)
        months = ", ".join(f"{date(yy, mm, 1):%b %Y} {v:+.0f}k" for (yy, mm), v in zip(last12, vals))
        cc_line = ""
        if a in cc and b in cc:
            cc_line = f" Continuing claims in the same weeks: {cc[a]:,.0f} vs {cc[b]:,.0f} ({cc[a] - cc[b]:+,.0f})."
        note = (
            f"US DOL initial jobless claims (series ICSA, seasonally adjusted, via FRED, read {iso(self.now)}): {ic[a]:,.0f} in the week ending "
            f"{a:%Y-%m-%d}, which contains the 12th and so is the payroll survey reference week for {date(y, mo, 1):%B %Y}, vs {ic[b]:,.0f} in the "
            f"{date(*prev_month(y, mo), 1):%B} reference week ending {b:%Y-%m-%d} ({d_ic:+,.0f}).{cc_line}\n"
            f"The market resolves Yes if the first-print {date(y, mo, 1):%B %Y} NFP change in the BLS Employment Situation is at least +{thr:,.0f},000.\n"
            f"Calculation on the BLS payroll series (CES0000000001, total nonfarm SA, BLS Public Data API, current vintage): monthly changes for the last 12 months were {months}; "
            f"{hits12} of 12 were at or above +{thr:,.0f}k (mean {statistics.mean(vals):+.1f}k, median {statistics.median(vals):+.1f}k). "
            f"Since {date(*min(ch), 1):%b %Y}, in the {len(cond)} months whose reference-week claims change was within 10,000 of this month's ({d_ic:+,.0f}), "
            f"payrolls rose by +{thr:,.0f}k or more {k} times ({p * 100:.0f}%); across all {len(allm)} months it was {kall} ({kall / len(allm) * 100:.0f}%). "
            f"Caveat: current-vintage changes, not first prints."
        )
        links = [FRED.format(sid="ICSA,CCSA", cosd=f"{b - timedelta(days=35):%Y-%m-%d}"), BLS_CES]
        return [Candidate(
            market_address=m.address,
            claim=f"nfp {y}-{mo:02d} survey-week claims {ic[a]:.0f} vs {ic[b]:.0f}; cond base rate {k}/{len(cond)} >= {thr:.0f}k",
            note=note, links=links, direction=direction,
            fact_key=f"nfp:claims:{a:%Y%m%d}:{ic[a]:.0f}", adapter=self.name, observed_at=iso(self.now),
            primary_domains=["fred.stlouisfed.org", "api.bls.gov"],
            meta={"state_key": f"nfp:claims:{a:%Y-%m-%d}:{ic[a]:.0f}", "p": p,
                  "state_changed_at": f"{a + timedelta(days=5):%Y-%m-%d}T13:30:00Z"},
        )]

    def _adp(self, m, y, mo, thr, ch):
        adp = self.fred("ADPMNUSNERSA", "2023-12-01")
        ach = monthly_changes(adp, 1 / 1000)                         # persons -> thousands
        if (y, mo) not in ach:
            return []                                                # ADP for the target month not out yet
        a_now = ach[(y, mo)]
        pairs = [(ach[k], ch[k]) for k in ach if k in ch and k < (y, mo)]
        near = [b for a, b in pairs if abs(a - a_now) <= 50]
        if len(near) < 6:
            return []
        k = sum(1 for b in near if b >= thr)
        p = k / len(near)
        diffs = [b - a for a, b in pairs]
        note = (
            f"ADP National Employment Report (private employment, series ADPMNUSNERSA via FRED, read {iso(self.now)}): {date(y, mo, 1):%B %Y} change "
            f"{a_now:+.0f}k (level {adp[-1][1]:,.0f}). The market resolves Yes if the first-print BLS NFP change for {date(y, mo, 1):%B %Y} is at least "
            f"+{thr:,.0f}k.\n"
            f"Calculation from the same ADP series and the BLS payroll series (CES0000000001, current vintage): since {date(*min(k for k in ch), 1):%b %Y}, in the {len(near)} months "
            f"where ADP's change was within 50k of {a_now:+.0f}k, BLS payrolls rose by +{thr:,.0f}k or more {k} times ({p * 100:.0f}%). "
            f"BLS minus ADP over {len(pairs)} months: median {statistics.median(diffs):+.0f}k, range {min(diffs):+.0f}k to {max(diffs):+.0f}k."
        )
        return [Candidate(
            market_address=m.address, claim=f"nfp {y}-{mo:02d} ADP {a_now:+.0f}k; cond base rate {k}/{len(near)} >= {thr:.0f}k",
            note=note, links=[FRED.format(sid="ADPMNUSNERSA", cosd=f"{date(y, mo, 1) - timedelta(days=200):%Y-%m-01}"), BLS_CES], direction=lean_vs_market(p, m.odds_yes),
            fact_key=f"nfp:adp:{y}{mo:02d}:{a_now:.0f}", adapter=self.name, observed_at=iso(self.now),
            primary_domains=["fred.stlouisfed.org", "api.bls.gov"],
            meta={"state_key": f"nfp:adp:{y}-{mo:02d}:{a_now:.0f}", "p": p, "state_changed_at": self.now.isoformat()},
        )]


class IpcaAdapter(Adapter):
    name = "ipca15"

    def match(self, m):
        return "ipca" in m.question.lower() and "ibge" in m.question.lower()

    def _sidra(self, t: int, v: int, p: str) -> dict[tuple[int, int], float]:
        rows = self.t.get_json(SIDRA.format(t=t, v=v, p=p))
        out = {}
        for r in rows[1:]:
            try:
                out[(int(r["D3C"][:4]), int(r["D3C"][4:]))] = float(r["V"])
            except (KeyError, ValueError):
                continue
        return out

    def research(self, m):
        ym = target_month(m.question)
        t = re.search(r"[≥>]=?\s*(-?\d+\.\d+)%", m.question)
        if not ym or not t:
            return []
        thr = float(t.group(1))
        y, mo = ym
        i15 = self._sidra(7062, 355, "last%2026")
        ipca = self._sidra(7060, 63, "last%2026")
        if (y, mo) not in i15 or (y, mo) in ipca:
            return []                                    # need the IPCA-15 of the month, before the IPCA itself
        x = i15[(y, mo)]
        need = round(thr - x, 2)
        gaps = sorted(((k, round(ipca[k] - i15[k], 2)) for k in ipca if k in i15 and k < (y, mo)))[-25:]
        if len(gaps) < 12:
            return []
        g = [v for _, v in gaps]
        hits = [(k, v) for k, v in gaps if v >= need - 1e-9]
        p = len(hits) / len(gaps)
        hl = ", ".join(f"{date(k[0], k[1], 1):%b %Y} {v:+.2f}" for k, v in hits) or "none"
        note = (
            f"IBGE IPCA-15 (SIDRA table 7062, monthly change), read {iso(self.now)}: {date(y, mo, 1):%B %Y} = {x:+.2f}%. The IPCA-15 is IBGE's "
            f"mid-month index (prices collected roughly from the middle of the previous month to the middle of the reference month), released before the full IPCA.\n"
            f"The market resolves Yes if the full IPCA monthly change for {date(y, mo, 1):%B %Y} is {thr:.2f}% or higher, i.e. at least {need:+.2f} pp above this IPCA-15.\n"
            f"Calculation from IBGE SIDRA tables 7060 (IPCA) and 7062 (IPCA-15), same month, last {len(gaps)} months "
            f"({date(*gaps[0][0], 1):%b %Y}-{date(*gaps[-1][0], 1):%b %Y}): IPCA minus IPCA-15 had median {statistics.median(g):+.2f} pp, range "
            f"{min(g):+.2f} to {max(g):+.2f} pp; a gap of {need:+.2f} pp or more occurred in {len(hits)} of {len(gaps)} months ({p * 100:.0f}%): {hl}."
        )
        return [Candidate(
            market_address=m.address, claim=f"ipca15 {y}-{mo:02d} {x:+.2f}; ipca needs {need:+.2f}pp gap, hit {len(hits)}/{len(gaps)}",
            note=note, links=[SIDRA.format(t=7062, v=355, p="last%2026"), SIDRA.format(t=7060, v=63, p="last%2026")],
            direction=lean_vs_market(p, m.odds_yes), fact_key=f"ipca15:{y}{mo:02d}:{x}", adapter=self.name, observed_at=iso(self.now),
            primary_domains=["apisidra.ibge.gov.br", "ibge.gov.br"],
            meta={"state_key": f"ipca15:{y}-{mo:02d}:{x}", "p": p},
        )]
