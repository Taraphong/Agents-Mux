#!/bin/bash
# Pull the newest project files from GitHub and restart the server.
#
# Usage:
#   ./update.sh                 Download the latest published release, install
#                               changed dependencies, restart, and check server.
#   ./update.sh --tag v1.2.3    Install a specific release (or roll back).
#   ./update.sh --branch main   Use a branch instead of a release; the web page
#                               defaults to main and can pass any branch name.
#   ./update.sh --repo owner/repo
#   ./update.sh --no-restart    Copy files only (no restart or health check).
#   ./update.sh --dry-run       Show what would be updated without writing.
#   ./update.sh --help
#
# The updater only replaces app files (app.py, core/, services/, routes/,
# templates/, skills/, install scripts). It never touches .env,
# .app-settings.json, .app-auth.json, certs/, history/, logs/,
# the agent working folder, scheduled-jobs.json, or .venv.
#
# Environment overrides:
#   AI_WEB_UPDATE_REPO     Default: Taraphong/Agents-mux
#   AI_WEB_UPDATE_TAG      Release tag to install (default: latest release)
#   AI_WEB_UPDATE_BRANCH   Development branch; overrides release selection
#   AI_WEB_UPDATE_TOKEN    GitHub token for a private repository (requires
#                          curl; it is only sent to GitHub over HTTPS)
#                          (or set GITHUB_TOKEN)
#   AI_WEB_UPDATE_URL      Full tarball URL (mirror or offline copy)

set -u

SCRIPT_PATH="${BASH_SOURCE[0]}"
for _ in 1 2 3 4 5 6 7 8; do
  [ -L "$SCRIPT_PATH" ] || break
  _target="$(readlink "$SCRIPT_PATH" 2>/dev/null)" || break
  case "$_target" in
    /*) SCRIPT_PATH="$_target" ;;
    *) SCRIPT_PATH="$(dirname "$SCRIPT_PATH")/$_target" ;;
  esac
done
APP_DIR="$(cd -P "$(dirname "$SCRIPT_PATH")" && pwd)"
if [ -x "$APP_DIR/.venv/bin/python" ]; then
  PYTHON="$APP_DIR/.venv/bin/python"
else
  PYTHON="$(command -v python3 || command -v python || true)"
fi

REPO="${AI_WEB_UPDATE_REPO:-Taraphong/Agents-mux}"
BRANCH="${AI_WEB_UPDATE_BRANCH:-}"
TAG="${AI_WEB_UPDATE_TAG:-}"
RESTART=1
DRY_RUN=0

# Files and folders that make up the running app. Anything not listed here is
# machine-specific data and must survive an update untouched.
APP_FILES="app.py requirements.txt install.sh start_web.sh update.sh .env.example"
APP_DIRS="templates skills core services routes"

say() {
  printf '%s\n' "$*"
}

die() {
  say "❌ $*" >&2
  exit 1
}

is_termux() {
  [ -n "${PREFIX:-}" ] && [ -d "${PREFIX:-}/bin" ] && command -v pkg >/dev/null 2>&1
}

# requirements.txt pins cryptography for every non-Android platform, but pip
# never sees that line on Termux: the updater filters it and uses the system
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
  [ -n "${PYTHON:-}" ] || return 0
  if ! pkg list-installed 2>/dev/null | grep -q '^python-cryptography/'; then
    pkg install -y python-cryptography </dev/null >/dev/null ||
      pkg install -y python-cryptography </dev/null ||
      die "Failed to install python-cryptography — try: pkg install python-cryptography"
  fi
  local cfg="$APP_DIR/.venv/pyvenv.cfg"
  if [ -f "$cfg" ] && ! grep -q '^include-system-site-packages *= *true' "$cfg"; then
    sed -i 's/^include-system-site-packages.*/include-system-site-packages = true/' "$cfg"
  fi
  if ! "$PYTHON" -c 'from cryptography.fernet import Fernet' >/dev/null 2>&1; then
    die "python-cryptography is not importable by the active Python — run: pkg install python-cryptography"
  fi
  if ! crypto_version_ok "$PYTHON"; then
    die "python-cryptography is older than $TERMUX_CRYPTO_MIN — run: pkg update && pkg install python-cryptography"
  fi
}

