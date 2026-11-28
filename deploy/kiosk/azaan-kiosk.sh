#!/usr/bin/env bash
# Opens the AzaanHome screen fullscreen in Chromium once the backend answers.
# Started at desktop login by azaan-kiosk.desktop (or the labwc autostart line, see README).
set -u

# Only one kiosk loop at a time: the installer registers this script twice (labwc autostart and
# XDG autostart) and both can fire; the second copy exits here.
LOCK="${XDG_RUNTIME_DIR:-/tmp}/azaan-kiosk.lock"
exec 9>"$LOCK"
flock -n 9 || exit 0

URL="${AZAAN_URL:-http://localhost:8080/?kiosk=1}"
PROFILE="${HOME}/.config/azaan-kiosk"
# HTTP cache in RAM, emptied before every browser start: the page comes from this Pi, so caching gains nothing,
# and a stale copy would keep showing old scripts after an update.
CACHE="${XDG_RUNTIME_DIR:-/tmp}/azaan-kiosk-cache"

BROWSER="$(command -v chromium-browser || command -v chromium || true)"
if [ -z "$BROWSER" ]; then
  echo "Chromium not found: sudo apt install chromium-browser" >&2
  exit 1
fi

# wait up to 2 minutes for the backend
for _ in $(seq 1 120); do
  curl -fs -o /dev/null "${URL%%\?*}api/state" && break
  sleep 1
done

# never let the screen blank on X11 (Wayland: disable blanking in raspi-config)
command -v xset >/dev/null && [ -n "${DISPLAY:-}" ] && xset s off -dpms s noblank 2>/dev/null

# restart the browser if it is closed or crashes
while true; do
  # a crashed session must not show the "restore pages" bubble
  sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"Crashed"/"exit_type":"Normal"/' \
    "$PROFILE/Default/Preferences" 2>/dev/null
  rm -rf "$CACHE" "${HOME}/.cache/azaan-kiosk"
  "$BROWSER" \
    --kiosk "$URL" \
    --user-data-dir="$PROFILE" \
    --disk-cache-dir="$CACHE" \
    --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
    --disable-features=Translate,TranslateUI --disable-pinch --overscroll-history-navigation=0 \
    --password-store=basic --check-for-update-interval=31536000 \
    --ozone-platform-hint=auto --touch-events=enabled
  sleep 3
done
