#!/usr/bin/env python3
"""The publication gate: everything that must hold before a repository is published, in one command.

It fails closed. A missing tool, an error, an unsupported entry or a finding anywhere makes it exit non-zero; it never
prints success after skipping a step.

  1. one candidate commit is resolved (default HEAD) and used for everything below; the index and the working tree are
     ignored, and uncommitted changes are reported but never part of anything;
  2. public_tree_check.py on the original repository: the candidate tree and every commit reachable from any ref;
  3. gitleaks on the original repository's complete history (every ref), because the allowlisted-path checks do not
     look for credentials;
  4. a fresh single-commit export of the candidate commit (modes and symlinks kept), compared entry by entry (paths,
     blob ids, modes) against the allowlisted entries of the candidate;
  5. public_tree_check.py, gitleaks (history) and gitleaks (the exported files, without git) on that exact artifact.

--baseline accepts findings of the two wording rules in file versions that are already published, by exact blob id.
It applies to the repository's history step only: never to the candidate tree and never to the export. The gate checks
that every listed blob is reachable from a head or tag of the published remote (read live with `git ls-remote`), that
none is in the candidate tree, and that every entry still matches something. It needs a full clone and fails closed in
a shallow one.

gitleaks is required. Findings show rule and location but never the matched text.

Usage: release_gate.py --repo DIR --allowlist FILE ([--identity "Name <email>"]... | uses git user.name/user.email)
                       [--commit REF] [--private-terms FILE] [--binary-allow FILE] [--exempt FILE] [--keep-export DIR]
                       [--baseline FILE [--published-remote NAME]]
Exit codes: 0 every step passed, 1 a step failed, 2 usage or missing tool.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from public_tree_check import DENY_GLOBS, Baseline, glob_to_re, load_baseline, load_lines, ls_tree


def run(cmd: list[str], label: str) -> bool:
    print(f"== {label}", flush=True)
    r = subprocess.run(cmd)
    if r.returncode != 0:
        print(f"FAIL {label} (exit {r.returncode})", flush=True)
        return False
    return True


def gitleaks(repo_or_dir: Path, label: str, *, history: bool) -> bool:
    cmd = ["gitleaks", "detect", "--source", str(repo_or_dir), "--no-banner", "--redact", "--exit-code", "1"]
    if history:
        cmd += ["--log-opts", "--all"]
    else:
        cmd += ["--no-git"]
    return run(cmd, f"gitleaks: {label}")


def entries_of(repo: Path, commit: str, allow: list, deny: list) -> dict[str, tuple[str, str]]:
    out = {}
    for e in ls_tree(str(repo), commit):
        if any(a.match(e.path) for a in allow) and not any(d.match(e.path) for d in deny):
            out[e.path] = (e.mode, e.sha)
    return out


def is_shallow(repo: Path) -> bool:
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--is-shallow-repository"], capture_output=True, text=True)
    return r.stdout.strip() != "false"


def published_tips(repo: Path, remote: str) -> list[str]:
    """The commits the remote's heads and tags point at right now (`git ls-remote`). Raises RuntimeError when the remote
    cannot be read, lists nothing, or lists a commit that is not present locally (run `git fetch` first)."""
    r = subprocess.run(
        ["git", "-C", str(repo), "ls-remote", "--heads", "--tags", remote], capture_output=True, text=True
    )
    if r.returncode != 0:
        raise RuntimeError(f"git ls-remote {remote}: {r.stderr.strip()}")
    tips = sorted({ln.split("\t")[0] for ln in r.stdout.splitlines() if ln.strip()})
    if not tips:
        raise RuntimeError(f"remote {remote} lists no heads or tags")
    for sha in tips:
        if subprocess.run(["git", "-C", str(repo), "cat-file", "-e", sha], capture_output=True).returncode != 0:
            raise RuntimeError(f"{remote} lists {sha[:10]}, which is not in this clone: run git fetch {remote}")
    return tips


def _reachable(repo: Path, tips: list[str], *args: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-list", *args, "--stdin"],
        input="\n".join(tips) + "\n",
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        raise RuntimeError(f"git rev-list: {out.stderr.strip()}")
    return [ln for ln in out.stdout.splitlines() if ln.strip()]


def published_blob_ids(repo: Path, remote: str) -> set[str]:
    """Blob ids reachable from the heads and tags the remote lists right now. Publication is decided by blob, never by
    the commit a finding is labelled with."""
    return {ln.split(" ", 1)[0] for ln in _reachable(repo, published_tips(repo, remote), "--objects")}


def published_commit_ids(repo: Path, remote: str) -> set[str]:
    """Commits reachable from the heads and tags the remote lists right now. Fails closed in a shallow clone, where
    reachability cannot be proven."""
    if is_shallow(repo):
        raise RuntimeError("published commits cannot be determined in a shallow clone: use a full clone")
    return set(_reachable(repo, published_tips(repo, remote)))


def baseline_problems(repo: Path, commit: str, baseline: Baseline, remote: str) -> list[str]:
    """Gate rules 3 and 4 for the baseline: shallow clones fail closed, no listed blob is in the candidate tree, and
    every listed blob is published."""
    if is_shallow(repo):
        return ["the baseline cannot be verified in a shallow clone: use a full clone"]
    problems = []
    tree = {e.sha for e in ls_tree(str(repo), commit)}
    for blob, rule in sorted(baseline.entries):
        if blob in tree:
            problems.append(f"baseline entry {blob[:10]} ({rule}) is in the candidate tree: HEAD must be clean")
    try:
        published = published_blob_ids(repo, remote)
    except RuntimeError as exc:
        return [*problems, str(exc)]
    for blob, rule in sorted(baseline.entries):
        if blob not in published:
            problems.append(f"baseline entry {blob[:10]} ({rule}) is not reachable from any head or tag of {remote}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--allowlist", type=Path, required=True)
    ap.add_argument(
        "--identity",
        action="append",
        help="'Name <email>' (repeatable). The first is the identity for new commits and signs the export; any further "
        "one is accepted only on commits already reachable from --published-remote's heads and tags",
    )
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--private-terms", type=Path)
    ap.add_argument("--binary-allow", type=Path)
    ap.add_argument("--exempt", type=Path)
    ap.add_argument("--keep-export", type=Path, help="write the export here instead of a temporary directory")
    ap.add_argument("--baseline", type=Path, help="published-baseline.json: accepted findings in published history")
    ap.add_argument("--published-remote", default="origin", help="remote whose heads and tags are the published state")
    args = ap.parse_args()

    missing = [t for t in ("git", "gitleaks") if shutil.which(t) is None]
    if missing:
        print(
            f"FAIL required tool(s) not found: {', '.join(missing)}. The gate does not skip a credential scan: install "
            "gitleaks and run it again.",
            file=sys.stderr,
        )
        return 2

    repo = args.repo.resolve()

    def git(*a: str) -> str:
        r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"git {' '.join(a)}: {r.stderr.strip()}")
        return r.stdout.strip()

    try:
        commit = git("rev-parse", "--verify", f"{args.commit}^{{commit}}")
        identities = args.identity or []
        if not identities:
            name, email = git("config", "user.name"), git("config", "user.email")
            identities = [f"{name} <{email}>"]
        identity = identities[0]
        name, _, rest = identity.partition(" <")
        email = rest.rstrip(">")
        dirty = git("status", "--porcelain")
    except RuntimeError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 2
    if not name or not email:
        print("FAIL --identity must look like 'Name <email>'", file=sys.stderr)
        return 2
    print(f"candidate commit {commit[:10]}")
    if dirty:
        print("note: uncommitted changes exist; they are not part of the candidate and are not checked")

    tmp = Path(tempfile.mkdtemp(prefix="omp-public-gate."))
    try:
        idents = tmp / "identities.txt"
        idents.write_text(f"{identity}\n")
        check_opts = ["--allowlist", str(args.allowlist), "--identities", str(idents)]
        legacy_opts: list[str] = []
        identities_ok = True
        if len(identities) > 1:
            print("== published commits (for the extra identities)")
            try:
                published = published_commit_ids(repo, args.published_remote)
            except RuntimeError as exc:
                print(f"FAIL {exc}")
                identities_ok = False
            else:
                extra = tmp / "published-identities.txt"
                extra.write_text("".join(f"{i}\n" for i in identities[1:]))
                commits_file = tmp / "published-commits.txt"
                commits_file.write_text("".join(f"{c}\n" for c in sorted(published)))
                legacy_opts = ["--published-identities", str(extra), "--published-commits", str(commits_file)]
        for flag, value in (
            ("--private-terms", args.private_terms),
            ("--binary-allow", args.binary_allow),
            ("--exempt", args.exempt),
        ):
            if value:
                check_opts += [flag, str(value)]
        checker = [sys.executable, str(HERE / "public_tree_check.py")]

        baseline_opts: list[str] = []
        baseline_ok = True
        if args.baseline:
            print("== baseline of published history")
            try:
                baseline = load_baseline(str(args.baseline))
            except (OSError, ValueError) as exc:
                print(f"FAIL baseline: {exc}")
                baseline = None
                baseline_ok = False
            if baseline is not None:
                for p in baseline_problems(repo, commit, baseline, args.published_remote):
                    print(f"FAIL {p}")
                    baseline_ok = False
            baseline_opts = ["--baseline", str(args.baseline), "--baseline-strict"]

        ok = baseline_ok and identities_ok
        ok = (
            run(
                [*checker, str(repo), "--commit", commit, *check_opts, *legacy_opts, *baseline_opts],
                "tree and history of the repository",
            )
            and ok
        )
        ok = gitleaks(repo, "every ref of the repository", history=True) and ok

        export = args.keep_export or tmp / "fresh"
        ok_export = run(
            [
                sys.executable,
                str(HERE / "fresh_history.py"),
                str(repo),
                str(export),
                "--allowlist",
                str(args.allowlist),
                "--name",
                name,
                "--email",
                email,
                "--commit",
                commit,
            ],
            "fresh single-commit export",
        )
        ok = ok and ok_export
        if ok_export:
            allow = [glob_to_re(g) for g in load_lines(str(args.allowlist))]
            deny = [glob_to_re(g) for g in DENY_GLOBS]
            want = entries_of(repo, commit, allow, deny)
            got = {e.path: (e.mode, e.sha) for e in ls_tree(str(export), "HEAD")}
            everything = {e.path for e in ls_tree(str(repo), commit)}
            problems = []
            if want != got:
                problems.append(
                    f"the export differs from the candidate at {len(set(want) ^ set(got))} path(s) or in modes/blob ids"
                )
            if set(want) != everything:
                problems.append(
                    f"{len(everything - set(want))} tracked path(s) of the candidate are not exported (not allowlisted)"
                )
            count = subprocess.run(
                ["git", "-C", str(export), "rev-list", "--count", "HEAD"], capture_output=True, text=True
            ).stdout.strip()
            if count != "1":
                problems.append(f"the export has {count} commits, expected 1")
            print("== export equals the candidate (paths, blob ids, modes)")
            for p in problems:
                print(f"FAIL {p}")
            ok = ok and not problems
            ok = run([*checker, str(export), *check_opts], "tree and history of the export") and ok
            ok = gitleaks(export, "the export's history", history=True) and ok
            ok = gitleaks(export, "the exported files", history=False) and ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if not ok:
        print("public-tree check FAILED")
        return 1
    print("public-tree check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
