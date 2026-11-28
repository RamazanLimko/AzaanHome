#!/usr/bin/env bash
# AzaanHome installer for Raspberry Pi OS (Bookworm or newer, desktop).
# Run as the desktop user (e.g. "pi"), NOT with sudo; it asks for sudo where needed.
# Normally started by deploy/get.sh for a downloaded release (which then updates itself from Settings);
# it also works from a git checkout (developers; update with git pull and run it again).
#
#   ./deploy/install.sh               full install
#   ./deploy/install.sh --dry-run     only print what would be done
#   ./deploy/install.sh --no-kiosk    no fullscreen browser at login (web/LAN only)
#   ./deploy/install.sh --no-system   skip everything that needs sudo (packages, sudoers, udev, raspi-config)
#   ./deploy/install.sh --no-service  no systemd service and no kiosk (e.g. to test an install)
#
# Safe to run again (e.g. after "git pull").
set -euo pipefail

DRY=0 KIOSK=1 SYSTEM=1 SERVICE=1
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --no-kiosk) KIOSK=0 ;;
    --no-system) SYSTEM=0 ;;
    --no-service) SERVICE=0 KIOSK=0 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"           # the program (this copy)
DATA_DIR="${AZAAN_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/azaanhome}"  # settings, audio, timetable
# A release lives in <base>/releases/<version>; the service runs <base>/current through <base>/launcher.sh, so an
# update only switches "current". A git checkout runs from where it is.
BASE="" RUN_DIR="$APP_DIR" VERSION=""
if [ "$(basename "$(dirname "$APP_DIR")")" = releases ]; then
  BASE="$(dirname "$(dirname "$APP_DIR")")"
  RUN_DIR="$BASE/current"
  VERSION="$(basename "$APP_DIR")"
fi
USER_NAME="$(id -un)"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"

say() { printf '\n\033[1;32m==>\033[0m %s\n' "$*"; }
run() {
  printf '  + %s\n' "$*"
  if [ "$DRY" = 0 ]; then "$@"; fi
}
write_file() { # write_file <path> <content>
  printf '  + write %s\n' "$1"
  if [ "$DRY" = 0 ]; then mkdir -p "$(dirname "$1")"; printf '%s\n' "$2" > "$1"; fi
}

if [ "$(id -u)" = 0 ]; then
  echo "Please run this as your normal desktop user, not as root (it uses sudo where needed)." >&2
  exit 1
fi

say "AzaanHome ${VERSION:+$VERSION }in $APP_DIR for user $USER_NAME (data in $DATA_DIR)"

# ------------------------------------------------------------------ 1. system packages
if [ "$SYSTEM" = 1 ]; then
  say "Installing system packages (mpv, Chromium, Python venv, Noto fonts incl. Arabic)"
  run sudo apt-get update
  # The browser: keep the Chromium that is already installed; otherwise "chromium" (Debian, Raspberry Pi OS Trixie)
  # and only where that does not exist the older "chromium-browser" (on Trixie that name is a placeholder or an old
  # Bookworm build and must not be chosen).
  # (grep reads all of apt's output: with "grep -q" apt would get SIGPIPE, which pipefail counts as a failure)
  installed() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep "ok installed" >/dev/null; }
  available() { apt-cache policy "$1" 2>/dev/null | grep 'Candidate: [0-9]' >/dev/null; }
  if installed chromium; then BROWSER_PKG=chromium
  elif installed chromium-browser; then BROWSER_PKG=chromium-browser
  elif available chromium; then BROWSER_PKG=chromium
  else BROWSER_PKG=chromium-browser
  fi
  run sudo apt-get install -y mpv "$BROWSER_PKG" python3-venv fonts-noto-core fonts-noto-ui-core curl
fi

# ------------------------------------------------------------------ 2. Python environment
say "Creating the Python environment"
run python3 -m venv "$APP_DIR/.venv"
run "$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
run "$APP_DIR/.venv/bin/pip" install --quiet -e "$APP_DIR"
if [ -n "$BASE" ]; then
  say "Making $VERSION the version that runs"
  run ln -sfn "releases/$VERSION" "$BASE/current"
  run install -m 0755 "$APP_DIR/deploy/launcher.sh" "$BASE/launcher.sh"
  run rm -f "$BASE/update-pending"
fi

# ------------------------------------------------------------------ 3. data folders
say "Preparing the data folder"
run mkdir -p "$DATA_DIR/config" "$DATA_DIR/data/audio" "$DATA_DIR/data/sounds"
# Older versions (also as "AzaanApp" in ~/azaanapp) kept settings, audio and the timetable inside the program
# folder: copy them over once (nothing in the data folder is overwritten; the old files stay where they were).
for OLD in "$APP_DIR" "$HOME/azaanapp"; do
  if [ "$OLD" != "$DATA_DIR" ] && [ -f "$OLD/config/settings.json" ] && [ ! -f "$DATA_DIR/config/settings.json" ]; then
    echo "  Copying settings, audio and timetable from $OLD to $DATA_DIR"
    run cp -an "$OLD/config/." "$DATA_DIR/config/"
    for d in audio sounds; do
      if [ -d "$OLD/data/$d" ]; then run cp -an "$OLD/data/$d/." "$DATA_DIR/data/$d/"; fi
    done
    if [ -f "$OLD/data/prayer_times.csv" ]; then run cp -an "$OLD/data/prayer_times.csv" "$DATA_DIR/data/"; fi
  fi
done
if [ ! -f "$DATA_DIR/data/prayer_times.csv" ]; then
  echo "  No timetable yet: the screen shows the sample (calculated for Vienna) until you upload yours"
  echo "  in Settings > Prayer times."
fi

