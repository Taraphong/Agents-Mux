#!/usr/bin/env bash
set -euo pipefail

blocked='(^|/)(\.env([^/]*)?|certs|history)(/|$)'
staged_files="$(git diff --cached --name-only --diff-filter=ACMR)"

if [[ -n "$staged_files" ]] && printf '%s\n' "$staged_files" | grep -E "$blocked"; then
  echo "Commit blocked: secret or runtime data paths must not be committed." >&2
  exit 1
fi
