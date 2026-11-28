# Azaan App – Specification v1.0

Target: Raspberry Pi 4 (4 GB), Raspberry Pi OS (64-bit), 7" touch screen, USB speakers.
Status: implemented (milestones 1–6). Items marked **[DEFAULT]** are assumptions that can be changed in the settings.
Section 15 lists where the implementation differs from or adds to this text. Hardware checks: `docs/PI_CHECKLIST.md`.

---

## 1. Scope

A standalone prayer-times appliance: shows clock, Gregorian + Hijri date, all prayer times and a countdown;
plays azaan audio per prayer; has a full alarm clock; is fully configurable from the touch screen **and**
from any browser on the local network. Works offline except for time synchronisation.

---

## 2. Prayer-times data (CSV)

### 2.1 File format (based on the supplied `IZW_JAHRESGEBETSZEITEN_2026` sample)
- UTF-8 (BOM tolerated), comma or semicolon delimiter (auto-detected), one header row.
- Column 1 = date **without year**. Accepted spellings: `Jan 1`, `1 Jan`, `01-01`, `1.1.`, `01/01`.
- Remaining columns, matched **by position** (names are ignored, because the sample uses `assr` / `ishaa`):
  `fajr, sunrise, dhuhr, asr, maghrib, isha`. Maghrib = sunset.
- Times `HH:MM` (24 h; `H:MM` and `HH:MM:SS` tolerated).
- Header names are only used for friendly error messages.

### 2.2 Validation on load/upload (reported with row number, nothing is applied until valid)
- Every date 1 Jan – 31 Dec present exactly once (29 Feb optional).
- Times parse; order within a day is `fajr < sunrise < dhuhr < asr < maghrib < isha`.
- Warning (not error) when a time moves more than 6 min between consecutive days, except on a detected DST day.
- Warning when a DST shift (±60 min jump of Dhuhr) is detected inside the file (see 2.4).

### 2.3 29 February **[confirmed]**
If the file has no 29 Feb, use the row for 28 Feb.

### 2.4 Daylight saving **[confirmed]**
Setting: `Apply daylight saving` (on/off). The time zone is the **system time zone** (see 6.3).
- **Off (default):** no summer-time calculation. CSV times are used exactly as written, all year,
  because the CSV already contains the times as they should be shown.
- **On:** the app adds the DST offset (+60 min, configurable) to every CSV time on the days when
  the system time zone is in DST. Start/end dates are taken from the time-zone rules, so they are
  correct for every year (the file never needs the dates).
- Use *On* only with a CSV that contains **standard (winter) time all year**.

> **Finding in the supplied sample:** it already contains the DST jump (Dhuhr 12:05 → 13:05 on 29 Mar,
> 12:44 → 11:44 on 25 Oct, i.e. EU rules *for 2026 only*). For this file the toggle must stay **off**,
> otherwise the hour is applied twice. The file will also be a few days wrong in other years (DST dates move).
> **Tool:** a built-in "Normalise to winter time" action (upload sample → download standard-time CSV)
> removes the hour inside the detected DST range. Recommended for the real file.

### 2.5 Sample file facts (analysed)
- 365 rows, 1 Jan – 31 Dec, no 29 Feb, no ordering errors, no suspicious jumps (apart from the two DST days).
- Fajr → Sunrise gap ranges **84 min (20 Feb) – 118 min (23 Jul)**; this bounds the custom Fajr (see 4).
- Latest Isha 22:33 (24 Jun, in DST); earliest Fajr 03:07 (15 Jun).

---

## 3. Prayers and per-prayer settings

### 3.1 Prayer list (all shown, in this order)
Fajr · **Custom Fajr** (optional) · Sunrise · Dhuhr · **Jumu'ah** (Fridays only, optional) · Asr · Maghrib · Isha

Sunrise is shown but has azaan off by default **[DEFAULT]** (it is not a prayer, but you can enable it).
All times are always visible except Custom Fajr and Jumu'ah, which have a *visible* switch.