ensure_termux_pynacl() {
  is_termux || return 0
  [ -n "${PYTHON:-}" ] || return 0
  if ! pkg list-installed 2>/dev/null | grep -q '^python-pynacl/'; then
    say "🔐 Installing Termux PyNaCl package (python-pynacl)"
    pkg install -y python-pynacl </dev/null >/dev/null ||
      pkg install -y python-pynacl </dev/null ||
      die "Failed to install python-pynacl — try: pkg install python-pynacl"
  fi
  local cfg="$APP_DIR/.venv/pyvenv.cfg"
  if [ -f "$cfg" ] && ! grep -q '^include-system-site-packages *= *true' "$cfg"; then
    sed -i 's/^include-system-site-packages.*/include-system-site-packages = true/' "$cfg"
  fi
  if ! "$PYTHON" -c 'import nacl.secret' >/dev/null 2>&1; then
    die "python-pynacl is not importable by the active Python — run: pkg install python-pynacl"
  fi
}

ensure_termux_davey_tools() {
  is_termux || return 0
  [ -n "${PYTHON:-}" ] || return 0
  local missing=""
  local package
  for package in rust maturin; do
    pkg list-installed 2>/dev/null | grep -q "^${package}/" || missing="$missing $package"
  done
  if [ -n "$missing" ]; then
    say "🦀 Installing Termux DAVE build tools (rust maturin)"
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
  [ -n "${PYTHON:-}" ] || return 0
  if ! pkg list-installed 2>/dev/null | grep -q '^build-essential/'; then
    say "🛠️  Installing Termux build tools (build-essential)"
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
    local filtered="$WORK_DIR/requirements.termux.txt"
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
    ' "$requirements" > "$filtered" ||
      die "Could not prepare the Termux requirements file"
    say "🐍 Installing dependencies (Termux: python-cryptography and python-pynacl come from pkg; build tools ensured)"
    "$PYTHON" -m pip install --quiet -r "$filtered" ||
      die "Could not install the dependencies (it will retry on the next update)"
    awk '
      {
        line = $0
        sub(/^[[:space:]]+/, "", line)
        if (tolower(line) ~ /^davey([[:space:]]*[^a-z0-9_-].*)?$/) print line
      }
    ' "$requirements" > "$filtered" ||
      die "Could not prepare the Termux davey requirements file"
    if [ -s "$filtered" ]; then
      say "🦀 Building davey from source for Discord DAVE voice support"
      PYTHONPATH="$APP_DIR/scripts/termux/maturin_shim${PYTHONPATH:+:$PYTHONPATH}" \
        "$PYTHON" -m pip install --quiet --no-build-isolation -r "$filtered" ||
        die "Could not build davey — check the rust and maturin packages"
    fi
  else
    "$PYTHON" -m pip install --quiet -r "$requirements" ||
      die "Could not install the dependencies (it will retry on the next update)"
  fi
}

usage() {
  sed -n '2,27p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --branch)
      [ "$#" -ge 2 ] || die "--branch requires a branch name"
      BRANCH="$2"
      TAG=""
      shift 2
      ;;
    --tag)
      [ "$#" -ge 2 ] || die "--tag requires a release tag"
      TAG="$2"
      BRANCH=""
      shift 2
      ;;
    --repo)
      [ "$#" -ge 2 ] || die "--repo requires owner/repo"
      REPO="$2"
      shift 2
      ;;
    --no-restart)
      RESTART=0
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "Unknown option: $1 (use --help for usage)"
      ;;
  esac
done

