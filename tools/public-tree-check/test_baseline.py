"""Tests for the published-history baseline: its file format, the checker's `--baseline` flag and the gate's rules that
every listed blob is published, is not in the candidate tree and still matches. Forbidden words are assembled at run
time. Standard library only.
Run: python3 -m unittest discover -s tools/public-tree-check
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

import test_tools as tt

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from public_tree_check import BASELINE_RULES, load_baseline
from release_gate import baseline_problems, published_blob_ids

COMMITTED = HERE / "published-baseline.json"
NAMED = f"// pasted from {tt.AI_NAME}\n"
PATH = "plugins/p/src/a.ts"


def entry(blob: str, rule: str = "ai-name", cls: str = "C1", path: str = PATH) -> dict:
    return {"blob": blob, "path": path, "rule": rule, "class": cls}


def data(*entries: dict) -> dict:
    return {"classes": {"C1": {"reason": "published fixtures named a vendor"}}, "entries": list(entries)}


class BaselineFile(tt.Base):
    def load(self, payload: dict):
        f = self.tmp / "b.json"
        f.write_text(json.dumps(payload))
        return load_baseline(str(f))

    def test_a_valid_file_loads(self) -> None:
        b = self.load(data(entry("a" * 40)))
        self.assertIn(("a" * 40, "ai-name"), b.entries)
        self.assertEqual(b.classes["C1"], "published fixtures named a vendor")

    def test_only_the_wording_rules_may_be_baselined(self) -> None:
        for rule in ("email", "home-path", "tailnet-host", "private-term", "process-narrative", "binary-blob"):
            with self.assertRaises(ValueError, msg=rule):
                self.load(data(entry("a" * 40, rule=rule)))

    def test_every_class_needs_a_reason_and_every_entry_a_class(self) -> None:
        with self.assertRaises(ValueError):
            self.load({"classes": {"C1": {"reason": " "}}, "entries": []})
        with self.assertRaises(ValueError):
            self.load({"classes": {"C1": {}}, "entries": []})
        with self.assertRaises(ValueError):
            self.load(data(entry("a" * 40, cls="C9")))

    def test_an_entry_names_a_full_blob_id_once(self) -> None:
        with self.assertRaises(ValueError):
            self.load(data(entry("abc123")))
        with self.assertRaises(ValueError):
            self.load(data(entry("a" * 40), entry("a" * 40)))

    def test_the_committed_baseline_is_valid_and_narrow(self) -> None:
        if not COMMITTED.exists():
            self.skipTest("no committed baseline")
        b = self.load(json.loads(COMMITTED.read_text()))
        self.assertTrue(all(rule in BASELINE_RULES for _, rule in b.entries))
        self.assertTrue(all(blob and len(blob) == 40 for blob, _ in b.entries))
        used = {e["class"] for e in b.entries.values()}
        self.assertEqual(used, set(b.classes), "a class nothing uses should be removed")

    def test_the_committed_baseline_names_no_blob_of_the_candidate_tree(self) -> None:
        if not COMMITTED.exists():
            self.skipTest("no committed baseline")
        top = subprocess.run(["git", "-C", str(HERE), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode != 0:
            self.skipTest("not inside a git checkout")
        tree = subprocess.run(
            ["git", "-C", top.stdout.strip(), "ls-tree", "-r", "HEAD"], capture_output=True, text=True
        )
        if tree.returncode != 0:
            self.skipTest("no HEAD commit")
        in_tree = {ln.split()[2] for ln in tree.stdout.splitlines()}
        b = self.load(json.loads(COMMITTED.read_text()))
        self.assertFalse({blob for blob, _ in b.entries} & in_tree)


class CheckerBaseline(tt.Base):
    """History holds a vendor-named file version that a later commit removed."""

    def setUp(self) -> None:
        super().setUp()
        self.repo.write(PATH, NAMED)
        self.repo.commit("Add")
        self.old = self.repo.git("rev-parse", f"HEAD:{PATH}").stdout.strip()
        self.repo.write(PATH, "export const ok = true;\n")
        self.repo.commit("Clean")

    def with_baseline(self, payload: dict, *extra: str) -> tuple[int, str]:
        f = self.tmp / "baseline.json"
        f.write_text(json.dumps(payload))
        return self.check("--baseline", str(f), *extra)

    def test_without_a_baseline_the_history_fails(self) -> None:
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("ai-name", out)

    def test_a_listed_history_blob_is_known_and_does_not_fail(self) -> None:
        rc, out = self.with_baseline(data(entry(self.old)))
        self.assertEqual(rc, 0, out)
        self.assertIn("known C1: 1 finding(s)", out)
        self.assertNotIn("FAIL", out)

    def test_the_same_text_in_an_unlisted_blob_fails(self) -> None:
        self.repo.write(PATH, NAMED + "// again\n")
        self.repo.commit("Again")
        self.repo.write(PATH, "export const ok = true;\n")
        self.repo.commit("Clean again")
        rc, out = self.with_baseline(data(entry(self.old)))
        self.assertEqual(rc, 1, out)
        self.assertIn("ai-name", out)

    def test_a_listed_blob_at_head_still_fails(self) -> None:
        self.repo.write(PATH, NAMED)
        self.repo.commit("Back")
        rc, out = self.with_baseline(data(entry(self.old)))
        self.assertEqual(rc, 1, out)
        self.assertIn("HEAD", out)

    def test_an_entry_for_another_rule_does_not_cover_the_finding(self) -> None:
        rc, out = self.with_baseline(data(entry(self.old, rule="provenance")))
        self.assertEqual(rc, 1, out)
        self.assertIn("ai-name", out)

    def test_an_entry_that_matches_nothing_fails_only_when_strict(self) -> None:
        stale = data(entry(self.old), entry("b" * 40))
        rc, out = self.with_baseline(stale)
        self.assertEqual(rc, 0, out)
        rc, out = self.with_baseline(stale, "--baseline-strict")
        self.assertEqual(rc, 1, out)
        self.assertIn("baseline-stale", out)

    def test_a_malformed_baseline_is_a_usage_error(self) -> None:
        rc, out = self.with_baseline(data(entry("a" * 40, rule="email")))
        self.assertEqual(rc, 2, out)


class PublishedByBlob(tt.Base):
    """A bare repository stands in for the published remote."""

    def setUp(self) -> None:
        super().setUp()
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True, env=tt.GIT_ENV)
        self.repo.git("remote", "add", "pub", str(self.remote))
        self.repo.write(PATH, NAMED)
        self.repo.commit("Published fixture")
        self.published = self.repo.git("rev-parse", f"HEAD:{PATH}").stdout.strip()
        self.repo.git("push", "-q", "pub", "main")
        self.repo.write(PATH, "export const ok = true;\n")
        self.repo.commit("Clean")
        self.repo.git("push", "-q", "pub", "main")
        self.head = self.repo.git("rev-parse", "HEAD").stdout.strip()

    def problems(self, *entries: dict, repo: Path | None = None) -> list[str]:
        f = self.tmp / "b.json"
        f.write_text(json.dumps(data(*entries)))
        return baseline_problems(repo or self.repo.root, self.head, load_baseline(str(f)), "pub")

    def test_a_published_blob_passes(self) -> None:
        self.assertEqual(self.problems(entry(self.published)), [])

    def test_the_blob_counts_as_published_when_an_unpublished_commit_carries_it_too(self) -> None:
        self.repo.git("checkout", "-q", "-b", "wip", "HEAD~1")
        self.repo.write("notes.txt", "wip\n")
        self.repo.commit("Unpublished work on top of the fixture")
        self.repo.git("checkout", "-q", "main")
        self.assertEqual(self.problems(entry(self.published)), [])

    def test_a_blob_only_in_an_unpublished_commit_fails(self) -> None:
        self.repo.git("checkout", "-q", "-b", "wip")
        self.repo.write(PATH, NAMED + "// local only\n")
        self.repo.commit("Local")
        local_only = self.repo.git("rev-parse", f"HEAD:{PATH}").stdout.strip()
        self.repo.git("checkout", "-q", "main")
        out = self.problems(entry(local_only))
        self.assertEqual(len(out), 1, out)
        self.assertIn("not reachable", out[0])

    def test_a_tag_that_exists_only_locally_does_not_publish_a_blob(self) -> None:
        self.repo.git("checkout", "-q", "-b", "wip")
        self.repo.write(PATH, NAMED + "// tagged locally\n")
        self.repo.commit("Tagged")
        tagged = self.repo.git("rev-parse", f"HEAD:{PATH}").stdout.strip()
        self.repo.git("tag", "v-local")
        self.repo.git("checkout", "-q", "main")
        self.assertIn("not reachable", self.problems(entry(tagged))[0])
        self.repo.git("push", "-q", "pub", "v-local")
        self.assertEqual(self.problems(entry(tagged)), [])

    def test_a_listed_blob_in_the_candidate_tree_fails(self) -> None:
        f = self.tmp / "b.json"
        f.write_text(json.dumps(data(entry(self.repo.git("rev-parse", "HEAD:README.md").stdout.strip()))))
        out = baseline_problems(self.repo.root, self.head, load_baseline(str(f)), "pub")
        self.assertTrue(any("candidate tree" in p for p in out), out)

    def test_a_shallow_clone_fails_closed(self) -> None:
        clone = self.tmp / "shallow"
        subprocess.run(
            ["git", "clone", "-q", "--depth", "1", f"file://{self.remote}", str(clone)], check=True, env=tt.GIT_ENV
        )
        self.assertEqual(len(self.problems(entry(self.published), repo=clone)), 1)
        self.assertIn("shallow", self.problems(entry(self.published), repo=clone)[0])

    def test_an_unreadable_remote_fails_closed(self) -> None:
        f = self.tmp / "b.json"
        f.write_text(json.dumps(data(entry(self.published))))
        out = baseline_problems(self.repo.root, self.head, load_baseline(str(f)), "nowhere")
        self.assertTrue(out)

    def test_a_remote_commit_missing_locally_is_an_error(self) -> None:
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True, env=tt.GIT_ENV)
        (other / "x.txt").write_text("x\n")
        subprocess.run(["git", "-C", str(other), "add", "x.txt"], check=True, env=tt.GIT_ENV)
        subprocess.run(["git", "-C", str(other), "commit", "-q", "-m", "More"], check=True, env=tt.GIT_ENV)
        subprocess.run(["git", "-C", str(other), "push", "-q", "origin", "main"], check=True, env=tt.GIT_ENV)
        with self.assertRaises(RuntimeError):
            published_blob_ids(self.repo.root, "pub")


class GateWithBaseline(tt.Base):
    """The whole gate with a baseline, against a bare repository that stands in for the published remote."""

    def test_the_baseline_lets_published_history_pass_but_never_head(self) -> None:
        if not tt.have_gitleaks():
            self.skipTest("gitleaks is required for this scenario")
        remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True, env=tt.GIT_ENV)
        self.repo.git("remote", "add", "pub", str(remote))
        self.repo.write(PATH, NAMED)
        self.repo.commit("Add")
        old = self.repo.git("rev-parse", f"HEAD:{PATH}").stdout.strip()
        self.repo.write(PATH, "export const ok = true;\n")
        self.repo.commit("Clean")
        self.repo.git("push", "-q", "pub", "main")
        f = self.tmp / "baseline.json"
        f.write_text(json.dumps(data(entry(old))))
        args = [
            sys.executable,
            str(tt.GATE),
            "--repo",
            str(self.repo.root),
            "--allowlist",
            str(self.allow),
            "--identity",
            tt.IDENTITY,
            "--baseline",
            str(f),
            "--published-remote",
            "pub",
        ]
        r = subprocess.run(args, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("known C1", r.stdout)
        # without the push the blob is not published: the gate fails
        self.repo.write(PATH, NAMED + "// later\n")
        self.repo.commit("Later")
        self.repo.write(PATH, "export const ok = true;\n")
        self.repo.commit("Clean later")
        later = self.repo.git("rev-parse", "HEAD~1:" + PATH).stdout.strip()
        f.write_text(json.dumps(data(entry(old), entry(later))))
        r = subprocess.run(args, capture_output=True, text=True, timeout=300)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("not reachable", r.stdout)


class GateIdentities(tt.Base):
    """A second identity is accepted on published commits only; new commits carry the primary identity."""

    EXTRA = "Second Author <second@example.com>"

    def setUp(self) -> None:
        super().setUp()
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True, env=tt.GIT_ENV)
        self.repo.git("remote", "add", "pub", str(self.remote))

    def commit_as_extra(self, rel: str, message: str) -> None:
        self.repo.write(rel, "export const ok = true;\n")
        self.repo.git("add", "-A", "-f")
        env = {
            **tt.GIT_ENV,
            "GIT_AUTHOR_NAME": "Second Author",
            "GIT_AUTHOR_EMAIL": "second@example.com",
            "GIT_COMMITTER_NAME": "Second Author",
            "GIT_COMMITTER_EMAIL": "second@example.com",
        }
        subprocess.run(
            ["git", "-C", str(self.repo.root), "commit", "-q", "-m", message], env=env, check=True, capture_output=True
        )

    def gate(self, *identities: str, repo: Path | None = None) -> subprocess.CompletedProcess:
        cmd = [
            sys.executable,
            str(tt.GATE),
            "--repo",
            str(repo or self.repo.root),
            "--allowlist",
            str(self.allow),
            "--published-remote",
            "pub",
        ]
        for i in identities:
            cmd += ["--identity", i]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=300)

    def need_gitleaks(self) -> None:
        if not tt.have_gitleaks():
            self.skipTest("gitleaks is required for this scenario")

    def test_an_old_published_commit_with_the_extra_identity_passes(self) -> None:
        self.need_gitleaks()
        self.commit_as_extra("plugins/p/src/a.ts", "Old")
        self.repo.git("push", "-q", "pub", "main")
        self.repo.write("plugins/p/src/b.ts", "export const b = 1;\n")
        self.repo.commit("New, primary identity")
        r = self.gate(tt.IDENTITY, self.EXTRA)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_new_commit_with_the_extra_identity_fails(self) -> None:
        self.need_gitleaks()
        self.repo.git("push", "-q", "pub", "main")
        self.commit_as_extra("plugins/p/src/a.ts", "New, extra identity")
        r = self.gate(tt.IDENTITY, self.EXTRA)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("identity", r.stdout)

    def test_without_the_extra_identity_the_old_commit_fails(self) -> None:
        self.need_gitleaks()
        self.commit_as_extra("plugins/p/src/a.ts", "Old")
        self.repo.git("push", "-q", "pub", "main")
        r = self.gate(tt.IDENTITY)
        self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_a_missing_remote_fails_closed_when_an_extra_identity_is_given(self) -> None:
        self.need_gitleaks()
        self.commit_as_extra("plugins/p/src/a.ts", "Old")
        self.repo.git("remote", "remove", "pub")
        r = self.gate(tt.IDENTITY, self.EXTRA)
        self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_a_shallow_clone_fails_closed_when_an_extra_identity_is_given(self) -> None:
        self.need_gitleaks()
        self.commit_as_extra("plugins/p/src/a.ts", "Old")
        self.repo.git("push", "-q", "pub", "main")
        clone = self.tmp / "shallow"
        subprocess.run(
            ["git", "clone", "-q", "--depth", "1", f"file://{self.remote}", str(clone)], check=True, env=tt.GIT_ENV
        )
        subprocess.run(["git", "-C", str(clone), "remote", "rename", "origin", "pub"], check=True, env=tt.GIT_ENV)
        r = self.gate(self.EXTRA, tt.IDENTITY, repo=clone)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("shallow", r.stdout)


class HistoricalWarnings(tt.Base):
    def test_a_historical_agent_word_warning_is_reported_with_and_without_a_baseline(self) -> None:
        self.repo.write(PATH, "// the agent writes here\n")
        self.repo.commit("Add")
        self.repo.write(PATH, "export const ok = true;\n")
        self.repo.commit("Clean")
        rc, plain = self.check()
        self.assertEqual(rc, 0, plain)
        self.assertIn("warn agent-word", plain)
        f = self.tmp / "baseline.json"
        f.write_text(json.dumps(data()))
        rc, with_baseline = self.check("--baseline", str(f))
        self.assertEqual(rc, 0, with_baseline)
        self.assertIn("warn agent-word", with_baseline)
        self.assertEqual(
            [ln for ln in plain.splitlines() if ln.startswith("warn")],
            [ln for ln in with_baseline.splitlines() if ln.startswith("warn")],
        )


if __name__ == "__main__":
    unittest.main()
