"""A stand-in for LM Studio's /v1/embeddings: a real HTTP server on an ephemeral loopback port.

Its vectors model what the tests need to see. A prompt ("search_query: ...") gets QUERY. A note
("search_document: ...") gets the vector at the cosine `meaning` names for the first substring of its text found
there, else cosine 0. Text without a task prefix gets a vector orthogonal to both, so a dropped prefix shows up as
a lost meaning. Vectors are sent at 2.5 times unit length, so a client that skips normalizing gets them wrong.

    with FakeEmbedder() as fake:            # jetos_embed.URL points at it until the block ends
        fake.meaning["Tailscale key expiry"] = 0.8
"""
import json
import math
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import jetos_embed  # noqa: E402

DIMS = jetos_embed.DIMS


def along(cosine: float) -> list[float]:
    """The unit vector at this cosine from QUERY."""
    v = [0.0] * DIMS
    v[0], v[1] = cosine, math.sqrt(max(0.0, 1 - cosine * cosine))
    return v


QUERY = along(1.0)
UNPREFIXED = [0.0, 0.0, 1.0] + [0.0] * (DIMS - 3)


class FakeEmbedder:
    def __init__(self):
        self.meaning: dict[str, float] = {}
        self.requests: list[dict] = []   # each request's JSON body, in order
        self.reply = self.good           # texts -> (HTTP status, body bytes); swap it for a broken server
        self.delay = lambda texts: 0.0   # seconds to wait before answering this request
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                fake.requests.append(body)
                time.sleep(fake.delay(body["input"]))
                status, out = fake.reply(body["input"])
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                except OSError:
                    pass  # the client gave up waiting, which is what a timeout test wants

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.block_on_close = False
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1/embeddings"
        self._patch = mock.patch.object(jetos_embed, "URL", self.url)

    def vector(self, text: str) -> list[float]:
        if text.startswith(jetos_embed.QUERY):
            return QUERY
        if text.startswith(jetos_embed.DOCUMENT):
            for needle, cosine in self.meaning.items():
                if needle in text:
                    return along(cosine)
            return along(0.0)
        return UNPREFIXED

    def answer(self, texts) -> dict:
        return {"object": "list", "model": jetos_embed.MODEL,
                "data": [{"object": "embedding", "index": i, "embedding": [2.5 * x for x in self.vector(t)]}
                         for i, t in enumerate(texts)]}

    def good(self, texts):
        return 200, json.dumps(self.answer(texts)).encode()

    def texts(self) -> list[str]:
        """Every text the server was asked to embed, in order."""
        return [t for body in self.requests for t in body["input"]]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()
        self.server.shutdown()
        self.server.server_close()


def closed_port_url() -> str:
    """A loopback URL nothing listens on: connections are refused."""
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}/v1/embeddings"