case "$REPO" in
  */*) ;;
  *) die "--repo must look like owner/repo" ;;
esac
if [ -n "$BRANCH" ]; then
  case "$BRANCH" in
    *[!A-Za-z0-9._/-]*) die "Invalid branch name: $BRANCH" ;;
  esac
elif [ -n "$TAG" ]; then
  case "$TAG" in
    *[!A-Za-z0-9._+-]*) die "Invalid release tag: $TAG" ;;
  esac
fi

[ -f "$APP_DIR/app.py" ] || die "app.py not found in $APP_DIR — run this script from the project folder"

# Resolve Termux cryptography before stopping the server or downloading a new
# release, so a package-manager problem cannot leave the app unreachable.
if [ "$DRY_RUN" -eq 0 ]; then
  ensure_termux_build_tools
  ensure_termux_crypto
  ensure_termux_pynacl
  ensure_termux_davey_tools
fi

UPDATE_TOKEN="${AI_WEB_UPDATE_TOKEN:-${GITHUB_TOKEN:-}}"

# The token is only ever sent to GitHub's own HTTPS endpoints; a custom
# AI_WEB_UPDATE_URL mirror must never inherit the GitHub credential.
is_github_update_url() {
  case "$1" in
    https://api.github.com/*|https://github.com/*|https://codeload.github.com/*) return 0 ;;
    *) return 1 ;;
  esac
}

fetch_to() {
  local url="$1" output="$2" token=""
  if [ -n "$UPDATE_TOKEN" ] && is_github_update_url "$url"; then
    token="$UPDATE_TOKEN"
  fi
  if command -v curl >/dev/null 2>&1; then
    if [ -n "$token" ]; then
      # --proto/--proto-redir keep every hop on HTTPS, so the credential is
      # never sent over plain HTTP after a redirect.
      curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 --max-time 180 \
        -H "Authorization: Bearer $token" \
        -H "Accept: application/vnd.github+json" \
        "$url" -o "$output"
    else
      curl -fsSL --retry 2 --max-time 180 "$url" -o "$output"
    fi
    return $?
  fi
  if command -v wget >/dev/null 2>&1; then
    if [ -n "$token" ]; then
      # wget re-sends headers after a redirect and cannot restrict the scheme
      # of later hops, so authenticated downloads need curl.
      say "❌ Downloading a private repo needs curl — install it first: pkg install curl" >&2
      return 1
    fi
    wget -q -T 180 -O "$output" "$url"
    return $?
  fi
  say "❌ curl or wget was not found — install one first: pkg install curl" >&2
  return 1
}

TMP_ROOT="${TMPDIR:-/tmp}"
mkdir -p "$TMP_ROOT" 2>/dev/null || true
WORK_DIR="$(mktemp -d "$TMP_ROOT/ai-web-update.XXXXXX")" || die "Could not create the temporary folder"
cleanup() {
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT INT TERM

ARCHIVE_URL="${AI_WEB_UPDATE_URL:-}"
SOURCE_REF=""
if [ -z "$ARCHIVE_URL" ]; then
  if [ -n "$BRANCH" ]; then
    SOURCE_REF="$BRANCH"
    if [ -n "$UPDATE_TOKEN" ]; then
      ARCHIVE_URL="https://api.github.com/repos/$REPO/tarball/$BRANCH"
    else
      ARCHIVE_URL="https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz"
    fi
  else
    if [ -z "$TAG" ]; then
      RELEASE_INFO_URL="https://api.github.com/repos/$REPO/releases/latest"
      if ! fetch_to "$RELEASE_INFO_URL" "$WORK_DIR/release.json"; then
        die "Could not find the latest published release for $REPO — publish a release first, or use --branch main during development"
      fi
      TAG="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("tag_name", ""))' "$WORK_DIR/release.json" 2>/dev/null || true)"
      [ -n "$TAG" ] || die "GitHub returned no release tag for $REPO — publish a release first, or use --branch main during development"
    fi
    case "$TAG" in
      *[!A-Za-z0-9._+-]*) die "Invalid release tag: $TAG" ;;
    esac
    SOURCE_REF="$TAG"
    if [ -n "$UPDATE_TOKEN" ]; then
      ARCHIVE_URL="https://api.github.com/repos/$REPO/tarball/$TAG"
    else
      ARCHIVE_URL="https://github.com/$REPO/archive/refs/tags/$TAG.tar.gz"
    fi
  fi
else
  SOURCE_REF="${TAG:-${BRANCH:-custom source}}"
fi
say "⬇️  Fetching $REPO ($SOURCE_REF)"
if ! fetch_to "$ARCHIVE_URL" "$WORK_DIR/source.tar.gz"; then
  die "Download failed: $ARCHIVE_URL (check the network, the repo/branch name, or AI_WEB_UPDATE_TOKEN for a private repo)"
fi
[ -s "$WORK_DIR/source.tar.gz" ] || die "The downloaded file is empty"

mkdir -p "$WORK_DIR/source"
if ! tar -xzf "$WORK_DIR/source.tar.gz" -C "$WORK_DIR/source" 2>"$WORK_DIR/tar.log"; then
  cat "$WORK_DIR/tar.log" >&2 2>/dev/null || true
  die "Could not extract the archive (tar is required: pkg install tar)"
fi

set -- "$WORK_DIR"/source/*/
[ -d "${1:-}" ] || die "No project folder was found in the downloaded archive"
SOURCE_DIR="${1%/}"
[ -f "$SOURCE_DIR/app.py" ] || die "The downloaded files have no app.py — check the repo/branch"