# ------------------------------------------------------------------ 4. backend service (systemd user service)
if [ "$SERVICE" = 1 ]; then
  say "Installing the backend service"
  UNIT="$CONFIG_HOME/systemd/user/azaan.service"
  if [ -n "$BASE" ]; then EXEC="$BASE/launcher.sh"; else EXEC="$APP_DIR/.venv/bin/python -m azaan"; fi
  write_file "$UNIT" "$(sed -e "s#@APP_DIR@#$RUN_DIR#g" -e "s#@DATA_DIR@#$DATA_DIR#g" -e "s#@EXEC@#$EXEC#g" \
    "$APP_DIR/deploy/azaan.service")"
  run systemctl --user daemon-reload
  run systemctl --user enable azaan
  run systemctl --user restart azaan
  if [ "$SYSTEM" = 1 ]; then
    run sudo loginctl enable-linger "$USER_NAME"
  fi
fi

# ------------------------------------------------------------------ 5. kiosk
if [ "$KIOSK" = 1 ]; then
  say "Starting the screen fullscreen after login"
  run chmod +x "$APP_DIR/deploy/kiosk/azaan-kiosk.sh"
  write_file "$CONFIG_HOME/autostart/azaan-kiosk.desktop" \
    "$(sed "s#\$HOME/azaanhome#$RUN_DIR#g" "$APP_DIR/deploy/kiosk/azaan-kiosk.desktop")"
  # labwc (default desktop on newer Raspberry Pi OS): also add it to its autostart file
  if command -v labwc >/dev/null 2>&1; then
    LABWC="$CONFIG_HOME/labwc/autostart"
    LINE="$RUN_DIR/deploy/kiosk/azaan-kiosk.sh &"
    if ! grep -qsxF "$LINE" "$LABWC"; then
      printf '  + %s: start the kiosk (older AzaanHome/AzaanApp lines replaced)\n' "$LABWC"
      if [ "$DRY" = 0 ]; then
        mkdir -p "$(dirname "$LABWC")"
        if [ -f "$LABWC" ]; then sed -i '/deploy\/kiosk\/azaan-kiosk\.sh/d' "$LABWC"; fi
        printf '%s\n' "$LINE" >> "$LABWC"
      fi
    fi
    # Touch screens: Raspberry Pi's Screen Configuration writes <touch ... mouseEmulation="yes"/> into the user's
    # rc.xml, which turns touches into mouse clicks, so pages can't be scrolled by swiping. Use real touch events.
    # (Run the installer again if that tool is used later.)
    RC="$CONFIG_HOME/labwc/rc.xml"
    if grep -qs '<touch [^>]*mouseEmulation="yes"' "$RC"; then
      printf '  + touch screen: mouseEmulation="no" in %s (backup %s.bak)\n' "$RC" "$RC"
      if [ "$DRY" = 0 ]; then
        cp -p "$RC" "$RC.bak"
        sed -i '/<touch /s/mouseEmulation="yes"/mouseEmulation="no"/g' "$RC"
      fi
      if pgrep -x labwc >/dev/null 2>&1; then run pkill -HUP -x labwc; fi  # reload the desktop's config
    fi
  fi
fi

# ------------------------------------------------------------------ 6. permissions: time/time zone, backlight
if [ "$SYSTEM" = 1 ]; then
  say "Allowing the app to set the time, time zone, NTP and Wi-Fi country (sudoers)"
  TMP_SUDOERS="$(mktemp)"
  sed "s/^azaan ALL=/$USER_NAME ALL=/" "$APP_DIR/deploy/sudoers.d/azaan" > "$TMP_SUDOERS"
  run sudo visudo -cf "$TMP_SUDOERS"
  run sudo install -m 0440 -o root -g root "$TMP_SUDOERS" /etc/sudoers.d/azaan
  rm -f "$TMP_SUDOERS"

  say "Allowing the app to manage Wi-Fi (polkit rule for NetworkManager)"
  if [ -d /etc/polkit-1/rules.d ] || command -v pkaction >/dev/null 2>&1; then
    TMP_RULE="$(mktemp)"
    sed "s/@USER@/$USER_NAME/g" "$APP_DIR/deploy/polkit/50-azaanhome-network.rules" > "$TMP_RULE"
    run sudo install -D -m 0644 "$TMP_RULE" /etc/polkit-1/rules.d/50-azaanhome-network.rules
    rm -f "$TMP_RULE"
  fi

  say "Allowing night mode to dim the backlight (udev rule, video group)"
  run sudo install -m 0644 "$APP_DIR/deploy/udev/99-azaan-backlight.rules" /etc/udev/rules.d/99-azaan-backlight.rules
  run sudo udevadm control --reload-rules
  run sudo udevadm trigger --subsystem-match=backlight
  run sudo usermod -aG video "$USER_NAME"

  if command -v raspi-config >/dev/null 2>&1; then
    say "Raspberry Pi settings: desktop auto-login, no screen blanking"
    run sudo raspi-config nonint do_boot_behaviour B4
    run sudo raspi-config nonint do_blanking 1
  fi
fi

# ------------------------------------------------------------------ done
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
say "Done"
cat <<EOF
  Screen on the Pi:      http://localhost:8080
  From other devices:    http://${IP:-<pi-address>}:8080   (also shown with a QR code in Settings > Access & backup)
  Your data:             $DATA_DIR (settings, audio, timetable; kept across updates)
  Azaan recordings:      included (Abdulkadir Sehitoglu); upload others in Settings > Audio
  Prayer times:          upload your mosque's timetable in Settings > Prayer times
  Logs:                  journalctl --user -u azaan -f
  Reboot once to start the fullscreen screen and apply the permissions:  sudo reboot
EOF
