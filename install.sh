#!/usr/bin/env bash
# Install AI Web automatically (Termux / Linux / macOS)
#
# Usage:
#   bash install.sh
#
# The script creates .venv, installs dependencies, creates .env from .env.example,
# prepares the required folders, and drops README/LICENSE/extra docs unless AI_WEB_KEEP_DOCS=1.

set -eu

APP_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

info() { printf '📦 %s\n' "$1"; }
ok() { printf '✅ %s\n' "$1"; }
die() {
  printf '❌ %s\n' "$1" >&2
  exit 1
}

case "${1:-}" in
  -h|--help)
    sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
esac

TMP_REQUIREMENTS=""
cleanup_tmp_requirements() {
  if [ -n "$TMP_REQUIREMENTS" ]; then
    rm -f "$TMP_REQUIREMENTS"
  fi
  return 0
}
trap cleanup_tmp_requirements EXIT

is_termux() {
  [ -n "${PREFIX:-}" ] && [ -d "${PREFIX:-}/bin" ] && command -v pkg >/dev/null 2>&1
}

# requirements.txt pins cryptography for every non-Android platform, but pip
# never sees that line on Termux: the installer filters it and uses the system
# python-cryptography package instead. Check the system package here so an old
# or half-built copy cannot pass the install silently.
TERMUX_CRYPTO_MIN="50.0.0"

crypto_version_ok() {
  "$1" -c '
import re
import sys

from cryptography import __version__


def parse(value):
    parts = [int(part) for part in re.findall(r"\d+", value)[:3]]
    return tuple(parts + [0] * (3 - len(parts)))


raise SystemExit(0 if parse(__version__) >= parse(sys.argv[1]) else 1)
' "$TERMUX_CRYPTO_MIN" >/dev/null 2>&1
}

ensure_termux_crypto() {
  is_termux || return 0
  if ! pkg list-installed 2>/dev/null | grep -q '^python-cryptography/'; then
    pkg install -y python-cryptography </dev/null >/dev/null ||
      pkg install -y python-cryptography </dev/null ||
      die "Failed to install python-cryptography — try: pkg install python-cryptography"
  fi
  local cfg="$APP_DIR/.venv/pyvenv.cfg"
  if [ -f "$cfg" ] && ! grep -q '^include-system-site-packages *= *true' "$cfg"; then
    sed -i 's/^include-system-site-packages.*/include-system-site-packages = true/' "$cfg"
  fi
  if ! "$VENV_PY" -c 'from cryptography.fernet import Fernet' >/dev/null 2>&1; then
    die "python-cryptography is not importable by .venv — run: pkg install python-cryptography"
  fi
  if ! crypto_version_ok "$VENV_PY"; then
    die "python-cryptography is older than $TERMUX_CRYPTO_MIN — run: pkg update && pkg install python-cryptography"
  fi
}

ensure_termux_pynacl() {
  is_termux || return 0
  if ! pkg list-installed 2>/dev/null | grep -q '^python-pynacl/'; then
    info "Installing Termux PyNaCl package (python-pynacl)"
    pkg install -y python-pynacl </dev/null >/dev/null ||
      pkg install -y python-pynacl </dev/null ||
      die "Failed to install python-pynacl — try: pkg install python-pynacl"
  fi
  local cfg="$APP_DIR/.venv/pyvenv.cfg"
  if [ -f "$cfg" ] && ! grep -q '^include-system-site-packages *= *true' "$cfg"; then
    sed -i 's/^include-system-site-packages.*/include-system-site-packages = true/' "$cfg"
  fi
  if ! "$VENV_PY" -c 'import nacl.secret' >/dev/null 2>&1; then
    die "python-pynacl is not importable by .venv — run: pkg install python-pynacl"
  fi
}

ensure_termux_davey_tools() {
  is_termux || return 0
  local missing=""
  local package
  for package in rust maturin; do
    pkg list-installed 2>/dev/null | grep -q "^${package}/" || missing="$missing $package"
  done
  if [ -n "$missing" ]; then
    info "Installing Termux DAVE build tools (rust maturin)"
    pkg install -y rust maturin </dev/null >/dev/null ||
      pkg install -y rust maturin </dev/null ||
      die "Failed to install rust and maturin — try: pkg install rust maturin"
  fi
  command -v rustc >/dev/null 2>&1 && command -v cargo >/dev/null 2>&1 &&
    command -v maturin >/dev/null 2>&1 &&
    return 0
  die "rust, cargo and maturin are required to build davey — try: pkg install rust maturin"
}

