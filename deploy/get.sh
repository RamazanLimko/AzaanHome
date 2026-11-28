#!/usr/bin/env bash
# Installs (or reinstalls) the latest AzaanHome release on Raspberry Pi OS with desktop.
# Run it as your normal desktop user, not root (it asks for your password where needed):
#
#   curl -fsSL https://raw.githubusercontent.com/RamazanLimko/AzaanHome/main/deploy/get.sh | bash
#
# Options go to deploy/install.sh, e.g.  ... | bash -s -- --no-kiosk
# AZAAN_VERSION=1.2.0 installs that version instead of the latest.
#
# The release is downloaded from GitHub, its checksum checked, and unpacked into
# ~/.local/share/azaanhome/app/releases/<version>; then its deploy/install.sh sets everything up.
# Your settings, audio and timetable (~/.local/share/azaanhome/config and data) are kept.
set -euo pipefail

main() {
  local repo="${AZAAN_REPO:-RamazanLimko/AzaanHome}"
  local data="${AZAAN_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/azaanhome}"
  local base="$data/app" version="${AZAAN_VERSION:-}" tmp dest c

  if [ "$(id -u)" = 0 ]; then
    echo "Please run this as your normal desktop user, not as root (it uses sudo where needed)." >&2
    exit 1
  fi
  for c in curl tar sha256sum python3; do
    command -v "$c" >/dev/null 2>&1 || { echo "Missing the program '$c': sudo apt install $c" >&2; exit 1; }
  done

  if [ -z "$version" ]; then
    echo "==> Looking up the latest AzaanHome release"
    version="$(curl -fsSL "https://api.github.com/repos/$repo/releases/latest" |
      python3 -c 'import json, sys; print(json.load(sys.stdin)["tag_name"].lstrip("v"))')"
  fi
  case "$version" in
    *[!0-9.]* | "") echo "Unexpected version: '$version'" >&2; exit 1 ;;
  esac
  local download="${AZAAN_DOWNLOAD:-https://github.com/$repo/releases/download/v$version}"

  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  echo "==> Downloading AzaanHome $version"
  curl -fsSL -o "$tmp/azaanhome-$version.tar.gz" "$download/azaanhome-$version.tar.gz"
  curl -fsSL -o "$tmp/SHA256SUMS" "$download/SHA256SUMS"
  if ! (cd "$tmp" && grep " azaanhome-$version.tar.gz\$" SHA256SUMS | sha256sum -c --quiet - >/dev/null); then
    echo "The download is damaged (checksum does not match). Nothing was changed; please try again." >&2
    exit 1
  fi

  dest="$base/releases/$version"
  echo "==> Unpacking into $dest"
  rm -rf "$dest.partial"
  mkdir -p "$dest.partial"
  tar -xzf "$tmp/azaanhome-$version.tar.gz" -C "$dest.partial" --strip-components=1
  rm -rf "$dest"
  mv "$dest.partial" "$dest"

  export AZAAN_HOME="$data"
  exec bash "$dest/deploy/install.sh" "$@"
}

main "$@"
