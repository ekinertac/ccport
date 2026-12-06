"""Tests for ccport.py: Claude Code record filtering, role merging and pi output shape.

Run: python3 -m unittest test_ccport.py
"""

import json
import os
import tempfile
import unittest

import ccport


def rec(type_, content, **extra):
    d = {"type": type_, "cwd": "/Users/x/Code/proj", "timestamp": "2026-12-05T19:12:22.214Z",
         "message": {"role": type_, "content": content}}
    d.update(extra)
    return json.dumps(d)


class ReadClaude(unittest.TestCase):
    def read(self, *lines):
        return ccport.read_claude(list(lines))

    def test_keeps_text_and_drops_tools_and_thinking(self):
        turns, cwd, _, _ = self.read(
            rec("user", "hello"),
            rec("assistant", [{"type": "thinking", "thinking": "hmm"}]),
            rec("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]),
            rec("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "big output"}]),
            rec("assistant", [{"type": "text", "text": "done"}]),
        )
        self.assertEqual([(r, t) for r, t, _ in turns], [("user", "hello"), ("assistant", "done")])
        self.assertEqual(cwd, "/Users/x/Code/proj")

    def test_merges_consecutive_same_role(self):
        turns, *_ = self.read(
            rec("assistant", [{"type": "text", "text": "a"}]),
            rec("assistant", [{"type": "text", "text": "b"}]),
        )
        self.assertEqual([(r, t) for r, t, _ in turns], [("assistant", "a\n\nb")])

    def test_skips_meta_compact_summary_harness_and_reminders(self):
        turns, *_ = self.read(
            rec("user", "skill body", isMeta=True),
            rec("user", "summary of earlier", isCompactSummary=True),
            rec("user", "<command-name>/rename</command-name>"),
            rec("user", [{"type": "text", "text": "[Request interrupted by user]"}]),
            rec("user", "<system-reminder>noise</system-reminder>"),
            rec("user", "real question<system-reminder>noise</system-reminder>"),
        )
        self.assertEqual([t for _, t, _ in turns], ["real question"])

    def test_non_message_records_and_title(self):
        turns, _, title, model = self.read(
            json.dumps({"type": "custom-title", "customTitle": "My title"}),
            json.dumps({"type": "system", "subtype": "compact_boundary"}),
            json.dumps({"type": "assistant", "timestamp": "2026-12-05T19:12:22.214Z",
                        "message": {"role": "assistant", "model": "claude-x",
                                    "content": [{"type": "text", "text": "hi"}]}}),
        )
        self.assertEqual(title, "My title")
        self.assertEqual(model, "claude-x")
        self.assertEqual(len(turns), 1)

    def test_image_becomes_placeholder(self):
        turns, *_ = self.read(rec("user", [{"type": "image", "source": {}}, {"type": "text", "text": "see"}]))
        self.assertEqual(turns[0][1], "[image omitted]\nsee")


class BuildPi(unittest.TestCase):
    def test_shape(self):
        turns = [("user", "q", "2026-12-05T19:12:22.214Z"), ("assistant", "a", "2026-12-05T19:12:23.000Z")]
        out = ccport.build_pi(turns, "/p", "T", "claude-x", "sid", "2026-12-06T00:00:00.000Z")
        self.assertEqual(out[0], {"type": "session", "version": 3, "id": "sid",
                                  "timestamp": "2026-12-06T00:00:00.000Z", "cwd": "/p"})
        self.assertIsNone(out[1]["parentId"])
        self.assertEqual(out[2]["parentId"], out[1]["id"])
        self.assertEqual(out[2]["message"]["stopReason"], "stop")
        self.assertEqual(out[1]["message"]["timestamp"], 1796497942214)  # 2026-12-05T19:12:22.214Z
        self.assertEqual(out[3], {"type": "session_info", "id": "00000002", "parentId": out[2]["id"],
                                  "timestamp": "2026-12-06T00:00:00.000Z", "name": "T"})

    def test_pi_dir(self):
        self.assertEqual(ccport.pi_dir_for("/Users/x/Code/traces"), "--Users-x-Code-traces--")


class Main(unittest.TestCase):
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "s.jsonl"), os.path.join(d, "out.jsonl")
            with open(src, "w") as f:
                f.write(rec("user", "hello") + "\n" + rec("assistant", [{"type": "text", "text": "hi"}]) + "\n")
            ccport.main([src, "-o", dst])
            lines = [json.loads(l) for l in open(dst)]
            self.assertEqual([l["type"] for l in lines], ["session", "message", "message"])


if __name__ == "__main__":
    unittest.main()
