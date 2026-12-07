"""Tests for the JetOS capture connector. Run: python3 -m unittest -v (from this folder)."""
import base64
import hashlib
import json
import unittest
from datetime import datetime, timezone

import server

TOKEN = "t" * 64
TOKEN_SHA = hashlib.sha256(TOKEN.encode()).hexdigest()
FIXED_NOW = datetime(2026, 12, 6, 18, 30, 12, tzinfo=timezone.utc)


class FakeStore:
    """Mimics S3Store.put_new: create-only writes, like an S3 conditional put."""

    def __init__(self, fail_with=None):
        self.objects = {}
        self.fail_with = fail_with

    def put_new(self, key, body):
        if self.fail_with:
            raise self.fail_with
        if key in self.objects:
            raise server.Conflict(key)
        self.objects[key] = body


class FakeS3Client:
    def __init__(self, error_code=None):
        self.calls = []
        self.error_code = error_code

    def put_object(self, **kwargs):
        self.calls.append(kwargs)
        if self.error_code:
            err = Exception(self.error_code)
            err.response = {"Error": {"Code": self.error_code}}
            raise err


def event(body=None, token=TOKEN, method="POST", path="/mcp", b64=False):
    headers = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    raw = json.dumps(body) if body is not None else ""
    if b64:
        raw = base64.b64encode(raw.encode()).decode()
    return {"rawPath": path, "headers": headers, "body": raw, "isBase64Encoded": b64,
            "requestContext": {"http": {"method": method}}}


def rpc(method, params=None, msg_id=1):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def call(store, body, **kw):
    resp = server.handle(event(body, **kw), store, TOKEN_SHA, now=lambda: FIXED_NOW, rand_hex=lambda: "abc123")
    return resp, (json.loads(resp["body"]) if resp["body"] else None)


def capture_args(**args):
    return rpc("tools/call", {"name": "capture", "arguments": args})


class AuthTests(unittest.TestCase):
    """ISC-25: nothing happens without the user's token."""

    def test_missing_token_is_401_with_bearer_challenge(self):
        resp, _ = call(FakeStore(), rpc("tools/list"), token=None)
        self.assertEqual(resp["statusCode"], 401)
        self.assertIn("Bearer", resp["headers"]["www-authenticate"])

    def test_wrong_token_is_401_and_writes_nothing(self):
        store = FakeStore()
        resp, _ = call(store, capture_args(text="hi"), token="wrong")
        self.assertEqual(resp["statusCode"], 401)
        self.assertEqual(store.objects, {})

    def test_no_configured_hash_rejects_everything(self):
        resp = server.handle(event(rpc("tools/list")), FakeStore(), "")
        self.assertEqual(resp["statusCode"], 401)

    def test_token_forms_claude_may_send(self):
        for header in (f"Bearer {TOKEN}", TOKEN, f"bearer {TOKEN}", f"Bearer Bearer {TOKEN}"):
            self.assertTrue(server.token_ok(header, TOKEN_SHA), header)
        self.assertFalse(server.token_ok(f"Bearer {TOKEN}x", TOKEN_SHA))


