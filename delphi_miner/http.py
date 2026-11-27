"""Tiny HTTP layer on urllib. Always sends a User-Agent (Delphi blocks bare urllib)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field

USER_AGENT = "delphi-miner/0.1 (+https://github.com/yayguru/delphi-miner)"


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self):
        return json.loads(self.body.decode("utf-8") or "null")

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def is_html(self) -> bool:
        ct = self.headers.get("content-type", "")
        return "text/html" in ct or self.body[:15].lower().startswith((b"<!doctype", b"<html"))


class Transport:
    """Real network transport. Tests swap in FakeTransport."""

    def __init__(self, timeout: float = 30.0, min_interval: float = 1.0):
        self.timeout = timeout
        self.min_interval = min_interval
        self._last = 0.0

    def request(self, method: str, url: str, headers: dict | None = None, body: bytes | None = None) -> Response:
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        h = {"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.8, */*;q=0.5"}
        h.update(headers or {})
        req = urllib.request.Request(url, data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                resp = Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read())
        except urllib.error.HTTPError as e:
            resp = Response(e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read() or b"")
        finally:
            self._last = time.monotonic()
        return resp

    def get(self, url: str, headers: dict | None = None) -> Response:
        return self.request("GET", url, headers)

    def get_json(self, url: str, headers: dict | None = None):
        r = self.get(url, headers)
        if r.status >= 400:
            raise RuntimeError(f"GET {url} -> HTTP {r.status}")
        return r.json()


@dataclass
class FakeTransport(Transport):
    """Routes requests to canned responses: {(METHOD, url_prefix): Response | callable}."""

    routes: dict = field(default_factory=dict)
    calls: list = field(default_factory=list)
    timeout: float = 0
    min_interval: float = 0
    _last: float = 0

    def request(self, method, url, headers=None, body=None):
        self.calls.append((method, url, dict(headers or {}), body))
        best = None
        for (m, prefix), resp in self.routes.items():
            if m == method and url.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
                best = (prefix, resp)
        if best is None:
            return Response(599, {}, b'{"error":{"code":"no_route"}}')
        resp = best[1]
        return resp(method, url, headers, body) if callable(resp) else resp


def json_response(obj, status: int = 200, headers: dict | None = None) -> Response:
    h = {"content-type": "application/json"}
    h.update(headers or {})
    return Response(status, h, json.dumps(obj).encode())


def encode_multipart(fields: list[tuple[str, str]], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    """fields: [(name, value)], files: [(field, filename, data, content_type)]."""
    boundary = "----delphiminer" + uuid.uuid4().hex
    out = bytearray()
    for name, value in fields:
        out += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n".encode()
        out += value.encode("utf-8") + b"\r\n"
    for name, filename, data, ctype in files:
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {ctype}\r\n\r\n").encode()
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"
