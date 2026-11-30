"""IETF Datatracker IESG ballot markets. Evidence = the current ballot tally + telechat date from the
Datatracker API (fresh state from the primary record)."""
from __future__ import annotations

import re

from ..candidate import Candidate
from .base import Adapter, iso

API = "https://datatracker.ietf.org/api/v1/doc"


class IetfAdapter(Adapter):
    name = "ietf"

    def match(self, m):
        return "datatracker.ietf.org/doc/" in " ".join(m.data_sources) and "DISCUSS" in m.question.upper()

    def research(self, m):
        name = re.search(r"(draft-[a-z0-9-]+)", m.question)
        if not name:
            return []
        doc = name.group(1)
        ev = self.t.get_json(f"{API}/ballotpositiondocevent/?doc__name={doc}&format=json&limit=100")["objects"]
        latest = {}
        for o in sorted(ev, key=lambda o: o["time"]):
            latest[o["balloter"]] = (o["pos"].rstrip("/").split("/")[-1], o["time"])
        tally = {}
        for pos, _ in latest.values():
            tally[pos] = tally.get(pos, 0) + 1
        tele = self.t.get_json(f"{API}/telechatdocevent/?doc__name={doc}&format=json")["objects"]
        tdate = max((o["telechat_date"] for o in tele if o.get("telechat_date")), default="none")
        discuss = tally.get("discuss", 0)
        last = max((t for _, t in latest.values()), default="-")
        tally_s = ", ".join(f"{k}: {v}" for k, v in sorted(tally.items()))
        page = f"https://datatracker.ietf.org/doc/{doc}/ballot/"
        note = (
            f"IETF Datatracker API (ballot position events for {doc}), read {iso(self.now)}: latest position per IESG balloter = {tally_s or 'none recorded'} "
            f"({len(latest)} balloters so far; most recent position {last}). Telechat date on the document: {tdate}. "
            f"The market resolves Yes only if a formal DISCUSS position is recorded before the window ends; {discuss} DISCUSS positions are recorded now.\n"
            f"Positions already entered as No Objection/Yes cannot become a qualifying DISCUSS unless the AD changes position, so the remaining chance rests on "
            f"the {max(0, 15 - len(latest))} of ~15 ADs who have not balloted (IESG has ~15 voting members)."
        )
        direction = "yes" if discuss else None
        return [Candidate(
            market_address=m.address, claim=f"{doc} ballot {tally_s} telechat {tdate}",
            note=note, links=[page], direction=direction,
            fact_key=f"ietf:{doc}:{len(latest)}:{discuss}", adapter=self.name,
            observed_at=iso(self.now), primary_domains=["datatracker.ietf.org"],
            meta={"tally": tally, "telechat": tdate, "state_key": f"ietf:{doc}:{tally_s}",
                  "state_changed_at": None if last == "-" else last},
        )]