### 3.2 Settings available for **every** entry (same panel)
| Setting | Notes |
|---|---|
| Label | free text, any language/script; English default |
| Visible | all on by default; Custom Fajr is the only one off by default |
| Azaan enabled | independent per entry |
| Volume % | 0–100 |
| Audio file | default per prayer; Custom Fajr defaults to Fajr's file and may be changed |
| Pre-azan reminder | optional: on/off, minutes before, own chime/sound, own volume, show on screen yes/no |
| Iqama | optional: on/off, minutes after azaan, show countdown yes/no |
| Test button | plays the file at the configured volume; Stop button stops it |

Audio file names expected on disk: `fajr`, `dhuhr`, `asr`, `maghrib`, `isha` (+ optional `sunrise`, `jumuah`); formats mp3/wav/ogg/flac.

### 3.3 Jumu'ah **[confirmed: just another prayer timing]**
No CSV column exists for it, so its time is defined by the user: **fixed clock time** *or* **Dhuhr + X minutes** (**[DEFAULT]** Dhuhr + 0).
Shown only on Fridays. Option "hide Dhuhr on Fridays" **[DEFAULT]** off.

---

## 4. Custom Fajr (between Fajr and Sunrise)

- Mode A: `X minutes after Fajr`. Mode B: `X minutes before Sunrise`. Mode C: a **fixed clock time** every day,
  validated by the same rule (at least the margin after Fajr and before Sunrise; the message shows the allowed
  clock range, e.g. 05:40–07:09).
- Allowed range for the day: Fajr < time < Sunrise, with a minimum safety margin of 1 minute **[DEFAULT]**.
- Validation **[confirmed]**: checked against the *current day* when the value is edited, and **re-checked every day**.
  - Out of range → input field red, inline message ("Allowed today: 1–83 min"), and a **red banner on the main screen** for as long as the day is invalid.
  - Informational hint (not a warning): the worst-case value valid all year (for the sample: 83 min for Mode A).
  - **[DEFAULT]** On an invalid day the custom time is neither shown nor played; the banner explains why.
- Visibility and azaan on/off are independent of each other (3.2).
- **Play now (▶ on the home screen)**: enabled only while Fajr ≤ now < Custom Fajr (any mode, valid day). It plays
  the Custom Fajr azaan immediately (even when its azaan switch or quick mute is off), and that day's scheduled
  Custom Fajr azaan and reminder are dropped. Stored in `config/state.json`, so a restart does not bring them back;
  the next day is normal again. Outside the window the button is disabled and a tap explains why. From other
  devices it needs the PIN (`POST /api/custom_fajr/play`, 409 outside the window or without an azaan file).

---

## 5. Alarm clock

### 5.1 Alarm fields
Label · enabled · type · sound · volume · gradual volume increase (on/off, seconds) ·
snooze length (min) · auto-stop after N minutes · repeat · "skip next occurrence".

### 5.2 Types
1. **Clock alarm:** `HH:MM`.
2. **Prayer-relative alarm:** `X minutes before | after` + anchor `Fajr | Custom Fajr | Sunrise | Dhuhr | Jumu'ah | Asr | Maghrib | Isha`.
   Time is recomputed every day from that day's prayer times (incl. DST toggle). Offset 0–720 min.
   Weekday rules refer to the day of the **anchor prayer** (so "90 min after Isha" on Monday may ring after midnight).

### 5.3 Repeat
Once (on a chosen date or "next occurrence"; disables itself after ringing) · specific weekdays (Mon–Sun chips) · every day.

### 5.4 Ringing screen
Full-screen, large Snooze and Stop buttons, label, current time. Sound is separate from azaan files (own folder).
Alarm sounds are uploadable from the web page.

### 5.5 Collision with azaan **[confirmed]**
Azaan has priority: azaan plays at its volume, the alarm sound is held. An **info banner** states
"Alarm '<label>' is also ringing" with Snooze/Stop available. If the alarm was not dismissed when the azaan ends, its sound resumes.

