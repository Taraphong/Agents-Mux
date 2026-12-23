---
name: skill-creator
description: "Create or update reusable skills for agents in this project. Use when asked to create a skill, add a workflow as a skill, improve an existing skill, or for Thai requests such as สร้าง skill, เพิ่ม skill, or ปรับปรุง skill. Produces a concise SKILL.md with clear triggers, numbered steps, examples, and only the optional resources the task needs."
---

# Skill Creator

Use this skill to turn a repeatable workflow into a skill agents can discover and
follow in this project.

## Step-by-Step Workflow

1. Clarify the job: state what the skill does, when an agent should use it,
   what input it needs, and what finished output looks like. Ask the user only
   when a missing choice changes the result.
2. Choose a short lowercase name with hyphens, such as `log-triage`. The folder
   is `skills/<name>/` and its `SKILL.md` is the entrypoint.
3. Write a catalog description for frontmatter. Start with one short sentence
   that says what the skill does: that sentence is shown under `/skill <name>`
   in the chat suggestion menu. Then add the trigger conditions, keywords, and
   phrases that mean the skill should be used. Keep the whole description under
   600 characters and include Thai trigger phrases when users may ask in Thai.
   The catalog shows only `name` and `description`; never create a skill
   without a description.
4. Draft the `SKILL.md` body starting with a title, then these sections in order:
   - `## Step-by-Step Workflow` — numbered steps with exact commands or tool
     calls and the relative path of any resource each step needs.
   - `## Guidelines / Rules` — must-dos, quality standards, and clear
     do/don't rules.
   - `## Examples` — at least one realistic request and its expected result.
   - `## Gotchas / Edge Cases` — common failures and how to handle them.
   Keep the whole document under about 500 lines and below 20,000 characters,
   because the app loads at most 20,000 characters per `SKILL.md`.
5. Use progressive disclosure. Put long reference material in `references/`,
   deterministic helpers in `scripts/`, and templates or starter files in
   `assets/` only when the skill needs them. For example:
   `{"references/api.md": "...", "scripts/validate.py": "..."}`. Refer to each
   file by its relative path in the step that reads or runs it.
6. Create the skill with the `create_skill` tool when it is available:
   `<tool_call>{"name":"create_skill","arguments":{"name":"log-triage","description":"What it does and when to use it.","content":"# Log Triage\n\n## Step-by-Step Workflow\n...","files":{"references/error-patterns.md":"..."}}}</tool_call>`.
   Pass the body without frontmatter for a new skill; the tool writes `name` and
   `description` frontmatter itself. On an update, include only extra frontmatter
   keys that must be preserved in `content`; the tool keeps those keys but
   rewrites `name` and `description`. Each call needs user approval; wait for
   the tool result before saying the skill exists.
7. If working directly in the repository without the tool, create
   `skills/<name>/SKILL.md` with flat frontmatter (`name:` and `description:`)
   followed by the body, and create only the needed resource files under that
   folder. When updating an existing skill, read it first and keep unrelated
   frontmatter keys such as `license` or `allowed-tools`.
8. Validate the result: the folder contains `SKILL.md`, the frontmatter name
   matches the folder, the description states when to use it, the body is
   non-empty, every referenced resource exists, and no resource leaves the
   skill folder. Then exercise it in Settings or with
   `/skill <name> <prompt>` when the app is running.
9. Report the skill name, path, trigger description, resource files, and how to
   select or test it.

## Guidelines / Rules

- Make the skill self-contained. An agent that loads only `SKILL.md` must know
  enough to start, and must know exactly when to open each resource file.
- Write steps as clear actions an agent can perform, with concrete inputs,
  outputs, and verification. Avoid vague advice such as "handle errors
  properly" without saying how.
- Keep one job per skill. If a workflow grows into separate domains, create
  separate skills and name the handoff between them instead of making one giant
  guide.
- Every new or updated skill must have a concise description in the `SKILL.md`
  frontmatter. The first sentence is the short summary shown in `/skill`
  suggestions, so describe what the skill does instead of repeating a generic
  usage label.
- Skills are plain instruction text for the model. They do not grant new tools,
  permissions, network access, or secrets; use the tools the app already
  provides and state when approval or user input is required.
- Never put API keys, tokens, passwords, private keys, personal data, or runtime
  state in a skill or its resources.
- Resource paths must start with `scripts/`, `references/`, or `assets/`. Use
  relative paths without `..` or leading `/`, keep files as text, and keep each
  file under 200 KB.
- Keep executable helpers small and deterministic. Files ending in `.sh` or
  `.py` under `scripts/` are marked executable automatically.
- Use bilingual triggers in the description when appropriate, and write the
  instructions in the language the agent should follow when doing the task.
- Do not create empty optional folders. Add `scripts/`, `references/`, or
  `assets/` only when there is a real file to ship in them.

## Examples

Example request:

> สร้าง skill สำหรับตรวจ log ผิดปกติและสรุปสาเหตุที่เป็นไปได้

Result:

- Name: `log-triage`
- Description: `Inspect application logs for errors and summarize the likely cause. Use when asked to triage logs, find errors, or ตรวจ log.`
- `skills/log-triage/SKILL.md`: a concise guide with a numbered workflow,
  rules for reading logs safely, one sample input/output, and gotchas for large
  or rotated logs.
- Optional resource: `references/error-patterns.md` with detailed patterns,
  referenced from the step that classifies errors.

Call shape:

```json
{
  "name": "log-triage",
  "description": "Inspect application logs for errors and summarize the likely cause. Use when asked to triage logs, find errors, or ตรวจ log.",
  "content": "# Log Triage\n\n## Step-by-Step Workflow\n1. Read the requested log file.\n2. Read references/error-patterns.md only when classifying errors.\n3. Report the likely cause and evidence.\n\n## Guidelines / Rules\n...",
  "files": {
    "references/error-patterns.md": "# Error Patterns\n\n..."
  }
}
```

## Gotchas / Edge Cases

- `create_skill` rejects an empty body, non-text descriptions, and non-object
  `files` maps. Do not send `files` as a JSON array.
- A missing description in some older skills falls back to the first body
  paragraph, but always provide an explicit description so the catalog is
  predictable.
- The frontmatter parser reads only a flat `key: value` form (plus simple block
  scalars). Do not use nested YAML, lists with dashes, or complex structures in
  frontmatter.
- Updating a skill with `create_skill` does not delete old resource files that
  are omitted from the new `files` map. Check for stale files and do not leave
  references that point at removed content.
- If `create_skill` is unavailable, direct file writes must still stay inside
  `skills/<name>/`; never write a skill folder outside `skills/`.
- A skill appears in `/skills` and Settings only when its folder contains
  `SKILL.md`. Restarting is not needed for a newly saved skill in normal use;
  reopen or refresh the skills list if the page was already open.
- If a requested change needs new credentials, machine access, or a tool the
  app does not have, stop and explain what is missing instead of promising it
  through the skill text.
