#!/usr/bin/env bash
# Starts the current AzaanHome release (the systemd service runs this). Installed by deploy/install.sh as
# <base>/launcher.sh, next to <base>/current and <base>/releases/.
#
# After an update the app writes <base>/update-pending (from=, to=, attempts=). Every start counts one attempt;
# the new version removes the file once it has run for two minutes. If it fails to start 3 times, this script
# switches <base>/current back to the previous release and leaves <base>/update-rolled-back for the app to show.
set -u
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MARK="$BASE/update-pending"
MAX_FAILED_STARTS=3

value() { sed -n "s/^$1=\([0-9A-Za-z.+-]*\)\$/\1/p" "$MARK" | head -n1; }

if [ -f "$MARK" ]; then
  from="$(value from)" to="$(value to)" attempts="$(value attempts)"
  attempts=$(( ${attempts:-0} + 1 ))
  if [ "$attempts" -gt "$MAX_FAILED_STARTS" ] && [ -n "$from" ] && [ -d "$BASE/releases/$from" ]; then
    echo "AzaanHome $to did not start $MAX_FAILED_STARTS times: switching back to $from" >&2
    ln -sfn "releases/$from" "$BASE/.current.back" && mv -Tf "$BASE/.current.back" "$BASE/current"
    printf 'from=%s\nto=%s\n' "$from" "$to" > "$BASE/update-rolled-back"
    rm -f "$MARK"
  else
    printf 'from=%s\nto=%s\nattempts=%s\n' "$from" "$to" "$attempts" > "$MARK"
  fi
fi

APP="$BASE/current"
cd "$APP" || exit 1
export PYTHONPATH="$APP/backend"
exec "$APP/.venv/bin/python" -m azaan "$@"