---

## 6. Time, date, Hijri

### 6.1 Main display content
Large clock (12/24 h setting), Gregorian date, Hijri date (month name configurable per month),
next prayer name + **countdown**, current prayer highlighted, time since last prayer, prayer table.
After Isha the countdown points to tomorrow's Fajr (also over New Year).

### 6.2 Hijri **[confirmed: multiple methods + manual adjustment]**
- Selectable method:
  1. Umm al-Qura (calculated, Saudi) **[DEFAULT]**
  2. Tabular – civil (Friday epoch)
  3. Tabular – astronomical (Thursday epoch)
- Manual adjustment of ±X days on top of any method (**[DEFAULT]** range −3…+3).
- Day change **[DEFAULT]** at Maghrib (switchable to midnight).
- Month names editable (Arabic/English/own spelling); Arabic-capable font bundled.
- Highlights: Ramadan start, Eid, Ashura, White Days, Fridays (optional).

### 6.3 Time synchronisation **[confirmed]**
- On startup and every N hours: NTP sync (systemd-timesyncd/chrony), status shown in Settings.
- Offline at startup or sync failed: amber banner "Clock not synchronised", **Sync now** button and **Set time manually** dialog (date + time).
  Manual set runs through a restricted helper (sudoers entry for `timedatectl set-time` only).
- **Time zone = system time zone** **[confirmed]**. The app reads it from the OS and can change it from the
  settings page; the change is applied on the system level (`timedatectl set-timezone`) through the same
  restricted helper, never kept as an app-only setting.
- No hardware RTC: if there is no internet after a power cut, the clock may be wrong until synced – banner makes this visible.
  (A DS3231 RTC is optional and fully supported by the OS if you add one later.)

---

## 7. Optional / "nice to have" features (all individually switchable)

| Feature | Behaviour |
|---|---|
| Stop button | persistent large button on the side while any azaan/alarm sound plays |
| Night mode | schedule or "from Isha to Fajr"; dims backlight (where supported) and switches to dark theme; tap to wake |
| Forbidden times (makruh) | **[confirmed: default values, all configurable]** after sunrise X min (default 15); before Dhuhr (zenith) X min (default 6); before Maghrib X min (default 15). Each period can be switched off. Shown as a red "Forbidden time" strip with remaining time |
| Ramadan mode | Imsak/Suhoor and Iftar countdown, Taraweeh highlight |
| Islamic midnight + last third of the night | computed Maghrib→Fajr; optional alarm anchors |
| Duha / Ishraq | Sunrise + X min |
| Qibla | needs latitude/longitude (optional setting) |
| Dua after azaan | text shown while azaan plays |
| Themes | light / dark / geometric backgrounds |
| Timer & stopwatch | simple, in the alarm area |
| Event log | last 500 events (azaan played/skipped, alarms, sync, errors) |
| Quick mute | "mute today" / "mute for 1 h" on screen and web |
| Boot catch-up | **[DEFAULT]** off; optional: play azaan if booted within N minutes after the time |

---

## 8. Audio

- Playback by the backend (not the browser).
- Output device selectable from **all** detected devices (USB, HDMI, 3.5 mm, Bluetooth), with a Test button.
  Default: the USB speakers if present.
- Master volume + per-event volume (percent). Output device remembered by name, re-detected on boot and when hot-plugged.
- Error handling: file missing/unplayable → banner + log entry, never a crash.

---

## 9. User interface

### 9.1 Layout
- Fully responsive: layout scales with viewport (CSS `clamp`, container units); tested at 800×480, 1024×600, 1280×720, landscape.
- Large but not oversized touch targets: **min 56 px** (scaled up proportionally on bigger resolutions), generous spacing, no hover-only actions.
- Kiosk fullscreen, cursor hidden, no screen blanking (except night mode).
- Menu/UI language: English. Prayer labels, Hijri month names and the alarm labels are user text.
- Built-in **on-screen keyboard** (Latin + optional Arabic) for text fields on the touch screen, so no OS keyboard is needed.

