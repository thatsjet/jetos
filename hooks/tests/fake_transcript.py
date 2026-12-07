"""Small synthetic Claude Code transcripts for hook tests, in the shape Claude Code writes them (JSONL, one entry a
line): a typed prompt opens a turn, the assistant's tool_use blocks are answered by user-role tool_result blocks.
Every line here is made up; no test ever copies a real transcript."""
from __future__ import annotations

import json
import os


class Transcript:
    def __init__(self, prompt: str = "Fix the parser and run the tests."):
        self.entries: list = []
        self.calls = 0
        self.prompt(prompt)

    def prompt(self, text: str) -> "Transcript":
        """The user types: a new turn starts."""
        self.entries.append({"type": "user", "message": {"role": "user", "content": text},
                             "timestamp": f"2026-12-07T10:{len(self.entries) % 60:02d}:00Z"})
        return self

    def call(self, name: str, tool_input: dict, result: str = "ok", error: bool = False, answered: bool = True,
             sidechain: bool = False) -> "Transcript":
        self.calls += 1
        call_id = f"toolu_{self.calls:04d}"
        self.entries.append({"type": "assistant", "isSidechain": sidechain, "message": {
            "role": "assistant", "content": [{"type": "tool_use", "id": call_id, "name": name, "input": tool_input}]}})
        if answered:
            block = {"type": "tool_result", "tool_use_id": call_id, "content": result}
            if error:
                block["is_error"] = True
            self.entries.append({"type": "user", "isSidechain": sidechain,
                                 "message": {"role": "user", "content": [block]}})
        return self

    def edit(self, path: str, **kw) -> "Transcript":
        return self.call("Edit", {"file_path": path, "old_string": "a", "new_string": "b"},
                         result=kw.pop("result", f"The file {path} has been updated successfully."), **kw)

    def write_file(self, path: str, **kw) -> "Transcript":
        return self.call("Write", {"file_path": path, "content": "x = 1\n"},
                         result=kw.pop("result", f"File created successfully at: {path}"), **kw)

    def bash(self, command: str, output: str = "", **kw) -> "Transcript":
        return self.call("Bash", {"command": command, "description": "run"}, result=output, **kw)

    def agent(self, **kw) -> "Transcript":
        return self.call("Agent", {"description": "check the fix", "prompt": "Check it."},
                         result=kw.pop("result", "Done."), **kw)

    def say(self, text: str) -> "Transcript":
        self.entries.append({"type": "assistant", "message": {"role": "assistant",
                                                              "content": [{"type": "text", "text": text}]}})
        return self

    def raw(self, line: str) -> "Transcript":
        """A line written as is, for a transcript that isn't well formed."""
        self.entries.append(line)
        return self

    def save(self, folder: str, name: str = "transcript.jsonl") -> str:
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            for e in self.entries:
                f.write((e if isinstance(e, str) else json.dumps(e)) + "\n")
        return path


PYTEST_PASS = "....\n============================== 14 passed in 0.31s ==============================\n"
PYTEST_FAIL_PIPED = "FAILED tests/test_parser.py::test_empty - AssertionError\n===== 1 failed, 13 passed in 0.40s =====\n"
UNITTEST_PASS = "..........\n----------------------------------------------------------------------\nRan 12 tests in 0.084s\n\nOK\n"
UNITTEST_FAIL = ("F.........\n======================================================================\nFAIL: test_x (t.T.test_x)\n"
                 "----------------------------------------------------------------------\nRan 10 tests in 0.1s\n\n"
                 "FAILED (failures=1)\n")
JETOS_CHECK_PASS = "ok    hooks     18 hooks load, have tests, fail closed, and are installed\nok    tests     hooks 400\n"
JETOS_CHECK_FAIL = "ok    hooks     18 hooks load\nFAIL  tests     hooks 2 failed\n"
GO_PASS = "ok  \texample.com/parser\t0.012s\n"
JEST_PASS = "PASS src/parser.test.js\nTests:       9 passed, 9 total\n"
CARGO_PASS = "running 4 tests\ntest result: ok. 4 passed; 0 failed; 0 ignored\n"
BUN_PASS = " 7 pass\n 0 fail\n"
