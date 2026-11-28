#!/usr/bin/env bash
# Builds the release files from the current commit (the release workflow runs this for a tag):
#   dist/azaanhome-<version>.tar.gz   the program, one top folder azaanhome-<version>/
#   dist/SHA256SUMS                   its checksum (checked by deploy/get.sh and the in-app updater)
#   dist/NOTES.md                     this version's section of CHANGELOG.md (the release notes)
# Usage: tools/build_release.sh [v<version>]   (the tag must match __version__ in backend/azaan/__init__.py)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

VERSION="$(sed -n 's/^__version__ = "\([0-9]*\.[0-9]*\.[0-9]*\)".*/\1/p' backend/azaan/__init__.py)"
[ -n "$VERSION" ] || { echo "no __version__ in backend/azaan/__init__.py" >&2; exit 1; }
if [ -n "${1:-}" ] && [ "${1#v}" != "$VERSION" ]; then
  echo "tag $1 does not match __version__ $VERSION" >&2
  exit 1
fi
NOTES="$(awk -v v="$VERSION" 'index($0, "## [" v "]") == 1 {on = 1; next} on && /^## \[/ {exit} on {print}' CHANGELOG.md)"
[ -n "$(printf '%s' "$NOTES" | tr -d '[:space:]')" ] || { echo "CHANGELOG.md has no section ## [$VERSION]" >&2; exit 1; }

NAME="azaanhome-$VERSION"
rm -rf dist && mkdir -p dist
git archive --format=tar.gz --prefix="$NAME/" -o "dist/$NAME.tar.gz" HEAD
(cd dist && sha256sum "$NAME.tar.gz" > SHA256SUMS)
printf '%s\n' "$NOTES" > dist/NOTES.md
echo "Built dist/$NAME.tar.gz ($(du -h "dist/$NAME.tar.gz" | cut -f1))"
