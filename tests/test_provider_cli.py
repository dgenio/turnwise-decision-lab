"""Tests for the opt-in ``turnwise_lab.provider_cli`` and the remaining refusal paths of
``turnwise_lab.provider.generate_public_synthetic``.

Everything here is offline: the only socket ever opened is to a loopback server started by the
test, and a mock stands in for the opener wherever a request must *not* be sent. No test calls
a real provider or reads the owner's ``OPENAI_API_KEY``. These are mechanism tests of the guards
(opt-in flag, key lookup, bounded timeout, bounded response); they say nothing about model
behaviour, cost or latency.
"""
import contextlib
import io
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch
from urllib.request import ProxyHandler, build_opener

from turnwise_lab import provider, provider_cli
from turnwise_lab.core import Request, Source

KEY_ENV = "TW_TEST_CLI_API_KEY"
REMOTE_ENDPOINT = "https://example.com/v1/chat/completions"


def _chat_reply(text):
    return json.dumps({
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }).encode("utf-8")


class _Handler(BaseHTTPRequestHandler):
    """Replies with ``server.status`` and ``server.payload``; records what it was sent."""

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.server.requests.append({
            "authorization": self.headers.get("Authorization"),
            "body": json.loads(self.rfile.read(length)),
        })
        self.send_response(self.server.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.server.payload)))
        self.end_headers()
        self.wfile.write(self.server.payload)

    def log_message(self, *args):
        pass


@contextlib.contextmanager
def _loopback_server(payload, status=200):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    server.payload = payload
    server.status = status
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # The module's opener honours HTTP(S)_PROXY; bypass proxies so the loopback request stays on loopback.
    direct = build_opener(provider._RefuseRedirects, ProxyHandler({}))
    try:
        with patch.object(provider, "_OPENER", direct):
            yield server, f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _no_request_opener():
    opener = MagicMock()
    opener.open.side_effect = AssertionError("a request was sent when none was allowed")
    return opener


class ProviderCliTests(unittest.TestCase):
    def _run_cli(self, *args):
        out = io.StringIO()
        with patch("sys.argv", ["provider_cli", *args]), contextlib.redirect_stdout(out):
            provider_cli.main()
        return out.getvalue()

    def test_refuses_without_allow_remote_even_with_a_key_and_sends_nothing(self):
        opener = _no_request_opener()
        with patch.dict(os.environ, {KEY_ENV: "mock-key"}), patch.object(provider, "_OPENER", opener):
            with self.assertRaises(PermissionError) as ctx:
                self._run_cli("--endpoint", REMOTE_ENDPOINT, "--model", "m", "--api-key-env", KEY_ENV)
        self.assertIn("--allow-remote", str(ctx.exception))
        opener.open.assert_not_called()

    def test_endpoint_and_model_are_required(self):
        for args in ((), ("--model", "m"), ("--endpoint", REMOTE_ENDPOINT)):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with patch("sys.argv", ["provider_cli", *args]), self.assertRaises(SystemExit) as ctx:
                    provider_cli.main()
                self.assertEqual(ctx.exception.code, 2)

    def test_missing_key_stops_before_any_request(self):
        opener = _no_request_opener()
        with patch.dict(os.environ), patch.object(provider, "_OPENER", opener):
            os.environ.pop(KEY_ENV, None)
            with self.assertRaises(RuntimeError) as ctx:
                self._run_cli("--endpoint", REMOTE_ENDPOINT, "--model", "m",
                              "--api-key-env", KEY_ENV, "--allow-remote")
        self.assertIn("no request sent", str(ctx.exception))
        opener.open.assert_not_called()

    def test_loopback_run_prints_the_result_and_sends_only_the_builtin_synthetic_task(self):
        with _loopback_server(_chat_reply("Synthetic answer [root_cause].")) as (server, endpoint):
            with patch.dict(os.environ, {KEY_ENV: "mock-key"}):
                printed = self._run_cli("--endpoint", endpoint, "--model", "mock-model",
                                        "--api-key-env", KEY_ENV, "--allow-remote")
        result = json.loads(printed)
        self.assertEqual(result["model"], "mock-model")
        self.assertEqual(result["answer"], "Synthetic answer [root_cause].")
        self.assertEqual(result["usage"]["total_tokens"], 10)
        self.assertTrue(result["actual_provider_call"])
        self.assertIsNone(result["cost_usd"], "billed cost must stay unknown, never 0")
        self.assertEqual(len(server.requests), 1, "exactly one request, no retries")
        sent = server.requests[0]
        self.assertEqual(sent["authorization"], "Bearer mock-key")
        self.assertEqual(sent["body"]["model"], "mock-model")
        self.assertEqual(sent["body"]["max_tokens"], 800)
        self.assertEqual(sent["body"]["temperature"], 0)
        user_message = sent["body"]["messages"][1]["content"]
        self.assertIn("synthetic checkout-api incident", user_message)
        self.assertIn("Document root_cause:", user_message)


class ProviderRefusalPathTests(unittest.TestCase):
    def setUp(self):
        self.request = Request(
            text="Explain the synthetic checkout root cause",
            sources=(Source("root_cause", "checkout root cause", "timeout mismatch caused an issue"),))
        self.env = patch.dict(os.environ, {KEY_ENV: "mock-key"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _call(self, endpoint, **kwargs):
        return provider.generate_public_synthetic(
            self.request, model="m", endpoint=endpoint, api_key_env=KEY_ENV, allow_remote=True, **kwargs)

    def test_timeout_outside_the_allowed_range_is_rejected_before_any_request(self):
        opener = _no_request_opener()
        with patch.object(provider, "_OPENER", opener):
            for bad in (0, -5, 121):
                with self.subTest(timeout_s=bad), self.assertRaises(ValueError) as ctx:
                    self._call(REMOTE_ENDPOINT, timeout_s=bad)
                self.assertIn("Timeout", str(ctx.exception))
        opener.open.assert_not_called()

    def test_a_2xx_status_other_than_200_is_an_error(self):
        with _loopback_server(_chat_reply("ignored"), status=202) as (server, endpoint):
            with self.assertRaises(RuntimeError):
                self._call(endpoint)
        self.assertEqual(len(server.requests), 1, "no retry after an unexpected status")

    def test_a_response_over_the_byte_limit_is_refused(self):
        with _loopback_server(b" " * 3_000_001) as (_, endpoint):
            with self.assertRaises(ValueError) as ctx:
                self._call(endpoint)
        self.assertIn("exceeded limit", str(ctx.exception))

    def test_a_blank_answer_is_not_accepted(self):
        for text in ("", "  \n "):
            with self.subTest(text=text), _loopback_server(_chat_reply(text)) as (_, endpoint):
                with self.assertRaises(ValueError) as ctx:
                    self._call(endpoint)
                self.assertIn("no usable text", str(ctx.exception))

    def test_an_http_error_status_is_raised_not_retried(self):
        with _loopback_server(b"{}", status=429) as (server, endpoint):
            with self.assertRaises(provider.HTTPError) as ctx:
                self._call(endpoint)
        self.assertEqual(ctx.exception.code, 429)
        self.assertEqual(len(server.requests), 1, "the first 429 must stop the run")


if __name__ == "__main__":
    unittest.main()
