"""Web server: serves the UI and pushes the live state to the kiosk and to browsers on the LAN.

- ``GET  /``             the single-page UI (frontend/)
- ``GET  /api/state``    current snapshot (same data as the WebSocket)
- ``WS   /ws``           one snapshot per second
- ``POST /api/audio/stop``  the Stop button (allowed for everybody on the LAN)
- ``/api/...``            settings API, see ``api.py`` (PIN needed from other devices)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import COOKIE, build_router
from .auth import LOCAL_HOSTS, Auth
from .service import AzaanService
from .timesync import SystemClock

log = logging.getLogger("azaan.server")

FRONTEND = Path(__file__).resolve().parent.parent.parent / "frontend"


class Hub:
    """Ticks the service once per second and fans the snapshot out to all WebSocket clients."""

    def __init__(self, service: AzaanService, clock: SystemClock | None = None,
                 now: Callable[[], datetime] | None = None):
        self.service = service
        self.clock = clock
        self.now = now or (lambda: datetime.now(service.tz))
        self.clients: set[WebSocket] = set()
        self.private: dict[WebSocket, bool] = {}  # may this client see calendar details (touch screen or PIN)?
        self.latest: dict | None = None

    def step(self) -> dict:
        now = self.now()
        self.service.tick(now)
        self.latest = self.service.snapshot(now)
        return self.latest

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        last_sync_check = 0.0
        while True:
            if self.clock is not None and loop.time() - last_sync_check > 60:
                last_sync_check = loop.time()
                status = await asyncio.to_thread(self.clock.status)
                self.service.clock_synced = status.ntp_synchronized
            self._maybe_refresh_weather(loop)
            self._maybe_sync_calendar(loop)
            self._maybe_update(loop)
            try:
                state = self.step()
                await self.broadcast(state)
            except Exception:  # never let the loop die
                log.exception("tick failed")
            # wake up just after the next full second
            await asyncio.sleep(1.0 - (datetime.now().microsecond / 1e6) + 0.01)

    def _maybe_sync_calendar(self, loop: asyncio.AbstractEventLoop) -> None:
        g, now = self.service.gcal, self.now()
        try:
            if g.due(now):
                g.busy = True
                loop.run_in_executor(None, g.sync, list(self.service.settings.calendar.hidden), now)
        except Exception:
            log.exception("calendar sync not started")

    def _maybe_update(self, loop: asyncio.AbstractEventLoop) -> None:
        """Daily check for a new release; with automatic updates, install it at a quiet moment at night."""
        up, now = self.service.updater, self.now()
        try:
            if up.due(now):
                up.state["last_attempt"] = now.isoformat(timespec="seconds")  # no second check while this runs
                loop.run_in_executor(None, up.check, now)
            elif self.service.auto_update_due(now):
                self.service.start_update()
        except Exception:
            log.exception("update check not started")

    def _maybe_refresh_weather(self, loop: asyncio.AbstractEventLoop) -> None:
        """Start a background fetch when one is due; the clock keeps ticking while it runs."""
        weather, cfg, now = self.service.weather, self.service.settings.weather, self.now()
        try:
            if weather.due(cfg, now):
                weather.busy = True  # set before the thread starts, so the next tick does not start another
                loop.run_in_executor(None, weather.refresh, cfg, now)
        except Exception:
            log.exception("weather refresh not started")

    async def broadcast(self, state: dict) -> None:
        dead = []
        public = None
        for ws in list(self.clients):
            try:
                if self.private.get(ws, False):
                    await ws.send_json(state)
                else:
                    public = public or redact(state)
                    await ws.send_json(public)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)
            self.private.pop(ws, None)


def redact(state: dict) -> dict:
    """The state for devices without the PIN: the next calendar event only as "Busy"."""
    cal = state.get("calendar")
    if not cal or not cal.get("next"):
        return state
    return {**state, "calendar": {**cal, "next": {**cal["next"], "title": "Busy", "location": ""}}}


def create_app(service: AzaanService, clock: SystemClock | None = None, *, run_loop: bool = True,
               now: Callable[[], datetime] | None = None) -> FastAPI:
    hub = Hub(service, clock, now)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(hub.run()) if run_loop else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            service.audio.stop_all()

    app = FastAPI(title="AzaanHome", lifespan=lifespan)
    app.state.hub = hub
    app.state.auth = Auth(service.paths.config / "auth.json")
    app.include_router(build_router(service, app.state.auth, clock, hub.step, hub.now))

    def private(conn) -> bool:  # Request or WebSocket
        host = conn.client.host if conn.client else None
        return host in LOCAL_HOSTS or app.state.auth.valid(conn.cookies.get(COOKIE))

    @app.get("/api/state")
    def state(request: Request) -> dict:
        s = hub.latest if hub.latest is not None else hub.step()
        return s if private(request) else redact(s)

    @app.post("/api/audio/stop")
    def stop_audio() -> dict:
        service.stop_audio()
        return hub.step()

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        hub.private[websocket] = private(websocket)
        hub.clients.add(websocket)
        try:
            s = hub.latest if hub.latest is not None else hub.step()
            await websocket.send_json(s if hub.private[websocket] else redact(s))
            while True:
                await websocket.receive_text()  # keep-alive / ignore
        except WebSocketDisconnect:
            pass
        finally:
            hub.clients.discard(websocket)
            hub.private.pop(websocket, None)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=FRONTEND / "static"), name="static")

    @app.middleware("http")
    async def revalidate_static(request, call_next):
        # Scripts and styles keep the same URL across updates: make browsers check for a newer version
        # every time (unchanged files are still answered with a cheap 304 via the ETag).
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response
    return app