say "📦 Source: $REPO@$SOURCE_REF"
say "📁 Destination: $APP_DIR"

# Count the files that actually differ, so the web page can say how many there
# are. --dry-run runs the same count, so a check reports what an update would
# change instead of having to parse the per-file lines.
count_dir_changes() {
  src="$1"
  dst="$2"
  count=0
  while IFS= read -r path; do
    cmp -s "$path" "$dst/${path#"$src"/}" 2>/dev/null || count=$((count + 1))
  done < <(find "$src" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' 2>/dev/null)
  printf '%s' "$count"
}

CHANGED_COUNT=0
SERVER_STOPPED=0

# Replacing app files while the old process serves requests can hand a browser
# the new entry script before the matching routes are loaded. Stop the server
# right before the first write, so a real update swaps files while the port is
# closed and starts the new release afterwards.
prepare_for_update_write() {
  [ "$DRY_RUN" -eq 1 ] && return 0
  [ "$RESTART" -eq 1 ] || return 0
  [ "$SERVER_STOPPED" -eq 1 ] && return 0
  [ -x "$APP_DIR/start_web.sh" ] || die "No runnable start_web.sh found"
  say "⏹️  Stopping the server before replacing app files"
  if ! "$APP_DIR/start_web.sh" --stop >/dev/null 2>&1; then
    die "Could not stop the server before replacing app files"
  fi
  SERVER_STOPPED=1
}

# Keep the old dependency list so the updater can tell whether pip must run.
OLD_REQUIREMENTS=""
if [ -f "$APP_DIR/requirements.txt" ]; then
  cp -f "$APP_DIR/requirements.txt" "$WORK_DIR/old-requirements.txt" 2>/dev/null \
    && OLD_REQUIREMENTS="$WORK_DIR/old-requirements.txt"
fi

for file in $APP_FILES; do
  [ -f "$SOURCE_DIR/$file" ] || continue
  if [ -f "$APP_DIR/$file" ] && cmp -s "$SOURCE_DIR/$file" "$APP_DIR/$file"; then
    say "   = $file (unchanged)"
    continue
  fi
  say "   → $file"
  CHANGED_COUNT=$((CHANGED_COUNT + 1))
  if [ "$DRY_RUN" -eq 0 ]; then
    prepare_for_update_write
    cp -f "$SOURCE_DIR/$file" "$APP_DIR/$file.new" && mv -f "$APP_DIR/$file.new" "$APP_DIR/$file" || die "Could not copy $file"
  fi
done

for dir in $APP_DIRS; do
  [ -d "$SOURCE_DIR/$dir" ] || continue
  # The loop owns only the app's own code, never user data: skills is merged,
  # and core/services/routes hold nothing machine-specific.
  dir_changed=$(count_dir_changes "$SOURCE_DIR/$dir" "$APP_DIR/$dir")
  if [ "$dir_changed" -eq 0 ]; then
    say "   = $dir/ (unchanged)"
    continue
  fi
  say "   → $dir/ ($dir_changed file(s) changed)"
  CHANGED_COUNT=$((CHANGED_COUNT + dir_changed))
  if [ "$DRY_RUN" -eq 0 ]; then
    prepare_for_update_write
    mkdir -p "$APP_DIR/$dir"
    # Merge instead of replacing the folder so user-created skills survive.
    cp -R "$SOURCE_DIR/$dir/." "$APP_DIR/$dir/" || die "Could not copy $dir"
  fi
done

# core/update_job.py reads this marker; keep the format stable.
say "UPDATE_CHANGED=$CHANGED_COUNT"
if [ "$CHANGED_COUNT" -eq 0 ]; then
  say "✅ Already up to date ($REPO@$SOURCE_REF)"
else
  say "🆕 $CHANGED_COUNT file(s) differ from $REPO@$SOURCE_REF"
fi

if [ "$DRY_RUN" -eq 1 ]; then
  say "🔍 Dry run finished — no files were written"
  exit 0
fi

chmod +x "$APP_DIR/start_web.sh" "$APP_DIR/install.sh" "$APP_DIR/update.sh" 2>/dev/null || true

# Reinstall dependencies only when requirements.txt actually changed, so a
# normal code update does not spend minutes in pip on a phone.
DEPS_CHANGED=0
if [ -n "$OLD_REQUIREMENTS" ] && [ -f "$APP_DIR/requirements.txt" ]; then
  cmp -s "$OLD_REQUIREMENTS" "$APP_DIR/requirements.txt" || DEPS_CHANGED=1
fi
# requirements.txt is already replaced when pip runs, so a failed install
# cannot be detected by comparing files next time; the marker forces a retry.
DEPS_MARKER="$APP_DIR/.deps-pending"
if [ -f "$DEPS_MARKER" ]; then
  DEPS_CHANGED=1
fi
if [ "${AI_WEB_UPDATE_FORCE_DEPS:-0}" = "1" ]; then
  DEPS_CHANGED=1
fi

if [ "$DEPS_CHANGED" -eq 1 ]; then
  if [ -n "$PYTHON" ]; then
    say "🐍 requirements.txt changed — installing dependencies"
    # Record the pending install before running pip and clear it only after
    # the packages are importable, so a failed installation is retried by the
    # next update instead of being reported forever without a way to repair it.
    : > "$DEPS_MARKER" 2>/dev/null || true
    (cd "$APP_DIR" && install_requirements requirements.txt) ||
      die "Could not install the dependencies (it will retry on the next update)"
    if ! "$PYTHON" -c 'import flask, requests, dotenv, cryptography' >/dev/null 2>&1; then
      die "Dependencies are installed but not importable by $PYTHON — the next update will retry (or run: $PYTHON -m pip install -r requirements.txt)"
    fi
    rm -f "$DEPS_MARKER"
  else
    say "⚠️  python not found — skipping dependency install (run install.sh yourself)"
  fi
fi

if [ "$RESTART" -eq 1 ]; then
  [ -x "$APP_DIR/start_web.sh" ] || die "No runnable start_web.sh found"
  if [ "$SERVER_STOPPED" -eq 1 ]; then
    say "🔁 Starting the server"
    "$APP_DIR/start_web.sh" --start || die "start failed — see logs/ai-web.log"
  else
    say "🔁 Restarting the server"
    "$APP_DIR/start_web.sh" --restart || die "restart failed — see logs/ai-web.log"
  fi
  CHECK_OUTPUT="$("$APP_DIR/start_web.sh" --check 2>&1)" || {
    [ -n "$CHECK_OUTPUT" ] && say "$CHECK_OUTPUT"
    die "The server or its Index page modules are not ready after the restart"
  }
  say "$CHECK_OUTPUT"
  CHECK_URL="$(printf '%s\n' "$CHECK_OUTPUT" | grep -oE 'https?://127\.0\.0\.1:[0-9]+' | head -n 1 || true)"
  [ -n "$CHECK_URL" ] || die "Could not find the server URL for the Index readiness check"
  [ -n "$PYTHON" ] || die "python not found — could not run the Index readiness check"
  [ -f "$APP_DIR/core/index_readiness.py" ] || die "Index readiness checker missing: core/index_readiness.py"
  (cd "$APP_DIR" && "$PYTHON" -m core.index_readiness --url "$CHECK_URL" --timeout 5) || die "The Index page modules did not load after the restart"
else
  say "ℹ️  Skipped the restart (run ./start_web.sh --restart when ready)"
fi

say "✅ Update finished"
