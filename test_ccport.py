"""Tests for ccport.py: Claude Code record filtering, role merging and pi output shape.

Run: python3 -m unittest test_ccport.py
"""

import io
import json
import os
import tempfile
import unittest
import unittest.mock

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


class BuildOpencode(unittest.TestCase):
    TURNS = [("assistant", "orphan", "2026-12-05T19:12:21.000Z"),
             ("user", "q", "2026-12-05T19:12:22.214Z"),
             ("assistant", "a", "2026-12-05T19:12:22.214Z")]  # same ms as the user turn

    def build(self):
        return ccport.build_opencode(self.TURNS, "/p", None, "google", "gemini-3-flash", "1.19.0", 1796500000000)

    def test_shape(self):
        out = self.build()
        info = out["info"]
        self.assertTrue(info["id"].startswith("ses_"))
        self.assertEqual(info["title"], "Imported from Claude Code")
        self.assertEqual(info["directory"], "/p")
        msgs = out["messages"]
        # The leading assistant turn has no user to parent it, so it is dropped.
        self.assertEqual([m["info"]["role"] for m in msgs], ["user", "assistant"])
        user, asst = msgs[0]["info"], msgs[1]["info"]
        self.assertEqual(user["model"], {"providerID": "google", "modelID": "gemini-3-flash"})
        self.assertEqual(asst["parentID"], user["id"])
        self.assertEqual(msgs[1]["parts"][0]["messageID"], asst["id"])
        self.assertEqual(msgs[1]["parts"][0]["text"], "a")

    def test_ids_ascend_even_with_equal_timestamps(self):
        msgs = self.build()["messages"]
        ids = [m["info"]["id"] for m in msgs]
        self.assertEqual(ids, sorted(ids))
        self.assertLess(msgs[0]["info"]["time"]["created"], msgs[1]["info"]["time"]["created"])

    def test_id_format_matches_opencode(self):
        ids = ccport.OpencodeIds()
        a, b = ids.make("msg", 1000), ids.make("msg", 1000)
        self.assertEqual(len(a), len("msg_") + 26)
        self.assertLess(a, b)
        # Descending IDs sort newest first, like opencode session IDs.
        self.assertGreater(ids.make("ses", 1000, descending=True), ids.make("ses", 2000, descending=True))

    def test_model_arg(self):
        self.assertEqual(ccport.opencode_model("openrouter/anthropic/claude-x"),
                         ("openrouter", "anthropic/claude-x"))

    def test_model_falls_back_to_recent_state(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "model.json")
            with open(state, "w") as f:
                json.dump({"recent": [{"providerID": "openrouter", "modelID": "~deepseek/x"}]}, f)
            old = ccport.OPENCODE_CONFIG, ccport.OPENCODE_STATE_MODEL
            ccport.OPENCODE_CONFIG, ccport.OPENCODE_STATE_MODEL = os.path.join(d, "none.json"), state
            try:
                self.assertEqual(ccport.opencode_model(None), ("openrouter", "~deepseek/x"))
            finally:
                ccport.OPENCODE_CONFIG, ccport.OPENCODE_STATE_MODEL = old


class Main(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.dir.name, "s.jsonl")
        with open(self.src, "w") as f:
            f.write(rec("user", "hello") + "\n" + rec("assistant", [{"type": "text", "text": "hi"}]) + "\n")

    def tearDown(self):
        self.dir.cleanup()

    def test_version(self):
        with self.assertRaises(SystemExit) as e, \
                unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            ccport.main(["--version"])
        self.assertEqual(e.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"ccport {ccport.__version__}")

    def test_pi(self):
        dst = os.path.join(self.dir.name, "out.jsonl")
        ccport.main(["pi", self.src, "-o", dst])
        lines = [json.loads(l) for l in open(dst)]
        self.assertEqual([l["type"] for l in lines], ["session", "message", "message"])

    def test_opencode_file(self):
        dst = os.path.join(self.dir.name, "out.json")
        ccport.main(["opencode", self.src, "-o", dst, "--model", "google/gemini-3-flash"])
        data = json.load(open(dst))
        self.assertEqual(len(data["messages"]), 2)


if __name__ == "__main__":
    unittest.main()