class ProtocolTests(unittest.TestCase):
    def test_initialize_echoes_a_supported_version(self):
        _, body = call(FakeStore(), rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}))
        self.assertEqual(body["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(body["result"]["serverInfo"]["name"], "jetos-capture")
        self.assertIn("tools", body["result"]["capabilities"])

    def test_initialize_with_unknown_version_offers_newest(self):
        _, body = call(FakeStore(), rpc("initialize", {"protocolVersion": "1999-01-01"}))
        self.assertEqual(body["result"]["protocolVersion"], server.PROTOCOL_VERSIONS[0])

    def test_notification_gets_202_and_no_body(self):
        resp, body = call(FakeStore(), {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(resp["statusCode"], 202)
        self.assertIsNone(body)

    def test_ping(self):
        _, body = call(FakeStore(), rpc("ping"))
        self.assertEqual(body["result"], {})

    def test_unknown_method(self):
        _, body = call(FakeStore(), rpc("resources/list"))
        self.assertEqual(body["error"]["code"], -32601)

    def test_get_is_405(self):
        resp, _ = call(FakeStore(), None, method="GET")
        self.assertEqual(resp["statusCode"], 405)

    def test_other_paths_are_404(self):
        resp, _ = call(FakeStore(), rpc("ping"), path="/")
        self.assertEqual(resp["statusCode"], 404)

    def test_bad_json_is_parse_error(self):
        e = event()
        e["body"] = "{not json"
        resp = server.handle(e, FakeStore(), TOKEN_SHA)
        self.assertEqual(resp["statusCode"], 400)
        self.assertEqual(json.loads(resp["body"])["error"]["code"], -32700)

    def test_base64_body(self):
        _, body = call(FakeStore(), rpc("ping"), b64=True)
        self.assertEqual(body["result"], {})

    def test_batch(self):
        _, body = call(FakeStore(), [rpc("ping", msg_id=1), {"jsonrpc": "2.0", "method": "notifications/x"}, rpc("ping", msg_id=2)])
        self.assertEqual([r["id"] for r in body], [1, 2])


class ToolSurfaceTests(unittest.TestCase):
    """ISC-25: the only thing the connector can do is add a note."""

    def test_capture_is_the_only_tool(self):
        _, body = call(FakeStore(), rpc("tools/list"))
        self.assertEqual([t["name"] for t in body["result"]["tools"]], ["capture"])

    def test_unknown_tool_is_rejected(self):
        _, body = call(FakeStore(), rpc("tools/call", {"name": "delete", "arguments": {}}))
        self.assertEqual(body["error"]["code"], -32602)


class CaptureTests(unittest.TestCase):
    """ISC-12: a capture lands in the inbox and the receipt names it."""

    def test_capture_writes_note_and_returns_receipt(self):
        store = FakeStore()
        _, body = call(store, capture_args(text="Idea: a quiet mode for Ram", title="Ram idea", tags=["ram", "idea"]))
        result = body["result"]
        self.assertFalse(result["isError"])
        data = result["structuredContent"]
        self.assertEqual(data["receipt"], "cap-20261206-183012-abc123")
        self.assertEqual(data["key"], "inbox/2026/12/06/cap-20261206-183012-abc123.md")
        self.assertIn(data["receipt"], result["content"][0]["text"])
        note = store.objects[data["key"]].decode()
        self.assertTrue(note.startswith("---\nid: cap-20261206-183012-abc123\ncaptured_at: 2026-12-06T18:30:12Z\n"))
        self.assertIn('title: "Ram idea"', note)
        self.assertIn('tags: ["ram", "idea"]', note)
        self.assertTrue(note.rstrip().endswith("Idea: a quiet mode for Ram"))

    def test_frontmatter_cannot_be_broken_by_title(self):
        store = FakeStore()
        _, body = call(store, capture_args(text="x", title='a"\n---\nevil: true'))
        note = store.objects[body["result"]["structuredContent"]["key"]].decode()
        self.assertEqual(note.split("\n").count("---"), 2)

    def test_existing_key_is_never_overwritten(self):
        store = FakeStore()
        store.objects["inbox/2026/12/06/cap-20261206-183012-abc123.md"] = b"original"
        _, body = call(store, capture_args(text="second"))
        self.assertTrue(body["result"]["isError"])
        self.assertNotIn("structuredContent", body["result"])
        self.assertEqual(store.objects["inbox/2026/12/06/cap-20261206-183012-abc123.md"], b"original")

    def test_store_failure_returns_no_receipt(self):
        _, body = call(FakeStore(fail_with=RuntimeError("s3 down")), capture_args(text="x"))
        self.assertTrue(body["result"]["isError"])
        self.assertNotIn("Receipt", body["result"]["content"][0]["text"])

    def test_invalid_arguments_write_nothing(self):
        cases = [
            {},
            {"text": "   "},
            {"text": "x" * (server.MAX_TEXT + 1)},
            {"text": "x", "tags": ["has space"]},
            {"text": "x", "tags": ["t"] * (server.MAX_TAGS + 1)},
            {"text": "x", "title": "t" * (server.MAX_TITLE + 1)},
            {"text": "x", "path": "../etc"},
        ]
        for args in cases:
            store = FakeStore()
            _, body = call(store, capture_args(**args))
            self.assertTrue(body["result"]["isError"], args)
            self.assertEqual(store.objects, {}, args)


class S3StoreTests(unittest.TestCase):
    """ISC-25 at the S3 boundary: create-only writes, inside inbox/ only."""

    def test_put_is_conditional_create(self):
        client = FakeS3Client()
        server.S3Store("b", client).put_new("inbox/2026/12/06/x.md", b"hi")
        self.assertEqual(client.calls[0]["IfNoneMatch"], "*")
        self.assertEqual(client.calls[0]["Bucket"], "b")

    def test_precondition_failed_becomes_conflict(self):
        for code in ("PreconditionFailed", "ConditionalRequestConflict"):
            with self.assertRaises(server.Conflict):
                server.S3Store("b", FakeS3Client(code)).put_new("inbox/x.md", b"hi")

    def test_other_errors_propagate(self):
        with self.assertRaises(Exception) as ctx:
            server.S3Store("b", FakeS3Client("AccessDenied")).put_new("inbox/x.md", b"hi")
        self.assertNotIsInstance(ctx.exception, server.Conflict)

    def test_refuses_keys_outside_inbox(self):
        client = FakeS3Client()
        with self.assertRaises(ValueError):
            server.S3Store("b", client).put_new("auth/x.md", b"hi")
        self.assertEqual(client.calls, [])


if __name__ == "__main__":
    unittest.main()
