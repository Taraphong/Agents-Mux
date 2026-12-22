---
name: docs-maintenance
description: "Update, verify, and research project documentation without stale claims. Use when asked to edit README or docs, document a feature, update a command table, check whether docs match code, or fetch current upstream docs; triggers include เขียนเอกสาร, อัปเดต docs, README, documentation. Keeps English/Thai docs aligned with actual behavior."
---

# Documentation Maintenance

Use this skill to keep docs accurate and current. Verify against the code and
fresh sources rather than trusting memory.

## Step-by-Step Workflow

1. Identify the audience and the exact docs to change. Check whether the project
   keeps paired English and Thai files (for example `README.md` and
   `README.th.md`, or `docs/SECURITY.md` and `docs/SECURITY.th.md`).
2. Read the current docs and the code they describe: commands, routes, settings,
   environment variables, file paths, and limits. List every mismatch before
   editing.
3. For external API/library documentation that may have changed, fetch the current
   official docs or release notes when web access is available. Record the URL and
   date; do not copy outdated examples from memory.
4. Make targeted edits. Keep command examples copy-pasteable, use exact paths and
   flags, and avoid documenting internal-only files that must not be copied to
   Termux or included in releases.
5. Keep paired languages in sync: update both files with the same facts and
   structure. Preserve existing terminology and user-facing tone.
6. Validate links, code fences, commands (at least `--help`/dry-run where
   applicable), and formatting. Re-read the diff for contradictory statements or
   secrets.
7. Report which docs changed, which sources were checked, and any code/doc
   mismatch that still needs a code fix or user decision.

## Guidelines / Rules

- Never document a feature as supported unless the code actually supports it.
- Never put real API keys, tokens, auth state, personal data, or private paths
  in documentation examples; use clear placeholders.
- Do not copy `AGENTS.md`, `docs/`, or development-only files to Termux; docs are
  maintained in the repo only.
- Keep documentation changes focused; do not rewrite the whole guide for a small
  behavior update.
- Prefer concise tables and task-oriented steps over marketing language.
- If a doc describes configuration, verify the default and validation range in
  code rather than guessing.

## Examples

Request: `อัปเดต README ว่าเพิ่ม skill ใหม่`

Result: check `list_skills()` and the current skills folder, update the relevant
README/README.th sections in both languages, avoid listing a stale count, and
verify the described selection path matches the UI code.

## Gotchas / Edge Cases

- English and Thai files can drift silently; diff corresponding sections, not
  just word count.
- A command that works locally may differ on Termux; note platform constraints
  only where verified.
- Documentation files (`*.md`) are excluded from the normal Termux rsync; do not
  assume editing docs deploys them.
- Upstream docs may describe a different version than the installed package;
  check the installed version or pin the documented behavior.
