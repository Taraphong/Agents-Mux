---
name: spec-to-ticket-tdd
description: "Turn an idea into a concise spec, task tickets, and tests before implementation. Use when asked to plan a feature, break work into tasks, write acceptance criteria, or follow test-driven development; triggers include เขียนสเปก, แตกงาน, แปลงเป็น ticket, TDD, ทำเทสต์ก่อน. Keeps tickets small, verifiable, and tied to failing tests first."
---

# Spec to Ticket & TDD

Use this skill to convert a rough idea into a clear spec, implementable tickets,
and tests that prove the result before code is considered done.

## Step-by-Step Workflow

1. Write a short spec:
   - problem and user outcome;
   - in scope and explicitly out of scope;
   - inputs, outputs, and public contracts;
   - error cases and security/privacy constraints;
   - acceptance checks that can be run or observed.
2. Break the spec into small tickets, each independently verifiable. Give each
   ticket a title, context, acceptance criteria, likely files, and test cases.
3. Add a dependency order and mark tickets that cannot run in parallel because
   they touch the same contract or migration.
4. Start implementation with the first ticket: write the failing test or
   executable check, run it to confirm failure for the expected reason, then
   write the smallest implementation that passes.
5. Refactor only after the test passes, then rerun the focused check and the
   surrounding suite. Repeat for the next ticket.
6. Update the spec and tickets when implementation reveals a wrong assumption;
   do not silently change behavior to make a test pass.
7. Finish with a status table: ticket, acceptance result, tests run, and any
   remaining risk or follow-up.

## Guidelines / Rules

- Acceptance criteria must be observable, not vague ("works correctly").
- Include negative cases: invalid input, unauthorized access, empty state,
  timeout, or rollback when relevant.
- Do not write implementation before a test that would fail without it unless
  the change is documentation-only or not meaningfully testable; explain why.
- Keep tickets small enough for one focused session and one reviewable diff.
- Preserve existing public shapes and compatibility while adding new behavior.
- For this project, consider bilingual UI text, accessibility, i18n parity, CSS
  braces, and Termux deployment constraints in the spec.

## Examples

Request: `อยากเพิ่ม endpoint สำหรับ export การตั้งค่า`

Tickets:
1. Define the response contract and auth requirement; add API tests for
   unauthenticated, empty, and populated settings.
2. Implement the route using the shared settings snapshot with secrets masked;
   tests confirm no secret value appears.
3. Add the UI action and Thai/English labels; run i18n, accessibility, and
   frontend type checks.

## Gotchas / Edge Cases

- A test that passes before the implementation proves nothing; confirm the
  failure reason first.
- Over-specified tickets become stale quickly; keep the acceptance criteria and
  let implementation details stay flexible.
- Do not hide a behavior change in a refactor ticket; split them.
- If the spec has an unresolved product choice, leave it as an explicit open
  question instead of inventing a requirement.