### 9.2 Screens
1. **Home:** banners on top; left column: large bold clock (fills the column width and the height the other parts
   leave free), Gregorian + Hijri date (tap → calendar), next prayer countdown (replaced by the Stop card while audio
   plays), calendar and weather as two equal boxes side by side (one takes the full row when the other is off),
   chips, shortcuts to Alarms and Settings; right column: prayer table. Portrait screens stack everything in one
   column (clock, dates, countdown, boxes, prayer table, shortcuts).
2. **Alarms:** list with toggles, add/edit dialog.
3. **Settings:** Prayers, Times (CSV, DST, time zone, sync), Audio, Display & night mode, Hijri, Optional features, Network/Access, Backup.
4. Ringing / azaan overlay.

### 9.3 Banners (stacked on Home)
- Red: custom Fajr out of range. Amber: clock not synchronised, audio device missing. Blue: alarm ringing during azaan.

### 9.4 Web configuration
Same UI served on the LAN (`http://azaan.local:8080` **[DEFAULT]**), full feature parity with the touch screen
plus file uploads (CSV, azaan files, alarm sounds), config import/export and a log viewer.
Access PIN/password set on first start **[DEFAULT]**; the touch screen itself needs no login.
Settings → Access & backup → *Connect from another device* shows how to reach it: `GET /api/network` (PIN from other
devices) reads the device's IPv4 addresses live (each interface via `SIOCGIFADDR` plus the default-route address
first; loopback and container/VM bridges left out) and the port the server listens on (`app.state.listen`, set by
`run_server`; a server bound to 127.0.0.1 reports "this device only"), plus `<hostname>.local` when avahi runs.
The main address is shown large with a QR code (vendored qrcode-generator 1.4.4, MIT).

---

## 10. Persistence and backup **[confirmed: JSON]**
- `config/settings.json` (prayers, DST, audio, display …) and `config/alarms.json`; CSV and audio in `data/`.
- Atomic writes (write temp → rename). Automatic timestamped backup before every change, last 20 kept; manual export/import as one `.zip`.
- Schema version in each file for later migrations; corrupt file → fall back to latest valid backup + banner.

---

## 11. Architecture

- **Backend:** Python 3.11+, FastAPI + uvicorn, async scheduler (1 s tick, recomputed daily and on config change), WebSocket pushes live state.
- **Frontend:** plain HTML/CSS/JS (no build step on the Pi), single responsive app used by kiosk and browsers.
- **Audio:** `mpv` controlled over IPC; devices enumerated through PipeWire/PulseAudio.
- **Kiosk:** Chromium `--kiosk` autostart (works on Wayland/labwc and X11); backend as `systemd` unit with `Restart=always`; hardware watchdog optional.
- **Layout:**
```
azaanhome/                       the program (replaced by updates)
  docs/ (SPEC.md)
  backend/ (app, scheduler, csv_loader, hijri, audio, alarms, timesync, api)
  frontend/ (index.html, css, js, vendor/)
  defaults/ (prayer_times_sample.csv; optional settings.json, alarms.json, audio_names.json)
  deploy/ (azaan.service, kiosk, install.sh, sudoers.d/azaan, udev)
  tools/ (make_sample_csv.py, normalize_csv.py, validate_csv.py)
  tests/
~/.local/share/azaanhome/        the user's data (AZAAN_HOME, kept across updates)
  config/ (settings.json, alarms.json, auth.json, backups/, …)
  data/ (prayer_times.csv, audio/, sounds/)
```

## 12. Reliability
- Scheduler tolerates clock jumps (NTP step, DST, manual set): events are recomputed, never fired twice.
- Recommended: quality SD card or USB SSD, optional read-only root + writable `data`/`config` partition.
- Logs rotated; a health check restarts the backend if the tick stalls.

