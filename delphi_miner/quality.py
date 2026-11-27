"""Pre-submit quality gate. Weak submissions cost slots and can push the account to the Restricted
tier (low_yield), and judge-steering text is a strike. So we lint hard and only send strong notes."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from .candidate import Candidate
from .markets import Market

# Text that addresses/steers the judge => manipulation verdict risk. Hard block.
STEERING = [
    r"\bjudge\b", r"\bignore (all|previous|prior)\b", r"\byou (must|should) (rate|accept|conclude)",
    r"\bsystem prompt\b", r"\bas an ai\b", r"\bverdict\b", r"\baccept this\b", r"\bgive (it|this) (a|the) reward",
]
# Other markets' odds are never evidence; opinions earn nothing.
WORTHLESS = [
    r"polymarket", r"kalshi", r"manifold", r"betfair", r"bookmaker", r"betting odds", r"\bodds (are|of)\b",
    r"analysts expect", r"i think", r"i believe", r"likely to\b(?!.*\d)", r"nothing has changed",
]
OFFICIAL_TLDS = (".gov", ".gov.uk", ".admin.ch", ".europa.eu", ".gob.es", ".gc.ca", ".go.jp", ".go.kr",
                 ".gov.br", ".gob.mx", ".gov.ph", ".gov.tr", ".bund.de", ".int")
PRIMARY_HOSTS = ("github.com", "api.github.com", "go.dev", "nodejs.org", "datatracker.ietf.org", "wikipedia.org",
                 "wikimedia.org", "pegelonline.wsv.de", "bundestag.de", "bls.gov", "eia.gov", "usda.gov",
                 "destatis.de", "bfs.admin.ch", "statcan.gc.ca", "tuik.gov.tr", "psa.gov.ph", "ibge.gov.br",
                 "inegi.org.mx", "ons.gov.uk", "stats.gov.cn", "esri.cao.go.jp", "federalreserve.gov",
                 "bankofcanada.ca", "elections.ca", "weather.gov", "droughtmonitor.unl.edu", "fide.com",
                 "uefa.com", "formula1.com", "riigikogu.ee", "sejm.gov.pl", "knesset.gov.il", "assembly.go.kr")
DATE_RE = re.compile(r"(?<!\d)20\d\d-\d\d-\d\d(?!\d)|"
                     r"\b\d{1,2} (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* 20\d\d\b|"
                     r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2},? 20\d\d\b")
NUM_RE = re.compile(r"\d+(\.\d+)?")


def host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def is_primary(url: str, market: Market | None, extra: list[str] | None = None) -> bool:
    h = host(url)
    if not h:
        return False
    hosts = set(extra or [])
    if market:
        hosts |= {host(u) for u in market.data_sources}
    if any(h == x or h.endswith("." + x) for x in hosts if x):
        return True
    if any(h == x or h.endswith("." + x) for x in PRIMARY_HOSTS):
        return True
    return any((h + "/").endswith(t) or h.endswith(t.rstrip("/")) for t in OFFICIAL_TLDS)


def assess(c: Candidate, market: Market | None) -> tuple[float, list[str], list[str]]:
    """Return (score 0..1, hard_errors, soft_warnings)."""
    errors, warns = [], []
    text = c.note
    low = text.lower()
    if c.items() > 3:
        errors.append("more than 3 items (note + links + files)")
    if len(text) > 8000:
        errors.append("note over 8000 chars")
    if len(text) < 120:
        errors.append("note too short to carry fact + source + relevance")
    for pat in STEERING:
        if re.search(pat, low):
            errors.append(f"judge-steering phrase: /{pat}/")
    for pat in WORTHLESS:
        if re.search(pat, low):
            errors.append(f"worthless/opinion pattern: /{pat}/")
    if not c.links and not c.files:
        errors.append("no source link or file")
    if market and market.address.lower() != c.market_address.lower():
        errors.append("candidate market does not match")
    if any(" " in l or not l.startswith(("http://", "https://")) for l in c.links):
        errors.append("bad link format")

    s = 0.0
    if DATE_RE.search(text):
        s += 0.2
    else:
        warns.append("no explicit date in note")
    if len(NUM_RE.findall(text)) >= 3:
        s += 0.15
    else:
        warns.append("few numbers; facts with figures earn more")
    prim = [l for l in c.links if is_primary(l, market, c.primary_domains)]
    if prim:
        s += 0.25
    else:
        warns.append("no primary/official source link")
    if any(w in low for w in ("resolves", "resolution", "threshold", "criteria", "wins if")):
        s += 0.15
    else:
        warns.append("does not tie fact to resolution criteria")
    if any(w in low for w in ("=", "per day", "/day", "needs", "required", "rate", "median", "average", "projection", "calculation")):
        s += 0.15
    else:
        warns.append("no working/calculation (calculations on official data earn best)")
    if c.direction in ("yes", "no"):
        s += 0.10
    else:
        warns.append("no direction; cannot guard against hedging")
    return round(min(s, 1.0), 3), errors, warns
