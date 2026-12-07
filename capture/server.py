"""JetOS capture connector: a remote MCP server with one tool, `capture`, that saves a note to S3.

Runs as an AWS Lambda behind a Function URL. Claude (web, desktop and the phone app) calls it from
Anthropic's cloud with a fixed bearer token, entered once in claude.ai's custom-connector dialog.

What this file guarantees, each pinned by a test in test_server.py:
- Every /mcp request without the right token gets 401, and a missing token hash rejects everything.
- The only tool is `capture`. There is no read, list or delete.
- A note is written only under inbox/, only as a new object (S3 conditional put), and the receipt is
  returned only after S3 accepted the write.
- Logs carry the receipt and size, never the note's text.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timezone

SERVER_NAME = "jetos-capture"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # newest first
INBOX_PREFIX = "inbox/"
MAX_TEXT = 20_000
MAX_TITLE = 200
MAX_TAGS = 10
TAG_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

TOOL = {
    "name": "capture",
    "title": "Capture to JetOS",
    "description": (
        "Save a note to the user's JetOS inbox. Use when the user asks to capture, save or remember something. "
        "Show the user the receipt ID it returns."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "The note, in the user's words.", "minLength": 1, "maxLength": MAX_TEXT},
            "title": {"type": "string", "description": "Optional short title.", "maxLength": MAX_TITLE},
            "tags": {
                "type": "array",
                "description": "Optional tags: letters, digits, - or _.",
                "items": {"type": "string", "pattern": TAG_RE.pattern},
                "maxItems": MAX_TAGS,
            },
        },
        "required": ["text"],
        "additionalProperties": False,
    },
    "outputSchema": {
        "type": "object",
        "properties": {
            "receipt": {"type": "string"},
            "key": {"type": "string"},
            "captured_at": {"type": "string"},
            "chars": {"type": "integer"},
        },
        "required": ["receipt", "key", "captured_at", "chars"],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
}


class Conflict(Exception):
    """The object key already exists, so nothing was written."""


class S3Store:
    """Writes new objects under inbox/ and refuses to replace an existing one."""

    def __init__(self, bucket: str, client=None):
        self.bucket = bucket
        self._client = client

    def _s3(self):
        if self._client is None:
            import boto3  # present in the Lambda runtime; imported lazily so tests need no AWS SDK

            self._client = boto3.client("s3")
        return self._client

    def put_new(self, key: str, body: bytes) -> None:
        if not key.startswith(INBOX_PREFIX):
            raise ValueError(f"refusing to write outside {INBOX_PREFIX}: {key}")
        try:
            self._s3().put_object(
                Bucket=self.bucket,
                Key=key,
                Body=body,
                ContentType="text/markdown; charset=utf-8",
                IfNoneMatch="*",
            )
        except Exception as e:  # botocore ClientError, matched by code so tests need no botocore
            code = (getattr(e, "response", None) or {}).get("Error", {}).get("Code")
            if code in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise Conflict(key) from e
            raise


def token_ok(header: str | None, expected_sha256: str) -> bool:
    """True when the Authorization header carries the token whose SHA-256 is expected_sha256."""
    if not header or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256 or ""):
        return False
    value = header.strip()
    for _ in range(2):  # accept "Bearer <t>", plain "<t>", and a doubled prefix from a dialog that adds its own
        if value[:7].lower() == "bearer ":
            value = value[7:].strip()
    digest = hashlib.sha256(value.encode()).hexdigest()
    return hmac.compare_digest(digest, expected_sha256)


def _http(status: int, body=None, headers: dict | None = None) -> dict:
    out = {"statusCode": status, "headers": dict(headers or {})}
    if body is None:
        out["body"] = ""
    else:
        out["headers"]["content-type"] = "application/json"
        out["body"] = json.dumps(body)
    return out


def _rpc_result(msg_id, result) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _validate(args) -> str | None:
    if not isinstance(args, dict):
        return "Arguments must be an object."
    unknown = set(args) - {"text", "title", "tags"}
    if unknown:
        return f"Unknown argument(s): {', '.join(sorted(unknown))}."
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        return "text is required."
    if len(text) > MAX_TEXT:
        return f"text is longer than {MAX_TEXT} characters."
    title = args.get("title")
    if title is not None and (not isinstance(title, str) or len(title) > MAX_TITLE):
        return f"title must be text of at most {MAX_TITLE} characters."
    tags = args.get("tags")
    if tags is not None:
        if not isinstance(tags, list) or len(tags) > MAX_TAGS:
            return f"tags must be a list of at most {MAX_TAGS}."
        if not all(isinstance(t, str) and TAG_RE.fullmatch(t) for t in tags):
            return "Each tag may use only letters, digits, - and _ (up to 40 characters)."
    return None


def render_note(receipt: str, captured_at: str, args: dict) -> str:
    # String values are JSON-encoded, which is valid YAML, so no input can break the frontmatter.
    lines = ["---", f"id: {receipt}", f"captured_at: {captured_at}", "source: claude-connector"]
    if args.get("title"):
        lines.append(f"title: {json.dumps(args['title'])}")
    if args.get("tags"):
        lines.append(f"tags: {json.dumps(args['tags'])}")
    lines += ["---", "", args["text"].rstrip("\n"), ""]
    return "\n".join(lines)


def capture(args, store, now: datetime, rand_hex: str) -> dict:
    problem = _validate(args)
    if problem:
        return _tool_error(problem)
    receipt = f"cap-{now:%Y%m%d-%H%M%S}-{rand_hex}"
    key = f"{INBOX_PREFIX}{now:%Y/%m/%d}/{receipt}.md"
    captured_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        store.put_new(key, render_note(receipt, captured_at, args).encode())
    except Conflict:
        return _tool_error("A note with this receipt already exists, so nothing was saved. Try again.")
    except Exception as e:
        print(json.dumps({"event": "capture_failed", "error": type(e).__name__}))
        return _tool_error("Saving failed, so nothing was saved. Try again.")
    data = {"receipt": receipt, "key": key, "captured_at": captured_at, "chars": len(args["text"])}
    print(json.dumps({"event": "captured", "receipt": receipt, "chars": data["chars"]}))
    return {"content": [{"type": "text", "text": f"Saved to the JetOS inbox. Receipt: {receipt}"}],
            "structuredContent": data, "isError": False}


def dispatch(msg, store, now, rand_hex):
    """Answer one JSON-RPC message. Returns None for notifications."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid request")
    if "id" not in msg:
        return None  # notifications (initialized, cancelled, ...) need no answer
    msg_id, method, params = msg["id"], msg["method"], msg.get("params") or {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return _rpc_result(msg_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method == "ping":
        return _rpc_result(msg_id, {})
    if method == "tools/list":
        return _rpc_result(msg_id, {"tools": [TOOL]})
    if method == "tools/call":
        if params.get("name") != TOOL["name"]:
            return _rpc_error(msg_id, -32602, f"Unknown tool: {params.get('name')}")
        return _rpc_result(msg_id, capture(params.get("arguments") or {}, store, now(), rand_hex()))
    return _rpc_error(msg_id, -32601, f"Method not found: {method}")


def handle(event: dict, store, token_sha256: str, now=None, rand_hex=None) -> dict:
    """Handle one Lambda Function URL event (payload format 2.0)."""
    now = now or (lambda: datetime.now(timezone.utc))
    rand_hex = rand_hex or (lambda: secrets.token_hex(3))
    if event.get("rawPath", "/") != "/mcp":
        return _http(404, {"error": "not found"})
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if not token_ok(headers.get("authorization"), token_sha256):
        return _http(401, {"error": "unauthorized"}, {"www-authenticate": 'Bearer realm="jetos-capture"'})
    method = event.get("requestContext", {}).get("http", {}).get("method", "")
    if method != "POST":
        return _http(405, None, {"allow": "POST"})
    raw = event.get("body") or ""
    try:
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return _http(400, _rpc_error(None, -32700, "Parse error"))
    if isinstance(payload, list):
        replies = [r for r in (dispatch(m, store, now, rand_hex) for m in payload) if r is not None]
        return _http(200, replies) if replies else _http(202)
    reply = dispatch(payload, store, now, rand_hex)
    return _http(202) if reply is None else _http(200, reply)


_STORE = None


def lambda_handler(event, context):
    global _STORE
    if _STORE is None:
        _STORE = S3Store(os.environ["BUCKET"])
    return handle(event, _STORE, os.environ.get("TOKEN_SHA256", ""))
