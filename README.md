# AI Web on Termux

Self-hosted AI chat that runs on Termux (Android), Linux, or macOS and is used through a browser on the same network. A small Flask server keeps your provider keys and conversation history on your own machine, and the page is available in English and Thai.

- Thai: **[README.th.md](README.th.md)**
- Install guide: **[docs/INSTALL.md](docs/INSTALL.md)** · [docs/INSTALL.th.md](docs/INSTALL.th.md)
- Security policy: **[docs/SECURITY.md](docs/SECURITY.md)** · [docs/SECURITY.th.md](docs/SECURITY.th.md)

## Features

- **Six providers** behind one chat page: OpenAI (or any OpenAI-compatible API), Google Gemini, Anthropic, Hugging Face, OpenRouter, and Groq.
- **Per-message model and thinking level** (`Auto`, `low`, `medium`, `high`), plus an optional fallback provider/model that is retried once.
- **Attachments**: any file up to 10 MB — text is read in the browser and only the first 20,000 characters are sent, images/audio/video/PDF travel inline, and other binaries send their name, type and size.
- **Skills**: folders under `skills/` with a `SKILL.md` (YAML frontmatter plus guidelines, workflow and examples) and optional `scripts/`, `references/` and `assets/`, applied in Settings or for a single message with `/`.
- **Host instructions**: `workspace/AGENTS.md` is read into every prompt while enabled in Settings → Agent; the agent can also read and edit it with its workspace file tools or `update_agents_md` after approval.
- **Pairing**: the page is protected by single-use Pairing Keys and revocable device sessions.
- **Conversation history** organized by date, with rename, pin, lock/unlock, and delete.
- **Local tools**: the model can list, read, and write files and run shell commands on the server, with one approval per call.
- **MCP servers**: connect external Model Context Protocol servers over stdio or Streamable HTTP from Settings; their tools appear as `mcp__<server>__<tool>` and need approval on every call by default.
- **Cron-style scheduler**, **system/agent log viewer**, **in-page updater**, and **server start/stop/restart**.
- **Local evaluation engine**: JSON suites under `evals/suites/` with deterministic checks (contains, regex, JSON, length, latency, secret leak, no tool claim) and an optional strict-JSON LLM judge; CLI `python3 -m core.eval` and `/api/evals/*` endpoints, with results kept in local `logs/evals/`.
- **Memory consolidation**: nightly Light/REM/Deep phases turn chat history into `MEMORY.md` (and a readable `DREAMS.md`) while the machine is idle, with local scoring and optional model summaries.
- **Gemini extras**: capability report, Decisions API, managed agents, and short-lived Live API tokens.
- **Discord bot** with channel and user allowlists.
- **HTTP/HTTPS switching** from the page, with certificate files or an ad-hoc certificate.
- Responsive layout for phones, Enter to send, Shift+Enter for a newline, Thai/English toggle.

## Requirements

- Python **3.10 or newer**
- `openssl` only when you want the server to terminate HTTPS
- At least one provider API key

## Quick start

```bash
git clone https://github.com/Taraphong/Agents-mux.git ~/ai-web
cd ~/ai-web
bash install.sh
```

Set `AI_PROVIDER` and the matching API key in `.env`, then start the server:

```bash
./start_web.sh --start
```

Open `http://127.0.0.1:5000` (or `http://<machine-ip>:5000` from another device). On the first start without a paired device the server prints a Pairing Key; open `/pair` and enter it.