## 13. Milestones (all done)
1. ✅ CSV loader + validation + DST logic + unit tests, Hijri, time sync status.
2. ✅ Backend scheduler + audio + per-prayer settings + custom Fajr + Jumu'ah.
3. ✅ Home screen UI (responsive, kiosk) + countdown + banners.
4. ✅ Settings UI (touch + web) + on-screen keyboard + uploads + backup.
5. ✅ Alarm clock incl. prayer-relative alarms and collision rules.
6. ✅ Optional features (night mode, Ramadan, extra times, Qibla, Islamic days, dua, timer/stopwatch, quick mute,
   themes), installer, systemd/kiosk, polish.

## 14. Open points
Resolved: DST toggle semantics (2.4), time zone (6.3), forbidden-time defaults (7), Hijri methods (6.2).

Still open (current behaviour in brackets, all changeable later):
1. Use of a **normalised winter-time CSV** instead of the sample (which already contains the 2026 DST shift).
   [The upload in Settings → Prayer times can convert it.]
2. Behaviour of Custom Fajr on invalid days (4). [Neither shown nor played; red banner.]
3. Hijri day-change rule (6.2). [At Maghrib, switchable to midnight.]

## 15. Implementation notes (differences and additions)
- **Access (9.4):** the touch screen never needs a PIN. From other devices the PIN is needed for settings, alarms,
  timer and mute; *Stop*, *Snooze*, alarm *Stop* and the night-mode wake-up stay open to everyone on the LAN.
- **Hijri adjustment:** −3…+3 days.
- **Alarm anchors (5.2):** in addition to the prayers also Imsak, Duha, Islamic midnight and last third of the night.
- **Alarm "once" without a date** is stored with the date of its next occurrence when saved.
- **Timer** runs on the Pi (keeps running when the screen is left); the stopwatch runs in the browser only.
  The timer has its own settings (`settings.timer`: sound, volume, auto stop minutes) in Settings → Audio, kept
  until changed; an empty sound means automatic (first sound file named *timer*, else *alarm*), and a missing
  file falls back to automatic with a warning banner.
- **Weather:** Open-Meteo forecast API (current, hourly, 16 daily values; `timezone=auto`) and its geocoding API for
  the place search. Fetched in a background thread from the server loop: every 15 min, at once after a location
  change, every 2 min after a failure; the last answer is kept (`config/weather.json`) and marked stale after 1 h.
  Offline = last attempt failed and data older than 30 min: `settings.weather.offline` = `hide` (default: no weather
  shown) or `forecast` (this hour from the stored hourly forecast, marked offline; hidden once it no longer reaches
  today). Nothing is shown before the first successful fetch.
  `settings.weather` = enabled, name, latitude, longitude (default Vienna). `GET /api/weather`
  (open, like the home screen), `GET /api/weather/search?q=` (PIN from other devices). WMO codes map to 12 icons,
  with moon variants at night.
- **Calendar:** FullCalendar 6.1.15 (MIT, vendored in `frontend/static/vendor/fullcalendar`) for Month / Week /
  Work week / Day; prayer bands are background events from `GET /api/prayer-times?start=&end=` (open, ≤ 62 days).
  Hijri dates per day from `GET /api/hijri?start=&end=` (open, ≤ 100 days): same method, adjustment and month names
  as the home screen; a day shows its daytime date, `from_maghrib` the date that begins at its Maghrib (only with
  "change at Maghrib").
  Google Calendar via OAuth "Desktop app" + PKCE (the device-code flow does not allow Calendar scopes): loopback
  redirect `http://127.0.0.1:<port>/api/calendar/oauth/callback` finishes on the Pi; elsewhere the redirected address
  is pasted (`POST /api/calendar/oauth/finish`). Scopes: openid, email, calendar.readonly, calendar.events. Several
  accounts (`prompt=select_account consent`): client and accounts in `config/google_client.json` /
  `google_accounts.json` (0600); calendars are keyed "account|calendar id", a calendar visible to several accounts is
  listed once (preferring a writable one); `POST /api/calendar/logout?email=` signs out one account. Cache in
  `calendar_cache.json`; sync every
  5 min (−7 … +62 days), offline after 15 min of failures. All `/api/calendar/*` need the PIN from other devices; the
  live state shows other devices only "Busy" for the next event.
