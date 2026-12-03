"""Uses the real requests library against a local fake server. No real agent, no token, no model."""
import json
import os
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import adapters.settlement_http_json_v1 as module
from adapters.factory import get_adapter
from adapters.settlement_http_json_v1 import (
    SettlementAgentError,
    SettlementHttpJsonV1Adapter,
)


TOKEN = "t" * 40
OK = {
    "schema_version": "1",
    "agent_id": "settlement-exception-triage",
    "status": "ok",
    "answer": "TRD-1001 needs SSI review",
    "data_source": "synthetic_demo",
}
REAL_POST = module.requests.post
SEEN = []
REPLIES = {}


class FakeAgent(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        SEEN.append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "type": self.headers.get("Content-Type"),
            "body": body,
        })
        code, payload, headers, delay = REPLIES[self.path]
        if delay:
            time.sleep(delay)
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class QuietServer(HTTPServer):
    def handle_error(self, request, client_address):
        pass  # the client closing early is expected in the size and timeout tests


class SettlementHttpJsonV1AdapterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = QuietServer(("127.0.0.1", 0), FakeAgent)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, path, code, payload, headers=None, delay=0, timeout=None):
        REPLIES[path] = (code, payload, headers or {}, delay)
        SEEN.clear()
        record = {"binding": {"endpoint": "https://fake.invalid" + path}}

        def post(url, **kwargs):
            # The same request, sent to the local server over plain HTTP.
            self.assertTrue(url.startswith("https://"))
            self.post_kwargs = dict(kwargs)
            if timeout:
                kwargs["timeout"] = timeout
            return REAL_POST(self.base + path, **kwargs)

        with mock.patch.dict(os.environ, {module.TOKEN_ENV_VAR: TOKEN}), mock.patch.object(module.requests, "post", post):
            return SettlementHttpJsonV1Adapter().invoke(
                record,
                "Why did TRD-1001 fail?",
                caller_role="demo-all-access",
            )

    def call_error(self, *args, **kwargs):
        with self.assertRaises(SettlementAgentError) as caught:
            self.call(*args, **kwargs)
        self.assertNotIn(TOKEN, str(caught.exception))
        return caught.exception

    def test_success_maps_answer_and_sends_only_query(self):
        self.assertEqual(self.call("/ok", 200, OK), OK["answer"])
        self.assertEqual(len(SEEN), 1)
        self.assertEqual(json.loads(SEEN[0]["body"]), {"query": "Why did TRD-1001 fail?"})
        self.assertEqual(SEEN[0]["auth"], "Bearer " + TOKEN)
        self.assertEqual(SEEN[0]["type"].split(";")[0], "application/json")
        self.assertEqual(self.post_kwargs["timeout"], (5, 55))
        self.assertIs(self.post_kwargs["allow_redirects"], False)

    def test_python_error_formats(self):
        for code, error_code, status in (
            (401, "UNAUTHENTICATED", "denied"),
            (403, "CALLER_NOT_AUTHORIZED", "denied"),
            (400, "INVALID_JSON", "invalid_input"),
            (422, "OUT_OF_SCOPE", "out_of_scope"),
            (502, "INVOCATION_FAILED", "error"),
            (503, "AUTH_UNAVAILABLE", "error"),
        ):
            error = self.call_error("/python", code, {
                "schema_version": "1",
                "agent_id": "settlement-exception-triage",
                "status": status,
                "error_code": error_code,
                "message": "safe text",
            })
            self.assertEqual((error.code, error.http_status), (error_code, code))
            self.assertIn("safe text", str(error))
            self.assertEqual(len(SEEN), 1)

    def test_nginx_error_formats_are_not_retried(self):
        for code, error_code in (
            (429, "SERVICE_BUSY"),
            (502, "UPSTREAM_UNAVAILABLE"),
            (413, "BODY_TOO_LARGE"),
        ):
            error = self.call_error("/nginx", code, {"status": "error", "error": {"code": error_code}})
            self.assertEqual((error.code, error.http_status), (error_code, code))
            self.assertEqual(len(SEEN), 1)

    def test_alb_error_formats(self):
        error = self.call_error("/alb", 404, {"error": "NOT_FOUND"})
        self.assertEqual((error.code, error.http_status), ("NOT_FOUND", 404))
        error = self.call_error("/html", 504, b"<html>504 Gateway Time-out</html>")
        self.assertEqual((error.code, error.http_status), ("NON_JSON_ERROR", 504))

    def test_200_with_wrong_contract_is_rejected(self):
        for bad in (
            {"status": "denied"},
            {**OK, "agent_id": "other"},
            {**OK, "schema_version": "2"},
            {**OK, "answer": "  "},
            {**OK, "answer": None},
            ["x"],
            b"not json",
        ):
            self.assertEqual(self.call_error("/bad", 200, bad).code, "UNEXPECTED_RESPONSE")

    def test_redirect_is_not_followed(self):
        error = self.call_error("/redirect", 302, b"", headers={"Location": self.base + "/stolen"})
        self.assertEqual((error.code, error.http_status), ("NON_JSON_ERROR", 302))
        self.assertEqual([seen["path"] for seen in SEEN], ["/redirect"])

    def test_response_echoing_the_token_is_withheld(self):
        error = self.call_error("/echo", 200, {**OK, "answer": "leak " + TOKEN})
        self.assertEqual(error.code, "RESPONSE_WITHHELD")

    def test_oversized_response_is_rejected(self):
        error = self.call_error("/big", 200, b"x" * (module.MAX_RESPONSE_BYTES + 1))
        self.assertEqual(error.code, "RESPONSE_TOO_LARGE")

    def test_read_timeout_sends_one_post(self):
        error = self.call_error("/slow", 200, OK, delay=1.5, timeout=(5, 0.3))
        self.assertEqual(error.code, "READ_TIMEOUT")
        self.assertEqual(len(SEEN), 1)

    def test_missing_token_or_bad_input_sends_nothing(self):
        SEEN.clear()
        record = {"binding": {"endpoint": "https://fake.invalid/x"}}
        adapter = SettlementHttpJsonV1Adapter()
        with mock.patch.dict(os.environ, {module.TOKEN_ENV_VAR: ""}):
            with self.assertRaises(SettlementAgentError) as caught:
                adapter.invoke(record, "q")
            self.assertEqual(caught.exception.code, "TOKEN_NOT_CONFIGURED")
        with mock.patch.dict(os.environ, {module.TOKEN_ENV_VAR: TOKEN}):
            for query in ("", "   ", "x" * 2001, None):
                with self.assertRaises(SettlementAgentError) as caught:
                    adapter.invoke(record, query)
                self.assertEqual(caught.exception.code, "INVALID_QUERY")
            with self.assertRaises(SettlementAgentError) as caught:
                adapter.invoke({"binding": {"endpoint": "http://fake.invalid/x"}}, "q")
            self.assertEqual(caught.exception.code, "INVALID_ENDPOINT")
        self.assertEqual(SEEN, [])

    def test_connection_failure_hides_the_cause(self):
        unused = socket.socket()
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
        unused.close()
        record = {"binding": {"endpoint": "https://fake.invalid/x"}}
        with mock.patch.dict(os.environ, {module.TOKEN_ENV_VAR: TOKEN}), mock.patch.object(
            module.requests,
            "post",
            lambda url, **kwargs: REAL_POST(f"http://127.0.0.1:{port}/x", **kwargs),
        ):
            with self.assertRaises(SettlementAgentError) as caught:
                SettlementHttpJsonV1Adapter().invoke(record, "q")
        self.assertEqual(caught.exception.code, "CONNECTION_FAILED")
        self.assertIsNone(caught.exception.__cause__)

    def test_factory_registration(self):
        adapter = get_adapter({"binding": {"adapter": "settlement-http-json-v1"}})
        self.assertIsInstance(adapter, SettlementHttpJsonV1Adapter)


if __name__ == "__main__":
    unittest.main()
