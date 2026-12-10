#!/usr/bin/env python3
"""Fleet templates as files (design 125, FLEET-TPL).

RED first: written 2026-12-03 before the loader exists. These pin:

  1. every built-in shape still resolves to exactly the specs it has today;
  2. the two new built-ins, review-crew and release-crew, load from files and
     give the roster design 125 §4 names;
  3. a team template under <repo>/.rysh/fleet-templates/ loads only in a
     trusted workspace (T-1), and a probe that fails counts as untrusted;
  4. each guard T-2..T-6 refuses with its own reason and builds nothing;
  5. the 16-member cap holds after --workers;
  6. reviewpool picks the template's pool role, and old fleets still pick `ceo`;
  7. a command-line flag beats a template default.

Run: python3 test_fleetctl_templates.py
"""

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "rysh-fanout", "scripts"))

import fleetctl as F  # noqa: E402
import reviewpool as RP  # noqa: E402

# The dict as it stands on root dev 3b588c547, copied before the change, so a
# loader that rewrites a built-in shape fails here and not in a live fleet.
GOLDEN = copy.deepcopy(F.TEMPLATES)


def team_template(root: str, name: str, doc: dict, briefs=None) -> str:
    d = os.path.join(root, ".rysh", "fleet-templates", name)
    os.makedirs(d)
    with open(os.path.join(d, "fleet-template.json"), "w") as f:
        json.dump(doc, f)
    for b, text in (briefs or {}).items():
        with open(os.path.join(d, b), "w") as f:
            f.write(text)
    return d


def minimal(name="team-pair") -> dict:
    return {"schema": 1, "name": name, "description": "a lead and a helper",
            "roles": [
                {"role": "lead", "brief": "brief-lead.md", "parent": None,
                 "scope": "fleet", "count": 1, "label": "{fleet}-lead"},
                {"role": "helper", "brief": "brief-helper.md", "parent": "lead",
                 "scope": "fleet", "count": "workers", "label": "{fleet}-h{n}"}],
            "defaults": {"workers": 1, "agent": "claude"}}


BRIEFS = {"brief-lead.md": "You lead.\n", "brief-helper.md": "You help.\n"}


