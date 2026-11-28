"""AzaanHome runner.

    python3 -m azaan                        web server + screen UI on port 8080 (default)
    python3 -m azaan --headless             azaan only, no web server
    python3 -m azaan --status               print the current state once
    python3 -m azaan --list-devices         list audio outputs
    python3 -m azaan --test fajr            play the Fajr azaan once
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import time as _time
from datetime import datetime
from pathlib import Path

from .audio import AudioManager, MpvBackend
from .service import AzaanService, Paths, seed_media
from .timesync import SystemClock


def build(root: Path) -> tuple[AzaanService, SystemClock]:
    clock = SystemClock()
    status = clock.status()
    backend = MpvBackend()
    if not backend.available():
        logging.warning("mpv not found: install it with 'sudo apt install mpv'")
    seed_media(Paths(root))  # the program's default azaan recordings and sounds, once each
    service = AzaanService(Paths(root), AudioManager(backend), clock.system_timezone(),
                           clock_synced=status.ntp_synchronized)
    return service, clock


def run_headless(service: AzaanService, clock: SystemClock) -> None:
    running = True

    def _stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGHUP, lambda *_: service.reload())
    logging.info("azaan service started headless (time zone %s)", service.tz)
    last_sync_check = 0.0
    while running:
        if _time.monotonic() - last_sync_check > 60:
            service.clock_synced = clock.status().ntp_synchronized
            last_sync_check = _time.monotonic()
        service.tick(datetime.now(service.tz))
        _time.sleep(1 - (_time.time() % 1) + 0.01)
    service.audio.stop_all()


def run_server(service: AzaanService, clock: SystemClock, host: str, port: int) -> None:
    import uvicorn

    from .server import create_app

    signal.signal(signal.SIGHUP, lambda *_: service.reload())
    logging.info("azaan web server on http://%s:%d (time zone %s)", host, port, service.tz)
    app = create_app(service, clock)
    app.state.listen = (host, port)  # for "Connect from another device" in the settings
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main() -> int:
    ap = argparse.ArgumentParser(prog="azaan", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path(os.environ.get("AZAAN_HOME", ".")))
    ap.add_argument("--host", default=os.environ.get("AZAAN_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("AZAAN_PORT", "8080")))
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--test", metavar="PRAYER")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.list_devices:
        for d in MpvBackend().list_devices():
            print(f"{d.id}\t{d.description}")
        return 0

    service, clock = build(args.root.resolve())
    if args.status:
        print(json.dumps(service.snapshot(datetime.now(service.tz)), indent=2, ensure_ascii=False))
        return 0
    if args.test:
        service.test_azaan(args.test)
        while service.audio.playing:
            _time.sleep(0.5)
            service.audio.poll()
        return 0
    if args.headless:
        run_headless(service, clock)
    else:
        run_server(service, clock, args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
