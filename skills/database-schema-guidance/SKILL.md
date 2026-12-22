---
name: database-schema-guidance
description: "Design or change database schemas, indexes, queries, and migrations safely. Use when asked to add tables or columns, fix slow queries, plan a migration, or review SQLite/SQL schema changes; triggers include ฐานข้อมูล, schema, migration, index, SQL. Includes backup, compatibility, rollback, and test steps."
---

# Database & Schema Guidance

Use this skill for schema design and data migrations. The priority is preserving
data and keeping old and new code compatible during rollout.

## Step-by-Step Workflow

1. Read the current schema, access patterns, data volume expectations, and the
   code that reads or writes the affected tables. Identify the real source of
   truth and whether the database is local SQLite, file-backed JSON, or another
   store.
2. Define the change in terms of queries and invariants:
   - required fields, types, nullability, and uniqueness;
   - read/write frequency and expected row growth;
   - indexes justified by actual filters/order/join columns;
   - retention, deletion, and privacy constraints.
3. Design a safe migration:
   - back up or snapshot the data before destructive changes;
   - prefer additive changes and a dual-read/dual-write window when old code may
     still run;
   - avoid rewriting a large table in one blocking transaction unless measured;
   - provide a rollback or recovery plan for partial failure.
4. Write the migration as an explicit, idempotent script or application helper
   with validation. Never run destructive DDL on a real database without user
   confirmation and a backup path.
5. Update queries and code to use the new schema, keeping compatibility where
   needed. Add tests for migration from an old fixture, fresh creation, empty
   data, duplicate/constraint errors, and rollback or failure handling.
6. Measure or reason about query plans for new indexes. Remove indexes that are
   unused or duplicate rather than adding every possible column.
7. Report schema changes, migration steps, backup location, tests run, and any
   irreversible action that still needs approval.

## Guidelines / Rules

- Never guess the production schema; inspect migrations, code, and fixtures.
- Preserve existing data and compatibility; avoid dropping or renaming columns
  until old readers are gone.
- Use transactions for multi-step updates and make failure states recoverable.
- Parameterize queries; never build SQL from untrusted input.
- Do not store secrets or unnecessary personal data in new columns, and respect
  existing redaction/retention rules.
- Keep migrations small and reviewable; separate schema change from backfill
  when both are large.
- For SQLite memory/index code in this project, check vector/table setup and
  capability fallbacks rather than assuming an extension exists.

## Examples

Request: `เพิ่มตารางเก็บ audit log ของการแก้ settings`

Result: define minimal columns (timestamp, actor/source, changed key names, no
secret values), add an index on timestamp, create an additive migration with a
test on an existing database fixture, and verify that secret values are never
written.

## Gotchas / Edge Cases

- SQLite has limited ALTER TABLE support; use the documented table-rebuild
  pattern with foreign keys off/on carefully and preserve indexes/triggers.
- Adding an index can slow writes and increase storage; validate the query it is
  meant to accelerate.
- Empty tables in tests can hide default-value and backfill failures; include
  representative old rows.
- Interrupted migrations must be safe to retry; check idempotence explicitly.
