#!/usr/bin/env bash
#
# BENCprint base installer (public).
#
# Sets up the print server: the virtualenv, every dependency, the format engine,
# the generic formats (plain/receipt/todo/mouser_bom/digikey_bom), and the web
# UI. The BENCO-branded templates live in a separate private repo and are added
# on top afterwards (see that repo's install-templates.sh).
#
#   ./install.sh                            # full install into ~/benco-printer
#   ./install.sh --host micro@r-triy        # ...and do it on the Pi over ssh
#   ./install.sh --service                  # also install+enable the systemd unit
#   ./install.sh --dev                      # just deps + verify, run from this checkout
#   ./install.sh --help
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"   # the BENCprint checkout
TARGET="${HOME}/benco-printer"       # install root; ALSO the virtualenv root
HOST=""                              # remote install over ssh when set
MODE="full"                          # full | dev
WITH_SERVICE=0
WITH_VENV=1

PY_DEPS=(flask pyserial openpyxl xlrd)

say()  { printf '\033[0;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[0;33m!!\033[0m  %s\n' "$*" >&2; }
die()  { printf '\033[0;31mxx\033[0m  %s\n' "$*" >&2; exit 1; }

usage() {
  sed -n '3,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

Options:
  --dev             Don't deploy - just install deps and verify this checkout
                    loads. For running the server in place from server/.
  --target DIR      Install root (default: ~/benco-printer). This directory is
                    ALSO the virtualenv, matching bencprint.service's
                    ExecStart=<target>/bin/python3.
  --host USER@HOST  Copy this checkout to that machine and run the installer
                    there. Everything else applies to the remote side.
  --service         Install and enable the systemd unit (needs sudo).
  --no-venv         Don't create or populate a virtualenv (deps assumed present).
  -h, --help        This message.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dev)      MODE="dev"; WITH_VENV=0; shift ;;
    --target)   TARGET="${2:?--target needs a directory}"; shift 2 ;;
    --host)     HOST="${2:?--host needs user@host}"; shift 2 ;;
    --service)  WITH_SERVICE=1; shift ;;
    --no-venv)  WITH_VENV=0; shift ;;
    -h|--help)  usage; exit 0 ;;
    *)          die "unknown option: $1  (try --help)" ;;
  esac
done

# ------------------------------------------------------- remote delegation --
if [[ -n "$HOST" ]]; then
  say "Copying the BENCprint checkout to ${HOST}"
  ssh "$HOST" 'mkdir -p ~/bencprint-install'
  tar -C "$(dirname "$HERE")" -cf - \
      --exclude='__pycache__' --exclude='.git' --exclude='backup' --exclude='*.pyc' \
      "$(basename "$HERE")" | ssh "$HOST" 'tar -C ~/bencprint-install -xf -'
  remote_args=(--target "$TARGET")
  [[ $WITH_SERVICE -eq 1 ]] && remote_args+=(--service)
  [[ $WITH_VENV -eq 0 ]] && remote_args+=(--no-venv)
  say "Running the installer on ${HOST}"
  # shellcheck disable=SC2029
  ssh -t "$HOST" "cd ~/bencprint-install/$(basename "$HERE") && ./install.sh ${remote_args[*]}"
  say "Remote install finished."
  exit 0
fi

# ------------------------------------------------------------- validation ---
[[ -d "$HERE/server" ]] || die "no server/ directory in this checkout: $HERE"

PYTHON="$(command -v python3 || true)"
[[ -n "$PYTHON" ]] || die "python3 not found on PATH"
PY_VER="$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
say "Using python3 ${PY_VER} (${PYTHON})"

# tomllib is stdlib from 3.11; older Pythons need the tomli backport, without
# which the engine can't read a single .toml and the server won't start.
if ! "$PYTHON" -c 'import tomllib' >/dev/null 2>&1; then
  say "Python ${PY_VER} has no tomllib - adding the tomli backport"
  PY_DEPS+=(tomli)
fi

if [[ "$MODE" == "dev" ]]; then
  TARGET="$HERE/server"   # run in place
  [[ $WITH_SERVICE -eq 1 ]] && { warn "--service is ignored with --dev"; WITH_SERVICE=0; }
fi