ensure_termux_build_tools() {
  is_termux || return 0
  if ! pkg list-installed 2>/dev/null | grep -q '^build-essential/'; then
    info "Installing Termux build tools (build-essential)"
    pkg install -y build-essential </dev/null >/dev/null ||
      pkg install -y build-essential </dev/null ||
      die "Failed to install build-essential — try: pkg install build-essential"
  fi
  command -v clang >/dev/null 2>&1 && command -v cc >/dev/null 2>&1 &&
    return 0
  die "build tools are missing after installing build-essential — try: pkg install build-essential"
}

install_requirements() {
  local requirements="$1"
  if is_termux; then
    TMP_REQUIREMENTS="$(mktemp)" || die "Could not create a temporary requirements file"
    # Termux provides cryptography and PyNaCl through pkg; pip cannot build
    # cryptography 50 without a Rust toolchain for the Android target.
    awk '
      {
        line = $0
        sub(/^[[:space:]]+/, "", line)
        name = tolower(line)
        if (name ~ /^cryptography([[:space:]]*[^a-z0-9_-].*)?$/) next
        if (name ~ /^pynacl([[:space:]]*[^a-z0-9_-].*)?$/) next
        if (name ~ /^davey([[:space:]]*[^a-z0-9_-].*)?$/) next
        print
      }
    ' "$requirements" > "$TMP_REQUIREMENTS" ||
      die "Could not prepare the Termux requirements file"
    info "Installing dependencies (Termux: python-cryptography and python-pynacl come from pkg)"
    "$VENV_PY" -m pip install --quiet -r "$TMP_REQUIREMENTS" ||
      die "Failed to install dependencies — check your internet connection and try again"
    awk '
      {
        line = $0
        sub(/^[[:space:]]+/, "", line)
        if (tolower(line) ~ /^davey([[:space:]]*[^a-z0-9_-].*)?$/) print line
      }
    ' "$requirements" > "$TMP_REQUIREMENTS" ||
      die "Could not prepare the Termux davey requirements file"
    if [ -s "$TMP_REQUIREMENTS" ]; then
      info "Building davey from source for Discord DAVE voice support"
      PYTHONPATH="$APP_DIR/scripts/termux/maturin_shim${PYTHONPATH:+:$PYTHONPATH}" \
        "$VENV_PY" -m pip install --quiet --no-build-isolation -r "$TMP_REQUIREMENTS" ||
        die "Failed to install davey — check the rust and maturin packages and try again"
    fi
    rm -f "$TMP_REQUIREMENTS"
    TMP_REQUIREMENTS=""
  else
    "$VENV_PY" -m pip install --quiet -r "$requirements" ||
      die "Failed to install dependencies — check your internet connection and try again"
  fi
}

# ---------- 1. Check Python / the existing .venv ----------
VENV_PY="$APP_DIR/.venv/bin/python"

