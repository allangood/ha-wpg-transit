#!/usr/bin/env bash
# Refuse to commit when the real Winnipeg Transit API key is in the staged tree.
# The key is read from WPG_TRANSIT_KEY; it is never stored in this repository.
set -euo pipefail
if [[ -z "${WPG_TRANSIT_KEY:-}" ]]; then
  echo "check-secrets: WPG_TRANSIT_KEY is not set, cannot check" >&2
  exit 1
fi
if git grep --cached -q -F -- "$WPG_TRANSIT_KEY"; then
  echo "check-secrets: API key found in staged files, aborting" >&2
  git grep --cached -l -F -- "$WPG_TRANSIT_KEY" >&2
  exit 1
fi
echo "check-secrets: clean"