- **Program and data:** the program folder (`Paths.program`) and the data folder (`AZAAN_HOME`, `Paths.root`) are
  separate, so updates never touch settings, audio or the timetable. `deploy/install.sh` uses
  `~/.local/share/azaanhome` and copies the data of older in-program installs over once.
- **Local calendars:** `localcal.py`, `config/local_calendar.json` (`calendars` [id, name, colour], `events` [id,
  calendar_id, title, start/end local wall time or dates (all-day end inclusive), location, description, repeat
  none|daily|weekly|monthly|yearly, repeat_until, exdates, reminder minutes]). Occurrences are produced in Google's
  event shape (keys `local|<id>`, repeating ids `<id>~YYYYMMDD`, all-day end exclusive) and merged into
  `/api/calendar/events` and `/api/calendar/status`; create/update/delete go through the same routes by key
  (`DELETE …?scope=this|all`); `/api/calendar/local` adds/renames/recolours/deletes calendars. Monthly/yearly skip
  months without the day (31st, 29 Feb). The home screen's next event is the nearer of Google's and the local one.
- **Reminders = alarms:** `AlarmClock.events_for_day` adds every local reminder as an alarm event with a transient
  `Alarm` (id `rem:<occurrence id>`, label "title · time", reminder sound, snooze 5, auto stop 2 min), so ringing,
  snooze, priority behind the azaan and the ringing screen are the alarm's. `/api/calendar/alarms` lists alarm
  occurrences for the calendar (⏰ entries, tap → `AzaanAlarms.openEditor`).
- **Restart / shut down:** `power.py`, `POST /api/system/restart-app|reboot|poweroff` (PIN from other devices).
  Device actions use `systemctl reboot|poweroff` when logind answers CanReboot/CanPowerOff = "yes" for the service
  (Raspberry Pi OS), otherwise the sudoers rule; the app restart only works when the process is the "azaan" user
  service's main PID. Actions run 1.5 s after the answer.
- **Setup guide:** `config/setup.json` (`done`); a fresh install (no `settings.json` at start) starts with it, an
  existing install is marked done. The kiosk opens `setup.js` once per page load while `setup_needed`; steps:
  welcome, Wi-Fi, time zone, prayer times (calculate / upload / later), speakers + azaan info, PIN, connect a phone
  (QR), summary. `POST /api/setup/done|again`.
- **Wi-Fi:** `wifi.py` wraps `nmcli` (terse output with escaped colons): status, scan (one entry per SSID), connect
  (WPA password, hidden networks), forget, rfkill state and `raspi-config nonint do_wifi_country` (sudoers). The
  installer adds `/etc/polkit-1/rules.d/50-azaanhome-network.rules` so the user service may control NetworkManager.
  API `/api/wifi`, `/wifi/networks`, `/wifi/connect`, `/wifi/forget`, `/wifi/countries`, `/wifi/country` (PIN).
