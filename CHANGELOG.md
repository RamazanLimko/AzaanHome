# Changelog

All notable changes to AzaanHome are listed here. The format follows [Keep a Changelog](https://keepachangelog.com),
and versions follow [Semantic Versioning](https://semver.org): `MAJOR.MINOR.PATCH`.

## [Unreleased]

## [0.9.4] - 2026-11-28

### Added
- Settings → Access & backup → Device: **Restart AzaanHome**, **Restart device** and **Shut down** (with a
  confirmation). Works without extra permissions on Raspberry Pi OS; the installer also adds a sudoers fallback.

## [0.9.3] - 2026-11-28

### Added
- Calendars on the device, no account needed: several calendars with their own colour (Settings → Calendar),
  events with repetition (daily, weekly, monthly, yearly, until a date) and a reminder.
- Reminders and alarms are one feature: an event's reminder rings like an alarm (Snooze, Stop, azaan priority),
  and every alarm appears in the calendar (⏰); tap it to edit. **+ New** (or a tap on a time slot) adds an event or
  an alarm.
- The home screen's next event also comes from the calendars on this device.

## [0.9.2] - 2026-11-28

### Fixed
- Installer: the Chromium check of 0.9.1 still chose "chromium-browser" on Trixie, because the installer's strict
  shell mode (pipefail) counted an early-stopping grep as a failure. Now tested end to end on Debian 13.

## [0.9.1] - 2026-11-28

### Fixed
- Installer: on Debian and Raspberry Pi OS Trixie it chose the placeholder package "chromium-browser", the package
  installation failed and the installer stopped before setting anything up. It now installs "chromium" there.

## [0.9.0] - 2026-11-28

First public **beta** of AzaanHome, free software under the GNU GPL v3 or later. Please report problems as GitHub
issues; version 1.0.0 follows after testing.

### Highlights
- Home screen with a large clock, Gregorian and Hijri date, next prayer countdown, calendar and weather; adapts to
  any screen from 800×480 to 1920×1080, landscape or portrait, and to phones.
- Azaan per prayer with reminders, iqama countdown, Custom Fajr, Jumu'ah, quick mute and a dua while it plays.
- Alarm clock with prayer-relative alarms, timer and stopwatch.
- Google Calendar (several accounts) with prayer times and Hijri dates in month, week and day views.
- Weather and forecast from Open-Meteo.
- Settings on the touch screen and from any phone or computer at home (PIN), with a QR code to connect.
- Night mode, Ramadan mode, extra times, Islamic days, Qibla, Arabic labels and on-screen keyboard.
- Setup guide at the first start: Wi-Fi, time zone, prayer times, speakers and azaan, PIN, connecting a phone.
- Wi-Fi in the settings (scan, connect, forget, Wi-Fi country).
- Prayer times calculated for any city (six methods, Shafi'i or Hanafi Asr), with the method suggested by country.
- Gentle alarm, timer and reminder melodies composed for AzaanHome (CC0).
- Default azaan recordings and sounds are copied to the data folder once each (not again after deleting, not
  twice when the same recording is already there).

### Installing and updating
- One-line installer for Raspberry Pi OS that installs the latest release.
- Updates from GitHub releases in **Settings → Updates**: manual (you decide when) or automatic (at night, never
  close to a prayer, alarm or timer). A new version is installed next to the running one, tested before the
  switch, and rolled back automatically if it does not start; settings are backed up first.
- Settings, audio and the timetable live in their own data folder (`~/.local/share/azaanhome`), so updates never
  touch them.

### Getting started
- A calculated sample timetable is shown (with a warning) until you upload your mosque's timetable;
  `tools/make_sample_csv.py` calculates one for any place.
- Azaan recordings by Abdülkadir Şehitoğlu for every prayer (source in the README); upload others in Settings →
  Audio.
