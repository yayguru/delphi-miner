"""An evidence candidate: one claim, one market, <=3 items."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Candidate:
    market_address: str
    claim: str                    # one-line fact, used for dedup
    note: str                     # full note: fact, source, why it matters, working
    links: list[str]
    direction: str | None         # "yes" / "no" / None (unknown) - never submit both sides of one market
    fact_key: str                 # stable id of the fact (source + observation), for dedup
    adapter: str = "manual"
    observed_at: str = ""         # ISO time the source was read
    primary_domains: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)   # local paths to attach
    meta: dict = field(default_factory=dict)

    def items(self) -> int:
        return 1 + len(self.links) + len(self.files)

    def fingerprint(self) -> str:
        return hashlib.sha256(f"{self.market_address.lower()}|{self.fact_key}".encode()).hexdigest()[:20]

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict) -> "Candidate":
        keys = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in d.items() if k in keys})


def load_queue(qdir: Path) -> list[tuple[Path, Candidate]]:
    out = []
    for p in sorted(qdir.glob("*.json")):
        if p.name == "example.json":
            continue
        try:
            out.append((p, Candidate.from_json(json.loads(p.read_text()))))
        except (ValueError, TypeError) as e:
            print(f"[queue] skip {p.name}: {e}")
    return out
