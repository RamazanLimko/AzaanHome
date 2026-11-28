# Third-party notices

AzaanHome is licensed under the GNU GPL v3 or later (see [`LICENSE`](LICENSE)). It includes or uses the following
third-party software, all under licences compatible with the GPL.

## Included in this repository

| Software | Version | Licence | Location |
|---|---|---|---|
| [FullCalendar](https://fullcalendar.io) | 6.1.15 | MIT | `frontend/static/vendor/fullcalendar/` (licence: `LICENSE.md` there) |
| [qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator) | 1.4.4 | MIT | `frontend/static/vendor/qrcode-generator/` (licence: `LICENSE.md` there) |

## Installed by the installer (not included)

Python packages from PyPI, installed into the program's virtual environment:

| Package | Licence |
|---|---|
| [FastAPI](https://fastapi.tiangolo.com) | MIT |
| [Starlette](https://www.starlette.io) | BSD-3-Clause |
| [Pydantic](https://docs.pydantic.dev) | MIT |
| [Uvicorn](https://www.uvicorn.org) | BSD-3-Clause |
| [websockets](https://websockets.readthedocs.io) | BSD-3-Clause |
| [hijridate](https://github.com/dralshehri/hijridate) (Umm al-Qura calendar) | MIT |

System packages from Raspberry Pi OS: `mpv` (audio playback), Chromium (kiosk), Python, and the Noto fonts.

## Data and services

- **Sample timetable** (`defaults/prayer_times_sample.csv`): calculated by AzaanHome's own
  `tools/make_sample_csv.py` (formulas as published by PrayTimes.org); no third-party data.
- **Weather and place search:** [Open-Meteo](https://open-meteo.com), used over the internet under its free terms
  for non-commercial use; data © Open-Meteo, CC BY 4.0.
- **Calendar:** Google Calendar API, with each user's own Google Cloud client.
- **Azaan recordings** (`defaults/audio/*.mp3`): recited by Abdülkadir Şehitoğlu, downloaded from
  <https://pratikbilgievi.net/en-guzel-mp3-ezan-sesi-indir/> (no licence stated there; all rights remain with their owners; not covered by the GPL). Removed on request
  of a rights holder.
- **Sounds:** the alarm, timer and reminder sounds in `defaults/sounds/` were
  composed and synthesised for AzaanHome by `tools/make_sounds.py` (no samples) and are dedicated to the public
  domain (CC0).