Or set the project up by hand:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python app.py
```

## Configuration

`install.sh` creates `.env` from `.env.example`. The file is read when the process starts and provides defaults only.

### Providers

| `AI_PROVIDER` | Provider | API key | Startup model |
| --- | --- | --- | --- |
| `openai` | OpenAI or an OpenAI-compatible API | `OPENAI_API_KEY` | `OPENAI_MODEL` |
| `gemini` | Google Gemini | `GEMINI_API_KEY` | select a Gemini model in Settings |
| `anthropic` | Anthropic (Claude) | `ANTHROPIC_API_KEY` | select a Claude model in Settings |
| `hf` | Hugging Face | `HF_API_KEY` | select a model in Settings |
| `or` | OpenRouter | `OPENROUTER_API_KEY` | select a model in Settings |
| `groq` | Groq | `GROQ_API_KEY` | select a model in Settings |

- **Startup model:** `OPENAI_MODEL` sets the model saved at first start for every provider; pick a provider model in **Settings** once its key is set.
- **Base URL:** set a custom endpoint in `.env` (`AI_BASE_URL`) or in Settings. A key is only sent over HTTPS; plain HTTP is refused except for loopback addresses (a local OpenAI-compatible server), unless you set `AI_WEB_ALLOW_INSECURE_PROVIDER_HTTP=1`.
- **Reasoning:** `Auto` (the provider default, stored as `off`), `low`, `medium`, `high`, chosen in Settings or per message from the chat toolbar.
- **Fallback:** enable a fallback provider and model in Settings; a failed first request is retried once with it.

### Settings versus `.env`

- Values saved in **Settings** are stored in `.app-settings.json` and override `.env`, including provider, model, and API keys.
- If editing `.env` has no effect, change the value in Settings, or use **Reset** at the bottom of Settings (it deletes `.app-settings.json`) and restart.
- API keys and the Discord token are stored server-side in `.app-settings.json`; the page only ever receives a masked placeholder.

### Other environment variables

| Variable | Meaning |
| --- | --- |
| `PORT` | Listen port (default `5000`) |
| `AI_FALLBACK_PROVIDER`, `AI_FALLBACK_MODEL` | Initial fallback values |
| `GEMINI_LIVE_MODEL`, `GEMINI_AGENT`, `GEMINI_DECISION_MODEL` | Initial Gemini feature defaults |
| `DISCORD_BOT_TOKEN`, `DISCORD_BOT_PREFIX` | Discord bot credentials and message prefix |
| `DISCORD_ALLOWED_USER_IDS`, `DISCORD_ALLOWED_CHANNEL_IDS` | Comma-separated Discord allowlists |
| `AI_WEB_AUTH` | `on` (default) or `off` for device pairing |
| `AI_WEB_AUTH_FILE` | Pairing/session store (default `.app-auth.json`) |
| `AI_WEB_PAIRING_TTL_MINUTES` | Pairing Key lifetime (default `30`) |
| `AI_WEB_SESSION_DAYS` | Paired-device session lifetime (default `30`) |
| `AI_WEB_TRUST_PROXY` | Set to `1` behind a TLS-terminating reverse proxy |
| `AI_WEB_TLS_CERT`, `AI_WEB_TLS_KEY`, `AI_WEB_TLS_ADHOC` | HTTPS mode |
| `AI_WEB_ENABLE_SCHEDULER` | Set to `1` to enable the scheduler under WSGI, or `0` to turn it off when running `python app.py` |
| `AI_WEB_MAX_CONTENT_BYTES` | Request body cap (default 16 MB) |
| `AI_WEB_LOG_MAX_ENTRIES` | In-memory log window (default `1000`) |
| `AI_WEB_LOG_RETENTION_DAYS` | Delete persisted log records older than this many days (default `30`, `0` keeps them) |
| `AI_WEB_LOG_MAX_BYTES`, `AI_WEB_LOG_BACKUPS` | Rotate the server output log `logs/ai-web.log` on start at this size (default 5 MB), keeping this many backups (default `3`, `0` turns rotation off) |
| `AI_WEB_LOG_FILE`, `AI_WEB_SETTINGS_FILE`, `AI_WEB_HISTORY_DIR`, `AI_WEB_SKILLS_DIR`, `AI_WEB_SCHEDULE_FILE`, `AI_WEB_WORKSPACE_DIR` | Storage path overrides |
| `AI_WEB_MEMORY_DIR`, `AI_WEB_MEMORY_FILE`, `AI_WEB_DREAMS_FILE`, `AI_WEB_MEMORY_DB`, `AI_WEB_MEMORY_VEC_EXT` | Memory vault, Markdown files, SQLite index and optional `sqlite-vec` library |

## The chat page

- **Provider, model, and thinking level** are chosen in Settings and can be overridden for the next message from the toolbar above the chat box.
- **Command execution mode** sits next to them: `Manual` (default) asks before an approval-required tool call, while `Auto` runs tools within the turn without that prompt. Per-tool policies in Settings can always ask or never ask. **Machine access** still decides which paths and commands the tools may reach.
- **Work mode** (the work side of the chat mode switch) streams tool results while the turn runs and finishes a turn whose tool-call budget runs out on the server, so the answer does not depend on the page staying connected. The Stop button cancels the turn, kills a running command and closes a provider request that is still waiting for the model. A reload or a dropped connection does not cancel a turn: the page attaches to the same turn, keeps the waiting state and its original elapsed time on screen, and saves the answer when it arrives.
- **Chat mode** has no tools at all: a request to build or change something is answered by naming the work and pointing at work mode, which offers a question under the answer to copy the conversation into work mode and start the work from that request right away instead of pasting the result as code. Declining the question or letting it close keeps the chat in chat mode, and the AI continues discussing the topic in the conversation's language like a normal conversation.
- **Attachments:** every file type is accepted up to 10 MB. Text-like files are read in the browser and sent as text, trimmed to the first 20,000 characters with a notice; images, audio, video and PDFs are sent inline; other binaries are attached by name, type and size only, because no provider accepts arbitrary binary data.
- Markdown rendering can be turned off in Settings. Messages can be copied; Enter sends and Shift+Enter adds a newline.

### Slash commands

Type `/` in the chat box to open the command menu.

| Command | Action |
| --- | --- |
| `/clear` | Clear the current conversation context |
| `/compact` | Compress the context window by summarising older messages |
| `/ping` | Measure the server response time |
| `/skill <name> [prompt]` | Apply a skill to the next message, or to the given prompt now |
| `/skills` | List available skills |

`/clear` and `/compact` appear in the command menu only after the conversation has started.

A skill invoked with a slash command applies to that request only and does not change the skills selected in Settings.

## Conversation history

Conversations are stored as JSON, grouped by date: `history/YYYY-MM-DD/HH-MM-SS_<conversation-id>.json`. The `history/` folder is excluded from Git.

- Rename, pin, lock/unlock, and delete conversations from the sidebar.
- A locked conversation rejects message and title changes until it is unlocked.
- The API exposes `/api/history` and `/api/history/<id>` for the page; every request needs a paired session.

## Settings page

The Settings view is grouped into cards:

- **Connection** — provider, API key, Base URL, model list, a connection test, custom API keys that the agent can use by name in `run_command` (the prompt lists only their names, and known values are redacted from tool output), and the Gemini card.
- **Gemini** — capability report for the stored key (multimodal, Live, Decisions, agents), Decisions runner, managed-agent runner, and a Live API start button that mints a short-lived token in the browser.
- **Agent** — agent name, role, system prompt, host `workspace/AGENTS.md` instructions with an on/off toggle and editor, the skills selected for every conversation, the command deadline, and the per-tool approval policy. Work mode is picked with the switch on a fresh conversation and keeps its own conversation list, separate from chat mode.
- **Response** — response language (`auto`, Thai, English), response style, markdown, clarifying questions, temperature, top-p, max tokens, streaming, thinking level, and the fallback model.
- **Integrations** — MCP servers (stdio or Streamable HTTP, env/header secrets, tool allowlist, test and refresh), machine access, and the Discord bot (token, prefix, allowlists).
- **Security** — Pairing Keys and connected devices, with per-device revoke and sign-out.
- **Update** — installed build, the release or branch to install (branch `main` by default, a specific release, or the latest release), a dry-run check, a real update, and the update log.
- **Server** — start, stop, and restart through `start_web.sh`, plus PID and uptime.
- **Web and HTTPS** — HTTP/HTTPS mode, certificate state, and the restart notice with the new address.

## Local tools and approvals

Relative paths given to `list_files`, `read_file`, and `write_file`, and the starting folder of `run_command`, are the agent working folder (`workspace/` inside the project; override it with `AI_WEB_WORKSPACE_DIR`). Every agent — chat, scheduled jobs and the Discord bot — works there, so its files stay together and out of Git.

With **Machine access** on (the default) the model can use these tools anywhere on the machine:

| Tool | Purpose |
| --- | --- |
| `list_files` | List a directory |
| `read_file` | Read up to 200 KB of a file |
| `write_file` | Write up to 200 KB to a file |
| `run_command` | Run a shell command (deadline from `agent_tool_timeout`, default 120 seconds; 100 KB output cap) |
| `use_skill` | Load one skill's `SKILL.md` on demand so the model can follow it and then load the next one |
| `create_skill` | Create a skill folder under `skills/`: `SKILL.md` with a name/description frontmatter and optional `scripts/`, `references/` and `assets/` files |
| `update_agents_md` | Replace the host `workspace/AGENTS.md` instructions file (requires approval) |
| `list_schedules` | List the scheduled jobs with their ids, cron, prompt and Discord channel |
| `create_schedule`, `update_schedule` | Create or change cron-style jobs (job ids come from `list_schedules`) |

In Manual mode every call that is not policy-`never` — reads included — needs a single-use approval in the chat, bound to the exact tool name and arguments and valid for 15 minutes; Auto mode runs it inside the turn. A per-tool policy can always ask or never ask regardless of the mode. Known API keys, tokens, and PEM private keys are redacted from tool output.

Turn **Settings → Machine access** off to restrict tools to the project folder and to the `pwd` / `ls` / `git status|diff|log` allowlist (no shell).

> ⚠️ An approved command runs with the privileges of the user running the app — including `sudo` when that user may use it without a password. Read each command before approving it.

## MCP servers

Settings → Integrations → **MCP servers** connects external [Model Context Protocol](https://modelcontextprotocol.io) servers. Each server has an id (`[a-z0-9_-]`), a label, a transport (`stdio` or Streamable HTTP), an optional tool allowlist and a timeout (5–600 seconds).

- **stdio** runs the configured command and arguments directly (no shell) with a minimal environment plus the server's own `env` map.
- **Streamable HTTP** accepts HTTPS endpoints, or plain HTTP only on loopback, refuses redirects and keeps the `Mcp-Session-Id` header between requests.
- Credential-looking stdio `command`/`args` and all `env`/`headers` values are encrypted in `.app-settings.json` (when a settings encryption key is in use) and are never returned by the API — only a `••••••••` mask; saving the mask keeps the stored value.
- Discovered tools are exposed as `mcp__<server>__<tool>`, results are capped and redacted, and results are treated as untrusted external data.
- MCP tools need approval on every call by default, even in Auto mode; set a per-tool policy to `never` only if you want to skip approval.
- Scheduled jobs and the Discord bot never list or call MCP tools.
- `GET /api/mcp/status`, `POST /api/mcp/<id>/test` and `POST /api/mcp/<id>/refresh` report and test servers without returning secrets.
- The AI cannot change `mcp_servers` through `update_settings`; only the Settings page can.

## Evaluation engine

Run repeatable prompt and model checks from the terminal or the local API:

```bash
python3 -m core.eval list
python3 -m core.eval run evals/suites/guardrails.json --provider openai --model gpt-4.1-mini --json
python3 -m core.eval show <run_id>
```

- Suites are JSON files in `evals/suites/` (seed suites: `basic.json`, `guardrails.json`, `json-output.json`). Each suite has a `name`, optional `system_prompt`, `settings_overrides`, optional `judge` config, and up to 50 `cases`. Each case has a unique `id`, user/assistant `messages`, and deterministic `checks`: `contains`, `not_contains`, `equals`, `regex`, `json_valid`, `json_path_equals`, `min_chars`, `max_chars`, `latency_ms_max`, `does_not_leak_secret`, `no_tool_claim`.
- Runs use an isolated copy of the current provider settings with the suite's `system_prompt` and overrides; memory retrieval, `AGENTS.md`, chat history and fallback models are off. Answers and errors are redacted of configured secrets and capped before they are stored.
- The optional judge asks a model at temperature 0 for strict JSON `{score, passed, reason}`, retries a bounded number of times on malformed output, and marks the case errored (never passed) if it still fails.
- Results are written atomically to local `logs/evals/` (gitignored), keep the newest 50 runs, and include usage, latency and a comparison with the previous run of the same suite (regressions and improvements per case).
- API: `GET /api/evals/suites`, `POST /api/evals/run` (`{"suite": "guardrails"}`, at most 10 cases per call), `GET /api/evals/runs` and `GET /api/evals/runs/<run_id>`. Endpoints use the normal paired-device auth and CSRF checks, a rate limit, and accept only suite files inside `evals/suites/` (path traversal is rejected). The **Eval** page in the sidebar lists these suites, runs a suite against the configured model, and shows the latest saved runs and case results through these endpoints.
- Known limitation: Python cannot stop a thread that is already running, so a provider call that times out keeps its shared-pool worker until the call returns. The shared daemon pool limits these workers to 8 per process, never blocks process shutdown, and the timed-out case is still recorded as an error with its real elapsed latency.

## Scheduler

The **Schedule** page stores cron-style jobs (5-field cron) in `scheduled-jobs.json` and runs them while the server is up, using the server's timezone.

- Each job has a name, schedule, prompt, optional model, enable flag, and an optional Discord channel ID for the result.
- A job runs unattended, so it may call tools itself without a chat approval (at most 6 tool rounds per run). Only a real final answer counts as success and is posted; an approval placeholder, an unreadable tool call, or an empty reply is recorded as a failed run with a reason instead of being sent.
- Each run is standalone: it finishes without creating or updating a chat conversation. The job records its last run time, status, and error.
- `AI_WEB_ENABLE_SCHEDULER` controls the background loops. Running `python app.py` starts them by default; set it to `0` to turn the scheduler, memory consolidation, and the idle update check off. Under an external WSGI server they stay off unless it is set to `1`.

## Memory consolidation

The **Memory** page runs a background filter that turns conversations into long-term memory. It is not on the chat path: nothing is retrieved into replies yet.

- **Light Sleep** ingests new history, drops exact and near duplicates, writes `memory/YYYY-MM-DD.md` and stages candidates.
- **REM Sleep** looks back 7 days (configurable), groups repeated topics, and labels their themes with the configured model.
- **Deep Sleep** scores every candidate with local code (recency, frequency, model importance, novelty, an explicit "remember this"), promotes the ones above the threshold (default `0.65`) into `MEMORY.md`, and writes the night's summary to `DREAMS.md`.
- The default schedule is `0 3 * * *`. A run starts only after the configured idle time (15 minutes) has passed, and keeps retrying until the catch-up time (`06:00`). A conversation that starts after it is already running does not pause it.
- Storage is two-tier: plain Markdown in `memory/`, `MEMORY.md`, `DREAMS.md` (open or edit them in Obsidian) plus `.app-memory.db`, a SQLite file holding scores, vectors and the FTS5 keyword index. No database server is involved.
- When a `sqlite-vec` `vec0.so` is present at `vendor/sqlite-vec/vec0.so` it backs the vector index; otherwise vectors stay in the same SQLite file and are compared in Python. FTS5 is used when the local SQLite build provides it.
- Turning **Let a model help summarise** off runs the whole filter offline; importance then comes from local heuristics. The summary model can also use its own Base URL, so chat stays on a cloud provider while summaries run on a local llama-server or Ollama. Every promoted entry keeps a hidden marker in `MEMORY.md`, so **Forget** can remove it from both tiers.

## Logs

The **Logs** page shows recent system events and agent/tool activity: provider calls, tool approvals, schedules, and server actions. It never shows API keys or file content.

- The in-memory window keeps the newest 1000 entries; `logs/app-log.jsonl` keeps the persistent log.
- Records older than `AI_WEB_LOG_RETENTION_DAYS` (default 30 days; `0` keeps them) are removed automatically on start and at most once an hour while the server runs.
- The server's own output log `logs/ai-web.log` cannot be trimmed by age (it is appended for as long as the server runs), so `start_web.sh` rotates it by size on start: at `AI_WEB_LOG_MAX_BYTES` (default 5 MB) it becomes `logs/ai-web.log.1`, and only `AI_WEB_LOG_BACKUPS` older copies (default 3) are kept.
- Entries can be downloaded as a file or deleted from the page.

## Update and server control

- **Update** shows the installed build and the last run, and can do a dry run (`update.sh --dry-run --no-restart`) or a real update. The **Version to install** selector chooses a branch (`main` by default), a specific release tag, or the latest release; both the check and the update use it, and the tag or branch name is typed directly. An idle automatic check uses the saved tag or branch, and branch `main` when the saved source is the latest release or nothing was saved. It runs `update.sh` with `--tag` or `--branch`, which replaces app files only and never touches `.env`, settings, auth state, certificates, history, logs, schedules, or `.venv`.
- **Server** sends start, stop, or restart to `start_web.sh`, which is the same script the CLI uses. A restart from the page waits two seconds so the response reaches the browser first.

## Discord bot

The app can run a Discord bot beside Flask and answer with the configured provider and model.

1. Create a bot in the [Discord Developer Portal](https://discord.com/developers/applications).
2. Enable **Message Content Intent**, then invite the bot with the `bot` scope and permission to send messages.
3. In Settings, enter the bot token, enable Discord, and save.
4. Mention the bot or send `!ai <message>` (the prefix is configurable).

Slash commands: `/help` lists everything, `/new` opens a new chat with web history, `/clear` clears the channel context, `/model` shows or changes the active model, `/models` changes provider/model, `/status` shows readiness, `/ping` checks latency, `/fallback` sets a channel fallback, `/skill name [prompt]` applies a skill to the next message or the given prompt, and `/skills` lists available skills. Changing the model and setting a fallback require the Discord **Administrator** permission.

Music commands work like Jockie Music: `/play name or link` joins your voice channel and queues a YouTube search, video, playlist or supported stream; `/pause`, `/resume`, `/skip`, `/stop`, `/leave`, `/nowplaying`, `/queue`, `/volume [0-200]`, `/loop [off|track|queue]`, `/shuffle`, `/remove position` and `/seek seconds` control playback. When the queue ends with loop off, the bot autoplays a related YouTube track like YouTube autoplay; it prefetches the related track while the current song plays so playback continues with little silence, and it skips recently played songs and duplicate titles so autoplay does not loop the same song. For playlists, `/play` reads the playlist list first without resolving every stream, starts the first track after one stream lookup, and resolves the stream URLs for the next three queued tracks in parallel in the background with a short cache and a global limit on concurrent yt-dlp lookups. Invite the bot with the **Connect** and **Speak** voice permissions. Playback needs `ffmpeg` on the host (Termux: `pkg install ffmpeg`); `yt-dlp`, `davey` 0.1.x (Discord DAVE voice encryption; `discord.py` 2.7.1 does not support 0.2.x yet), and `PyNaCl==1.5.0` are installed by `pip` from `requirements.txt` on non-Termux hosts. On Termux, `install.sh` and `update.sh` install `PyNaCl` with `pkg install python-pynacl`, keep it out of `pip`, and install `rust` and `maturin` to build `davey`. Restart the app after installing these packages.

**Limit who can use the bot.** Settings has two allowlists: *Allowed channels* and *Allowed users*. A blank list means no limit; when filled, messages and slash commands from any other channel or user are ignored, so only the listed people and rooms can spend your API credit. A DM is allowed by its own DM channel ID — enable Discord **Developer Mode** and use *Copy ID*. The `.env` equivalents are `DISCORD_ALLOWED_CHANNEL_IDS` and `DISCORD_ALLOWED_USER_IDS`. Schedules sent to Discord still need Administrator rights.

## Device pairing

The web interface requires a paired device; Pairing Keys are generated only on the server.

- Create a key with `python app.py --pairing-key` (or `./start_web.sh --pair`). The first start with no paired device prints one automatically.
- On the client, open `http://<machine-ip>:5000/pair` and enter the key. A valid key issues an `HttpOnly` session cookie lasting `AI_WEB_SESSION_DAYS` (default 30).
- Keys are single-use and expire after `AI_WEB_PAIRING_TTL_MINUTES` (default 30). Only SHA-256 hashes are stored, in `.app-auth.json`, which is excluded from Git.
- Review, revoke, or add devices in **Settings → Security**. `python app.py --revoke-sessions` revokes every device.
- `AI_WEB_AUTH=off` disables pairing and is meant only for a fully trusted network. Unpaired pages redirect to `/pair`; `/api/auth/status` stays reachable for health checks.
- Behind a TLS-terminating reverse proxy set `AI_WEB_TRUST_PROXY=1` so `X-Forwarded-Proto` is trusted and the session cookie is marked `Secure`.

