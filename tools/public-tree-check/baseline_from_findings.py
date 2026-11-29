#!/usr/bin/env python3
"""Builds published-baseline.json from the history findings of public_tree_check.py (run without --baseline).

  baseline_from_findings.py --repo DIR --findings FILE --published-remote NAME --out FILE

Each `FAIL <rule> history <commit>:<path>:<line>` line is resolved to the blob id of <commit>:<path>. An entry is kept
only when that blob is reachable from a head or tag of the remote (gate rule 3, by blob). A finding at HEAD, a rule
other than ai-name or provenance, a path that matches no class, or a blob that is not published stops the run with
exit 1: review those by hand. Output is sorted, so a rerun on the same history writes the same file.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from public_tree_check import BASELINE_RULES
from release_gate import published_blob_ids

CLASSES = {
    "C1": "published test fixtures named real model providers; HEAD uses neutral fakes",
    "C2": "published protocol examples named real model providers; HEAD uses neutral examples",
    "C3": "published test title used a phrase about model ids that the provenance rule matches; HEAD reworded",
}
LINE = re.compile(r"^FAIL (\S+)\s+history ([0-9a-f]{7,40}):(.+):(\d+)\s")


def classify(rule: str, path: str) -> str | None:
    if rule == "provenance" and "/tests/" in path:
        return "C3"
    if rule == "ai-name" and path == "docs/protocol/control-1.md":
        return "C2"
    if rule == "ai-name" and "/tests/" in path:
        return "C1"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--findings", type=Path, required=True)
    ap.add_argument("--published-remote", default="origin")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    try:
        published = published_blob_ids(args.repo, args.published_remote)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    entries: dict[tuple[str, str], dict] = {}
    problems: list[str] = []
    for raw in args.findings.read_text().splitlines():
        if not raw.startswith("FAIL "):
            continue
        m = LINE.match(raw)
        if not m:
            problems.append(f"not a history file finding, review by hand: {raw.split('  ')[0]}")
            continue
        rule, commit, path, _ = m.groups()
        cls = classify(rule, path) if rule in BASELINE_RULES else None
        if cls is None:
            problems.append(f"no class for {rule} in {path} ({commit})")
            continue
        r = subprocess.run(
            ["git", "-C", str(args.repo), "rev-parse", "--verify", f"{commit}:{path}"], capture_output=True, text=True
        )
        if r.returncode != 0:
            problems.append(f"cannot resolve {commit}:{path}")
            continue
        blob = r.stdout.strip()
        if blob not in published:
            problems.append(f"{blob[:10]} ({rule}, {path}) is not published: not listed")
            continue
        entries[(blob, rule)] = {"blob": blob, "path": path, "rule": rule, "class": cls}
    for p in problems:
        print(f"FAIL {p}", file=sys.stderr)
    if problems:
        return 1
    used = {e["class"] for e in entries.values()}
    data = {
        "comment": "Findings of the wording rules in file versions that are already published. Exact blob ids; "
        "never applies to the candidate tree. Regenerate with baseline_from_findings.py; the gate checks every entry.",
        "classes": {c: {"reason": CLASSES[c]} for c in sorted(used)},
        "entries": [entries[k] for k in sorted(entries)],
    }
    args.out.write_text(json.dumps(data, indent="\t") + "\n")
    print(f"wrote {len(entries)} entries in {len(used)} classes to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
