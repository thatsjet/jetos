"""Tests for the embedding client and its vector cache (ISA ISC-29, ISC-13). The model is fake_embedder.py's server
on an ephemeral loopback port, or a closed port; the cache lives in a temp state dir."""
import base64
import hashlib
import json
import math
import os
import struct
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jetos_embed as e  # noqa: E402
import jetos_memory  # noqa: E402
from fake_embedder import QUERY, FakeEmbedder, along, closed_port_url  # noqa: E402


def close(a, b, places=6):
    return len(a) == len(b) and all(abs(x - y) < 10 ** -places for x, y in zip(a, b))


class Embed(unittest.TestCase):
    def test_unit_vectors_come_back_in_order(self):
        with FakeEmbedder() as fake:
            fake.meaning["b"] = 0.5
            got = e.embed(["search_query: a", "search_document: b"], timeout=5)
        self.assertTrue(close(got[0], QUERY) and close(got[1], along(0.5)), "vectors are normalized, in order")
        self.assertEqual(fake.requests, [{"model": e.MODEL, "input": ["search_query: a", "search_document: b"]}])

    def test_an_answer_out_of_order_is_put_back_by_index(self):
        with FakeEmbedder() as fake:
            fake.meaning["b"] = 0.5
            fake.reply = lambda texts: (200, json.dumps({"data": fake.answer(texts)["data"][::-1]}).encode())
            got = e.embed(["search_query: a", "search_document: b"], timeout=5)
        self.assertTrue(close(got[0], QUERY) and close(got[1], along(0.5)))

    def test_nothing_listening_is_unavailable_at_once(self):
        start = time.monotonic()
        with mock.patch.object(e, "URL", closed_port_url()), self.assertRaises(e.Unavailable):
            e.embed(["search_query: a"], timeout=5)
        self.assertLess(time.monotonic() - start, 0.5)

    def test_a_slow_model_times_out(self):
        with FakeEmbedder() as fake:
            fake.delay = lambda texts: 3.0
            start = time.monotonic()
            with self.assertRaises(e.Unavailable):
                e.embed(["search_query: a"], timeout=0.3)
            self.assertLess(time.monotonic() - start, 1.5)

    def test_any_broken_answer_is_unavailable_never_partial(self):
        def data(vectors):
            return 200, json.dumps({"data": [{"index": i, "embedding": v} for i, v in enumerate(vectors)]}).encode()
        good = along(0.5)
        broken = {
            "HTTP 500": lambda texts: (500, b'{"error": "model not loaded"}'),
            "not JSON": lambda texts: (200, b"<html>busy</html>"),
            "no data": lambda texts: (200, b'{"object": "list"}'),
            "one vector short": lambda texts: data([good] * (len(texts) - 1)),
            "one vector extra": lambda texts: data([good] * (len(texts) + 1)),
            "one vector short, no indexes": lambda texts: (200, json.dumps(
                {"data": [{"embedding": good}] * (len(texts) - 1)}).encode()),
            "one vector extra, no indexes": lambda texts: (200, json.dumps(
                {"data": [{"embedding": good}] * (len(texts) + 1)}).encode()),
            "767 numbers": lambda texts: data([good[:-1]] * len(texts)),
            "NaN": lambda texts: (200, json.dumps({"data": [{"index": i, "embedding": [float("nan")] + good[1:]}
                                                            for i in range(len(texts))]}).encode()),
            "strings": lambda texts: data([["0.1"] * e.DIMS] * len(texts)),
            "booleans": lambda texts: data([[True] * e.DIMS] * len(texts)),
            "null": lambda texts: data([None] * len(texts)),
            "all zeros": lambda texts: data([[0.0] * e.DIMS] * len(texts)),
            "a number too big for a float": lambda texts: (200, ('{"data": [' + ",".join(
                '{"index": %d, "embedding": [%s]}' % (i, ",".join(["1" + "0" * 400] + ["0.5"] * (e.DIMS - 1)))
                for i in range(len(texts))) + "]}").encode()),
            "repeated index": lambda texts: (200, json.dumps({"data": [{"index": 0, "embedding": good}] *
                                                          len(texts)}).encode()),
        }
        with FakeEmbedder() as fake:
            for name, reply in broken.items():
                with self.subTest(name):
                    fake.reply = reply
                    with self.assertRaises(e.Unavailable):
                        e.embed(["search_query: a", "search_document: b"], timeout=5)

    def test_no_proxy_setting_can_send_a_prompt_elsewhere(self):
        with FakeEmbedder() as proxy:
            base = proxy.url.rsplit("/v1/", 1)[0]
            with FakeEmbedder() as model, mock.patch.dict(os.environ, {
                    "http_proxy": base, "HTTP_PROXY": base, "all_proxy": base, "ALL_PROXY": base, "no_proxy": ""}):
                e.embed(["search_query: private words"], timeout=5)
        self.assertEqual(proxy.requests, [])
        self.assertEqual(model.texts(), ["search_query: private words"])


