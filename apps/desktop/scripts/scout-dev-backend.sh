#!/usr/bin/env bash
# Dev backend for Scout.app + phone (127.0.0.1:9119). Keeps one session token on disk so
# restarts do not force re-pairing unless you delete dashboard-session.token.
set -euo pipefail

# The checkout is this script's own repo; SCOUT_REPO overrides it.
ROOT="${SCOUT_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)}"

# PM's store Python. Its versioned folder changes when the pin moves, so take the newest one.
if [[ -z "${SCOUT_PYTHON:-}" ]]; then
  SCOUT_PYTHON="$(ls -d "$HOME"/.scout/tools/python-3.*/bin/python3 2>/dev/null | sort -V | tail -n 1)"
fi
PY="${SCOUT_PYTHON:?no PM Python under ~/.scout/tools; run: source ./activate}"

# The dependency environment PM committed for this checkout (it moves on every uv.lock change).
# PM keeps install state under the default home (~/.scout), not the dev data home, so resolve
# with SCOUT_HOME unset.
if [[ -z "${SCOUT_VENV_SITE:-}" ]]; then
  SCOUT_VENV_SITE="$(env -u SCOUT_HOME -u PYTHONPATH "$PY" -I -c '
import sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from pm.environments import committed_venv, site_packages
venv = committed_venv(root)
if venv is None:
    sys.exit("scout-dev-backend: PM has no environment for this checkout; run: source ./activate")
print(site_packages(venv))
' "$ROOT")"
fi
VENV_SITE="$SCOUT_VENV_SITE"

export SCOUT_HOME="${SCOUT_HOME:-$HOME/.scout-dev}"
export SCOUT_WEB_DIST="${SCOUT_WEB_DIST:-$ROOT/apps/desktop/dist}"
# Only this checkout and its environment: an inherited PYTHONPATH could shadow either.
export PYTHONPATH="${ROOT}:${VENV_SITE}"
echo "scout-dev-backend: $ROOT with $VENV_SITE" >&2

TOKEN_FILE="$SCOUT_HOME/dashboard-session.token"
if [[ ! -s "$TOKEN_FILE" ]]; then
  TOKEN_FILE="$TOKEN_FILE" "$PY" -c 'import os, pathlib, secrets; p=pathlib.Path(os.environ["TOKEN_FILE"]); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(secrets.token_urlsafe(32)); p.chmod(0o600)'
fi
export SCOUT_DASHBOARD_SESSION_TOKEN
SCOUT_DASHBOARD_SESSION_TOKEN="$(<"$TOKEN_FILE")"

exec "$PY" -m scout_backend.server_entry --host "${SCOUT_BACKEND_HOST:-127.0.0.1}" --port "${SCOUT_BACKEND_PORT:-9119}"
