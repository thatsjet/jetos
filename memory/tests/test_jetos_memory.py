"""Tests for memory search, recall with meaning, and the core budget (ISA ISC-29). Fixture notes are written to a
temp dir, and the embedding model is a fake server on loopback (fake_embedder.py) or a closed port."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jetos_embed  # noqa: E402
import jetos_memory as m  # noqa: E402
from fake_embedder import FakeEmbedder, closed_port_url  # noqa: E402

NOTES = {
    "Ideas/pi-sentinel.md": ('---\ntitle: "Always-on topology: Garage mini plus one read-only Pi sentinel"\n---\n\n'
                             "# Always-on topology\n\nThe Garage mini is the engine room. One Raspberry Pi with "
                             "a read-only SD card watches it and wakes it."),
    "Ideas/tailscale-expiry.md": ("# Tailscale key expiry on servers\n\nAlways-on servers need Tailscale key expiry "
                                  "disabled, plus a health check that warns before a device key expires."),
    "Ideas/pricing.md": ("# Price by safety team size\n\nPricing follows the size of the safety team, not the "
                         "congregation. Incremental prices are set per team-size step."),
    "People/rich.md": "# Rich Jones\n\nFounder and chair of a ministry Acme supports.",
    "README.md": "# Knowledge\n\nThis folder holds notes about pricing and everything else.",
    "plain-note.md": "No title here, just text about mesh radios.",
}


class Corpus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        for rel, text in NOTES.items():
            path = os.path.join(self.tmp.name, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        self.notes = m.load(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def slugs(self, hits):
        return [os.path.splitext(os.path.basename(h[1].path))[0] for h in hits]


class Parsing(Corpus):
    def test_titles_come_from_frontmatter_then_heading_then_filename(self):
        titles = {os.path.basename(n.path): n.title for n in self.notes}
        self.assertEqual(titles["pi-sentinel.md"], "Always-on topology: Garage mini plus one read-only Pi sentinel")
        self.assertEqual(titles["pricing.md"], "Price by safety team size")
        self.assertEqual(titles["plain-note.md"], "plain note")

    def test_readmes_and_the_core_are_not_notes(self):
        self.assertNotIn("README.md", [os.path.basename(n.path) for n in self.notes])

    def test_tokens_drop_stopwords_and_stem(self):
        self.assertEqual(m.tokens("The prices are pricing"), ["pric", "pric"])
        self.assertEqual(m.tokens("go ahead"), ["ahead"])


class Search(Corpus):
    def test_the_matching_note_ranks_first(self):
        self.assertEqual(self.slugs(m.search(self.notes, "is the pi in garage still watching the mini?"))[0],
                         "pi-sentinel")
        self.assertEqual(self.slugs(m.search(self.notes, "tailscale key expired on the server"))[0],
                         "tailscale-expiry")

    def test_recall_needs_two_matched_words_and_the_score(self):
        self.assertEqual(m.recall(self.notes, "push"), [])
        self.assertEqual(m.recall(self.notes, "pricing", min_score=0), [])
        hits = m.recall(self.notes, "set incremental prices by safety team size", min_score=0)
        self.assertEqual(self.slugs(hits)[0], "pricing")

    def test_the_score_floor_keeps_weak_two_word_matches_out(self):
        query = "set incremental prices by safety team size"
        self.assertEqual(m.recall(self.notes, query), [])  # this tiny corpus scores below the real floor
        self.assertTrue(m.recall(self.notes, query, min_score=0))

    def test_a_title_match_outranks_the_same_words_in_a_body(self):
        root = os.path.join(self.tmp.name, "weight")
        os.makedirs(root)
        with open(os.path.join(root, "a.md"), "w") as f:
            f.write("# Mesh radio setup\n\nLong notes about antennas, power budgets, towers and coverage maps.")
        with open(os.path.join(root, "b.md"), "w") as f:
            f.write("# Misc\n\nmesh radio")
        self.assertEqual(self.slugs(m.search(m.load(root), "mesh radio"))[0], "a")

    def test_results_come_best_first(self):
        hits = m.search(self.notes, "always-on servers tailscale key expiry pi sentinel garage mini", k=5)
        self.assertGreater(len(hits), 1)
        self.assertEqual([h[0] for h in hits], sorted((h[0] for h in hits), reverse=True))

    def test_an_empty_corpus_or_query_finds_nothing(self):
        self.assertEqual(m.search([], "pricing"), [])
        self.assertEqual(m.search(self.notes, "the and of"), [])

    def test_first_sentence_is_short(self):
        self.assertEqual(m.first_sentence("**Bold** start. Second sentence."), "Bold start.")
        self.assertTrue(m.first_sentence("word " * 40).endswith("..."))


class Names(Corpus):
    """People are notes (D12): a person's full name in the prompt brings back their note even at a modest score."""

    def test_a_full_name_is_recalled_even_below_the_score_floor(self):
        self.assertEqual(self.slugs(m.recall(self.notes, "who is rich jones?", min_score=999)), ["rich"])

    def test_a_first_name_alone_is_not_enough(self):
        self.assertEqual(m.recall(self.notes, "who is rich?", min_score=999), [])

    def test_single_word_titles_never_match_by_name(self):
        path = os.path.join(self.tmp.name, "Research", "floci.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write("# Floci\n\nAn emulator we evaluated.")
        notes = m.load(self.tmp.name)
        self.assertEqual(m.names_in("is floci any good?", notes), [])
        self.assertEqual([n.title for n in m.names_in("see the plain note", notes)], ["plain note"])

    def test_name_hits_respect_k_and_do_not_duplicate(self):
        prompt = "rich jones price by safety team size"
        hits = m.recall(self.notes, prompt, k=1, min_score=0)
        self.assertEqual(len(hits), 1)
        both = self.slugs(m.recall(self.notes, prompt, k=3, min_score=0))
        self.assertEqual(len(both), len(set(both)))
        self.assertIn("rich", both)


class Meaning(Corpus):
    """With cosines, a note that has a vector needs some keyword overlap (BM25 >= 5, one word) and a close meaning
    (cosine >= 0.69). In this corpus "tailscale key expired on the server" scores 8.24 for the Tailscale note, under
    the keyword floor of 12 and over the meaning floor of 5; "pricing" scores 1.81 for the pricing note."""

    def path(self, slug):
        return next(n.path for n in self.notes if os.path.basename(n.path) == f"{slug}.md")

    def recall(self, prompt, cosines, **kw):
        return self.slugs(m.recall(self.notes, prompt, cosines={self.path(s): c for s, c in cosines.items()}, **kw))

    def test_keyword_overlap_and_close_meaning_together_bring_a_note_back(self):
        prompt = "tailscale key expired on the server"
        self.assertEqual(m.recall(self.notes, prompt), [])  # keywords alone miss it
        self.assertEqual(self.recall(prompt, {"tailscale-expiry": 0.8}), ["tailscale-expiry"])

    def test_close_meaning_alone_is_not_enough(self):
        self.assertEqual(self.recall("pricing", {"pricing": 0.99}), [])

    def test_keyword_overlap_alone_is_not_enough(self):
        self.assertEqual(self.recall("tailscale key expired on the server", {"tailscale-expiry": 0.6}), [])
        query = "set incremental prices by safety team size"
        self.assertEqual(self.recall(query, {"pricing": 0.68}, min_score=0), [])  # keywords would take it

    def test_the_floors_are_inclusive(self):
        self.assertEqual(self.recall("tailscale key expired on the server", {"tailscale-expiry": 0.69}),
                         ["tailscale-expiry"])
        with mock.patch.object(m, "MEANING_MIN_BM25", 8.24):
            self.assertEqual(self.recall("tailscale key expired on the server", {"tailscale-expiry": 0.8}),
                             ["tailscale-expiry"])
        with mock.patch.object(m, "MEANING_MIN_BM25", 8.25):
            self.assertEqual(self.recall("tailscale key expired on the server", {"tailscale-expiry": 0.8}), [])

    def test_closest_meaning_comes_first(self):
        prompt = "always-on servers tailscale key expiry pi sentinel garage mini"  # BM25: tailscale 10.04, pi 9.44
        self.assertEqual(self.recall(prompt, {"tailscale-expiry": 0.75, "pi-sentinel": 0.9}),
                         ["pi-sentinel", "tailscale-expiry"])
        self.assertEqual(self.recall(prompt, {"tailscale-expiry": 0.75, "pi-sentinel": 0.9}, k=1), ["pi-sentinel"])

    def test_a_note_without_a_vector_yet_is_judged_by_keywords_after_the_meaning_hits(self):
        prompt = "always-on servers tailscale key expiry pi sentinel garage mini"
        self.assertEqual(self.recall(prompt, {}, min_score=0), ["tailscale-expiry", "pi-sentinel"])
        self.assertEqual(self.recall("tailscale key expired on the server", {}), [])  # 8.24, under the floor of 12
        self.assertEqual(self.recall(prompt, {"pi-sentinel": 0.7}, min_score=0), ["pi-sentinel", "tailscale-expiry"])

    def test_a_full_name_still_fills_a_free_slot(self):
        self.assertEqual(self.recall("who is rich jones?", {"rich": 0.1}), ["rich"])
        prompt = "rich jones and tailscale key expiry on servers"
        self.assertEqual(self.recall(prompt, {"tailscale-expiry": 0.8, "rich": 0.1}), ["tailscale-expiry", "rich"])
        self.assertEqual(self.recall(prompt, {"tailscale-expiry": 0.8, "rich": 0.1}, k=1), ["tailscale-expiry"])

    def test_hits_keep_their_shape(self):
        (score, note, matched), = m.recall(self.notes, "tailscale key expired on the server",
                                           cosines={self.path("tailscale-expiry"): 0.8})
        self.assertEqual((score, note.path, matched),
                         (8.24, self.path("tailscale-expiry"), ["expir", "key", "server", "tailscale"]))


class Eval(Corpus):
    def test_eval_counts_hits_and_noise(self):
        cases = [{"prompt": "set incremental prices by safety team size", "expect": ["pricing"]},
                 {"prompt": "push", "expect": []}]
        with mock.patch.object(m, "RECALL_MIN_SCORE", 0):
            r = m.run_eval(self.notes, cases)
        self.assertEqual((r["hit"], r["positives"], r["false"], r["negatives"]), (1, 1, 0, 1))

    def test_eval_with_meaning(self):
        tailscale = next(n.path for n in self.notes if n.path.endswith("tailscale-expiry.md"))
        cases = [{"prompt": "tailscale key expired on the server", "expect": ["tailscale-expiry"]},
                 {"prompt": "is the pi in garage still watching the mini?", "expect": []}]
        cosines = {cases[0]["prompt"]: {tailscale: 0.8}, cases[1]["prompt"]: {}}
        r = m.run_eval(self.notes, cases, cosines)
        self.assertEqual((r["hit"], r["false"]), (1, 0))


class Cli(Corpus):
    """`memory eval` and `memory embed` against a fake LM Studio (fake_embedder.py) or a closed port."""

    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {"JETOS_MEMORY_DIR": self.tmp.name, "JETOS_STATE_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def write_cases(self, cases):
        os.makedirs(os.path.join(self.tmp.name, "evals"), exist_ok=True)
        with open(os.path.join(self.tmp.name, "evals", "recall.jsonl"), "w") as f:
            f.writelines(json.dumps(c) + "\n" for c in cases)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = m.main([*argv, "--corpus", self.tmp.name])
        return code, out.getvalue(), err.getvalue()

    def test_eval_without_the_model_reports_keywords_only_and_passes(self):
        self.write_cases([{"prompt": "tailscale key expired on the server", "expect": ["tailscale-expiry"]}])
        with mock.patch.object(jetos_embed, "URL", closed_port_url()):
            code, out, _ = self.run_cli("eval")
        self.assertEqual(code, 0, out)
        self.assertIn("keywords:\nrecall: 0 of 1 prompts", out)
        self.assertIn("keywords+meaning: not run. The embedding model can't be reached", out)
        self.assertNotIn("keywords+meaning:\n", out)

    def test_eval_passes_when_meaning_does_at_least_as_well(self):
        self.write_cases([{"prompt": "tailscale key expired on the server", "expect": ["tailscale-expiry"]},
                          {"prompt": "push", "expect": []}])
        with FakeEmbedder() as fake:
            fake.meaning["Tailscale key expiry"] = 0.8
            code, out, _ = self.run_cli("eval")
        self.assertEqual(code, 0, out)
        self.assertIn("keywords:\nrecall: 0 of 1 prompts brought back an expected note in the top 3\n"
                      "quiet:  1 of 1 unrelated prompts got nothing\n", out)
        self.assertIn("keywords+meaning:\nrecall: 1 of 1 prompts brought back an expected note in the top 3\n"
                      "quiet:  1 of 1 unrelated prompts got nothing\n", out)

    def test_eval_fails_when_meaning_loses_a_hit(self):
        self.write_cases([{"prompt": "set incremental prices by safety team size", "expect": ["pricing"]}])
        with FakeEmbedder() as fake, mock.patch.object(m, "RECALL_MIN_SCORE", 0):
            fake.meaning["Price by safety team size"] = 0.3
            code, out, _ = self.run_cli("eval")
        self.assertEqual(code, 1, out)

    def test_eval_fails_when_meaning_adds_noise(self):
        self.write_cases([{"prompt": "tailscale key expired on the server", "expect": []}])
        with FakeEmbedder() as fake:
            fake.meaning["Tailscale key expiry"] = 0.8
            code, out, _ = self.run_cli("eval")
        self.assertEqual(code, 1, out)
        self.assertIn("noise:  'tailscale key expired on the server' got ['tailscale-expiry']", out)

    def test_eval_never_writes_the_cache(self):
        self.write_cases([{"prompt": "push", "expect": []}])
        with FakeEmbedder():
            self.run_cli("eval")
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, jetos_embed.CACHE_FILE)))

    def test_embed_fills_the_cache_once(self):
        with FakeEmbedder() as fake:
            self.assertEqual(self.run_cli("embed")[:2], (0, "embedded 5 notes; 5 of 5 notes have a vector\n"))
            self.assertEqual(self.run_cli("embed")[:2], (0, "embedded 0 notes; 5 of 5 notes have a vector\n"))
        self.assertEqual(len(fake.texts()), 5)

    def test_embed_without_the_model_fails(self):
        with mock.patch.object(jetos_embed, "URL", closed_port_url()):
            code, out, err = self.run_cli("embed")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("lms server start", err)


class Core(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"JETOS_MEMORY_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write_core(self, text):
        with open(os.path.join(self.tmp.name, "core.md"), "w") as f:
            f.write(text)

    def test_no_core(self):
        self.assertEqual(m.core_text(), (None, 0))

    def test_within_budget_loads_whole(self):
        self.write_core("# Core\n\n- Rule one.\n- Rule two.")
        text, total = m.core_text()
        self.assertEqual((text, total), ("# Core\n\n- Rule one.\n- Rule two.", 8))

    def test_over_budget_keeps_whole_lines_from_the_top(self):
        self.write_core("\n".join(f"- rule {i} " + "word " * 18 for i in range(30)))
        text, total = m.core_text()
        self.assertEqual(total, 630)
        self.assertLessEqual(len(text.split()), m.CORE_BUDGET)
        self.assertTrue(text.startswith("- rule 0 "))
        self.assertTrue(all(line.startswith("- rule ") for line in text.split("\n")))

    def test_cli_core_reports_budget(self):
        self.write_core("word " * 301)
        self.assertEqual(m.main(["core"]), 1)
        self.write_core("word " * 10)
        self.assertEqual(m.main(["core"]), 0)


if __name__ == "__main__":
    unittest.main()
