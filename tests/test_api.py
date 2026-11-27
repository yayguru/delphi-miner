import unittest

from delphi_miner.api import ApiError, EvidenceClient, Submission
from delphi_miner.http import FakeTransport, Response, json_response
from tests.helpers import SECRET, cfg, tmpdir

M = "0x1caa8ede6a19d50c0984e0b6101ee1cf1be7035d"


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.c = cfg(tmpdir(), key=SECRET, live=True)

    def test_headers_and_multipart(self):
        t = FakeTransport(routes={("POST", "https://delphi.fyi/v1/submissions"): json_response({"id": "s1", "status": "queued", "markets": []}, 202)})
        api = EvidenceClient(self.c, t)
        status, data = api.submit(Submission("note; with @semicolon", ["https://a.gov/x", "https://b.gov/y"], M))
        self.assertEqual((status, data["id"]), (202, "s1"))
        _, url, h, body = t.calls[0]
        self.assertEqual(h["Authorization"], f"Bearer {SECRET}")
        for k in ("X-Agent-Id", "X-Agent-Harness", "X-Agent-Model", "Idempotency-Key"):
            self.assertIn(k, h)
        self.assertIn(b'name="links[]"', body)
        self.assertEqual(body.count(b'name="links[]"'), 2)
        self.assertIn(b"note; with @semicolon", body)
        self.assertIn(M.encode(), body)

    def test_idempotency_key_deterministic(self):
        a = Submission("n", ["https://x"], M).idempotency_key()
        self.assertEqual(a, Submission("n", ["https://x"], M).idempotency_key())
        self.assertNotEqual(a, Submission("n2", ["https://x"], M).idempotency_key())

    def test_item_limit_enforced_locally(self):
        api = EvidenceClient(self.c, FakeTransport())
        with self.assertRaises(ApiError) as e:
            api.submit(Submission("n", ["https://a", "https://b", "https://c"], M))
        self.assertEqual(e.exception.code, "too_many_items")

    def test_rate_limit_error_parsed(self):
        t = FakeTransport(routes={("GET", "https://delphi.fyi/v1/limits"): json_response(
            {"error": {"code": "rate_limited", "message": "slow", "retryable": True, "retryAfterSeconds": 1200, "limit": "hourly"}, "requestId": "r1"}, 429)})
        with self.assertRaises(ApiError) as e:
            EvidenceClient(self.c, t).limits()
        self.assertEqual((e.exception.code, e.exception.limit, e.exception.retry_after), ("rate_limited", "hourly", 1200))

    def test_html_403_is_firewall(self):
        t = FakeTransport(routes={("POST", "https://delphi.fyi/v1/submissions"): Response(403, {"content-type": "text/html"}, b"<html>blocked</html>")})
        with self.assertRaises(ApiError) as e:
            EvidenceClient(self.c, t).submit(Submission("n", [], M))
        self.assertEqual(e.exception.code, "firewall_html")

    def test_no_key(self):
        c = cfg(tmpdir())
        with self.assertRaises(ApiError) as e:
            EvidenceClient(c, FakeTransport()).limits()
        self.assertEqual(e.exception.code, "no_key")

    def test_feedback_uses_x_api_key(self):
        t = FakeTransport(routes={("POST", "https://feedback.delphi.fyi/v1/feedback"): json_response({"id": "f1"}, 201)})
        EvidenceClient(self.c, t).send_feedback("docs", "text", "title")
        _, _, h, body = t.calls[0]
        self.assertEqual(h["x-api-key"], SECRET)
        self.assertNotIn("Authorization", h)
        self.assertIn(b'"wallet"', body)

    def test_list_paginates(self):
        pages = iter([json_response({"items": [{"id": "a"}], "nextCursor": "c2"}), json_response({"items": [{"id": "b"}], "nextCursor": None})])
        t = FakeTransport(routes={("GET", "https://delphi.fyi/v1/submissions"): lambda *a: next(pages)})
        self.assertEqual([x["id"] for x in EvidenceClient(self.c, t).list_submissions(M)], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