class Cache(unittest.TestCase):
    """cosines() as the hook calls it, refresh() as `memory embed` does, against notes in a temp folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.notes_dir = os.path.join(self.tmp.name, "notes")
        self.state = os.path.join(self.tmp.name, "state")
        self.env = mock.patch.dict(os.environ, {"JETOS_STATE_DIR": self.state})
        self.env.start()
        self.write("tailscale", "# Tailscale key expiry\n\nServers need key expiry off.")
        self.write("pricing", "# Pricing\n\nPrice by safety team size.")
        self.write("radio", "# Mesh radio\n\nRepeaters and antennas.")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write(self, slug, text):
        os.makedirs(self.notes_dir, exist_ok=True)
        with open(os.path.join(self.notes_dir, f"{slug}.md"), "w") as f:
            f.write(text)

    def notes(self):
        return jetos_memory.load(self.notes_dir)

    def path(self, slug):
        return os.path.join(self.notes_dir, f"{slug}.md")

    @property
    def cache_file(self):
        return os.path.join(self.state, e.CACHE_FILE)

    def stored(self):
        with open(self.cache_file) as f:
            return json.load(f)

    def test_cosines_for_every_note(self):
        with FakeEmbedder() as fake:
            fake.meaning.update({"Tailscale": 0.8, "Pricing": 0.3})
            got = e.cosines(self.notes(), "is my server's key expiring?")
        self.assertEqual(set(got), {self.path("tailscale"), self.path("pricing"), self.path("radio")})
        self.assertAlmostEqual(got[self.path("tailscale")], 0.8, places=6)
        self.assertAlmostEqual(got[self.path("pricing")], 0.3, places=6)
        self.assertAlmostEqual(got[self.path("radio")], 0.0, places=6)

    def test_prompts_and_notes_carry_their_task_prefixes(self):
        with FakeEmbedder() as fake:
            e.cosines(self.notes(), "is my server's key expiring?")
        self.assertEqual(fake.texts()[0], "search_query: is my server's key expiring?")
        self.assertIn("search_document: Tailscale key expiry\nServers need key expiry off.", fake.texts())

    def test_the_cache_file_is_keyed_by_model_and_exact_text(self):
        with FakeEmbedder() as fake:
            fake.meaning["Tailscale"] = 0.8
            e.cosines(self.notes(), "anything")
        doc = self.stored()
        self.assertEqual((doc["model"], doc["dims"]), ("text-embedding-nomic-embed-text-v1.5", 768))
        text = "search_document: Tailscale key expiry\nServers need key expiry off."
        key = hashlib.sha256(("text-embedding-nomic-embed-text-v1.5\n" + text).encode()).hexdigest()
        vector = struct.unpack("<768f", base64.b64decode(doc["vectors"][key]))
        self.assertTrue(close(vector, along(0.8)))
        self.assertEqual(len(doc["vectors"]), 3)

    def test_a_long_note_is_embedded_from_its_first_4000_characters(self):
        self.write("long", "# Long\n\n" + "word " * 2000)
        with FakeEmbedder() as fake:
            e.cosines(self.notes(), "anything")
        long_text = [t for t in fake.texts() if t.startswith("search_document: Long\n")]
        self.assertEqual([len(t) for t in long_text], [4000])

    def test_a_second_prompt_embeds_only_the_prompt(self):
        with FakeEmbedder() as fake:
            fake.meaning["Tailscale"] = 0.8
            first = e.cosines(self.notes(), "one")
            fake.requests.clear()
            second = e.cosines(self.notes(), "two")
        self.assertEqual(fake.texts(), ["search_query: two"])
        self.assertEqual(first, second)

    def test_an_edited_note_is_embedded_again_and_its_old_vector_dropped(self):
        with FakeEmbedder() as fake:
            fake.meaning["Mesh radio"] = 0.2
            e.cosines(self.notes(), "one")
            self.write("radio", "# Mesh radio\n\nRepeaters, antennas, and Tailscale keys.")
            fake.meaning = {"Tailscale keys": 0.9}
            fake.requests.clear()
            got = e.cosines(self.notes(), "two")
        self.assertEqual(fake.texts(), ["search_query: two",
                                        "search_document: Mesh radio\nRepeaters, antennas, and Tailscale keys."])
        self.assertAlmostEqual(got[self.path("radio")], 0.9, places=6)
        self.assertEqual(len(self.stored()["vectors"]), 3)

    def test_a_deleted_notes_vector_is_pruned_on_the_next_write(self):
        with FakeEmbedder():
            e.cosines(self.notes(), "one")
            os.remove(self.path("pricing"))
            self.write("new", "# New\n\nA new note.")
            e.cosines(self.notes(), "two")
        keys = set(self.stored()["vectors"])
        _, wanted = e.note_keys(self.notes())
        self.assertEqual(keys, set(wanted))

    def test_another_models_cache_is_not_used(self):
        with FakeEmbedder() as fake:
            e.cosines(self.notes(), "one")
            fake.requests.clear()
            with mock.patch.object(e, "MODEL", "some-other-embedder"):
                e.cosines(self.notes(), "two")
            self.assertEqual(len(fake.texts()), 4)  # the prompt and all three notes again
            self.assertEqual(self.stored()["model"], "some-other-embedder")
            fake.requests.clear()
            e.cosines(self.notes(), "three")
            self.assertEqual(len(fake.texts()), 4)

    def test_a_corrupt_cache_is_treated_as_empty(self):
        with FakeEmbedder() as fake:
            e.cosines(self.notes(), "one")
            good = self.stored()
            key = next(iter(good["vectors"]))
            corruptions = {
                "not JSON": "{\"model\": ",
                "not an object": "[]",
                "vectors not an object": json.dumps({**good, "vectors": []}),
                "bad base64": json.dumps({**good, "vectors": {**good["vectors"], key: "!!!"}}),
                "short vector": json.dumps({**good, "vectors": {
                    **good["vectors"], key: base64.b64encode(struct.pack("<767f", *[0.1] * 767)).decode()}}),
                "NaN vector": json.dumps({**good, "vectors": {
                    **good["vectors"], key: base64.b64encode(struct.pack("<768f", *[math.nan] * 768)).decode()}}),
                "wrong dims": json.dumps({**good, "dims": 1024}),
            }
            for name, text in corruptions.items():
                with self.subTest(name):
                    with open(self.cache_file, "w") as f:
                        f.write(text)
                    fake.requests.clear()
                    got = e.cosines(self.notes(), "again")
                    self.assertEqual(len(got), 3)
                    self.assertEqual(len(fake.texts()), 4)
                    self.assertEqual(self.stored(), good)

    def test_a_failed_write_leaves_the_old_cache_whole(self):
        with FakeEmbedder():
            e.cosines(self.notes(), "one")
            before = self.stored()
            self.write("new", "# New\n\nA new note.")

            def dump_half(doc, f, **kw):
                f.write(json.dumps(doc)[:100])
                raise OSError("disk full")

            with mock.patch.object(e.json, "dump", dump_half):
                got = e.cosines(self.notes(), "two")
        self.assertEqual(len(got), 4)  # this prompt still gets its meaning
        self.assertEqual(self.stored(), before)
        self.assertEqual(os.listdir(self.state), [e.CACHE_FILE])

    def test_no_model_means_none_and_nothing_written(self):
        with mock.patch.object(e, "URL", closed_port_url()):
            self.assertIsNone(e.cosines(self.notes(), "one"))
        self.assertFalse(os.path.exists(self.cache_file))

    def test_backfill_stops_at_the_budget_and_keeps_what_it_made(self):
        for i in range(37):
            self.write(f"n{i:02d}", f"# Note {i}\n\nBody {i}.")
        with FakeEmbedder() as fake, mock.patch.object(e, "BUDGET", 0.6):
            fake.delay = lambda texts: 0.25 if texts[0].startswith("search_document: ") else 0.0
            start = time.monotonic()
            got = e.cosines(self.notes(), "one")
            took = time.monotonic() - start
            self.assertLess(took, 0.6 + 0.3)
            self.assertIn(len(got), (16, 32))  # whole batches only; 40 notes need three
            self.assertEqual(len(self.stored()["vectors"]), len(got))
            fake.delay = lambda texts: 0.0
            self.assertEqual(len(e.cosines(self.notes(), "two")), 40)

    def test_a_budget_spent_between_batches_starts_no_more(self):
        # A batch that ends after the deadline leaves no time for the next one: no request is sent with a timeout
        # of zero or less (a negative socket timeout raises ValueError, which would cost the prompt its meaning).
        for i in range(20):
            self.write(f"n{i:02d}", f"# Note {i}\n\nBody {i}.")
        _, wanted = e.note_keys(self.notes())
        cache = {}
        with FakeEmbedder() as fake:
            self.assertEqual(e.fill(cache, wanted, time.monotonic() - 1), 0)
            self.assertEqual(fake.requests, [])
        self.assertEqual(cache, {})

    def test_a_model_failure_midway_keeps_the_meaning_it_has(self):
        for i in range(17):
            self.write(f"n{i:02d}", f"# Note {i}\n\nBody {i}.")
        with FakeEmbedder() as fake:
            fake.reply = lambda texts: (500, b"{}") if len(fake.requests) > 2 else fake.good(texts)
            got = e.cosines(self.notes(), "one")
        self.assertEqual(len(got), 16)
        self.assertEqual(len(self.stored()["vectors"]), 16)

    def test_refresh_embeds_every_missing_note_and_counts(self):
        with FakeEmbedder() as fake:
            self.assertEqual(e.refresh(self.notes()), (3, 3))
            self.assertEqual(e.refresh(self.notes()), (0, 3))
        self.assertEqual(len(fake.texts()), 3)
        self.assertEqual(len(self.stored()["vectors"]), 3)

    def test_refresh_saves_what_it_made_before_a_failure(self):
        for i in range(17):
            self.write(f"n{i:02d}", f"# Note {i}\n\nBody {i}.")
        with FakeEmbedder() as fake:
            fake.reply = lambda texts: (500, b"{}") if len(fake.requests) > 1 else fake.good(texts)
            with self.assertRaises(e.Unavailable):
                e.refresh(self.notes())
        self.assertEqual(len(self.stored()["vectors"]), 16)

    def test_refresh_without_the_model_is_unavailable(self):
        with mock.patch.object(e, "URL", closed_port_url()), self.assertRaises(e.Unavailable):
            e.refresh(self.notes())

    def test_prompt_cosines_reads_the_cache_and_never_writes_it(self):
        with FakeEmbedder() as fake:
            fake.meaning["Tailscale"] = 0.8
            got = e.prompt_cosines(self.notes(), ["one", "two", "one"])
            self.assertFalse(os.path.exists(self.cache_file))
            e.refresh(self.notes())
            fake.requests.clear()
            again = e.prompt_cosines(self.notes(), ["one", "two"])
        self.assertEqual(fake.texts(), ["search_query: one", "search_query: two"])
        self.assertEqual(set(got), {"one", "two"})
        self.assertAlmostEqual(again["two"][self.path("tailscale")], 0.8, places=6)


if __name__ == "__main__":
    unittest.main()
