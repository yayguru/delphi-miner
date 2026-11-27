"""English Wikipedia article-count markets. Evidence = required daily net growth vs observed net growth,
from the siteinfo API now and an archived Special:Statistics snapshot (Wayback) ~30 days ago."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from ..candidate import Candidate
from .base import Adapter, criteria_time, iso, parse_number

SITEINFO = "https://en.wikipedia.org/w/api.php?action=query&meta=siteinfo&siprop=statistics&format=json"
WAYBACK = "https://archive.org/wayback/available?url=en.wikipedia.org/wiki/Special:Statistics&timestamp={ts}"


class WikiAdapter(Adapter):
    name = "wikipedia"

    def match(self, m):
        return "siteinfo" in m.question.lower() or "siprop=statistics" in " ".join(m.data_sources)

    def _past_count(self, days: int):
        """(datetime, articles) from the closest archived Special:Statistics, or local snapshots."""
        ts = (self.now - timedelta(days=days)).strftime("%Y%m%d")
        try:
            snap = self.t.get_json(WAYBACK.format(ts=ts))["archived_snapshots"]["closest"]
            url = snap["url"].replace("http://", "https://", 1)
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", self.t.get(url).text))
            mt = re.search(r"Content pages \(.*?\) ([\d,]{7,})", text)
            if mt:
                when = datetime.strptime(snap["timestamp"], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                return when, int(parse_number(mt.group(1))), url
        except Exception:
            pass
        return None

    def _local_snapshots(self, count: int):
        if not self.state_dir:
            return []
        p = self.state_dir / "wiki_snapshots.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as f:
            f.write(json.dumps({"ts": self.now.isoformat(), "articles": count}) + "\n")
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]

    def research(self, m):
        thr_m = re.search(r"([\d,]{7,})\s*articles", m.question)
        target = criteria_time(m, r"queried at (\S+Z)") or m.closes_at
        if not thr_m or not target:
            return []
        thr = int(parse_number(thr_m.group(1)))
        now_count = int(self.t.get_json(SITEINFO)["query"]["statistics"]["articles"])
        snaps = self._local_snapshots(now_count)
        days_left = (target - self.now).total_seconds() / 86400
        if days_left <= 0:
            return []
        need = (thr - now_count) / days_left
        past = self._past_count(30)
        links = [SITEINFO]
        if past:
            when, cnt, url = past
            span = (self.now - when).total_seconds() / 86400
            rate = (now_count - cnt) / span
            basis = f"archived Special:Statistics of {when:%Y-%m-%d %H:%M} UTC showed {cnt:,} content pages, so net growth over {span:.1f} days was {rate:.0f}/day"
            links.append(url)
        else:
            old = [s for s in snaps if (self.now - datetime.fromisoformat(s["ts"])).total_seconds() > 2 * 86400]
            if not old:
                return []
            s0 = old[0]
            span = (self.now - datetime.fromisoformat(s0["ts"])).total_seconds() / 86400
            rate = (now_count - s0["articles"]) / span
            basis = f"our own siteinfo readings show {s0['articles']:,} on {s0['ts'][:16]} UTC, so net growth over {span:.1f} days was {rate:.0f}/day"
        proj = now_count + rate * days_left
        margin = proj - thr
        band = 0.03 * abs(rate) * days_left
        direction = "yes" if margin > band else "no" if margin < -band else None
        note = (
            f"English Wikipedia siteinfo API (query.statistics.articles), read {iso(self.now)}: {now_count:,} articles. "
            f"The market resolves on the same field at {iso(target)} against {thr:,}.\n"
            f"Gap: {thr - now_count:,} articles in {days_left:.2f} days = {need:.0f} net new articles/day required.\n"
            f"Observed: {basis}.\n"
            f"Calculation: projection at resolution = {now_count:,} + {rate:.0f}/day x {days_left:.2f} d = {proj:,.0f}, "
            f"{abs(margin):,.0f} {'above' if margin >= 0 else 'below'} the threshold. Required rate is {need / rate * 100 if rate else 0:.0f}% of the observed rate."
        )
        return [Candidate(
            market_address=m.address, claim=f"enwiki {now_count} need {need:.0f}/day observed {rate:.0f}/day projected {proj:.0f} vs {thr}",
            note=note, links=links[:2], direction=direction,
            fact_key=f"wiki:{self.now:%Y%m%d}:{round(need / 25)}:{round(rate / 25)}", adapter=self.name,
            observed_at=iso(self.now), primary_domains=["wikipedia.org", "archive.org"],
            meta={"count": now_count, "need": need, "rate": rate, "proj": proj, "thr": thr},
        )]
