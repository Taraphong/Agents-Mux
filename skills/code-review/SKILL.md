---
name: code-review
description: "Review a pull request, branch diff, or code change for bugs, regressions, security issues, missing tests, and contract breaks. Use when asked to review code, ตรวจ PR, รีวิวโค้ด, check a diff, or assess risk before merge. Produces prioritized findings with file and line references, not vague style opinions."
---

# Code Review

Use this skill to review a diff against its stated goal and the project's actual
contracts. Findings come first, ordered by impact.

## Step-by-Step Workflow

1. Read the task or PR description and establish the intended behavior and scope.
2. Inspect the complete diff, including tests, templates, CSS, configuration, and
   generated or moved files. Check `git status` for uncommitted or unrelated
   changes.
3. Read the surrounding code for each changed hunk. Verify callers, error
   handling, data shapes, auth checks, and cleanup paths rather than judging the
   hunk in isolation.
4. Check project-specific risks when relevant:
   - provider request/response normalization and streaming parity;
   - settings writes through the shared update path and secret masking;
   - history/settings/API response compatibility;
   - path guards, approval boundaries, and CSRF/auth on new routes;
   - bilingual i18n keys, accessibility, and CSS brace balance.
5. Look for missing or weak tests: only happy path, missing failure case, stale
   assertion, or test that does not exercise the changed branch.
6. Classify each finding by severity (blocker, high, medium, low) with exact file
   and line, a concrete failure scenario, and a minimal fix. Note what you
   verified and any residual risk.
7. If asked to fix findings, make only scoped patches and rerun the relevant
   checks; otherwise do not edit the code during review.

## Guidelines / Rules

- Report only actionable issues you can justify. Do not pad with style nits that
  the formatter or linter already enforces.
- Prioritize correctness, security, data loss, broken contracts, and regressions
  over preference.
- Verify claims against the code and tests; do not assume a check passed.
- Keep review comments in English, concise, and respectful. Use bilingual terms
  only when referring to user-visible UI text.
- Never approve or reject based on a hidden secret or unverifiable suspicion;
  point to the evidence or ask a focused question.
- If the diff is too large to review fully, say what was covered and what was
  not reviewed rather than implying complete coverage.

## Examples

Finding format:

> **High — `routes/index.py:1085`:** the new skill endpoint accepts a file map
> without validating resource paths. A payload with `../` can escape the skill
> folder. Validate through the shared skill writer and add a traversal test.

Non-finding style note: "Consider renaming variable" is low value unless it
causes confusion or breaks a convention enforced by the project.

## Gotchas / Edge Cases

- A passing test suite does not guarantee new branches are covered; inspect the
  tests themselves.
- A diff can look safe while changing a shared helper used by many routes; read
  callers before concluding.
- Check deleted files and renamed paths for broken imports or stale references.
- When reviewing translations, verify both Thai and English keys stay in sync.
