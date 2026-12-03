#!/usr/bin/env python3
"""The agent-exec env scrub (formerly the static CLEAN_ENV list, which gained 5
AWS names).

Run (from the rysh-fleet skill directory):  python3 scripts/test_clean_env_aws.py

ryshfan no longer carries the list: `clean_env(env, kind)` asks the DAEMON's own
binary (`env["bin"]`) for it. claude gets `<bin> exec-clean --agent claude --`
(the full rule), codex the generated `exec-clean --print-static` prefix (exact
names only, until codex is verified), and a binary that predates exec-clean the
legacy static list. `ryshfan.CLEAN_ENV` stays an attribute (PEP 562) for
existing importers.

FAKE values only, in environments built FROM SCRATCH (the parent's environment
is never copied, so no real value can enter). No stub is named like a tool or
put on PATH.

A claude member is no longer started by a typed shell line at all: fleetctl
sends `##claude …` to the pane (rysh exec --pane-id) and the daemon applies
its own exec-clean. The second class checks exactly that. clean_env stays for
codex, which is still typed.
"""

import importlib.util
import os
import shlex
import sys
import tempfile
import types
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
RYSHFAN = os.path.join(HERE, "..", "..", "rysh-fanout", "scripts", "ryshfan.py")

OLD_8 = ["CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH",
         "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID",
         "CLAUDE_SESSION_ID", "CLAUDE_PID", "CLAUDE_EFFORT"]
NEW_5 = ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_DEFAULT_REGION",
         "S3_ENDPOINT_URL", "AWS_SESSION_TOKEN"]
SYS_PATH = "/usr/bin:/bin"
PANE_ID = "0e9c1ea0-0416-4419-8000-000000000038"


def _load_real_ryshfan():
    """The real ryshfan.py under a private name; it has no import-time side effects."""
    spec = importlib.util.spec_from_file_location("ryshfan__clean_env_real", RYSHFAN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


REAL = _load_real_ryshfan()


def _write(path, body):
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755)


class CleanEnvChoosesByBinary(unittest.TestCase):
    """Which prefix clean_env types, decided by what the daemon binary can do."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        REAL._STATIC_PREFIX.clear()
        # an OLD binary: no exec-clean subcommand (exits 2, as rysh does for an unknown command)
        self.old = os.path.join(self.tmp.name, "rysh-old-stub")
        _write(self.old, "#!/bin/sh\necho 'unknown command' >&2\nexit 2\n")
        # a NEW binary: answers --print-static with a generated list (names only)
        self.new = os.path.join(self.tmp.name, "rysh-new-stub")
        _write(self.new, '#!/bin/sh\n[ "$1 $2" = "exec-clean --print-static" ] && { echo "env -u FAKE_A -u FAKE_B"; exit 0; }\nexit 2\n')

    def tearDown(self):
        REAL._STATIC_PREFIX.clear()
        self.tmp.cleanup()

    def test_legacy_list_is_unchanged_for_an_old_binary(self):
        self.assertEqual(REAL.clean_env({"bin": self.old}, "claude"),
                         "env " + " ".join("-u " + n for n in OLD_8 + NEW_5))
        self.assertEqual(REAL.clean_env({"bin": self.old}, "codex"), REAL._LEGACY_CLEAN_ENV)

    def test_new_binary_claude_uses_exec_clean(self):
        self.assertEqual(REAL.clean_env({"bin": self.new}, "claude"),
                         f"{shlex.quote(self.new)} exec-clean --agent claude --")

    def test_new_binary_codex_uses_the_generated_static_prefix(self):
        # codex is not verified yet: exact names only, and they come FROM THE BINARY
        self.assertEqual(REAL.clean_env({"bin": self.new}, "codex"), "env -u FAKE_A -u FAKE_B")

    def test_no_value_in_any_prefix(self):
        for b in (self.old, self.new):
            for k in ("claude", "codex"):
                p = REAL.clean_env({"bin": b}, k)
                self.assertNotIn("=", p)
                self.assertNotIn("FAKE-", p)

    def test_clean_env_attribute_still_resolves(self):
        # the recovery scripts read R.CLEAN_ENV; with no daemon reachable it is the legacy list
        orig = REAL.discover
        REAL.discover = lambda s: (_ for _ in ()).throw(SystemExit("no daemon in a test"))
        try:
            self.assertEqual(REAL.CLEAN_ENV, REAL._LEGACY_CLEAN_ENV)
        finally:
            REAL.discover = orig


class TheClaudeLaunchIsNotAShellString(unittest.TestCase):
    """fleetctl.start_agent starts a claude with rysh's own verb: a `##claude …`
    line sent to the child pane by `rysh exec --pane-id`. The environment scrub
    is then the daemon's own (exec-clean inside rysh), not a prefix typed into a
    shell — so there is no spawn string to run under `sh -c` any more, and the
    test is that NO such string reaches the pane."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.fanout = os.path.join(t, "fanout")
        self.launch = os.path.join(t, "launch")
        for d in (self.fanout, self.launch):
            os.mkdir(d)
        R = types.ModuleType("ryshfan")
        R.__dict__.update({k: v for k, v in vars(REAL).items() if not k.startswith("__")})
        self.typed, self.sent = [], []
        R.cmd_to_pane = lambda env, pane, command: (self.typed.append(command), "recorded")[1]
        R.fanout_dir = lambda env: self.fanout
        # claude_launch's globals are REAL's: patch the real module's seams
        for name, value in (("rysh_exec", self._rysh_exec), ("cmd_to_pane", R.cmd_to_pane),
                            ("daemon_claude_has_cwd", lambda env: True), ("CWD_SETTLE", 0)):
            patcher = unittest.mock.patch.object(REAL, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        sys.path.insert(0, HERE)
        from fleetctl_testing import load_fleetctl_with_stub
        self.fleetctl = load_fleetctl_with_stub(R, "fleetctl__test_clean_env_aws")

    def _rysh_exec(self, env, command, pane_id=None, timeout=30):
        self.sent.append((command, pane_id))
        return f"session id : {pane_id}\n" if command.startswith("##claude") else ""

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_claude_word_is_typed_into_the_pane(self):
        res = self.fleetctl.start_agent({"workspace": self.launch, "fanout": self.fanout, "bin": "rysh"},
                                        {"id": PANE_ID, "name": "t"}, "fake prompt",
                                        self.launch, "--dangerously-skip-permissions",
                                        agent="claude", fleet="t")
        self.assertEqual(self.typed, [], "nothing is typed into the pane's shell")
        lines = [c for c, _ in self.sent if c.startswith("##claude")]
        self.assertEqual(len(lines), 1, self.sent)
        self.assertEqual(self.sent[-1][1], PANE_ID, "sent to the child pane: rysh exec --pane-id")
        self.assertNotRegex(lines[0], r"(^|[\s;&|])claude\s", lines[0])
        self.assertNotIn("exec-clean", lines[0], "the scrub is rysh's, applied inside the daemon")
        self.assertNotIn("env -u", lines[0])
        self.assertEqual(res["session_id"], PANE_ID)


if __name__ == "__main__":
    unittest.main(verbosity=2)
