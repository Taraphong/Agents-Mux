#!/usr/bin/env bash
set -euo pipefail

blocked='(^|/)(\.env([^/]*)?|certs|history)(/|$)'
while IFS= read -r -d '' staged_file; do
  if [[ "$staged_file" =~ $blocked ]]; then
    echo "Commit blocked: secret or runtime data paths must not be committed." >&2
    exit 1
  fi
done < <(git diff --cached --name-only -z --diff-filter=ACMR)