venv_ok() {
  [ -x "$VENV_PY" ] &&
    "$VENV_PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

PYTHON_BIN=""
if [ -z "${PYTHON:-}" ] && venv_ok; then
  # Reinstalling on a prepared machine: the existing .venv works without Python on PATH.
  info "Found an existing .venv, reusing it ($("$VENV_PY" --version 2>&1))"
else
  PYTHON_BIN="${PYTHON:-}"
  PYTHON_TOO_OLD=""
  if [ -z "$PYTHON_BIN" ]; then
    for candidate in python3 python; do
      command -v "$candidate" >/dev/null 2>&1 || continue
      if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        PYTHON_BIN="$candidate"
        break
      fi
      PYTHON_TOO_OLD="$candidate"
    done
  fi

  if [ -z "$PYTHON_BIN" ]; then
    if [ -x "$VENV_PY" ]; then
      die "An existing .venv is unusable and no Python was found on PATH — check .venv or install Python again"
    fi
    if [ -n "$PYTHON_TOO_OLD" ]; then
      die "Found $PYTHON_TOO_OLD but Python 3.10 or newer is required (found $("$PYTHON_TOO_OLD" --version 2>&1)) — install a newer Python or set PYTHON=/path/to/python3"
    fi
    die "Python not found — install it first: pkg install python (Termux) or sudo apt install python3 python3-venv"
  fi

  if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
    die "Python 3.10 or newer is required (found $("$PYTHON_BIN" --version 2>&1))"
  fi
  info "Using $("$PYTHON_BIN" --version 2>&1) at $(command -v "$PYTHON_BIN")"
fi

# ---------- 2. Create the virtual environment ----------
# Branch instead of expanding an optional array: an empty "${arr[@]}" is an
# unbound variable under set -u on the bash 3.2 shipped by macOS.
create_venv() {
  if is_termux; then
    # Termux provides python-cryptography as a system package; the venv must
    # be able to see it instead of pip building the sdist from source.
    "$PYTHON_BIN" -m venv --system-site-packages .venv
  else
    "$PYTHON_BIN" -m venv .venv
  fi
}

if [ -n "$PYTHON_BIN" ]; then
  if [ -x "$VENV_PY" ]; then
    info "Updating .venv to use $("$PYTHON_BIN" --version 2>&1)"
    create_venv || die "Failed to update .venv — on Debian/Ubuntu install python3-venv"
  else
    info "Creating .venv"
    create_venv || die "Failed to create .venv — on Debian/Ubuntu install python3-venv"
  fi
fi

[ -x "$VENV_PY" ] || die "Not found: $VENV_PY"

# ---------- 3. Install dependencies ----------
info "Updating pip"
"$VENV_PY" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true

if is_termux; then
  info "Using Termux packages python-cryptography, python-pynacl, rust, maturin and build-essential"
  ensure_termux_build_tools
  ensure_termux_crypto
  ensure_termux_pynacl
  ensure_termux_davey_tools
fi

info "Installing dependencies from requirements.txt (this may take a while)"
install_requirements requirements.txt

# pip can succeed while the interpreter still cannot import the packages (a
# .venv rebuilt by another Python version keeps the old ones in a different
# lib/pythonX.Y folder). Stop here with one line instead of letting the first
# start write a ModuleNotFoundError traceback into logs/ai-web.log.
if ! "$VENV_PY" -c 'import flask, requests, dotenv, cryptography' >/dev/null 2>&1; then
  die "Dependencies are installed but not importable by $VENV_PY — run: $VENV_PY -m pip install -r requirements.txt"
fi

# ---------- 4. Configuration file and folders ----------
if [ ! -f .env ]; then
  (umask 077; cp .env.example .env; chmod 600 .env)
  info "Created .env from .env.example"
else
  info "Found an existing .env, not overwriting it"
fi

mkdir -p logs history

# ---------- 5. Remove documentation the app never reads ----------
# A git clone or a ZIP brings the README, the license and docs/ with it, but the
# running app never opens them. Delete every one of them after install so a phone
# keeps the space. Set AI_WEB_KEEP_DOCS=1 to keep the documentation.
if [ "${AI_WEB_KEEP_DOCS:-0}" = "1" ]; then
  info "Keeping README, LICENSE and docs/ (AI_WEB_KEEP_DOCS=1)"
else
  REMOVED_DOCS=""
  remove_doc() {
    [ -e "$1" ] || return 0
    if rm -rf "$1" 2>/dev/null; then
      REMOVED_DOCS="$REMOVED_DOCS ${1#"$APP_DIR"/}"
    else
      info "Could not remove ${1#"$APP_DIR"/} (permission denied) — leaving it in place"
    fi
  }
  for path in README.md README.th.md LICENSE; do
    remove_doc "$APP_DIR/$path"
  done
  if [ -d "$APP_DIR/docs" ] && [ ! -L "$APP_DIR/docs" ]; then
    for path in "$APP_DIR/docs"/*; do
      [ -e "$path" ] || continue
      remove_doc "$path"
    done
    rmdir "$APP_DIR/docs" 2>/dev/null || true
  fi
  if [ -n "$REMOVED_DOCS" ]; then
    info "Removed unused documentation:$REMOVED_DOCS"
  fi
fi

chmod +x start_web.sh 2>/dev/null || true

# ---------- 6. startweb command (Termux) ----------
LINKED=""
if [ -n "${PREFIX:-}" ] && [ -d "$PREFIX/bin" ] && [ -d /data/data/com.termux ]; then
  ln -sf "$APP_DIR/start_web.sh" "$PREFIX/bin/startweb" && LINKED="$PREFIX/bin/startweb"
fi

# ---------- 7. Summary ----------
ok "Installation complete"
printf '\n'
printf 'Next steps:\n'
printf '  1) Add the provider API key to %s\n' "$APP_DIR/.env"
printf '  2) Start the server:  ./start_web.sh --start\n'
if [ -n "$LINKED" ]; then
  printf '     or use the short command:  startweb --start  (installed at %s)\n' "$LINKED"
fi
printf '  3) Open the web app at http://127.0.0.1:5000\n'
printf '     Other devices on the same network use http://<IP-of-this-machine>:5000\n'
printf '\n'
printf 'Note: the system uses a Pairing Key instead of a login page — open /pair and enter the key from ./start_web.sh --pair\n'