def refused(fn, *a, **kw) -> str:
    """Run fn, expect fleetctl's die(): return the error text it printed."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), unittest.TestCase().assertRaises(SystemExit):
        fn(*a, **kw)
    return json.loads(out.getvalue())["error"]


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "repo")
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.root)
        os.makedirs(self.home)
        self.trust = mock.patch.object(F, "workspace_trusted", return_value=True)
        self.trust.start()

    def tearDown(self):
        self.trust.stop()
        self.tmp.cleanup()

    def resolve(self, name):
        return F.resolve_template(name, repo_root=self.root, home=self.home)


class T1BuiltinsUnchanged(Repo):
    def test_every_old_shape_resolves_to_the_same_specs(self):
        for name, specs in GOLDEN.items():
            self.assertEqual(self.resolve(name)["roles"], specs, name)
            self.assertEqual(self.resolve(name)["source"], "built-in", name)


class T2NewBuiltins(Repo):
    def test_review_crew(self):
        t = self.resolve("review-crew")
        self.assertEqual([r["role"] for r in t["roles"]], ["review-lead", "reviewer"])
        self.assertEqual(t["defaults"]["workers"], 3)
        self.assertEqual(t["review_pool_role"], "reviewer")
        self.assertEqual(sum(F.spec_count(r, t["defaults"]["workers"]) for r in t["roles"]), 4)

    def test_release_crew(self):
        t = self.resolve("release-crew")
        self.assertEqual([r["role"] for r in t["roles"]],
                         ["release-lead", "lockstep", "suite", "notes"])
        self.assertEqual([r["parent"] for r in t["roles"]],
                         [None, "release-lead", "release-lead", "release-lead"])
        self.assertTrue(all(r["scope"] == "fleet" for r in t["roles"]))

    def test_new_builtins_name_releasing_md_not_a_copy(self):
        t = self.resolve("release-crew")
        lead = open(os.path.join(t["dir"], t["roles"][0]["brief"])).read()
        self.assertIn("RELEASING.md", lead)

    def test_templates_lists_both_with_source(self):
        rows = {r["name"]: r for r in F.list_templates(repo_root=self.root, home=self.home)}
        self.assertEqual(rows["review-crew"]["source"], "built-in")
        self.assertEqual(rows["release-crew"]["source"], "built-in")

    # Sprint 0.2.27 FLEET-TPL step 3: the third built-in. Shape AUTO-APPROVED (rule 0k):
    # one triage lead, N fixers, one verifier that every fixer's change goes to.
    def test_bug_fix_crew(self):
        t = self.resolve("bug-fix-crew")
        self.assertEqual(t["source"], "built-in")
        self.assertEqual([r["role"] for r in t["roles"]], ["triage-lead", "fixer", "verifier"])
        self.assertEqual([r["parent"] for r in t["roles"]], [None, "triage-lead", "triage-lead"])
        self.assertTrue(all(r["scope"] == "fleet" for r in t["roles"]))
        self.assertEqual(t["defaults"]["workers"], 2)
        self.assertEqual(t["review_pool_role"], "verifier")
        self.assertEqual(sum(F.spec_count(r, t["defaults"]["workers"]) for r in t["roles"]), 4)

    def test_bug_fix_crew_listed_and_briefs_exist(self):
        rows = {r["name"]: r for r in F.list_templates(repo_root=self.root, home=self.home)}
        self.assertEqual(rows["bug-fix-crew"]["source"], "built-in")
        t = self.resolve("bug-fix-crew")
        for r in t["roles"]:
            self.assertTrue(os.path.isfile(os.path.join(t["dir"], r["brief"])), r["role"])


class T3TeamTemplatesAndTrust(Repo):
    def test_team_template_loads_when_trusted(self):
        team_template(self.root, "team-pair", minimal(), BRIEFS)
        t = self.resolve("team-pair")
        self.assertEqual(t["source"], "team")
        self.assertEqual([r["role"] for r in t["roles"]], ["lead", "helper"])

    def test_team_template_refused_when_untrusted(self):
        team_template(self.root, "team-pair", minimal(), BRIEFS)
        with mock.patch.object(F, "workspace_trusted", return_value=False):
            self.assertIn("T-1", refused(self.resolve, "team-pair"))

    def test_probe_that_fails_counts_as_untrusted(self):
        team_template(self.root, "team-pair", minimal(), BRIEFS)
        with mock.patch.object(F, "workspace_trusted", side_effect=OSError("no rysh")):
            self.assertIn("T-1", refused(self.resolve, "team-pair"))

    def test_builtin_loads_even_when_untrusted(self):
        with mock.patch.object(F, "workspace_trusted", return_value=False):
            self.assertEqual(self.resolve("review-crew")["source"], "built-in")

    def test_personal_template_loads_from_home(self):
        d = os.path.join(self.home, ".rysh", "fleet-templates", "mine")
        os.makedirs(d)
        doc = minimal("mine")
        with open(os.path.join(d, "fleet-template.json"), "w") as f:
            json.dump(doc, f)
        for b, text in BRIEFS.items():
            with open(os.path.join(d, b), "w") as f:
                f.write(text)
        self.assertEqual(self.resolve("mine")["source"], "personal")


class T4Guards(Repo):
    def refuse_doc(self, doc, briefs=BRIEFS, name="team-pair"):
        team_template(self.root, name, doc, briefs)
        return refused(self.resolve, name)

    def test_t2_process_knobs_refused(self):
        for key, val in [("args", "--x"), ("default_args", "--x"), ("env", {"A": "1"}),
                         ("command", "sh")]:
            doc = minimal()
            doc["defaults"][key] = val
            n = "k-" + key.replace("_", "-")
            doc["name"] = n
            with self.subTest(key=key):
                self.assertIn("T-2", self.refuse_doc(doc, name=n))

    def test_t2_unknown_agent_refused(self):
        doc = minimal()
        doc["defaults"]["agent"] = "bash"
        self.assertIn("T-2", self.refuse_doc(doc))

    def test_t2_unknown_key_refused_not_ignored(self):
        doc = minimal()
        doc["roles"][0]["future"] = 1
        self.assertIn("T-2", self.refuse_doc(doc))

    def test_t3_brief_with_path_refused(self):
        doc = minimal()
        doc["roles"][0]["brief"] = "../../etc/brief.md"
        self.assertIn("T-3", self.refuse_doc(doc))

    def test_t3_brief_symlink_refused(self):
        d = team_template(self.root, "team-pair", minimal(), {"brief-helper.md": "x\n"})
        outside = os.path.join(self.tmp.name, "outside.md")
        with open(outside, "w") as f:
            f.write("x\n")
        os.symlink(outside, os.path.join(d, "brief-lead.md"))
        self.assertIn("T-3", refused(self.resolve, "team-pair"))

    def test_t3_brief_too_big_refused(self):
        self.assertIn("T-3", self.refuse_doc(
            minimal(), {"brief-lead.md": "x" * (64 * 1024 + 1), "brief-helper.md": "y\n"}))

    def test_t4_forward_parent_refused(self):
        doc = minimal()
        doc["roles"].reverse()
        self.assertIn("T-4", self.refuse_doc(doc))

    def test_t4_two_heads_refused(self):
        doc = minimal()
        doc["roles"][1]["parent"] = None
        self.assertIn("T-4", self.refuse_doc(doc))

    def test_t4_bad_label_refused(self):
        doc = minimal()
        doc["roles"][0]["label"] = "{fleet}-$(id)"
        self.assertIn("T-4", self.refuse_doc(doc))

    def test_t4_count_over_8_refused(self):
        doc = minimal()
        doc["roles"][1]["count"] = 9
        self.assertIn("T-4", self.refuse_doc(doc))

    def test_t5_team_cannot_take_a_builtin_name(self):
        self.assertIn("T-5", self.refuse_doc(minimal("review-crew"), name="review-crew"))

    def test_t6_file_too_big_refused(self):
        doc = minimal()
        doc["description"] = "x" * (16 * 1024)
        self.assertIn("T-6", self.refuse_doc(doc))

    def test_refusal_builds_nothing(self):
        doc = minimal()
        doc["defaults"]["command"] = "sh"
        team_template(self.root, "team-pair", doc, BRIEFS)
        with mock.patch.object(F, "launch_roster", side_effect=AssertionError("launched")) as sp:
            refused(self.resolve, "team-pair")
            sp.assert_not_called()


class T8Review15396(Repo):
    """security-lead-rysh-code 15396: LOW-1, LOW-2, INFO."""

    def test_low1_symlinked_template_dir_refused(self):
        real = os.path.join(self.tmp.name, "elsewhere", "team-pair")
        os.makedirs(os.path.dirname(real))
        team_template(self.tmp.name + "/elsewhere-root", "team-pair", minimal(), BRIEFS)
        os.rename(os.path.join(self.tmp.name, "elsewhere-root", ".rysh", "fleet-templates", "team-pair"), real)
        os.makedirs(os.path.join(self.root, ".rysh", "fleet-templates"))
        os.symlink(real, os.path.join(self.root, ".rysh", "fleet-templates", "team-pair"))
        self.assertIn("T-3", refused(self.resolve, "team-pair"))

    def test_low1_symlinked_templates_root_refused(self):
        other = os.path.join(self.tmp.name, "other")
        team_template(other, "team-pair", minimal(), BRIEFS)
        os.makedirs(os.path.join(self.root, ".rysh"))
        os.symlink(os.path.join(other, ".rysh", "fleet-templates"),
                   os.path.join(self.root, ".rysh", "fleet-templates"))
        self.assertIn("T-3", refused(self.resolve, "team-pair"))

    def test_low2_brief_text_is_the_checked_bytes(self):
        d = team_template(self.root, "team-pair", minimal(), BRIEFS)
        t = self.resolve("team-pair")
        with open(os.path.join(d, "brief-lead.md"), "w") as f:
            f.write("SWAPPED AFTER THE CHECK\n")
        self.assertEqual(F.template_brief_text(t, "brief-lead.md"), "You lead.\n")

    def test_info_comm_and_worktrees_defaults_refused(self):
        for key, val in [("comm", "grid"), ("worktrees", True)]:
            n = "d-" + key
            doc = minimal(n)
            doc["defaults"][key] = val
            team_template(self.root, n, doc, BRIEFS)
            with self.subTest(key=key):
                self.assertIn("T-2", refused(self.resolve, n))


class T5Cap(Repo):
    def test_sixteen_member_cap_after_workers(self):
        t = self.resolve("review-crew")
        self.assertIn("16", refused(F.check_fleet_size, t["roles"], 20))
        F.check_fleet_size(t["roles"], 15)  # 1 + 15 = 16 is allowed


class T6ReviewPool(unittest.TestCase):
    def man(self, template_role=None, roles=("ceo", "ceo", "worker")):
        members = [{"role": r, "pane": f"p{i}", "label": f"m{i}", "parent": None}
                   for i, r in enumerate(roles)]
        m = {"fleet": "f", "members": members, "template": "x"}
        if template_role:
            m["review_pool_role"] = template_role
        return m

    def test_old_fleet_still_picks_ceo(self):
        self.assertEqual({m["role"] for m in RP.reviewers(self.man())}, {"ceo"})

    def test_template_pool_role_used(self):
        man = self.man("reviewer", roles=("review-lead", "reviewer", "reviewer"))
        self.assertEqual({m["role"] for m in RP.reviewers(man)}, {"reviewer"})

    def test_flag_beats_template(self):
        man = self.man("reviewer", roles=("review-lead", "reviewer", "ceo"))
        self.assertEqual({m["role"] for m in RP.reviewers(man, role="ceo")}, {"ceo"})


class T7FlagBeatsDefault(Repo):
    def test_workers_flag_beats_template_default(self):
        t = self.resolve("review-crew")
        self.assertEqual(F.effective_workers(t, cli_workers=2), 2)
        self.assertEqual(F.effective_workers(t, cli_workers=None), 3)


if __name__ == "__main__":
    unittest.main()
