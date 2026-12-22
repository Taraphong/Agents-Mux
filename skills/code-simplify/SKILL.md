---
name: code-simplify
description: "Reduce unnecessary complexity in code without changing behavior. Use when asked to simplify, refactor locally, remove duplication, shorten a function, or make a change easier to maintain; triggers include ลดความซับซ้อน, refactor, clean up code. Preserves public APIs, contracts, and existing user behavior."
---

# Code Simplify

Use this skill to make a focused piece of code smaller and clearer while keeping
its behavior unchanged.

## Step-by-Step Workflow

1. State the target and the behavior that must stay identical. Identify callers,
   tests, and public contracts before editing.
2. Read the surrounding code and note the simplest existing pattern in the
   project. Prefer reusing a helper already present over adding a new abstraction.
3. Remove complexity in small passes:
   - delete dead branches, unused imports, duplicate calculations, and
     redundant wrappers;
   - flatten deep nesting with early returns where it reads clearly;
   - replace ad hoc string concatenation or hand-rolled parsing with an existing
     shared helper;
   - keep names explicit and keep error handling intact.
4. Do not mix simplification with behavior changes, new features, or broad style
   rewrites. If a larger refactor is needed, describe it separately.
5. Run focused tests for the affected module, then the relevant project checks.
   Add a regression test if the existing suite does not cover the preserved
   behavior.
6. Review the final diff and confirm it is smaller or clearer, not just moved
   around. Report what was simplified and what was intentionally left alone.

## Guidelines / Rules

- Preserve public data contracts, API response shapes, error semantics, auth
  checks, and user-visible text.
- Prefer obvious code over clever one-liners. Readability beats line count.
- Do not introduce a new dependency or abstraction for a one-off cleanup.
- Keep security boundaries exactly as strict after refactoring; never remove a
  validation, redaction step, or approval check as "redundant".
- Respect project architecture: core modules stay Flask-free and import layers
  stay acyclic.
- Leave unrelated code untouched and preserve user changes in the working tree.

## Examples

Before: a five-level nested handler with repeated path normalization.

After: resolve the path through the shared helper, return early on invalid input,
and keep the same error messages and permission checks. Verify with the module's
tests, including the traversal rejection case.

## Gotchas / Edge Cases

- "Equivalent" rewrites can subtly change empty-list, null, or falsy handling;
  check edge cases explicitly.
- Removing a duplicate call may change side effects or ordering; verify whether
  the operation is idempotent.
- Do not simplify code that mirrors an external provider's required payload shape
  into something the provider will reject.
- If tests fail after a simplification, revert the riskiest part first rather
  than adjusting tests to match changed behavior.