# ----------------------------------------------------------------- venv -----
if [[ $WITH_VENV -eq 1 ]]; then
  if [[ ! -x "$TARGET/bin/python3" ]]; then
    say "Creating the virtualenv at ${TARGET}"
    "$PYTHON" -m venv "$TARGET"
  else
    say "Reusing the existing virtualenv at ${TARGET}"
  fi
  VENV_PY="$TARGET/bin/python3"
  say "Installing dependencies: ${PY_DEPS[*]}"
  "$TARGET/bin/pip" install --quiet --upgrade pip
  "$TARGET/bin/pip" install --quiet "${PY_DEPS[@]}"
else
  VENV_PY="$PYTHON"
  say "Skipping the virtualenv (--no-venv / --dev)"
fi

# ------------------------------------------------------------ server files --
if [[ "$MODE" == "full" ]]; then
  say "Installing the print server into ${TARGET}"
  mkdir -p "$TARGET/formats" "$TARGET/webui/static" "$TARGET/webui/templates" "$TARGET/gui"
  cp "$HERE/server/formatter.py" "$HERE/server/formatter_api.py" \
     "$HERE/server/formats_engine.py" "$HERE/server/server.py" "$TARGET/"

  say "Installing the generic formats"
  cp "$HERE"/server/formats/*.toml "$HERE"/server/formats/*.py "$TARGET/formats/"

  say "Installing the web UI"
  cp "$HERE/server/webui/__init__.py" "$TARGET/webui/"
  cp "$HERE/server/webui/templates/index.html" "$TARGET/webui/templates/"
  cp "$HERE"/server/webui/static/* "$TARGET/webui/static/"

  # The web UI's Excel import/export reuses the desktop parser. Without it the
  # server still runs; only the Import/Export buttons disappear.
  say "Installing the Excel parser (for the web UI's import/export)"
  cp "$HERE/gui/excel_import.py" "$TARGET/gui/"
fi

# --------------------------------------------------------------- service ----
if [[ $WITH_SERVICE -eq 1 ]]; then
  UNIT="$HERE/server/bencprint.service"
  [[ -f "$UNIT" ]] || die "no bencprint.service in $HERE/server"
  say "Installing the systemd unit (sudo required)"
  sudo cp "$UNIT" /etc/systemd/system/bencprint.service
  sudo systemctl daemon-reload
  sudo systemctl enable bencprint
  sudo systemctl restart bencprint
fi

# ---------------------------------------------------------------- verify ----
say "Verifying the install"
VERIFY_DIR="$TARGET"
[[ "$MODE" == "dev" ]] && VERIFY_DIR="$HERE/server"
OUT="$(cd "$VERIFY_DIR" && "$VENV_PY" - <<'PY'
import sys
sys.path.insert(0, '.')
try:
    import formats_engine
except Exception as e:
    print('ENGINE-FAIL %s' % e); raise SystemExit(1)
formats = formats_engine.get_formats()
for e in formats_engine.errors():
    print('BROKEN %s: %s' % (e.get('file'), e.get('error')))
print('FORMATS %s' % ','.join(sorted(formats)))
PY
)" || die "the engine could not be loaded - see the error above"

echo "$OUT" | grep '^BROKEN' | sed 's/^BROKEN /!!  broken template: /' >&2 || true
INSTALLED="$(echo "$OUT" | sed -n 's/^FORMATS //p' | tr ',' ' ')"
say "Formats available: ${INSTALLED}"

missing=()
for t in plain receipt todo mouser_bom digikey_bom; do
  [[ " $INSTALLED " == *" $t "* ]] || missing+=("$t")
done
[[ ${#missing[@]} -eq 0 ]] || die "generic formats did not load: ${missing[*]}"

echo
say "Done."
if [[ "$MODE" == "dev" ]]; then
  cat <<EOF

  Run it from this checkout:
      cd "$HERE/server" && python3 server.py
EOF
else
  cat <<EOF

  Start it:        ${TARGET}/bin/python3 ${TARGET}/server.py
  Or via systemd:  sudo systemctl restart bencprint
  Then check:      curl -s http://localhost:8420/formats | python3 -m json.tool | head

  Adding a template later needs no restart - just drop the file into
  ${TARGET}/formats
  (The private BENCO templates install this way too - see that repo's
  install-templates.sh.)
EOF
fi
