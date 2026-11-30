"""Software release markets: Node.js dist index, GitHub releases (e.g. oven-sh/bun), Go release history.
Evidence = release cadence computed from the primary record + fresh state (open release PRs, milestone
progress, commits since the last tag)."""
from __future__ import annotations

import re
import statistics
from datetime import datetime, timezone
from urllib.parse import quote

from ..candidate import Candidate
from .base import Adapter, iso, semver

NODE_INDEX = "https://nodejs.org/dist/index.json"
GO_HISTORY = "https://go.dev/doc/devel/release"


def _d(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if "T" in s else datetime.fromisoformat(s + "T00:00:00+00:00")


def cadence(dates: list[datetime]) -> tuple[float, float]:
    """(median gap days, max gap days) over sorted release dates."""
    ds = sorted(dates)
    gaps = [(b - a).total_seconds() / 86400 for a, b in zip(ds, ds[1:])]
    if not gaps:
        return 0.0, 0.0
    return statistics.median(gaps), max(gaps)


def gaps_of(dates: list[datetime]) -> list[float]:
    ds = sorted(dates)
    return [(b - a).total_seconds() / 86400 for a, b in zip(ds, ds[1:])]


def hazard(gaps: list[float], days_since: float, days_left: float) -> tuple[float | None, int, int]:
    """Empirical P(next release inside the window | none for days_since days) from past gaps."""
    longer = [g for g in gaps if g > days_since]
    inside = [g for g in longer if g <= days_since + days_left]
    if len(longer) < 2:
        return None, len(inside), len(longer)
    return len(inside) / len(longer), len(inside), len(longer)


def lean(days_since: float, days_left: float, med: float, gmax: float, gaps: list[float] | None = None) -> str | None:
    if gaps:
        p, _, _ = hazard(gaps, days_since, days_left)
        if p is not None:
            return "yes" if p >= 0.7 else "no" if p <= 0.3 else None
    total = days_since + days_left
    if med and total >= max(med * 1.5, gmax * 1.05):
        return "yes"
    return None


def hazard_line(gaps: list[float], days_since: float, days_left: float) -> str:
    p, k, n = hazard(gaps, days_since, days_left)
    if p is None:
        return ""
    return (f"Conditional base rate from the same history: of the {n} past gaps longer than {days_since:.1f} days, {k} ended within "
            f"{days_since + days_left:.1f} days ({p * 100:.0f}%). ")


class NodeAdapter(Adapter):
    name = "nodejs"

    def match(self, m):
        return "nodejs.org/dist/index.json" in " ".join(m.data_sources) + m.criteria

    def research(self, m):
        tv = re.search(r"v(\d+)\.(\d+)\.(\d+)", m.question)
        dl = re.search(r'on or before "?(\d{4}-\d\d-\d\d)', m.criteria)
        if not tv or not dl:
            return []
        major, target = int(tv.group(1)), semver(tv.group(0))
        deadline = _d(dl.group(1)).replace(hour=23, minute=59)
        idx = self.t.get_json(NODE_INDEX)
        line = [x for x in idx if semver(x["version"])[:1] == (major,)]
        if not line:
            return []
        latest = max(line, key=lambda x: semver(x["version"]))
        if semver(latest["version"]) >= target:
            return []  # already resolved; nothing new to add
        minors = {}
        for x in line:
            v = semver(x["version"])
            minors.setdefault(v[:2], _d(x["date"]))
            minors[v[:2]] = min(minors[v[:2]], _d(x["date"]))
        recent = sorted(minors.values())[-8:]
        med, gmax = cadence(recent)
        last_minor = max(minors.values())
        days_since = (self.now - last_minor).total_seconds() / 86400
        days_left = (deadline - self.now).total_seconds() / 86400
        # Fresh state: an open release proposal PR in nodejs/node for the target version.
        want = ".".join(map(str, target))
        pr_line, links, pr_created = "", [NODE_INDEX], None
        try:
            q = quote(f'repo:nodejs/node is:pr "{want}" in:title')
            res = self.t.get_json(f"https://api.github.com/search/issues?q={q}", self.gh_headers())
            items = res.get("items", [])
            if items:
                it = items[0]
                pr_line = f"Release proposal PR '{it['title']}' ({it['state']}, opened {it['created_at'][:10]}): {it['html_url']}. "
                links.append(it["html_url"])
                pr_created = it.get("created_at")
            else:
                pr_line = f"GitHub search of nodejs/node PR titles for \"{want}\" returned no release proposal as of {iso(self.now)}. "
        except Exception:
            pass
        g = gaps_of(sorted(minors.values()))
        direction = "yes" if pr_line.startswith("Release proposal") else lean(days_since, days_left, med, gmax, g)
        dates = ", ".join(d.strftime("%Y-%m-%d") for d in recent)
        note = (
            f"nodejs.org/dist/index.json read {iso(self.now)}: newest v{major} entry is {latest['version']} dated {latest['date']}; "
            f"the target {'.'.join(map(str, target))} is not listed yet. The market resolves Yes if v{want} or later is listed with a date on or before {deadline:%Y-%m-%d}.\n"
            f"Calculation from the same feed: first-release dates of the last {len(recent)} v{major} minor lines were {dates}; "
            f"median gap = {med:.1f} days, max gap = {gmax:.1f} days. The last minor ({iso(last_minor)[:10]}) is {days_since:.1f} days old and "
            f"{days_left:.1f} days remain to the deadline, i.e. {days_since + days_left:.1f} days total vs the {med:.1f}-day median cadence.\n"
            f"{pr_line}"
        )
        return [Candidate(
            market_address=m.address, claim=f"node v{major} latest {latest['version']} median gap {med:.1f}d since {days_since:.0f}d left {days_left:.0f}d pr={bool(len(links) > 1)}",
            note=note, links=links[:2], direction=direction,
            fact_key=f"node:{latest['version']}:{len(links)}:{self.now:%Y%m%d}", adapter=self.name,
            observed_at=iso(self.now), primary_domains=["nodejs.org", "github.com"],
            meta={"median": med, "max": gmax, "days_since": days_since, "days_left": days_left,
                  "state_key": f"node:{latest['version']}:pr={'open' if len(links) > 1 else 'none'}",
                  "state_changed_at": (pr_created or latest["date"] + "T00:00:00Z")},
        )]


class GithubReleaseAdapter(Adapter):
    name = "github-releases"

    def match(self, m):
        return any(re.search(r"api\.github\.com/repos/[^/]+/[^/]+/releases", u) for u in m.data_sources)

    def research(self, m):
        api = next(u for u in m.data_sources if re.search(r"api\.github\.com/repos/[^/]+/[^/]+/releases", u))
        repo = re.search(r"repos/([^/]+/[^/]+)/releases", api).group(1)
        tag = re.search(r"tagged\s+(\S+?)\s+or later", m.question) or re.search(r'"(\S+-v\d+\.\d+\.\d+)"', m.criteria)
        end = re.search(r"at or before (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)", m.criteria)
        if not tag or not end:
            return []
        target, deadline = semver(tag.group(1)), _d(end.group(1))
        rels = self.t.get_json(f"https://api.github.com/repos/{repo}/releases?per_page=30", self.gh_headers())
        rels = [r for r in rels if not r.get("draft") and r.get("published_at")]
        if not rels:
            return []
        latest = max(rels, key=lambda r: r["published_at"])
        if semver(latest["tag_name"]) >= target:
            return []
        dates = [_d(r["published_at"]) for r in rels if not r.get("prerelease")][:10]
        med, gmax = cadence(dates)
        days_since = (self.now - _d(latest["published_at"])).total_seconds() / 86400
        days_left = (deadline - self.now).total_seconds() / 86400
        ahead = ""
        try:
            cmp = self.t.get_json(f"https://api.github.com/repos/{repo}/compare/{latest['tag_name']}...HEAD", self.gh_headers())
            ahead = f"The default branch is {cmp.get('ahead_by')} commits ahead of {latest['tag_name']} (GitHub compare API). "
        except Exception:
            pass
        g = gaps_of(dates)
        direction = lean(days_since, days_left, med, gmax, g)
        hz = hazard_line(g, days_since, days_left)
        gaps = ", ".join(d.strftime("%Y-%m-%d") for d in sorted(dates))
        note = (
            f"GitHub releases API for {repo}, read {iso(self.now)}: latest release {latest['tag_name']} published {latest['published_at']}. "
            f"The market needs {tag.group(1)} or later published before {iso(deadline)}.\n"
            f"Calculation: the last {len(dates)} stable releases were published {gaps}; median gap = {med:.1f} days, max gap = {gmax:.1f} days. "
            f"{days_since:.1f} days have passed since {latest['tag_name']} and {days_left:.1f} days remain, so the window ends {days_since + days_left:.1f} days after the last release "
            f"vs the {med:.1f}-day median. {hz}{ahead}"
        )
        return [Candidate(
            market_address=m.address, claim=f"{repo} latest {latest['tag_name']} median {med:.1f}d since {days_since:.0f}d left {days_left:.0f}d",
            note=note, links=[f"https://github.com/{repo}/releases"], direction=direction,
            fact_key=f"gh:{repo}:{latest['tag_name']}:{self.now:%Y%m%d}", adapter=self.name,
            observed_at=iso(self.now), primary_domains=["github.com"],
            meta={"median": med, "max": gmax, "days_since": days_since, "days_left": days_left,
                  "state_key": f"gh:{repo}:{latest['tag_name']}", "state_changed_at": latest["published_at"]},
        )]


class GoReleaseAdapter(Adapter):
    name = "go-release"

    def match(self, m):
        return "go.dev/doc/devel/release" in " ".join(m.data_sources)

    def research(self, m):
        tv = re.search(r"Go (\d+)\.(\d+)\.(\d+)", m.question)
        end = re.search(r"as of (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z)", m.criteria)
        if not tv or not end:
            return []
        minor, patch = f"{tv.group(1)}.{tv.group(2)}", int(tv.group(3))
        deadline = _d(end.group(1))
        html = self.t.get(GO_HISTORY).text
        rel = {}
        for v, d in re.findall(r"go(\d+\.\d+(?:\.\d+)?)\s*\(released (\d{4}-\d\d-\d\d)\)", html):
            rel[v] = _d(d)
        line = sorted((semver(v), d) for v, d in rel.items() if v.startswith(minor + ".") or v == minor)
        if not line or line[-1][0][2:3] and line[-1][0][2] >= patch:
            return []
        dates = [d for _, d in line[-6:]]
        med, gmax = cadence(dates)
        last_v, last_d = line[-1]
        days_since = (self.now - last_d).total_seconds() / 86400
        days_left = (deadline - self.now).total_seconds() / 86400
        ms_line, links = "", [GO_HISTORY]
        try:
            mss = self.t.get_json("https://api.github.com/repos/golang/go/milestones?state=open&per_page=100", self.gh_headers())
            ms = next((x for x in mss if x["title"] == f"Go{minor}.{patch}"), None)
            if ms:
                ms_line = (f"GitHub milestone Go{minor}.{patch} (golang/go) has {ms['open_issues']} open and {ms['closed_issues']} closed issues, "
                           f"due {(ms.get('due_on') or 'unset')[:10]}. ")
                links.append(ms["html_url"])
        except Exception:
            pass
        g = gaps_of([d for _, d in line])
        direction = lean(days_since, days_left, med, gmax, g)
        hz = hazard_line(g, days_since, days_left)
        hist = ", ".join(f"{'.'.join(map(str, v))} {d:%Y-%m-%d}" for v, d in line[-6:])
        note = (
            f"Go Release History (go.dev/doc/devel/release) read {iso(self.now)}: latest {minor}.x entry is go{'.'.join(map(str, last_v))} (released {last_d:%Y-%m-%d}); "
            f"go{minor}.{patch} is not listed. The market resolves Yes only if it is listed with a date by {iso(deadline)}.\n"
            f"Calculation: recent {minor}.x minor revisions: {hist}; median gap = {med:.1f} days, max = {gmax:.1f} days. "
            f"{days_since:.1f} days since the last one, {days_left:.1f} days left, total {days_since + days_left:.1f} days vs the median. {hz}\n{ms_line}"
        )
        return [Candidate(
            market_address=m.address, claim=f"go {minor} latest {'.'.join(map(str, last_v))} median {med:.1f} since {days_since:.0f} left {days_left:.0f}",
            note=note, links=links[:2], direction=direction,
            fact_key=f"go:{'.'.join(map(str, last_v))}:{self.now:%Y%m%d}", adapter=self.name,
            observed_at=iso(self.now), primary_domains=["go.dev", "github.com"],
            meta={"median": med, "max": gmax, "days_since": days_since, "days_left": days_left,
                  "state_key": f"go:{'.'.join(map(str, last_v))}:ms={len(links)}", "state_changed_at": f"{last_d:%Y-%m-%dT%H:%M:%SZ}"},
        )]
