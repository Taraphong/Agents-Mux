# Contributing

Thank you for helping improve **AI Web on Termux**. This guide explains how to set up the project, make changes, run verification checks, and submit work to the repository.

## Requirements

- Python 3.10 or newer
- Node.js and npm
- Git
- A machine that can run Flask and open the application in a web browser

## Local setup

Clone the repository and create a virtual environment:

```bash
git clone <repository-url>
cd Agents-mux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt
npm install
```

Create the local environment file from the template:

```bash
cp .env.example .env
```

Never commit `.env`, API keys, certificates, private keys, or runtime state.

## Running locally

Start the web application with:

```bash
./start_web.sh
```

Open the URL and port reported by the script in a browser.

## Branches

Update `main` before creating a new branch:

```bash
git switch main
git pull --ff-only
git switch --no-track -c <type>/<agent>/<short-purpose> origin/main
```

Examples:

```text
feat/codex/add-provider
fix/codex/settings-validation
test/codex/memory-retrieval
docs/codex/update-contributing
```

If the work continues an existing unmerged branch, continue on that branch instead of creating an unnecessary second branch.

## Development guidelines

- `app.py` is the only Flask assembly point. Modules under `core/`, `routes/`, and `services/` must not import `app`.
- Keep the module dependency graph acyclic.
- Keep provider catalog data and provider-specific request/response handling in their designated modules.
- Route settings writes through `core/settings_update.py`.
- Add chat-page features as plain ES modules without introducing a bundler.
- Keep all user-visible application text bilingual in English and Thai.
- Preserve public data contracts, including conversation history and settings response shapes.
- Preserve accessibility, keyboard focus, theme contrast, and balanced CSS braces.
- Use `apply_patch` for file edits.
- Change only files related to the task and preserve other contributors' work.

## Tests and checks

Run the full verification gate when practical:

```bash
bash scripts/check_all.sh
```

Useful focused checks include:

```bash
pytest tests/test_<name>.py
node --test tests/js/<name>.test.js
node scripts/checks/check_i18n.mjs
python3 scripts/checks/check_accessibility.py
npm run typecheck
```

When changing the UI, verify both light and dark themes, including hover, focus, active colors, contrast, and layout in a browser.

When changing behavior, add or update meaningful tests for that behavior.

## Commit messages

Write commit messages in English and describe the outcome clearly:

```text
Add provider timeout handling
Fix bilingual settings validation
Update memory retrieval tests
```

## Pull requests

Before pushing, review the diff and staged file names:

```bash
git diff
git diff --cached --name-only
git status
```

Push only to the feature branch:

```bash
git push -u origin <branch-name>
```

Pull requests should include:

- The problem or goal addressed
- The solution and key files affected
- The verification commands run and their results
- Any known limitations or follow-up work

Never push directly to protected `main`, and do not open a pull request on the user's behalf without explicit instruction.

## Security and local data

Never commit or expose any of the following:

- API keys, passwords, tokens, or `.env`
- `certs/`, especially private keys
- `.app-*`, history, logs, memory, or workspace data
- Virtual environments, `node_modules/`, or cache files

For Termux development smoke tests, use the `ts` SSH alias and the documented deployment excludes in `AGENTS.md`. Do not copy secrets, runtime state, `AGENTS.md`, `docs/`, or development documentation to the deployed host.
