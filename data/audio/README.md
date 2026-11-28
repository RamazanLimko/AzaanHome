# Azaan recordings

AzaanHome comes with an azaan for every prayer, recited by Abdülkadir Şehitoğlu (`defaults/audio/`, from
<https://pratikbilgievi.net/en-guzel-mp3-ezan-sesi-indir/>; see the main README). They are copied here once on the first start. Upload other recordings in
**Settings → Audio** – on the touch screen or from a phone or computer – and choose one per prayer in
**Settings → Prayers**.

On an installed device the files live in the data folder, `~/.local/share/azaanhome/data/audio/`, so updates never
touch them. Supported: `.mp3`, `.ogg`, `.wav`, `.flac`, `.m4a` and `.opus`.

The name a file is stored under is its id; the name shown in the app can be changed in **Settings → Audio →
Rename** without affecting any setting (stored in `config/audio_names.json`). Reminder chimes, alarm and timer
sounds go into `data/sounds/` the same way.

Files you put into this folder of a development checkout are not committed (see `.gitignore`).
