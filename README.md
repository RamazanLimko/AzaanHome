# AzaanHome

**A prayer-times clock for your home, built from a Raspberry Pi and a touch screen.** It shows the time, the
Gregorian and Hijri date, all prayer times with a countdown, the weather and your next calendar event; it plays
the azaan for each prayer and is a full alarm clock. Everything can be set up on the touch screen **and** from any
phone or computer at home.

Free and open source under the [GNU GPL v3](LICENSE). Requirements and design: [`docs/SPEC.md`](docs/SPEC.md);
after installing, go through [`docs/PI_CHECKLIST.md`](docs/PI_CHECKLIST.md) once.

| Home screen with calendar and weather | Azaan playing (with dua and a banner) | Ramadan: Iftar countdown, extra times |
|---|---|---|
| ![Home](docs/screenshots/home.png) | ![Azaan playing](docs/screenshots/azaan-playing.png) | ![Ramadan](docs/screenshots/ramadan.png) |

| Arabic labels, Jumu'ah | Night mode | Alarm ringing |
|---|---|---|
| ![Arabic labels](docs/screenshots/arabic-labels.png) | ![Night mode](docs/screenshots/night-mode.png) | ![Ringing](docs/screenshots/alarm-ringing.png) |

| Alarms | Prayer-relative alarm | Timer |
|---|---|---|
| ![Alarms](docs/screenshots/alarms-list.png) | ![Prayer alarm](docs/screenshots/alarm-prayer-time.png) | ![Timer](docs/screenshots/timer.png) |

| Settings: custom Fajr out of range | On-screen keyboard (Arabic) | Qibla | Settings on a phone |
|---|---|---|---|
| ![Settings](docs/screenshots/settings-custom-fajr.png) | ![Keyboard](docs/screenshots/settings-keyboard.png) | ![Qibla](docs/screenshots/settings-qibla.png) | ![Phone](docs/screenshots/settings-phone.png) |

## Features

**Prayer times and azaan**
- Prayer times from your mosque's timetable (a CSV file, dates without year; 29 Feb falls back to 28 Feb). Until you
  upload one, a calculated sample timetable is shown with a warning; `tools/make_sample_csv.py` calculates a
  timetable for any place.
- One azaan file per prayer; per prayer: label (any language), azaan on/off, volume, file, reminder before the
  azaan, iqama countdown.
- **Custom Fajr** between Fajr and Sunrise (*X min after Fajr* / *X min before Sunrise* / *fixed time*) with its own
  visibility and azaan switches; turns red with a red banner when outside the day's range. Between Fajr and Custom
  Fajr, the **▶** on its row plays the azaan right away; it then does not play again at the set time that day.
- **Jumu'ah** on Fridays (Dhuhr ± minutes or a fixed time) with the same settings as the other prayers.
- **Daylight-saving toggle:** off = CSV as written; on = the system time zone's summer hour is added.
- Forbidden prayer times (configurable minutes), dua shown while the azaan plays, quick mute (1 h, 3 h, rest of
  today), boot catch-up.

**Calendar and extras**
- Hijri date with Umm al-Qura, tabular civil or tabular astronomical, ±days adjustment, day change at Maghrib,
  own month names; Islamic days (Ramadan, Eid, Arafah, Ashura, White Days, Friday Al-Kahf reminder).
- **Ramadan mode** (automatic in Hijri Ramadan): Imsak in the list and an Iftar / Imsak countdown.
- Extra times: Imsak, Duha, Islamic midnight, last third of the night.
- Qibla direction from latitude/longitude (compass in the settings, optional on the home screen).

**Alarm clock**
- Clock alarms and **prayer alarms** – X minutes before/after any prayer or extra time, recalculated daily.
- Once or on weekdays, skip next, snooze, gradual volume increase, automatic stop, own sounds.
- The azaan has priority; a coinciding alarm waits, a banner says so, and it rings afterwards.
- Kitchen timer and stopwatch.
- **Calendar** on the device – several calendars with their own colours, repeating events, reminders that ring
  like an alarm – and optionally your Google Calendar: month, week, work week and day views with the prayer times
  and your alarms drawn in, prayer times for any date, and the next event on the home screen.
