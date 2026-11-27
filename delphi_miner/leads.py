"""Optional Firecrawl lead finder for markets without an adapter. Leads are research pointers only:
they are written to leads/ for a human or LLM agent to turn into a queue/ candidate. Never auto-submitted."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .http import Transport
from .markets import Market

FC_SEARCH = "https://api.firecrawl.dev/v2/search"


def query_for(m: Market) -> str:
    q = re.sub(r"^Will\s+", "", m.question).rstrip("?")
    q = re.sub(r"\b(per|according to)\b.*$", "", q).strip()
    return q[:180]


def find_leads(m: Market, t: Transport, key: str, out_dir: Path, limit: int = 8) -> list[dict]:
    if not key:
        return []
    body = json.dumps({"query": query_for(m), "limit": limit, "tbs": "qdr:w"}).encode()
    r = t.request("POST", FC_SEARCH, {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, body)
    if r.status >= 400:
        return []
    data = r.json().get("data", {})
    web = data.get("web", data if isinstance(data, list) else [])
    leads = [{"url": x.get("url"), "title": x.get("title"), "snippet": x.get("description")} for x in web]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{m.address}.json").write_text(json.dumps({"market": m.address, "question": m.question, "leads": leads}, indent=2))
    return leads
