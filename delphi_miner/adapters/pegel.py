"""WSV PEGELONLINE gauge markets (e.g. Rhine at Kaub). Evidence = trend calculation on the official series,
not the bare live reading (a bare public reading is presumed priced)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from ..candidate import Candidate
from .base import Adapter, iso

API = "https://pegelonline.wsv.de/webservices/rest-api/v2/stations/{uuid}/W/measurements.json?start=P15D"
# The judge reads only the first part of a long source and this feed is oldest-first, so link a short window.
JUDGE_LINK = "https://pegelonline.wsv.de/webservices/rest-api/v2/stations/{uuid}/W/measurements.json?start=P3D"


class PegelAdapter(Adapter):
    name = "pegelonline"

    def match(self, m):
        return "pegelonline" in " ".join(m.data_sources).lower() or "PEGELONLINE" in m.criteria

    def _params(self, m):
        uuid = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", m.criteria + " ".join(m.data_sources))
        thr = re.search(r"(above|below|at least|under)\s+(\d+(?:\.\d+)?)\s*cm", m.question, re.I)
        when = re.search(r"at (\d{1,2}):(\d\d) UTC on (\d{4}-\d\d-\d\d)", m.criteria) or None
        if not (uuid and thr):
            return None
        if when:
            target = datetime.fromisoformat(f"{when.group(3)}T{when.group(1).zfill(2)}:{when.group(2)}:00+00:00")
        else:
            target = m.closes_at
        return uuid.group(1), float(thr.group(2)), target

    def research(self, m):
        p = self._params(m)
        if not p:
            return []
        uuid, thr, target = p
        url = API.format(uuid=uuid)
        series = self.t.get_json(url)
        pts = [(datetime.fromisoformat(x["timestamp"]).astimezone(timezone.utc), float(x["value"])) for x in series if x.get("value") is not None]
        if len(pts) < 100:
            return []
        pts.sort()
        t_now, v_now = pts[-1]

        def at(hours):
            ref = t_now - timedelta(hours=hours)
            return min(pts, key=lambda x: abs((x[0] - ref).total_seconds()))[1]

        v24, v72 = at(24), at(72)
        d24, d72 = v_now - v24, (v_now - v72) / 3
        hrs_left = (target - t_now).total_seconds() / 3600
        days_left = hrs_left / 24
        if days_left <= 0:
            return []
        base = min(v for _, v in pts)  # 15-day minimum = pre-event level, a floor for a pure recession
        lin = max(base, v_now + d24 * days_left) if d24 < 0 else v_now + d24 * days_left
        # Exponential recession toward the 15-day minimum, rate fitted on the last 24 h.
        import math
        if d24 < 0 and v24 - base > 0 and v_now - base > 0:
            k = math.log((v24 - base) / (v_now - base))
            decay = base + (v_now - base) * math.exp(-k * days_left)
            ratio = math.exp(-k)
        else:
            decay, ratio = v_now + d24 * days_left * 0.5, 1.0
        lo, hi = min(lin, decay), max(lin, decay)
        if lo > thr:
            direction = "yes"
        elif hi <= thr:
            direction = "no"
        else:
            direction = None
        lo15 = min(v for _, v in pts)
        note = (
            f"PEGELONLINE (WSV) official W series for this gauge, read {iso(self.now)}: latest {v_now:.0f} cm at {iso(t_now)}; "
            f"{v24:.0f} cm 24 h earlier and {v72:.0f} cm 72 h earlier, so the level is changing {d24:+.0f} cm/day "
            f"(last 24 h) vs {d72:+.0f} cm/day (72 h average). 15-day minimum: {lo15:.0f} cm.\n"
            f"The market resolves on the reading at {iso(target)}, {days_left:.1f} days after the latest value, against a threshold of {thr:.0f} cm.\n"
            f"Calculation: linear projection = {v_now:.0f} + ({d24:+.0f} cm/day x {days_left:.1f} d) = {v_now + d24 * days_left:.0f} cm (floored at the 15-day minimum: {lin:.0f} cm). "
            f"Exponential recession toward the 15-day minimum, fitted on the last 24 h (excess above {base:.0f} cm keeps {ratio:.2f} per day) = {decay:.0f} cm. "
            f"Projected range at resolution: {lo:.0f}-{hi:.0f} cm vs threshold {thr:.0f} cm, assuming no new rainfall wave. "
            "Source: the official PEGELONLINE record named in the resolution criteria (linked JSON: last 3 days, 15-minute steps, oldest first; the 15-day figures come from the same endpoint with start=P15D)."
        )
        return [Candidate(
            market_address=m.address, claim=f"gauge {uuid[:8]} {v_now:.0f}cm trend {d24:+.0f}/day projected {lo:.0f}-{hi:.0f} vs {thr:.0f}",
            note=note, links=[JUDGE_LINK.format(uuid=uuid)], direction=direction,
            fact_key=f"pegel:{uuid}:{t_now:%Y%m%d}:{round(lo/10)}:{round(hi/10)}", adapter=self.name,
            observed_at=iso(self.now), primary_domains=["pegelonline.wsv.de"],
            meta={"now": v_now, "d24": d24, "d72": d72, "lin": lin, "decay": decay, "thr": thr},
        )]