- **Weather** next to the calendar on the home screen (icon and temperature) for a location of your choice;
  tap it for the forecast: now, the next 24 hours and today plus the following days (up to 16).

**Appliance**
- **Setup guide** at the first start on the touch screen: Wi-Fi, time zone, prayer times (calculated for your city,
  your mosque's timetable, or later), speakers and azaan recordings, a PIN, and connecting your phone with a QR code.
- **Wi-Fi** in the settings: scan, connect (on-screen keyboard), forget networks, set the Wi-Fi country.
- Prayer times **calculated for any city** (six common methods, Shafi'i or Hanafi Asr) when there is no timetable.
- Azaan recordings by Abdülkadir Şehitoğlu for every prayer, and gentle alarm, timer and reminder melodies made
  for AzaanHome.
- Fullscreen kiosk that adapts to the resolution (800×480 to 1920×1080, phones in portrait; the prayer list fills
  the column and its text grows with the available space), large touch targets,
  on-screen keyboard (English, Arabic, numbers), dark/light theme, **night mode** (dims the backlight or the
  picture; a tap brightens it).
- Settings on the touch screen and from any browser on the LAN (PIN for other devices), uploads, backup/restore.
- Time synchronisation with *Sync now*, manual clock and system time zone from the app.
- Audio output selection (USB, HDMI, 3.5 mm, Bluetooth); starts at boot; JSON settings with automatic backups.

## What you need

- Raspberry Pi 4 or 5 (2 GB RAM or more) with **Raspberry Pi OS with desktop** (Bookworm or newer)
- A screen, ideally a touch screen (800×480 up to 1920×1080, landscape or portrait)
- Speakers (USB, HDMI, 3.5 mm jack or Bluetooth)
- Internet for the time (the Pi has no battery-backed clock), weather and calendar; prayer times and the azaan
  work offline

## Installing on the Raspberry Pi

On Raspberry Pi OS with desktop, open a terminal as your normal user (not root) and run:

```bash
curl -fsSL https://raw.githubusercontent.com/RamazanLimko/AzaanHome/main/deploy/get.sh | bash
```

```bash
sudo reboot
```

This downloads the latest [release](https://github.com/RamazanLimko/AzaanHome/releases), checks its checksum and
installs it; it asks for your password once for the system settings. Running it again reinstalls the latest
release and keeps your settings.

```bash
sudo reboot
```

What the installer does:
1. installs mpv, Chromium, the Python venv and Noto fonts (incl. Arabic);
2. creates the Python environment in `.venv`;
3. creates your data folder `~/.local/share/azaanhome` (settings, audio, timetable – kept when the program is
   updated or reinstalled);
4. installs the backend as a systemd **user** service (so it can use the desktop's speakers) and starts it at boot;
5. starts the screen fullscreen after login (XDG autostart, plus labwc's autostart on newer Pi OS; if both fire,
   the kiosk script runs only once);
6. allows the app to set the time, time zone and NTP (`/etc/sudoers.d/azaan`, only those commands) and night
   mode to dim the backlight (udev rule);
7. enables desktop auto-login and disables screen blanking (`raspi-config`);
8. allows the app to manage Wi-Fi (a polkit rule for NetworkManager) and to set the Wi-Fi country;
9. switches touch screens from mouse emulation to real touch in `~/.config/labwc/rc.xml`, so pages scroll by
   swiping (Raspberry Pi's Screen Configuration sets mouse emulation; run the installer again after using it).

Options (add `-s --` and the option after `bash`, e.g. `| bash -s -- --no-kiosk`): `--dry-run` (only print),
`--no-kiosk` (no fullscreen screen), `--no-system` (nothing that needs sudo). From a git checkout (developers) run
`deploy/install.sh` directly; that copy is updated with `git pull` instead of from Settings.

## Updates

New versions are published as [GitHub releases](https://github.com/RamazanLimko/AzaanHome/releases). AzaanHome
checks once a day; **Settings → Updates** shows the installed version, what is new, and how to update:
- **Manual** (default): a notice appears there and on the *Settings* button; tap *Update* when it suits you.
- **Automatic:** new versions are installed at night (00:00–05:00), never close to a prayer, alarm or timer.

An update installs the new version next to the running one, tests it, backs up the settings and only then switches;
the screen reloads by itself. If the new version does not start, the previous one comes back automatically and a
banner says so. Your settings, audio and timetable are never touched.

After the reboot the **setup guide** opens on the touch screen and walks through Wi-Fi, time zone, prayer times
(calculate them for your city, upload your mosque's timetable, or later), speakers, azaan recordings, a PIN for
other devices and connecting your phone. Every step can be skipped; the guide can be started again from
**Settings → Access & backup**. Until you set your prayer times, the screen shows a sample timetable (calculated for
Vienna) with an amber note.

Every prayer starts with an azaan recited by **Abdülkadir Şehitoğlu** (see *Azaan recordings* below); upload other
recordings – one per prayer, or one for all – in **Settings → Audio** from your phone or computer. Gentle alarm,
timer and reminder melodies made for AzaanHome are included.
- Other devices: **Settings → Access & backup → Connect from another device** shows the current address and port
  (read live from the device) with a QR code to scan – the first one to open the settings creates the PIN.
- Logs: `journalctl --user -u azaan -f`

Then go through [`docs/PI_CHECKLIST.md`](docs/PI_CHECKLIST.md) once.

<details>
<summary>Manual installation from a git checkout (what the installer does)</summary>

```bash
git clone https://github.com/RamazanLimko/AzaanHome.git ~/azaanhome
```

```bash
sudo apt install -y mpv chromium-browser python3-venv fonts-noto-core fonts-noto-ui-core curl
```

```bash
cd ~/azaanhome && python3 -m venv .venv && .venv/bin/pip install -e .
```

```bash
mkdir -p ~/.config/systemd/user ~/.local/share/azaanhome && sed -e "s#@APP_DIR@#$HOME/azaanhome#g" -e "s#@DATA_DIR@#$HOME/.local/share/azaanhome#g" ~/azaanhome/deploy/azaan.service > ~/.config/systemd/user/azaan.service
```

```bash
systemctl --user daemon-reload && systemctl --user enable --now azaan && sudo loginctl enable-linger "$USER"
```

```bash
mkdir -p ~/.config/autostart && cp ~/azaanhome/deploy/kiosk/azaan-kiosk.desktop ~/.config/autostart/
```

On labwc, if the kiosk does not start, add `$HOME/azaanhome/deploy/kiosk/azaan-kiosk.sh &` to
`~/.config/labwc/autostart`. For the time functions, replace `azaan` with your user name in
`deploy/sudoers.d/azaan` and install it:

```bash
sudo install -m 0440 ~/azaanhome/deploy/sudoers.d/azaan /etc/sudoers.d/azaan && sudo visudo -c
```

For night-mode backlight control:

```bash
sudo install -m 0644 ~/azaanhome/deploy/udev/99-azaan-backlight.rules /etc/udev/rules.d/ && sudo usermod -aG video "$USER"
```

Auto-login and no screen blanking: `sudo raspi-config` → *System Options* → *Boot / Auto Login* → *Desktop
Autologin*; *Display Options* → *Screen Blanking* → *No*.
</details>

## Prayer-times CSV

- First column: date without year (`Jan 1`, `1 Jan`, `01-01`, `1.1.`).
- Then, in this order: `fajr, sunrise, dhuhr, asr, maghrib, isha` (matched by position, header names are
  ignored). Maghrib is sunset. Times are `HH:MM`, 24 h. Comma or semicolon.
- Example: [`defaults/prayer_times_sample.csv`](defaults/prayer_times_sample.csv) – the sample shown until you
  upload your own (calculated for Vienna with the Muslim World League method; not an official timetable).
- **No timetable from your mosque?** Calculate one for your place, e.g. for London with daylight saving:
  `python3 tools/make_sample_csv.py --lat 51.5074 --lon -0.1278 --tz Europe/London --method mwl > london.csv`
  (methods: `mwl`, `isna`, `egypt`, `makkah`, `karachi`, `diyanet`; `--hanafi` for the Hanafi Asr). Compare it with
  a local timetable before relying on it.

> **Daylight saving and the sample file:** the sample already contains the 2026 summer-time shift (all times jump
> by one hour on 29 Mar and 25 Oct), so use it with *Apply daylight saving* **off**. For a file that works in
> every year, upload it with *Convert to winter time* ticked and turn *Apply daylight saving* on. The same works
> on the command line:

```bash
python3 tools/validate_csv.py defaults/prayer_times_sample.csv
```

```bash
python3 tools/normalize_csv.py my_timetable.csv my_timetable_winter.csv
```

## Using it

**Home screen:** clock, dates, next prayer with countdown, the prayer list (current = gold "now", next = green),
chips (iqama, reminder, forbidden time, Ramadan countdown, Islamic day, timer, snoozed alarm, mute, Qibla) and
banners (red: custom Fajr out of range or CSV problem; amber: clock not synchronised or file missing; blue: alarm
waiting for the azaan). While audio plays, a large red **Stop** card and the dua replace the countdown. The bell
button mutes the azaan; tap the mute chip to unmute. **Tap the bell in a prayer row** to switch that prayer's
azaan off or on (saved like a setting). If there is no azaan file for it, a dialog says so and *Yes* opens that
prayer in Settings; *No* changes nothing. From other devices this needs the PIN. **Tap anywhere else on a row**
to open that prayer's settings (extra times such as Imsak or Duha open the *Extras* tab). The **▶** on the Custom
Fajr row is active only between today's Fajr and Custom Fajr: it plays the Custom Fajr azaan now, and that day's
scheduled Custom Fajr azaan and its reminder are dropped (kept across a restart). At other times it is greyed out
and a tap only says why.

**Alarms** (button shows the next alarm): tabs *Alarms*, *Timer*, *Stopwatch*.
- Clock alarm or prayer alarm (X min before/after Fajr, Custom Fajr, Sunrise, Dhuhr, Jumu'ah, Asr, Maghrib,
  Isha, Imsak, Duha, Islamic midnight, last third). For prayer alarms the weekday is the prayer's day.
- Once (next time or a date) or weekdays; skip next time; sound, volume, gradual increase, snooze, auto stop.
  The editor shows when it rings next.
- Ringing: full screen with *Snooze* and *Stop*. A snoozed alarm shows as a chip – tap to cancel.
- Timer presets (1 min – 1 h) or custom; it keeps running in the background. It rings with the **timer sound**:
  pick it once in **Settings → Audio → Timer** (sound, volume, stop after X minutes, *Test*) and it stays until
  you change it. The Timer tab shows the current sound and has a *Change…* shortcut. *Automatic* (the default)
  uses the first file in `data/sounds/` named "timer", otherwise "alarm". If the chosen file is deleted, the
  timer uses the automatic choice and an amber banner says so.

**Settings** (touch screen or browser; changes are a draft until *Save*):

| Tab | What you can change |
|---|---|
| Prayers | Per prayer: label, show/hide (Custom Fajr, Jumu'ah), azaan, volume, file (upload, test), reminder, iqama; Custom Fajr (minutes after Fajr / before Sunrise, or a fixed time); Jumu'ah time |
| Prayer times | CSV upload/download (optionally converted to winter time), **calculate for a place**, daylight saving, forbidden times |
| Hijri date | Method, ±days adjustment with preview, day change at Maghrib, month names |
| Audio | Output device, master volume, timer sound (sound, volume, auto stop), azaan files and reminder/alarm sounds (upload, play, **rename**, delete) |
| Date & time | Sync status and *Sync now*, 24-hour clock, azaan after a restart, time zone, manual clock |
| Wi-Fi | Networks in range (tap to connect, password with the on-screen keyboard), other/hidden network, saved networks (forget), Wi-Fi country |
| Calendar | Calendars on this device (add, name, colour, show/hide, delete), the calendar new events go to, Google account (optional), next event on the home screen |
| Extras | Night mode, Ramadan, extra times, Islamic days, dua text, **weather** (on/off, location search), location and Qibla, theme |
| Access & backup | Restart AzaanHome or the device, shut down, setup guide, connect from another device (current address, port and QR code), PIN for other devices, backup/restore (.zip, optionally with audio), event log |
| Updates | Installed version, what is new, *Check now*, *Update*, manual or automatic updates |

**Audio files and their names:** every uploaded file keeps a permanent id (the name it is stored under) that
prayers, alarms and the timer refer to; what you see is a separate **display name**, at first the original file
name. *Rename* in **Settings → Audio** changes only the display name, so it never breaks a setting. The display
name is used everywhere a file appears: file pickers, the Prayers overview, the alarm list, the timer (also
"Automatic (now: …)"), the Stop card while testing, and warnings about missing files. Uploading a
file whose name is already taken keeps both (the new one gets a unique id and a name like "azan.mp3 (2)").
Display names are stored in `config/audio_names.json` and included in backups.

**Weather:** from [Open-Meteo](https://open-meteo.com) (free, no account or key; based on the national weather
services' models). The Pi fetches the chosen location every 15 minutes in the background and keeps the last answer
in `config/weather.json`. **Without internet** (the last attempt failed and the data is over 30 minutes old) the
weather is **hidden** by default; with *When offline → Show the forecast* it shows this hour from the stored forecast
instead, marked "Forecast", and the forecast window says it is offline. Change
the place in **Settings → Extras → Weather**: type a name, tap *Search* (or *Done* on the on-screen keyboard), pick a
result and *Save* – the new weather appears within seconds.

**Access:** the touch screen never asks for a PIN. Other devices need the PIN to change settings, alarms, mute
or the timer (five wrong PINs lock that device out for a minute). The home screen, Stop, Snooze and the night-mode
wake-up stay open to everyone on the network.

## Calendar

Tap the calendar box on the home screen (it shows your next event) or the date under the clock. Everything works on
the device itself; Google Calendar is optional.

- **Views:** Month, Week, Work week (Mon–Fri) and Day; ‹ Today › to move. The week and day views show each prayer
  time as a thin gold band behind your events. Tap a day (month view) for its prayer times and events; **Go to date**
  shows any date. In the editor, *Start at a prayer time* takes that day's prayer time.
- **Calendars on this device:** *My calendar* is there from the start; add more (Family, Mosque, Work …) with their
  own colour in **Settings → Calendar**, show or hide them, rename or delete them. Stored in
  `config/local_calendar.json` and included in backups.
- **Events:** **+ New** (or a tap on a time slot) → *Event*: title, calendar, all day or times, location, notes,
  *Repeat* (every day, week, month or year, optionally until a date) and a *Reminder* (at the start, 5 min … 1 day
  before). Changing a repeating event changes all repetitions; deleting asks *Only this day* or *All*.
- **Reminders and alarms are one feature:** an event's reminder rings exactly like an alarm (full-screen notice,
  Snooze, Stop, the reminder chime; the azaan has priority) and events with a reminder show a 🔔. Every alarm –
  also "15 min before Fajr" – appears in the calendar as a ⏰ entry; tap it to edit it. **+ New** → *Alarm* (or a
  tap on a time slot) creates an alarm at that day and time in the alarm editor and comes back to the calendar.
- **Hijri dates:** every day shows its Hijri date (gold) – in the month cells, under the day headings and in the day
  panel – with the same method, day adjustment and month names as the home screen (Settings → Hijri). With *Change
  at Maghrib* the Maghrib band shows the day that begins then (☾ 12), and today shows the evening date too after
  Maghrib, just like the home screen.
- **Privacy:** on other devices the calendar needs the PIN; without it the home screen only shows "Busy".
- **Offline:** this device's calendars never need internet. Google events are synced every 5 minutes and kept for
  the past week and the next two months, so they stay visible without internet (marked "Offline"); creating or
  changing Google events needs internet.

**Connecting Google (optional; once, about 15 minutes):**


1. Open <https://console.cloud.google.com/>, create a project (e.g. "AzaanHome").
2. *APIs & Services → Library*: enable the **Google Calendar API**.
3. *Google Auth Platform* (OAuth consent screen): type **External**, an app name and your e-mail; under
   *Audience* add your Google account as a test user, then **Publish app** ("In production") – otherwise Google
   ends the sign-in after 7 days. For a personal project Google shows an "unverified app" notice when you sign in;
   continue with *Advanced → Go to AzaanHome*.
4. *Clients → Create client*: application type **Desktop app** → create → **Download JSON**.
5. In AzaanHome: **Settings → Calendar → Upload client JSON** (or paste ID and secret), then **Sign in with Google**:
   - on the Pi's touch screen it finishes by itself;
   - on a phone or computer (easier for typing the password) Google ends on a page that cannot be reached
     (`127.0.0.1`) – that is expected: copy that page's whole address and paste it into the field below the button.
6. Choose which calendars to show and where new events go, then **Save**.
7. **More accounts** (e.g. a second Google account or a family member): **+ Add another account** and sign in with
   that account (Google lets you pick or add it). In Testing mode each account must be listed as a test user first.
   All accounts' events appear together; a calendar both accounts can see (a shared family calendar, holidays)
   appears once. *Sign out* next to an account removes only that account.

The app asks Google only for: your e-mail address, reading your calendar list, and reading/writing events. The
client secret and the accounts' sign-in tokens are stored in `config/` (owner-only, not in git, not in backups);
**Sign out** removes an account from the Pi and revokes its access at Google.

## Development

```bash
pip install -e ".[dev]"
```

```bash
python3 -m pytest
```

```bash
PYTHONPATH=backend python3 -m azaan --root . --port 8080
```

`python3 -m azaan` also has `--status` (print today's state), `--list-devices`, `--test fajr` and `--headless`
(azaan only, no web server).

| Module | Purpose |
|---|---|
| `backend/azaan/prayer_csv.py` | CSV loading, validation with line numbers, DST detection, normalisation |
| `backend/azaan/day_times.py` | Times for a date: DST toggle, 29 Feb, custom Fajr, Jumu'ah, forbidden times, next/previous prayer |
| `backend/azaan/hijri.py` | Hijri date: three methods, adjustment, day change at Maghrib |
| `backend/azaan/extras.py` | Imsak, Duha, Islamic midnight, last third, Qibla, Islamic days, Ramadan, night window |
| `backend/azaan/timesync.py` | Clock status, NTP sync, manual time, system time zone (`timedatectl`) |
| `backend/azaan/settings.py` | Settings model, validation, JSON store with atomic saves and 20 backups |
| `backend/azaan/audio.py` | `mpv` playback (loop, fade-in), device list, priorities |
| `backend/azaan/backlight.py` | Backlight control for night mode (`/sys/class/backlight`) |
| `backend/azaan/scheduler.py` | Fires each event once; safe against clock jumps; boot catch-up |
| `backend/azaan/alarms.py` | Alarm model and occurrences (clock and prayer-relative), JSON store |
| `backend/azaan/alarm_clock.py` | Alarm runtime: ringing, snooze, stop, auto-stop, skip next, timer |
| `backend/azaan/service.py` | Ties everything together; `snapshot()` is the data for the screen; mute, night mode |
| `backend/azaan/server.py` | Web server: UI, WebSocket live updates, Stop |
| `backend/azaan/api.py` | API for settings, uploads, alarms, timer, mute, time, backup, log |
| `backend/azaan/auth.py` | PIN (hashed), sessions, lockout |
| `backend/azaan/updater.py` | Updates from GitHub releases: check, download, verify, install next to the running version, switch, confirm |
| `backend/azaan/netinfo.py` | The device's addresses for "Connect from another device" |
| `backend/azaan/wifi.py` | Wi-Fi through NetworkManager (`nmcli`): status, scan, connect, forget, country |
| `backend/azaan/praycalc.py` | Prayer times calculated for any place (also `tools/make_sample_csv.py`) |
| `frontend/` | Plain HTML/CSS/JS, no build step: `app.js` (home), `settings.js`, `alarms.js`, `ui.js` (shared controls), `keyboard.js` |
| `deploy/` | `get.sh` (one-line installer), `install.sh`, `launcher.sh` (starts the current release, rolls back a failed update), systemd user service, kiosk autostart, sudoers rule, udev backlight rule |
| `tools/` | Timetable calculation for any place, the default sounds (`make_sounds.py`), CSV validation and winter-time conversion |

| Part | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI/uvicorn, scheduler ticking every second, WebSocket |
| Frontend | Plain HTML/CSS/JS, one responsive app for the kiosk and the browser |
| Audio | `mpv`, played by the backend |
| Kiosk | Chromium `--kiosk`, backend as a systemd user service |
| Storage | Data folder (`AZAAN_HOME`, installed: `~/.local/share/azaanhome`): `config/` (settings, alarms, PIN hash, mute state), `data/` (timetable, audio). The program's `defaults/` holds the sample timetable and optional starting settings |

## Azaan recordings

The default azaan recordings in [`defaults/audio/`](defaults/audio) are recited by **Abdülkadir Şehitoğlu**, in the
traditional makams:

| File | Recording | Used for |
|---|---|---|
| `fajr.mp3` | Sabah Ezanı (Saba) | Fajr, Custom Fajr |
| `dhuhr.mp3` | Öğle Ezanı (Rast) | Dhuhr, Jumu'ah |
| `asr.mp3` | İkindi Ezanı (Hicaz) | Asr |
| `maghrib.mp3` | Akşam Ezanı (Segâh) | Maghrib |
| `isha.mp3` | Yatsı Ezanı (Uşşak) | Isha |

They were downloaded from [pratikbilgievi.net – “En Güzel MP3 Ezan Sesi İndir”](https://pratikbilgievi.net/en-guzel-mp3-ezan-sesi-indir/) and renamed; the page
offers them for download but states no licence. All rights remain with their owners. If you hold rights to these
recordings and want them removed or credited differently, please open an issue. They are copied to the data folder
once on the first start; replace them any time in **Settings → Audio**.

## Contributing

Bug reports, ideas and pull requests are welcome – see [`CONTRIBUTING.md`](CONTRIBUTING.md). Security problems:
please report them privately as described in [`SECURITY.md`](SECURITY.md).

## Licence

AzaanHome is free software: you can redistribute it and/or modify it under the terms of the
[GNU General Public License](LICENSE) as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. It is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY. Copyright © 2026 Ramazan Limko and contributors.

Included third-party code (FullCalendar, qrcode-generator) and the Python packages it uses are listed in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). The azaan recordings are not covered by the GPL (see *Azaan
recordings*); the alarm, timer and reminder melodies were composed for AzaanHome (`tools/make_sounds.py`) and are
free for any use (CC0).
