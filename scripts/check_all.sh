#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

python3 -m py_compile app.py
python3 scripts/checks/check_css_braces.py
ruff check .
ruff format --check
mypy core/ routes/ services/
node --test
node scripts/checks/check_i18n.mjs
python3 scripts/checks/check_accessibility.py
npm run typecheck
pytest --cov=core --cov=routes --cov=services
