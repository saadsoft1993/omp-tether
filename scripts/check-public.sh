#!/usr/bin/env bash
# The publication gate for this repository (see tools/public-tree-check/release_gate.py): the committed tree and every
# ref's history, a credential scan of that history, a fresh single-commit export of the candidate commit, and the same
# checks on that exact artifact. It fails closed; gitleaks is required.
#
#   scripts/check-public.sh [--commit REF]
#
# Environment:
#   PUBLIC_IDENTITY       'Name <email>' every new commit must carry; it also signs the export (default: git's configured user)
#   PUBLIC_IDENTITY_EXTRA a second 'Name <email>', accepted only on commits already reachable from the PUBLISHED_REMOTE's heads and
#                         tags (older history); fails closed in a shallow clone or when the remote cannot be read
#   PRIVATE_TERMS_FILE    optional file of private regexes (hostnames, other workspaces' names), kept outside the repo
#   BINARY_ALLOW_FILE     optional file of reviewed binary paths
#   EXEMPT_FILE           per-file exemptions of the content rules (default: tools/public-tree-check/exemptions.json, committed:
#                         exact paths, each with a one-line reason; it may exempt product names and nothing else)
#   BASELINE_FILE         accepted findings in published history (default: tools/public-tree-check/published-baseline.json, committed:
#                         exact blob ids of the two wording rules, each class with a reason; never applies to the candidate tree)
#   PUBLISHED_REMOTE      remote whose heads and tags are the published state (default origin)
# Uncommitted changes are not part of the candidate: commit first.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOL="$ROOT/tools/public-tree-check"
args=(--repo "$ROOT" --allowlist "$TOOL/allowlist.txt")
if [[ -n "${PUBLIC_IDENTITY_EXTRA:-}" ]]; then
  args+=(--identity "${PUBLIC_IDENTITY:-$(git -C "$ROOT" config user.name) <$(git -C "$ROOT" config user.email)>}" --identity "$PUBLIC_IDENTITY_EXTRA")
elif [[ -n "${PUBLIC_IDENTITY:-}" ]]; then
  args+=(--identity "$PUBLIC_IDENTITY")
fi
[[ -n "${PRIVATE_TERMS_FILE:-}" ]] && args+=(--private-terms "$PRIVATE_TERMS_FILE")
[[ -n "${BINARY_ALLOW_FILE:-}" ]] && args+=(--binary-allow "$BINARY_ALLOW_FILE")
EXEMPT_FILE="${EXEMPT_FILE:-$TOOL/exemptions.json}"
[[ -f "$EXEMPT_FILE" ]] && args+=(--exempt "$EXEMPT_FILE")
BASELINE_FILE="${BASELINE_FILE:-$TOOL/published-baseline.json}"
[[ -f "$BASELINE_FILE" ]] && args+=(--baseline "$BASELINE_FILE" --published-remote "${PUBLISHED_REMOTE:-origin}")
exec python3 "$TOOL/release_gate.py" "${args[@]}" "$@"
