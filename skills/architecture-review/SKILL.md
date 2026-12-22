---
name: architecture-review
description: "Review or propose software architecture, module boundaries, dependencies, and technical-debt reduction. Use when asked about architecture, design review, refactoring direction, coupling, import layers, or planning larger changes; triggers include สถาปัตยกรรม, โครงสร้างโปรเจกต์, technical debt. Produces pragmatic options with tradeoffs and migration steps."
---

# Architecture & Technical Debt Review

Use this skill for design decisions and structural changes that affect more than
one module. Optimize for the smallest change that improves maintainability.

## Step-by-Step Workflow

1. Clarify the current pain, constraints, and what must not change (public API,
   data compatibility, deployment target, Termux constraints, security rules).
2. Map the current structure from the code, not from assumption:
   - module responsibilities and import direction;
   - shared contracts and data flow;
   - duplication or god objects causing repeated bugs;
   - tests and deployment constraints.
3. Identify the few real problem areas. Separate structural issues from
   incidental style preferences.
4. Propose two or three options, from smallest patch to larger refactor, with
   effort, risk, migration path, and reversibility. Recommend one and explain
   why it fits this project now.
5. If implementing, keep the change layered and incremental: add the new path,
   migrate callers, test both old and new behavior where compatibility matters,
   then remove the old path only when safe.
6. Update or add tests that pin the architecture rule being protected, such as
   import-layer checks or module boundary tests.
7. Report the decision, changed files, tradeoffs accepted, and follow-up debt
   that was intentionally deferred.

## Guidelines / Rules

- Prefer existing project patterns over new frameworks or abstractions.
- Keep `app.py` as the Flask assembly point; do not create imports of `app` from
  core/routes/services, and keep the import graph acyclic.
- Respect the Termux deployment target: avoid heavy dependencies and native
  build steps that are not already supported.
- Do not propose a big-bang rewrite when a bounded extraction or adapter solves
  the problem.
- Every abstraction should remove real duplication or isolate a real boundary;
  avoid speculative layers.
- Document only decisions that future maintainers need; no placeholder designs.

## Examples

Request: `core/tools.py ใหญ่เกินไป ควรแยกไหม`

Result: map the tool handlers and registry dependencies, note which handlers
share helpers, propose a focused extraction of one coherent group with its tests,
and state the import direction and compatibility checks before changing files.

## Gotchas / Edge Cases

- Moving code can create circular imports; check the import-layer tests.
- A design that is cleaner locally may break the single-file deployment or Termux
  setup; check operational constraints.
- Do not count line count alone as a quality metric; measure coupling, clarity,
  and testability.
- If the requested architecture change conflicts with an explicit project rule,
  surface the conflict and ask before violating the rule.
