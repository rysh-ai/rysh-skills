#!/usr/bin/env python3
"""ryshfan start: a child is started with rysh's own verb, `##claude`, never a
typed `claude …` line.

Run (from the rysh-fanout skill directory):
    python3 scripts/test_ryshfan_claude_verb.py

`rysh exec --pane-id <child> -- '##claude …'` is what pins the session id to
the pane id, stamps agent.parent/kind/cwd/args for the restart sweep, applies
the `##claude account`, the sandbox, the agent limits and the environment
scrub. A `claude …` line typed into the pane's shell gets none of that.
"""

import ast
import os
import re
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ryshfan  # noqa: E402

PANE = {"id": "dddddddd-0000-0000-0000-000000000004", "name": "child", "meta": {},
        "self": False, "active": False, "program": "", "qid": "t1.l1.g1.p1"}
SID = PANE["id"]


def read(*parts):
    with open(os.path.join(HERE, *parts)) as fh:
        return fh.read()


class TheLine(unittest.TestCase):
    def test_shape(self):
        line = ryshfan.claude_start_line("--model opus", "/ws/a", "/ws/.rysh/p.txt")
        self.assertEqual(line, "##claude --fresh-session --cwd /ws/a --prompt-file /ws/.rysh/p.txt --model opus")

    def test_no_cwd_and_no_args(self):
        self.assertEqual(ryshfan.claude_start_line("", "", "/p"), "##claude --fresh-session --prompt-file /p")

    def test_resume_shape_has_no_fresh(self):
        self.assertEqual(ryshfan.claude_start_line("", "/d", "/p", fresh=False), "##claude --cwd /d --prompt-file /p")

    def test_cwd_flag_rule(self):
        for ok in ("/ws", "/ws/a.b_c-d/e"):
            self.assertTrue(ryshfan.cwd_flag_ok(ok), ok)
        for bad in ("", "rel/x", "/ws/my repo", "/ws/../x", "/ws/", "/ws/é", "/" + "a" * 600):
            self.assertFalse(ryshfan.cwd_flag_ok(bad), bad)


class TheLaunch(unittest.TestCase):
    def setUp(self):
        self.execs, self.typed = [], []
        self.reply = f"claude: started in pane {SID[:8]}\n  session id : {SID}\n"
        patches = [
            mock.patch.object(ryshfan, "rysh_exec", lambda env, c, pane_id=None, timeout=30:
                              self.execs.append((c, pane_id)) or self.reply),
            mock.patch.object(ryshfan, "cmd_to_pane", lambda env, pane, c: self.typed.append(c) or ""),
            mock.patch.object(ryshfan, "daemon_claude_has_cwd", lambda env: True),
            mock.patch.object(ryshfan, "CWD_SETTLE", 0),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_it_is_sent_to_the_child_pane_by_rysh_exec(self):
        res = ryshfan.claude_launch({}, dict(PANE), "--model opus", "/ws/a", "/ws/p.txt")
        self.assertEqual(self.execs, [("##claude --fresh-session --cwd /ws/a --prompt-file /ws/p.txt --model opus", SID)])
        self.assertEqual(self.typed, [])
        self.assertEqual(res["session_id"], SID, "the id is read from rysh's reply: it is the pane id")

    def test_a_refusal_is_fatal_in_rysh_words(self):
        self.reply = "claude: pane dddddddd is running bash; nothing was started and nothing was changed\n"
        with self.assertRaises(SystemExit):
            ryshfan.claude_launch({}, dict(PANE), "", "/ws", "/ws/p.txt")

    def test_no_session_id_means_no_start(self):
        self.reply = "something else entirely\n"
        with self.assertRaises(SystemExit):
            ryshfan.claude_launch({}, dict(PANE), "", "/ws", "/ws/p.txt")

    def test_the_prompt_path_is_absolute(self):
        old = os.getcwd()
        os.chdir("/")
        self.addCleanup(os.chdir, old)
        ryshfan.claude_launch({}, dict(PANE), "", "/ws", "p.txt")
        self.assertIn(" --prompt-file /p.txt", self.execs[0][0])


class SessionFlagsAreRefused(unittest.TestCase):
    def test_each_selector(self):
        for flag in ("--session-id 1234abcd-0000-1111-2222-333344445555", "--resume", "-r x", "--continue", "-c",
                     "--session-id=1234abcd-0000-1111-2222-333344445555"):
            with self.assertRaises(SystemExit, msg=flag):
                ryshfan.start_claude_args(flag, False)
            with self.assertRaises(SystemExit, msg=flag):
                ryshfan.start_claude_args(flag, True)


class NothingTypesClaude(unittest.TestCase):
    """No f-string or literal in ryshfan builds a `… claude <args>` shell line any more."""

    def test_no_shell_launch_string(self):
        tree = ast.parse(read("ryshfan.py"))
        hits = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and re.search(r"(^|[\s&;|])claude\s+\{", node.value) or \
                    isinstance(node, ast.JoinedStr) and any(
                        isinstance(v, ast.Constant) and re.search(r"(^|[\s&;|])claude\s*$", v.value)
                        for v in node.values):
                hits.append(ast.get_source_segment(read("ryshfan.py"), node))
        self.assertEqual(hits, [])

    def test_skill_md_says_so(self):
        text = read("..", "SKILL.md")
        self.assertIn("##claude", text)
        self.assertRegex(text, r"[Nn]ever (a )?typed?\b")


if __name__ == "__main__":
    unittest.main()
