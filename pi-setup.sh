#!/usr/bin/env bash
#
# One-line base setup for BENCprint (the public print server). Clones this repo
# and runs its installer. No authentication needed - the repo is public.
#
#   curl -fsSL https://raw.githubusercontent.com/bropple/BENCprint/main/pi-setup.sh | bash -s -- --service
#
# Anything after `bash -s --` passes through to install.sh (see --help there):
#   --service       install + enable the systemd unit
#   --target DIR    install somewhere other than ~/benco-printer
#
# This installs the base server only. To add the private BENCO templates on top,
# clone that repo and run its install-templates.sh (step two).
#
set -euo pipefail

GH_USER="${BENCPRINT_GH_USER:-bropple}"
REPO="BENCprint"
WORKDIR="${BENCPRINT_DIR:-$HOME/bencprint-src}"
PROTO="${BENCPRINT_PROTO:-https}"   # public repo: https needs no key

say() { printf '\033[0;32m==>\033[0m %s\n' "$*"; }
die() { printf '\033[0;31mxx\033[0m  %s\n' "$*" >&2; exit 1; }

command -v git >/dev/null || die "git is not installed"

case "$PROTO" in
  ssh)   url="git@github.com:${GH_USER}/${REPO}.git" ;;
  https) url="https://github.com/${GH_USER}/${REPO}.git" ;;
  *)     die "BENCPRINT_PROTO must be 'ssh' or 'https', got: $PROTO" ;;
esac

dest="$WORKDIR/$REPO"
mkdir -p "$WORKDIR"
if [[ -d "$dest/.git" ]]; then
  say "Updating $REPO"
  git -C "$dest" pull --ff-only
else
  say "Cloning $REPO"
  git clone "$url" "$dest"
fi

say "Running the installer"
cd "$dest"
chmod +x install.sh
exec ./install.sh "$@"