- **Calculated prayer times:** `praycalc.py` (PrayTimes.org formulas; MWL, ISNA, Egypt, Umm al-Qura, Karachi,
  Diyanet; Shafi'i/Hanafi Asr; angle-based high-latitude rule). `POST /api/prayer-times/calculate` writes a winter-time
  CSV for the current year, turns on daylight saving (zone rules), optionally sets weather and Qibla location, and
  records the source in `config/prayer_source.json`; the method is suggested from the place's country.
- **Default audio:** `defaults/audio/` (azaan by Abdülkadir Şehitoğlu, ids `fajr`, `dhuhr`, `asr`, `maghrib`,
  `isha` = the built-in defaults) and `defaults/sounds/` (made by `tools/make_sounds.py`, CC0; ids `alarm`, `timer`,
  `reminder`) are copied to `data/` once each (`config/seeded.json`) by `__main__.build()`; a file whose content is
  already there under another name is skipped.
- **Releases and updates:** the version is `__version__` in `backend/azaan/__init__.py` (also the package version);
  a tag `vX.Y.Z` makes the *Release* workflow publish `azaanhome-X.Y.Z.tar.gz` + `SHA256SUMS` (notes from
  `CHANGELOG.md`). `deploy/get.sh` installs a release into `<data>/app/releases/<version>`; the service runs
  `<data>/app/current` through `<data>/app/launcher.sh`. `updater.py` checks GitHub daily
  (`settings.updates.mode`: manual | automatic; automatic installs 00:00–05:00 when nothing plays and no azaan,
  reminder, iqama, alarm or timer is within 40 min ahead / 10 min behind). Install: download, verify SHA-256,
  unpack safely, own `.venv` + `pip install`, `--status` smoke test, zip backup of `config/`, write
  `update-pending`, switch `current` atomically, `systemctl --user restart`. The new version removes
  `update-pending` after 2 minutes and prunes all but the previous release; the launcher switches back after 3
  failed starts and leaves `update-rolled-back` (red banner). A git checkout is never updated by the app. API:
  `GET /api/update`, `POST /api/update/check|install|dismiss` (PIN from other devices); the live state carries
  `version` (pages reload when it changes) and `update_available` (badge on *Settings*).
- **Defaults:** a fresh install uses the built-in settings. The program's `defaults/` holds the sample timetable
  `prayer_times_sample.csv` (calculated with `tools/make_sample_csv.py`: Vienna, Muslim World League, 2026) and may
  hold `settings.json`, `alarms.json`, `audio_names.json` for a ready-made setup (copied to `config/` only if
  missing). While the user has no `data/prayer_times.csv` (and the setting is the default path), the sample is read
  from the program with an amber "sample" banner; without any azaan recording a single blue hint replaces the
  per-prayer "file not found" warnings. No audio is shipped.
- **Audio file names:** the stored file name is a file's permanent id (settings and alarms refer to it); a
  separate display name (default: the original file name) lives in `config/audio_names.json` and is changed with
  `PATCH /api/files/{audio|sounds}/{id}` (`{"label"}`; 1–80 characters, any script, unique per folder → 409).
  Uploads never overwrite: a taken name gets a random suffix in the id and "(2)" in the display name; characters
  the disk name cannot hold are replaced in the id only. Files copied in by hand show their file name.
- **Caching:** the page and `/static/*` are sent with `Cache-Control: no-cache`, so browsers pick up an update
  on the next reload (unchanged files are answered with 304).
- **Kiosk:** the script takes a lock (`$XDG_RUNTIME_DIR/azaan-kiosk.lock`), so only one browser loop runs even
  when both the XDG and the labwc autostart start it. Its HTTP cache lives in `$XDG_RUNTIME_DIR` (RAM) and is
  emptied before every browser start, so the screen always shows the installed version after an update.
- **Quick mute** silences azaan and reminders (not alarms) for 1 h, 3 h or the rest of the day; survives a restart.
- **Night mode** uses the display backlight when available, otherwise a dark overlay; the first tap only wakes the
  screen; azaan and ringing alarms brighten it.
- **Imsak** = Fajr − X minutes (default 10); always listed during Ramadan. **Duha** = Sunrise + X (default 20).
  **Islamic midnight / last third** are based on the night from Maghrib to the next Fajr.
- **Islamic days** shown: Islamic New Year, Ashura, Ramadan day N and last ten nights, Eid al-Fitr, first ten days
  of Dhu al-Hijjah, Arafah, Eid al-Adha, Tashriq, White Days, Friday Al-Kahf reminder.
- **Qibla** = initial great-circle bearing to the Kaaba from true north.
- **Service** runs as a systemd *user* service (desktop audio session) instead of a dedicated system user.