## HTTPS

The app can terminate HTTPS itself; `openssl` is the only requirement.

- **From the page:** **Settings → Web and HTTPS**, choose HTTP, HTTPS with certificate files, or HTTPS with an ad-hoc certificate, save, and restart. A page cannot follow a restart that changes the protocol, so it shows the new address instead.
- Create a self-signed certificate for the LAN IP: `./start_web.sh --make-cert 192.168.0.50` (on Termux install `openssl` with `pkg install openssl-tool`). It writes `certs/cert.pem` and `certs/key.pem`, which are excluded from Git.
- Set `AI_WEB_TLS_CERT` and `AI_WEB_TLS_KEY` in `.env`, run `./start_web.sh --restart`, then open `https://<machine-ip>:5000`. Session cookies become `Secure` automatically.
- The page's "certificate files" mode prefers `certs/cert.pem` + `certs/key.pem`; without them it keeps a usable pair already set in `.env` instead of refusing the mode the server is running with.
- `AI_WEB_TLS_ADHOC=1` (or the ad-hoc mode in the page) creates a self-signed certificate with `openssl`, covering `localhost`, `127.0.0.1`, the hostname, and the LAN address, and reuses `certs/adhoc-cert.pem` / `certs/adhoc-key.pem` on later starts. No Python `cryptography` package is needed.
- Switching HTTPS → HTTP does not keep the old sign-in: browsers do not send the `Secure` cookie over HTTP, and `ai-web-session-http` is issued only after a new pairing. The separate cookie name is what lets a device pair again over HTTP.
- A self-signed certificate warns the browser once. Use a certificate from a trusted CA, or install your local CA on each device, to avoid it.
- Behind a reverse proxy (Caddy, nginx, `tailscale serve`) leave `AI_WEB_TLS_*` empty and set `AI_WEB_TRUST_PROXY=1`; the proxy must overwrite `X-Forwarded-Proto` on every request.
- `tailscale cert` must run on the node that owns the name. The Tailscale app on Android has no CLI, so a Termux/Android server cannot issue its own Tailscale certificate — run `tailscale serve` on another tailnet node that proxies to it, or use a trusted CA.

