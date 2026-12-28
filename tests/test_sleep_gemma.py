"""Exercise both sides of the llama-server JSON contract entirely in memory."""
from io import BytesIO
import json
import socket
import unittest
from unittest.mock import Mock, patch

from steward_v25 import gemma
from steward_v25.gemma import DEFAULT, MODEL, Gemma, _DeadlineSocket
from steward_v25.storage import decode, encode


TEXT = "The same offline checks passed on two occasions."


def reply(content=None, *, model=MODEL, role="assistant", finish="stop", **extra):
    message = {"role": role, "content": json.dumps({"principle": TEXT}) if content is None else content}
    return encode({"model": model, "choices": [
        {"finish_reason": finish, "message": {**message, **extra}}]})


def http(status=200, body=None, media="application/json", length=None):
    payload = reply() if body is None else body
    size = len(payload) if length is None else length
    return (f"HTTP/1.1 {status} Test\r\nContent-Type: {media}\r\nContent-Length: {size}\r\n"
            "Connection: close\r\n\r\n").encode() + payload


class ModelContract(unittest.TestCase):
    def setUp(self):
        # Run the stdlib HTTP encoder and decoder, substituting only the socket.
        gate = patch.object(gemma, "_DeadlineSocket", side_effect=AssertionError("no socket"))
        self.factory = gate.start()
        self.addCleanup(gate.stop)
        backoff = patch.object(gemma.time, "sleep")
        self.sleep = backoff.start()
        self.addCleanup(backoff.stop)

    def responses(self, *messages):
        sockets = []
        for message in messages:
            sock = Mock()
            sock.makefile.return_value = BytesIO(message)
            sockets.append(sock)
        self.factory.side_effect = sockets
        return sockets

    def test_request_uses_exact_alias_and_closed_schema(self):
        transport = Mock(return_value=reply())
        self.assertEqual(Gemma(transport=transport).suggest("review", ["First", "Second"]), TEXT)
        body = decode(transport.call_args.args[0])
        self.assertEqual(body["model"], "gemma-4-E4B-it-Q4_K_M")
        self.assertEqual((body["temperature"], body["stream"]), (0, False))
        self.assertLessEqual(body["max_tokens"], 384)
        fmt = body["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertIs(fmt["json_schema"]["strict"], True)
        schema = fmt["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["principle"])
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(schema["properties"], {
            "principle": {"type": "string", "minLength": 1, "maxLength": 240}})

    def test_prompt_limits_and_json_delimiting(self):
        transport = Mock(return_value=reply())
        model = Gemma(transport=transport)
        model.suggest("x" * 400, ["omitted", "y" * 500, '}"', "short"])
        messages = decode(transport.call_args.args[0])["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertEqual(json.loads(messages[1]["content"]),
                         {"topic": "x" * 120, "examples": ["y" * 160, '}"', "short"]})

    def test_sensitive_excerpt_never_leaves_boundary(self):
        transport = Mock()
        self.assertIsNone(Gemma(transport=transport).suggest("check", ["pass" + "word"]))
        transport.assert_not_called()

    def test_numeric_loopback_ipv4_and_ipv6_http(self):
        for host, parsed, family in (("127.0.0.1", "127.0.0.1", socket.AF_INET),
                                     ("[::1]", "::1", socket.AF_INET6)):
            with self.subTest(host=host):
                sock, = self.responses(http())
                model = Gemma(f"http://{host}:8080/v1/chat/completions")
                self.assertEqual(model.suggest("package", ["x"]), TEXT)
                self.factory.assert_called_with(family, socket.SOCK_STREAM)
                sock.connect.assert_called_once_with((parsed, 8080))
                request = b"".join(call.args[0] for call in sock.sendall.call_args_list)
                headers, body = request.split(b"\r\n\r\n")
                self.assertTrue(headers.startswith(b"POST /v1/chat/completions HTTP/1.1"))
                self.assertIn(b"Content-Type: application/json", headers)
                self.assertEqual(decode(body)["model"], MODEL)
                sock.close.assert_called_once()

    def test_reject_nonlocal_or_ambiguous_endpoints(self):
        for url in (DEFAULT.replace("127.0.0.1", "localhost"), DEFAULT + "#fragment",
                    DEFAULT.replace("127.0.0.1", "example.invalid"),
                    DEFAULT.replace("8080", "0"), DEFAULT.replace("8080", "65536"),
                    DEFAULT.replace("127.0.0.1", "127.0.0.1@127.0.0.1"),
                    DEFAULT.replace("127.0.0.1", "127.1"), DEFAULT + "?",
                    DEFAULT.replace("http:", "https:"), DEFAULT + "/..", DEFAULT + "\n"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Gemma(url)
        self.factory.assert_not_called()

    def test_loopback_rechecked_at_connection(self):
        with self.assertRaises(ValueError):
            gemma._LocalHTTP("example.invalid", 8080, timeout=1).connect()
        self.factory.assert_not_called()

    def test_invalid_timeouts_and_retry_counts(self):
        for value in (True, 0, -0.1, 31, float("nan"), float("inf"), "3", None):
            with self.assertRaises(ValueError):
                Gemma(timeout=value)
        for value in (True, 1.5, -1, 4, None):
            with self.assertRaises(ValueError):
                Gemma(retries=value)

    def test_timeout_budget_applies_to_successive_reads(self):
        sock = Mock(deadline=10.0)
        with patch.object(gemma.time, "monotonic", side_effect=[6, 9, 10]):
            _DeadlineSocket._limit(sock)
            sock.settimeout.assert_called_with(4)
            _DeadlineSocket._limit(sock)
            sock.settimeout.assert_called_with(1)
            with self.assertRaises(TimeoutError):
                _DeadlineSocket._limit(sock)

    def test_transient_http_status_retries_then_succeeds(self):
        sockets = self.responses(http(429), http(503), http())
        self.assertEqual(Gemma(retries=2).suggest("check", []), TEXT)
        self.assertEqual(self.sleep.call_count, 2)
        for sock in sockets:
            sock.close.assert_called_once()

    def test_retry_cap_when_local_service_unavailable(self):
        transport = Mock(side_effect=[TimeoutError, ConnectionRefusedError, OSError, TimeoutError])
        self.assertIsNone(Gemma(retries=3, transport=transport).suggest("check", []))
        self.assertEqual(transport.call_count, 4)
        self.assertEqual(self.sleep.call_count, 3)
        self.assertEqual(len({call.args[0] for call in transport.call_args_list}), 1)

    def test_batch_deadline_shrinks_final_attempt(self):
        model = Gemma(timeout=30, retries=0)
        with patch.object(gemma.time, "monotonic", side_effect=[10, 10, 68, 70]), \
                patch.object(model, "_post", return_value=reply()) as post:
            self.assertEqual(model.suggest("one", []), TEXT)
            self.assertEqual(post.call_args.args[1], 30)
            self.assertEqual(model.suggest("two", []), TEXT)
            self.assertEqual(post.call_args.args[1], 2)
            self.assertIsNone(model.suggest("three", []))
            self.assertEqual(post.call_count, 2)

    def test_max_groups_prevents_unbounded_calls(self):
        transport = Mock(return_value=reply())
        model = Gemma(transport=transport)
        for _ in range(8):
            self.assertEqual(model.suggest("check", []), TEXT)
        self.assertIsNone(model.suggest("check", []))
        self.assertEqual(transport.call_count, 8)

    def test_redirect_permanent_error_media_and_size_refusals(self):
        for raw in (http(301), http(400), http(media="text/html"), http(length=16385)):
            with self.subTest(raw=raw[:30]):
                sock, = self.responses(raw)
                self.assertIsNone(Gemma().suggest("check", []))
                sock.close.assert_called_once()
        self.sleep.assert_not_called()

    def test_truncated_response_refused(self):
        self.responses(http(body=reply(), length=len(reply()) + 1))
        self.assertIsNone(Gemma(retries=0).suggest("check", []))

    def test_missing_malformed_or_ambiguous_envelope(self):
        good = decode(reply())
        choices = good["choices"]
        for raw in (None, b"\xff", b"{", b"{}", b"[0]", b" " * 16385,
                    encode(dict(good, choices=[])), encode(dict(good, choices=choices * 2)),
                    reply(model="unrequested"), reply(role="user"), reply(finish="length"),
                    reply(tool_calls=[{}]), reply(refusal="refusing"), reply(content=123),
                    reply().replace(b"{", b'{"model":"x",', 1)):
            with self.subTest(raw=repr(raw)[:20]):
                self.assertIsNone(Gemma(transport=lambda _: raw).suggest("check", []))
        self.sleep.assert_not_called()

    def test_principle_shape_and_safety(self):
        for text in ("", " ", " leading", "trailing ", "A\nB", "X" * 241,
                     "pass" + "word", None, 1, {}, [], True):
            body = reply(json.dumps({"principle": text}))
            with self.subTest(text=text):
                self.assertIsNone(Gemma(transport=lambda _: body).suggest("check", []))
        for n in (1, 240):
            body = reply(json.dumps({"principle": "X" * n}))
            self.assertEqual(Gemma(transport=lambda _: body).suggest("check", []), "X" * n)

    def test_principle_rejects_non_json_duplicates_extra_fields_and_wrappers(self):
        for content in ('{"principle":"one","principle":"two"}', '{"principle":"one","op":"run"}',
                        '{"principle":NaN}', '{"principle":1e999}', '["entry"]', 'null', '{}',
                        '~~~json\n{"principle":"one"}\n~~~', '{"principle":"one"} {}'):
            with self.subTest(content=content):
                self.assertIsNone(Gemma(transport=lambda _: reply(content)).suggest("check", []))
