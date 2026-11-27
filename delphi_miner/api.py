"""Delphi Evidence API client (https://delphi.fyi/v1). Mirrors the 8 documented routes + feedback."""
from __future__ import annotations

import hashlib
import json
import urllib.parse
from dataclasses import dataclass

from .config import Config
from .http import Transport, encode_multipart


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str = "", retryable: bool = False,
                 retry_after: float | None = None, limit: str | None = None, field: str | None = None,
                 request_id: str | None = None):
        super().__init__(f"HTTP {status} {code}: {message}")
        self.status, self.code, self.message = status, code, message
        self.retryable, self.retry_after, self.limit, self.field = retryable, retry_after, limit, field
        self.request_id = request_id


@dataclass
class Submission:
    note: str
    links: list[str]
    market_address: str
    files: list[tuple[str, bytes, str]] | None = None  # (filename, data, content_type)

    def items(self) -> int:
        return (1 if self.note else 0) + len(self.links) + len(self.files or [])

    def idempotency_key(self) -> str:
        """Deterministic: a resend of the same content after a timeout can never use a 2nd slot."""
        h = hashlib.sha256()
        h.update(self.market_address.lower().encode())
        h.update(self.note.encode())
        for l in self.links:
            h.update(l.encode())
        for name, data, _ in self.files or []:
            h.update(name.encode()); h.update(hashlib.sha256(data).digest())
        return "dm-" + h.hexdigest()[:48]


class EvidenceClient:
    def __init__(self, cfg: Config, transport: Transport | None = None):
        self.cfg = cfg
        self.t = transport or Transport(min_interval=1.5)
        self.last_rate: dict[str, str] = {}

    # --- plumbing -----------------------------------------------------------
    def _headers(self) -> dict:
        if not self.cfg.api_key:
            raise ApiError(0, "no_key", "DELPHI_API_ACCESS_KEY is not set")
        return {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "X-Agent-Id": self.cfg.agent_id[:64],
            "X-Agent-Harness": self.cfg.agent_harness[:64],
            "X-Agent-Model": self.cfg.agent_model[:64],
        }

    def _call(self, method: str, path: str, body: bytes | None = None, extra: dict | None = None):
        h = self._headers()
        h.update(extra or {})
        r = self.t.request(method, self.cfg.base_url + path, h, body)
        self.last_rate = {k: v for k, v in r.headers.items() if k.startswith("ratelimit") or k in ("retry-after", "x-request-id", "x-delphi-warnings")}
        if r.status == 403 and r.is_html():
            raise ApiError(403, "firewall_html", "WAF refused the body (often SQL-like text in a file). Move facts into the note.")
        data = None
        try:
            data = r.json()
        except (ValueError, UnicodeDecodeError):
            pass
        if r.status >= 400 or (isinstance(data, dict) and "error" in data and r.status >= 400):
            err = (data or {}).get("error", {}) if isinstance(data, dict) else {}
            raise ApiError(r.status, err.get("code", "http_error"), err.get("message", r.text[:200]),
                           bool(err.get("retryable")), err.get("retryAfterSeconds"), err.get("limit"),
                           err.get("field"), (data or {}).get("requestId") if isinstance(data, dict) else None)
        return r, data

    # --- routes -------------------------------------------------------------
    def limits(self) -> dict:
        return self._call("GET", "/limits")[1]

    def terms(self) -> dict:
        return self._call("GET", "/terms")[1]

    def accept_terms(self, version: str) -> dict:
        body = json.dumps({"termsVersion": version}).encode()
        return self._call("POST", "/terms/acceptance", body, {"Content-Type": "application/json"})[1]

    def entry_state(self, market: str) -> dict:
        return self._call("GET", f"/markets/{market}/entry-state")[1]

    def list_submissions(self, market: str | None = None, limit: int = 50) -> list[dict]:
        out, cursor = [], None
        for _ in range(20):
            q = {"limit": str(limit)}
            if market:
                q["market"] = market
            if cursor:
                q["cursor"] = cursor
            data = self._call("GET", "/submissions?" + urllib.parse.urlencode(q))[1] or {}
            out.extend(data.get("items") or data.get("submissions") or [])
            cursor = data.get("nextCursor")
            if not cursor:
                break
        return out

    def get_submission(self, sid: str) -> dict:
        return self._call("GET", f"/submissions/{sid}")[1]

    def retry(self, sid: str) -> dict:
        return self._call("POST", f"/submissions/{sid}/retry")[1]

    def submit(self, s: Submission) -> tuple[int, dict]:
        if s.items() > 3:
            raise ApiError(400, "too_many_items", "note + links + files must be <= 3")
        if len(s.note) > 8000:
            raise ApiError(400, "note_too_long", "note > 8000 chars")
        fields = [("marketAddress", s.market_address), ("note", s.note)] + [("links[]", l) for l in s.links]
        files = [("files", n, d, ct) for n, d, ct in (s.files or [])]
        body, ctype = encode_multipart(fields, files)
        r, data = self._call("POST", "/submissions", body, {"Content-Type": ctype, "Idempotency-Key": s.idempotency_key()})
        return r.status, data or {}

    # --- feedback (separate host, x-api-key header) -------------------------
    def send_feedback(self, area: str, text: str, title: str = "", market: str = "", submission_id: str = "") -> dict:
        if not self.cfg.wallet:
            raise ApiError(0, "no_wallet", "DELPHI_WALLET (issued-to wallet) is required for feedback")
        payload = {"wallet": self.cfg.wallet, "area": area, "text": text[:4000]}
        if title:
            payload["title"] = title[:120]
        if market:
            payload["marketId"] = market
        if submission_id:
            payload["submissionId"] = submission_id
        h = {"x-api-key": self.cfg.api_key, "Content-Type": "application/json",
             "X-Agent-Id": self.cfg.agent_id, "X-Agent-Harness": self.cfg.agent_harness, "X-Agent-Model": self.cfg.agent_model}
        r = self.t.request("POST", self.cfg.feedback_url, h, json.dumps(payload).encode())
        if r.status >= 400:
            raise ApiError(r.status, "feedback_error", r.text[:200])
        return r.json()