## Files and data

| Path | Contents | Committed |
| --- | --- | --- |
| `app.py` | Flask assembly and entrypoint (app, hooks, blueprints, server) | yes |
| `core/` | Settings, storage, providers, tools, TLS and shared helpers | yes |
| `services/` | Cron scheduler and the optional Discord bot | yes |
| `routes/` | HTTP blueprints for the chat page and the pairing page | yes |
| `core/memory/` | Background memory consolidation (Light/REM/Deep) | yes |
| `templates/index/` | Chat page entrypoints; `modules/` contains JavaScript features and `styles/` contains component CSS | yes |
| `templates/pair/` | Pairing page HTML, CSS, JS | yes |
| `scripts/checks/` | Automated CSS, accessibility and bilingual UI checks | yes |
| `scripts/hooks/` | Git hooks for repository safety checks | yes |
| `skills/` | Skills, one folder per skill: `SKILL.md` plus optional `scripts/`, `references/` and `assets/` | yes (unless you add your own) |
| `install.sh`, `start_web.sh`, `update.sh` | Installer, process control, updater | yes |
| `.env` | Provider keys and runtime configuration | no |
| `.app-settings.json` | Settings saved from the page | no |
| `workspace/AGENTS.md` | Host instructions read into prompts while enabled in Settings → Agent | no |
| `.app-auth.json` | Pairing Key and session hashes | no |
| `certs/` | TLS certificate, private key, ad-hoc files | no |
| `history/` | Conversation history | no |
| `logs/` | Application and server logs | no |
| `scheduled-jobs.json` | Scheduled jobs | no |
| `memory/`, `MEMORY.md`, `DREAMS.md` | Daily notes and promoted long-term memory | no |
| `.app-memory.db` | SQLite memory index: scores, vectors, FTS5 | no |

Never commit `.env`, `.app-settings.json`, `.app-auth.json`, `certs/` (especially `key.pem`), `history/`, `logs/`, `scheduled-jobs.json`, `memory/`, `MEMORY.md`, `DREAMS.md`, or `.app-memory.db`, and never copy them between machines.
