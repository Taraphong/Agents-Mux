# Agent mode, continuation and streaming

Agent mode lets one chat turn keep working across more tool rounds than the
default budget allows. It is a per-install setting (**Settings → Agent → Tool
approvals**) and changes no permission by itself: approvals still follow the
command mode and the per-tool policies.

## Settings

| Key | Default | Meaning |
| --- | --- | --- |
| `agent_mode` | `false` | Let a turn chain continuations, stream tool results, and resume automatically when its round budget runs out. |
| `agent_tool_timeout` | `120` | Deadline in seconds for one `run_command` call in a chat turn (5–600). |
| `agent_tool_timeouts` | `{}` | Per-tool override of the deadline (Settings no longer edits it; the stored map is kept as is). |
| `tool_approval_policies` | `{}` | Per-tool `always`, `never` or `default` approval. `always` also asks in auto mode; `never` skips the prompt in manual mode. |
| `command_mode` | `manual` | `manual` asks before an approval-required tool; `auto` runs it inside the turn. |

The AI cannot change `agent_mode` or `tool_approval_policies` through
`update_settings`: both are locked permission keys, so only the Settings page can
change them. The deadline is a resource limit and stays editable.

## Endpoints

Every endpoint needs a paired device session and a same-origin request.

### `POST /api/chat`

```json
{
  "messages": [{"role": "user", "content": "list the folder"}],
  "command_mode": "auto",
  "thinking_level": "off",
  "model": "gpt-4.1-mini",
  "skills": ["notes"],
  "lang": "en",
  "agent_mode": true,
  "turn_id": "browser-turn-id",
  "stream": true
}
```

- `turn_id` is optional. The server generates one when it is missing and always
  returns it. Use one id per turn so Stop can cancel exactly that turn.
- `stream: true` answers with Server-Sent Events instead of one JSON body.
- `agent_mode` is optional; without it the saved setting applies.

Responses:

| Status | Body |
| --- | --- |
| 200 | Final answer: `answer`, `reasoning`, `provider`, `model`, `fallback_used`, `duration_ms`, `usage`, `turn_id`. |
| 200 | Approval card: `answer` (placeholder), `tool_request`, `approval_id`, `approval_expires_at`, `server_time`, `turn_id`. |
| 200 | Question: `question_request` with `question` and `options`, plus `turn_id`. |
| 202 | Continuation: `continue_needed: true`, `turn_id`, `new_messages`, `answer`, `provider`, `model`, `usage`, `reasoning`, `duration_ms`. |
| 409 | `cancelled: true`, `turn_id`, `error` — the turn was cancelled. |
| 502 | Tool budget exhausted (agent mode off), unreadable tool call, or provider failure. |
| 503 / 504 | Provider busy / network timeout. |

`202` only appears in agent mode and only when the bounded round set ends with
native tool calls still pending. `new_messages` holds just the turns this request
added, so a page can append them to the transcript it already owns; attachments
are not echoed back.

### `POST /api/agent/continue`

Same body as `/api/chat`. `messages` must be the transcript with the previously
returned `new_messages` appended, so it ends with the assistant turn whose
`tool_calls` are pending. The server runs those calls, asks the provider again,
and returns the same response shapes as `/api/chat` — including another `202`
when the next round set runs out. The server keeps no checkpoint: the page owns
the conversation and no saved history file is rewritten by a continuation.

### `POST /api/agent/cancel`

```json
{"turn_id": "browser-turn-id"}
```

Answers `{"ok": true, "turn_id": "...", "cancelled": true}`. Cancellation is
cooperative in the turn loop: the turn checks it before each provider call and
each tool call, and a running `run_command` is killed (its whole process group)
within about 100 ms. A provider request already in flight is aborted too: the
cancelled turn shuts its connection down, so the provider sees the client leave
instead of answering into nothing, and the turn stops with `409` without using
the reply.

## Streaming

`stream: true` returns `text/event-stream` with two event types:

| Event | Data |
| --- | --- |
| `tool_result` | `turn_id`, `round`, `index`, `call_id`, `tool`, `ok`, `duration_ms`, `result` |
| `final` | `{"status": <http status>, "payload": <the same body a non-streaming request returns>}` |

The response sets `Cache-Control: no-store` and `X-Accel-Buffering: no` so a
reverse proxy does not hold the events until the end.

If the client closes the stream before the `final` event, the turn is cancelled
at its next checkpoint (and a running command is killed), so a closed tab does
not keep the agent working.

## Timeouts, approvals and traces

- Only `run_command` has a deadline that can actually stop work: it kills its
  process group. Other tools are short local reads and writes and run directly on
  the request thread, with no abandoned worker.
- Each tool result is standardized as `{"tool": name, "ok": true|false, ...}`;
  a failure is returned to the model as `{"tool": name, "ok": false, "error": ...}`.
- Every finished call logs `tool.call` with `turn_id`, `parent`, `round`, `index`,
  `call_id`, `tool`, `duration_ms` and `ok`, so one grep follows a whole chain.
- `use_skill` loads one skill's `SKILL.md` on demand, so the model can follow a
  skill and then load the next one for a multi-step workflow.

See also: [Local tools and approvals](../README.md#local-tools-and-approvals) and
the Thai version, [AGENT.th.md](AGENT.th.md).
