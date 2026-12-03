#!/usr/bin/env python3
"""ryshfan start: the child claude runs in the supervisor's own directory.

Run (from the rysh-fanout skill directory):
    python3 scripts/test_ryshfan_start_cwd.py

`##new stack` opens panes in the workspace root, not in the anchor pane's
directory. A supervisor working in another folder would get children in the
workspace root, which then load that folder's CLAUDE.md and memory instead of
the supervisor's. `start` therefore names the supervisor's directory (or
--cwd) on the `##claude` line, or — on a daemon without `##claude --cwd`, or
for a path the flag does not accept — moves the pane's shell there first.
"""

import os
import shlex
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ryshfan  # noqa: E402

PANE = {"id": "dddddddd-0000-0000-0000-000000000004", "name": "child", "meta": {},
        "self": False, "active": False, "program": "", "qid": "t1.l1.g1.p1"}


class StartCwd(unittest.TestCase):
    def setUp(self):
        self.cmds, self.execs = [], []
        self.tmp = tempfile.mkdtemp()
        self.has_cwd = True

        def rysh_exec(env, cmd, pane_id=None, timeout=30):
            self.execs.append((cmd, pane_id))
            if cmd.startswith("##claude"):
                return f"claude: started\n  session id : {PANE['id']}\n"
            return ""

        patches = [
            mock.patch.object(ryshfan, "rysh_exec", rysh_exec),
            mock.patch.object(ryshfan, "cmd_to_pane", lambda env, pane, command: self.cmds.append(command) or ""),
            mock.patch.object(ryshfan, "fanout_dir", lambda env: self.tmp),
            mock.patch.object(ryshfan, "daemon_claude_has_cwd", lambda env: self.has_cwd),
            mock.patch.object(ryshfan, "CWD_SETTLE", 0),
            mock.patch.object(ryshfan, "record_session", lambda *a, **k: None),
            mock.patch.object(ryshfan, "mark_prompted", lambda *a, **k: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def start(self, **kw):
        res = ryshfan.op_start({}, dict(PANE), "audit the parser", "", panes=[dict(PANE)], **kw)
        lines = [c for c, _ in self.execs if c.startswith("##claude")]
        self.assertEqual(len(lines), 1, self.execs)
        return res, lines[0]

    def test_child_starts_in_the_supervisor_directory(self):
        here = os.path.join(self.tmp, "myrepo")
        os.makedirs(here)
        old = os.getcwd()
        os.chdir(here)
        self.addCleanup(os.chdir, old)
        res, line = self.start()
        self.assertIn(f" --cwd {os.getcwd()} ", line)
        self.assertEqual(res["cwd"], os.getcwd())
        self.assertEqual(self.cmds, [], "nothing is typed into the pane when --cwd carries the directory")

    def test_cwd_override(self):
        res, line = self.start(cwd="/srv/other")
        self.assertIn(" --cwd /srv/other ", line)
        self.assertEqual(res["cwd_via"], "flag")

    def test_a_path_the_flag_refuses_goes_the_cd_way(self):
        here = os.path.join(self.tmp, "my repo")
        res, line = self.start(cwd=here)
        self.assertNotIn("--cwd", line)
        self.assertEqual(self.cmds, [f"cd {shlex.quote(here)}"],
                         "a path with a space is not a --cwd value: the pane's shell is moved first")
        self.assertEqual(res["cwd_via"], "cd")
        self.assertEqual(res["cwd"], here)

    def test_an_older_daemon_goes_the_cd_way(self):
        self.has_cwd = False
        res, line = self.start(cwd="/srv/other")
        self.assertNotIn("--cwd", line)
        self.assertEqual(self.cmds, ["cd /srv/other"])
        self.assertEqual(res["cwd_via"], "cd")

    def test_the_cd_is_typed_before_the_launch(self):
        self.has_cwd = False
        order = []
        with mock.patch.object(ryshfan, "cmd_to_pane", lambda env, pane, c: order.append(("cd", c)) or ""), \
             mock.patch.object(ryshfan, "rysh_exec", lambda env, c, pane_id=None, timeout=30:
                               order.append(("exec", c)) or f"session id : {PANE['id']}"):
            ryshfan.op_start({}, dict(PANE), "audit", "", panes=[dict(PANE)], cwd="/srv/other")
        kinds = [k for k, c in order if k == "cd" or c.startswith("##claude")]
        self.assertEqual(kinds, ["cd", "exec"])


if __name__ == "__main__":
    unittest.main()
