---
name: security-audit
description: "Audit a codebase, feature, or pull request for security vulnerabilities and missing safeguards. Use when asked for a security review, vulnerability scan, auth/permission check, secret exposure check, or ตรวจความปลอดภัย; triggers include security audit, ช่องโหว่, ความปลอดภัย, OWASP. Produces severity-ranked findings with evidence and safe remediation."
---

# Security Audit

Use this skill for a structured security review. Findings must be evidence-based
and tied to a concrete path, request, or behavior.

## Step-by-Step Workflow

1. Establish scope and trust boundaries: public vs authenticated routes, file and
   shell tools, external APIs, provider credentials, browser UI, scheduled jobs,
   and deployment copies.
2. Check authentication and authorization first:
   - every sensitive route requires a valid session/pairing check;
   - state-changing requests have CSRF protection;
   - admin/owner-only actions cannot be triggered by another device or job.
3. Check input and path handling: path traversal, symlink escape, command
   injection, SQL/query construction, template/HTML injection, header injection,
   and unbounded request sizes or timeouts.
4. Check secret handling: `.env`, settings/auth files, API keys, tokens, cookies,
   private keys, logs, error responses, prompts, and deployed file copies. Verify
   masking and redaction on every output path.
5. Check agent-specific risks: prompt injection from files/web/tool output,
   over-broad tool permissions, missing approvals, shell allowlists, and
   untrusted data flowing into system prompts or scheduled jobs.
6. Check dependency and runtime risks that matter for this project, including
   TLS verification, proxy trust headers, update scripts, and Termux-compatible
   packages. Do not run destructive scanners against live systems.
7. Report each finding with severity, exact file/line, exploit preconditions,
   impact, and a minimal fix. Separately list checks performed with no finding,
   and anything not verified.

## Guidelines / Rules

- Do not expose real secret values in a report; show only the key name or a
  redacted marker.
- Prefer proving a vulnerability with a safe local reproduction or test over
  speculative warnings.
- Do not modify production credentials, auth state, or databases during an audit.
- Distinguish exploitable issues from hardening suggestions and style concerns.
- For fixes, add a regression test that fails before the patch and passes after.
- Keep user-facing error messages generic while preserving useful server logs.

## Examples

Finding:

> **High — `routes/index.py:1085`:** `POST /api/skills` passes caller-supplied
> resource paths to the skill writer. A path containing `../` could target files
> outside `skills/`. Normalize and verify the resolved path stays under the
> skills root, and add a traversal test.

No-finding note: "Auth and CSRF checks reviewed for `/api/settings`; protected by
the existing session and same-site guard."

## Gotchas / Edge Cases

- A check in the UI is not a security control; verify the server enforces it.
- Path validation can be bypassed by symlinks or encoded separators; test with
  resolved paths.
- A redaction pattern that only covers one output path may leak through logs or
  provider payloads.
- Security fixes can break compatibility or tests; rerun the full relevant suite
  and call out behavior changes explicitly.
