---
name: planning-reflection-eval
description: "Plan multi-step work, reflect before finishing, and verify with evals or quality gates. Use for complex tasks, ambiguous requests, agent changes, regression checks, or Thai requests such as วางแผน, ตรวจทานผลลัพธ์, ทำ eval, and ประเมินคุณภาพ. Turns a large request into checked steps and measurable acceptance criteria."
---

# Planning, Reflection & Eval

Use this skill for work that is large, risky, or easy to get subtly wrong. The
goal is a short plan, visible progress, a self-review, and evidence that the
result meets the acceptance criteria.

## Step-by-Step Workflow

1. Restate the goal in one sentence, list assumptions, and define acceptance
   checks a reviewer could verify. Ask the user only if a missing choice changes
   the implementation.
2. Break the work into ordered steps, each with a concrete output or check. Mark
   which steps are independent so they can run in parallel.
3. Identify the smallest relevant files and tests before editing. Note risks,
   contracts, and security boundaries that must not change.
4. Execute one step at a time, keeping changes scoped. After each step, verify the
   immediate result instead of waiting until the end.
5. Run a reflection pass before delivery:
   - Does the result match the original request and edge cases?
   - Are there untested paths, regressions, or unrelated edits?
   - Are errors handled, secrets kept out, and user-facing text complete?
6. Run the relevant checks. For code changes in this repository, run focused
   tests first, then `bash scripts/check_all.sh` when practical. For prompts or
   agent behavior, build a small rubric or set of cases and compare before/after.
7. Report what changed, what passed, what was not verified, and any remaining
   risk. Do not describe a check as passed unless it actually ran.

## Guidelines / Rules

- Keep plans short enough to maintain. Update the plan when new facts invalidate
  a step instead of silently switching approach.
- Prefer deterministic checks (tests, schema validation, lint, typecheck) over
  self-judgement alone. Use an LLM judge only when no deterministic check fits,
  and record its rubric and uncertainty.
- Test the failure path, not only the happy path. Include at least one case for
  empty input, bad permissions, timeout, or malformed data when relevant.
- Do not expand scope with opportunistic refactors; note them separately.
- When a check fails, fix the cause and rerun it. If blocked after reasonable
  attempts, stop and report the failure, attempted fixes, and needed decision.
- Keep eval inputs free of real secrets and private user data; use synthetic
  examples or redacted fixtures.

## Examples

Request: `เพิ่ม endpoint ใหม่แล้วต้องเช็กอะไรบ้าง`

Result: identify the route, auth check, input validation, error responses,
translation keys, and tests; implement with focused tests; run the project checks;
then summarize files, test results, and any manual browser smoke test still
needed.

## Gotchas / Edge Cases

- A passing subset of tests is not proof the full change is safe; note what was
  skipped and why.
- Self-review can miss the user's actual intent; compare the final diff to the
  restated goal and acceptance checks.
- Eval scores can be noisy or gameable; anchor them to concrete outputs and keep
  a few regression cases for previously fixed bugs.
- If a task cannot be completed in one turn, leave a clean checkpoint and clear
  next steps instead of claiming partial work is finished.
