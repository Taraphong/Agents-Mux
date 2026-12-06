#!/usr/bin/env bash
set -euo pipefail

blocked='(^|/)(\.env([^/]*)?|certs|history)(/|$)'
# .env.example is a tracked template with no values, so it is the one .env
# path the hook must let through.
env_template='(^|/)\.env\.example$'
while IFS= read -r -d '' staged_file; do
  if [[ "$staged_file" =~ $blocked && ! "$staged_file" =~ $env_template ]]; then
    echo "Commit blocked: secret or runtime data paths must not be committed." >&2
    exit 1
  fi
done < <(git diff --cached --name-only -z --diff-filter=ACMR)
