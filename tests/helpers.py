import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from delphi_miner.config import Config
from delphi_miner.http import FakeTransport, Response, json_response

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
SECRET = "sk_test_SUPERSECRET_1234567890"


def cfg(tmp: Path, key: str = "", live: bool = False) -> Config:
    c = Config()
    c.api_key, c.live, c.wallet = key, live, "0x" + "ab" * 20
    c.state_dir, c.queue_dir = tmp / "state", tmp / "queue"
    c.queue_dir.mkdir(parents=True, exist_ok=True)
    return c


def markets_json():
    return json.loads((FIX / "markets.json").read_text())


def pegel_series(start=228.0, now_v=187.0, base=56.0):
    pts, t0 = [], NOW - timedelta(days=15)
    # flat at base for 10 days, flood peak, then recession: 228 at -72h, 218 at -24h, 187 now
    for i in range(15 * 24 * 4 + 1):
        t = t0 + timedelta(minutes=15 * i)
        hrs_before = (NOW - t).total_seconds() / 3600
        if hrs_before > 120:
            v = base
        elif hrs_before > 72:
            v = base + (start + 10 - base) * (120 - hrs_before) / 48
        elif hrs_before > 24:
            v = start - (start - 218) * (72 - hrs_before) / 48
        else:
            v = 218 - (218 - now_v) * (24 - hrs_before) / 24
        pts.append({"timestamp": t.isoformat(), "value": round(v, 1)})
    return pts


def base_routes(markets=None):
    return {
        ("GET", "https://competition.delphi.fyi/markets.json"): json_response(markets if markets is not None else markets_json()),
        ("GET", "https://pegelonline.wsv.de/"): json_response(pegel_series()),
        ("GET", "https://en.wikipedia.org/w/api.php"): json_response({"query": {"statistics": {"articles": 7270185}}}),
        ("GET", "https://archive.org/wayback/available"): json_response({"archived_snapshots": {"closest": {
            "url": "http://web.archive.org/web/20261031113214/https://en.wikipedia.org/wiki/Special:Statistics",
            "timestamp": "20261031113214"}}}),
        ("GET", "https://web.archive.org/web/"): Response(200, {"content-type": "text/html"},
            b"<tr><td>Content pages <small>(Refer to the <a>article count</a>)</small></td><td>7,257,423</td></tr>"),
        ("GET", "https://nodejs.org/dist/index.json"): json_response([
            {"version": "v27.0.0-alpha.0.2.0", "date": "2026-11-25"},
            {"version": "v26.13.1", "date": "2026-11-10"}, {"version": "v26.13.0", "date": "2026-10-28"},
            {"version": "v26.12.0", "date": "2026-10-14"}, {"version": "v26.11.0", "date": "2026-10-07"},
            {"version": "v26.10.0", "date": "2026-09-21"}, {"version": "v26.9.0", "date": "2026-09-16"}]),
        ("GET", "https://api.github.com/search/issues"): json_response({"items": [{
            "title": "2026-11-30, Version 26.14.0 'Lithium' (LTS)", "state": "open", "created_at": "2026-11-20T10:00:00Z",
            "html_url": "https://github.com/nodejs/node/pull/67664"}]}),
        ("GET", "https://api.github.com/repos/oven-sh/bun/releases"): json_response([
            {"tag_name": t, "published_at": d, "draft": False, "prerelease": False} for t, d in [
                ("bun-v1.4.5", "2026-11-19T08:47:28Z"), ("bun-v1.4.4", "2026-10-22T10:11:32Z"), ("bun-v1.4.3", "2026-10-10T05:24:54Z"),
                ("bun-v1.4.2", "2026-09-05T05:55:48Z"), ("bun-v1.4.1", "2026-09-04T08:33:19Z"), ("bun-v1.4.0", "2026-08-20T08:00:00Z")]]),
        ("GET", "https://api.github.com/repos/oven-sh/bun/compare/"): json_response({"ahead_by": 335}),
        ("GET", "https://go.dev/doc/devel/release"): Response(200, {"content-type": "text/html"}, (
            "<p id='go1.27.0'>go1.27.0 (released 2026-08-19)</p><p>go1.27.1\n(released 2026-09-01)</p>"
            "<p>go1.27.2 (released 2026-10-08)</p><p>go1.27.3 (released 2026-10-19)</p><p>go1.27.4\n\t\t(released 2026-11-10)</p>").encode()),
        ("GET", "https://api.github.com/repos/golang/go/milestones"): json_response([
            {"title": "Go1.27.5", "open_issues": 18, "closed_issues": 18, "due_on": None, "html_url": "https://github.com/golang/go/milestone/999"}]),
        ("GET", "https://datatracker.ietf.org/api/v1/doc/ballotpositiondocevent/"): json_response({"objects": [
            {"balloter": "/p/1/", "pos": "/api/v1/name/ballotpositionname/yes/", "time": "2026-11-09T13:13:50Z"},
            {"balloter": "/p/2/", "pos": "/api/v1/name/ballotpositionname/noobj/", "time": "2026-11-26T13:21:59Z"}]}),
        ("GET", "https://datatracker.ietf.org/api/v1/doc/telechatdocevent/"): json_response({"objects": [{"telechat_date": "2026-12-03"}]}),
    }


def tmpdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="dm-test-"))
