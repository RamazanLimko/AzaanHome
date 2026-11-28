# First run on the Raspberry Pi – checklist

These points depend on the Pi, the display or the speakers and are worth checking once after `deploy/install.sh`
and a reboot. Logs: `journalctl --user -u azaan -f`.

## 1. Start-up

- [ ] A fresh install shows the sample timetable with an amber "Sample prayer times" banner and a blue "No azaan
      recordings yet" hint; after uploading a timetable (Settings → Prayer times) and a recording (Settings →
      Audio) both disappear.

- [ ] After a reboot the screen shows the app fullscreen without logging in (no desktop, no browser bars).
- [ ] No "Restore pages?" bubble after pulling the power and starting again.
- [ ] The screen does not go black after 10 minutes (screen blanking off).
- [ ] `systemctl --user status azaan` shows *active (running)*.
- [ ] Settings → Access & backup → *Connect from another device* shows the Pi's current address and port; scan the
      QR code with a phone → the same screen opens there.
- [ ] Only one kiosk loop runs: `pgrep -fc azaan-kiosk.sh` prints `1` (a second autostart copy exits at once).

If the fullscreen browser does not start: add `$HOME/azaanhome/deploy/kiosk/azaan-kiosk.sh &` to
`~/.config/labwc/autostart` (or check `~/.config/autostart/azaan-kiosk.desktop`).

- [ ] **Settings → Updates** shows the installed version and *Check now* works (after the first release exists).
      When a newer release is out: *Update* installs it, the screen reloads by itself with the new version, and
      the settings, audio and timetable are unchanged.

- [ ] Fresh install: the setup guide opens on the touch screen; Wi-Fi list shows the networks, connecting with the
      on-screen keyboard works (wrong password → clear message); *Calculate for my city* sets the times; the test
      sound plays; *Finish* closes it and it does not come back after a reboot.
- [ ] **Settings → Wi-Fi:** connect to another network and back; *Forget* removes a saved network. On a Pi without a
      Wi-Fi country the screen asks for the country and *Turn on Wi-Fi* enables it.

- [ ] Calendar without Google: **+ New → Event** with *Repeat: every week* and *Reminder: 5 min before* – the
      reminder rings at the right time (full screen, Snooze/Stop); **+ New → Alarm** at a slot – it appears as ⏰ in
      the calendar and in the alarm list. Settings → Calendar: a second calendar with its own colour.

- [ ] Settings → Access & backup → Device: *Restart AzaanHome* (back in seconds), *Restart device* (back after about
      a minute, kiosk starts by itself), *Shut down* (screen goes dark; starts again after a power cycle).

## 2. Audio (USB speakers)

- [ ] **Settings → Audio** lists the USB speakers; upload an azaan recording, choose it for Fajr in Settings →
      Prayers, select the speakers, *Save*, *Test* → the Fajr azaan is audible.
- [ ] Volume: a prayer at 30 % is clearly quieter than at 100 %; master volume works on top.
- [ ] *Stop* (red card on the home screen) stops the azaan immediately.
- [ ] An alarm with *Gradual increase* 20 s starts quietly and gets louder (mpv `afade` filter).
- [ ] An alarm keeps repeating its sound until Snooze/Stop (mpv `--loop-file`).
- [ ] **Settings → Audio → Timer:** choose a sound, *Test*, *Save*; a 1-minute timer rings with it at the chosen
      volume and stops after the set minutes. After a reboot the same sound is still selected.
- [ ] Unplug and re-plug the USB speakers, then *Test* again (device should be found again; if not, re-select
      it in Settings → Audio).

If nothing is audible: `PYTHONPATH=backend .venv/bin/python -m azaan --list-devices`, then
`--test fajr` from `~/azaanhome` while the service is stopped (`systemctl --user stop azaan`).

## 3. Touch screen

- [ ] All buttons are easy to hit; the prayer list fits without scrolling (8 rows on Fridays with Jumu'ah).
- [ ] Tapping a text field (e.g. a prayer label) opens the on-screen keyboard; Arabic layout via *عربي*.
- [ ] The date/time pickers (Settings → Date & time, Jumu'ah fixed time, alarm "on a date") are usable by
      touch. *(These use Chromium's built-in pickers – tell me if they are awkward.)*
- [ ] Uploading a file from a USB stick works from the touch screen (Chromium file dialog).
- [ ] The mouse cursor is not visible during normal use.
- [ ] Swiping up/down in the middle of Settings or the alarm list scrolls the page (no need for the scrollbar).
- [ ] Tapping a bell in the prayer list mutes/unmutes that prayer; tapping Sunrise's bell without a
      `sunrise` file shows the "No azaan" dialog (*No* closes it, *Yes* opens Settings on Sunrise).
- [ ] Custom Fajr ▶ (in the morning, between Fajr and Custom Fajr): tap → the azaan plays at once; it does not
      play again at the Custom Fajr time. Before Fajr / after Custom Fajr the ▶ is grey and a tap only explains why.
- [ ] **Settings → Audio → Rename** a file used by a prayer or alarm (the on-screen keyboard opens): the new name
      shows in the pickers, and that azaan/alarm still plays.
- [ ] Home layout: the bold clock fills the left column up to the prayer list (landscape) or the full width
      (portrait); below it the dates, the next prayer countdown, then the calendar and weather boxes side by side.
      Nothing is cut off with a banner or while the azaan plays (the clock shrinks instead).
- [ ] Weather box (icon + temperature) next to the calendar box; tap it → forecast (now, next hours, the coming days); *Close*
      stays visible. Settings → Extras → Weather: search a place with the on-screen keyboard, *Done* shows results,
      pick one, *Save* → the home screen shows the new place within seconds. Unplug the network for over 30 min: the
      weather disappears (default); with *When offline → Show the forecast* it shows "Forecast" values instead.
- [ ] Calendar: tap the calendar box or the dates → week view with gold prayer bands; Month / Work week / Day;
      tap a day → its prayer times; *Go to date*. Hijri dates in the month cells, day headings and day panel match the
      home screen; change the Hijri adjustment in Settings → both move by the same days. Settings → Calendar → connect Google (see README); the next event
      appears on the home screen; create an event by tapping a slot (on-screen keyboard: *Save* stays visible), edit
      and delete it, and check it in Google Calendar on the phone.
- [ ] Custom Fajr *Fixed time*: a time outside today's Fajr–Sunrise range turns red in Settings and shows the red
      banner after saving.
- [ ] The prayer list fills the right column from top to bottom; the times are large and nothing is cut off
      (also on Fridays and with extra rows such as Imsak or Duha).

## 4. Clock and time zone

- [ ] **Settings → Date & time** shows "Clock synchronised with the internet".
- [ ] Unplug the network and reboot: the amber "Clock not synchronised" banner appears; *Set clock* works.
- [ ] Changing the time zone in the app changes it on the system (`timedatectl` shows the new zone).

## 5. Night mode

- [ ] Enable night mode with a fixed period that includes the current time: the screen dims.
  - Official Pi display: the backlight itself gets darker.
  - HDMI display: the picture gets darker (no backlight control).
- [ ] A tap brightens the screen for the configured seconds without pressing a button.
- [ ] An azaan or alarm during the night brightens the screen.

## 6. A real day

- [ ] All five azaans play at the times of your CSV; the countdown and "now" highlight are correct.
- [ ] A Friday with Jumu'ah enabled shows and plays Jumu'ah.
- [ ] Hijri date matches your local calendar (adjust *Settings → Hijri date → Adjustment* if needed).
- [ ] After pulling the power during the day, the next azaan still plays on time once the Pi is back.
