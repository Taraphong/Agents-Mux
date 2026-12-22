---
name: skill-maintenance
description: "Audit, clean up, and maintain the project's skill library: find duplicates, stale instructions, unused skills, broken resource paths, and overlapping triggers. Use when asked to review skills, รวม skill, ลบ skill ที่ไม่ได้ใช้, อัปเดตคลัง skill, or maintain skills; triggers include skill maintenance, ทำความสะอาด skill. Keeps each skill discoverable and accurate."
---

# Skill Maintenance

Use this skill to keep `skills/` healthy after the library grows. Authoring a new
skill is handled by `skill-creator`; this skill focuses on review and cleanup.

## Step-by-Step Workflow

1. Inventory every folder under `skills/` that contains `SKILL.md`. Read the
   `name`, `description`, body headings, and resource list from `core.skills`
   (`list_skills`) or by inspecting the files directly.
2. Check catalog quality:
   - `name` matches the folder and is short, lowercase, hyphenated;
   - `description` states what the skill does and clear trigger phrases;
   - descriptions are unique enough that an agent can choose correctly;
   - length stays below the display limit and body stays below 20,000 characters.
3. Find overlaps and gaps:
   - two skills covering the same job or nearly identical triggers;
   - a general skill referencing a missing worker skill;
   - outdated tools, paths, commands, or project rules in the body;
   - resources mentioned in the body that do not exist, or files no longer used.
4. Check usage signals available in the project: selected skills in saved
   settings, slash commands/transcripts or logs if accessible, and references in
   docs/tests. Do not treat absence of usage as automatic deletion when a skill is
   intentionally for rare tasks.
5. Propose a small cleanup plan: merge duplicates, update stale text, fix
   resource references, or retire unused skills. Get user confirmation before
   deleting or renaming a skill that a user may have selected in Settings.
6. Apply changes with `create_skill`/the skill files, rerun `core.skills` metadata
   checks, and verify every listed skill loads with a non-empty description and
   body. Report the before/after inventory and any skill kept despite low usage.

## Guidelines / Rules

- Prefer editing an existing skill over adding a near-duplicate.
- Never delete user-created skills or user modifications without explicit
  approval; preserve unrelated frontmatter keys.
- Keep maintenance changes scoped; do not rewrite a skill's behavior unless it is
  stale or contradictory.
- Skills are plain text instructions, not executable code. Do not add secrets,
  runtime state, or machine-specific paths.
- Keep descriptions bilingual-friendly when Thai triggers are relevant.
- Do not remove a skill only because it is rarely selected; judge whether the
  workflow is still valuable and accurate.

## Examples

Request: `ตรวจ skill ทั้งหมดว่ามีซ้ำไหม`

Result: list each skill and its trigger summary, point out overlaps such as
`code-review` versus `security-audit` only if their triggers truly collide,
recommend merges or scope clarifications, and wait for approval before deleting
anything.

## Gotchas / Edge Cases

- `create_skill` does not delete old resource files omitted from an update; check
  the folder contents for stale resources.
- Hidden or preview skills may have zero usage simply because the feature is new.
- A skill description with too many generic words can match every task and drown
  out more specific skills.
- Do not rename a skill without checking saved settings and scheduled jobs that
  reference its old name.
