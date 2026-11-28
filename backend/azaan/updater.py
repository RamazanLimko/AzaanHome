"""Updates from GitHub releases: check, download, verify, install next to the running version, switch, roll back.

Layout of an installed release (made by deploy/get.sh and deploy/install.sh):

    <base>/releases/<version>/      one folder per version: the program and its own .venv
    <base>/current -> releases/<v>  what the service runs, started by <base>/launcher.sh
    <base>/update-pending           written just before switching (from, to, attempts); the launcher counts the
                                    starts and switches back after 3 failed ones
    <base>/update-rolled-back       written by the launcher after switching back (shown as a banner)

The user's settings, audio and timetable live in the data folder, outside <base>/releases, so a switch never touches
them; a .zip backup of config/ is made before every update anyway. A git checkout is never updated by the app.

Steps of an update: download the release archive and SHA256SUMS → check the checksum → unpack into
releases/<new> → create its .venv and install the Python packages → start the new version once with --status
(must succeed) → back up config/ → write update-pending → switch "current" → restart the service. The new version
confirms itself after running for a while (update-pending is removed, old releases pruned).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import GITHUB_REPO, __version__

log = logging.getLogger(__name__)

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
CHECK_EVERY = timedelta(hours=24)
RETRY_AFTER = timedelta(hours=2)
HEALTHY_AFTER = timedelta(minutes=2)  # a new version that has run this long is kept
MAX_DOWNLOAD = 100 * 1024 * 1024
MAX_FAILED_STARTS = 3  # deploy/launcher.sh switches back after this many


class UpdateError(RuntimeError):
    pass


def parse_version(v: str) -> tuple[int, int, int] | None:
    v = str(v).strip().lstrip("v")
    return tuple(int(x) for x in v.split(".")) if VERSION_RE.match(v) else None  # type: ignore[return-value]


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and b is not None and a > b


# ---------------------------------------------------------------------- network and commands (replaceable in tests)

def fetch_json(url: str, timeout: float = 20) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"AzaanHome/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(2 * 1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"GitHub answered {exc.code}" + (" (no release yet?)" if exc.code == 404 else "")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError("GitHub is not reachable (no internet?)") from exc
    except ValueError as exc:
        raise UpdateError("unexpected answer from GitHub") from exc


def download_file(url: str, dest: Path, timeout: float = 60) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": f"AzaanHome/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
            total = 0
            while chunk := r.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_DOWNLOAD:
                    raise UpdateError("download is larger than expected")
                f.write(chunk)
    except urllib.error.URLError as exc:
        raise UpdateError(f"download failed: {exc}") from exc


def run_command(args: list[str], env: dict | None = None, timeout: float = 600) -> tuple[int, str]:
    try:
        p = subprocess.run(args, env={**os.environ, **(env or {})}, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr)[-4000:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


# ---------------------------------------------------------------------- helpers

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def expected_sum(sums_text: str, filename: str) -> str | None:
    for line in sums_text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == filename and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            return parts[0]
    return None


def extract_release(archive: Path, dest: Path) -> None:
    """Unpack a release archive (one top folder, stripped) into ``dest``; refuses anything unsafe."""
    dest.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if not parts or m.name.startswith("/") or ".." in parts:
                raise UpdateError(f"unsafe path in the archive: {m.name}")
            if len(parts) == 1:
                continue  # the top folder itself
            target = dest.joinpath(*parts[1:])
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(m)
                with open(target, "wb") as f:
                    shutil.copyfileobj(src, f)
                target.chmod(0o755 if m.mode & 0o111 else 0o644)
            else:
                raise UpdateError(f"unexpected entry in the archive: {m.name}")


def read_marker(path: Path) -> dict | None:
    try:
        data = dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    except OSError:
        return None
    return data if all(k in data for k in ("from", "to")) else None


# ---------------------------------------------------------------------- the updater

@dataclass
class Updater:
    program: Path  # this version's folder (with backend/, frontend/, deploy/)
    state_path: Path  # config/update.json: last check and the latest release
    version: str = __version__
    repo: str = GITHUB_REPO
    http_json: Callable[[str], dict] = fetch_json
    download: Callable[[str, Path], None] = download_file
    run: Callable[..., tuple[int, str]] = run_command
    state: dict = field(default_factory=dict)
    busy: bool = False
    progress: str = ""
    error: str | None = None  # of the last install attempt
    attempted: str | None = None  # version an automatic install was last tried for (once per start)

    def __post_init__(self) -> None:
        self.program = Path(self.program).resolve()
        self._lock = threading.Lock()
        try:
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.state = {}

    # ------------------------------------------------------------------ where am I

    @property
    def base(self) -> Path:
        return self.program.parent.parent

    @property
    def kind(self) -> str:
        """"release" (installed by the installer: can update itself) or "checkout" (git: update with git pull)."""
        ok = self.program.parent.name == "releases" and (self.base / "current").is_symlink()
        return "release" if ok else "checkout"

    @property
    def marker(self) -> Path:
        return self.base / "update-pending"

    @property
    def rollback_file(self) -> Path:
        return self.base / "update-rolled-back"

    # ------------------------------------------------------------------ checking

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError as exc:
            log.warning("update state not saved: %s", exc)

    def due(self, now: datetime) -> bool:
        last = self.state.get("last_attempt")
        if self.busy or not last:
            return not self.busy
        wait = RETRY_AFTER if self.state.get("check_error") else CHECK_EVERY
        return now - datetime.fromisoformat(last) >= wait

    def check(self, now: datetime) -> dict | None:
        """Ask GitHub for the latest release; returns it (also when it is not newer)."""
        self.state["last_attempt"] = now.isoformat(timespec="seconds")
        try:
            # AZAAN_RELEASES_API: another address answering like GitHub's "latest release" (to test updates)
            url = os.environ.get("AZAAN_RELEASES_API") or f"https://api.github.com/repos/{self.repo}/releases/latest"
            data = self.http_json(url)
            tag = str(data.get("tag_name", ""))
            ver = tag.lstrip("v")
            if not VERSION_RE.match(ver):
                raise UpdateError(f"unexpected release tag {tag!r}")
            assets = {a.get("name"): a.get("browser_download_url") for a in data.get("assets") or []}
            archive = f"azaanhome-{ver}.tar.gz"
            if not assets.get(archive) or not assets.get("SHA256SUMS"):
                raise UpdateError(f"release {tag} has no {archive} and SHA256SUMS")
            latest = {"version": ver, "tag": tag, "name": data.get("name") or tag,
                      "notes": str(data.get("body") or "")[:20000], "published": data.get("published_at"),
                      "url": data.get("html_url"), "archive": assets[archive], "sums": assets["SHA256SUMS"]}
            self.state.update(latest=latest, checked=now.isoformat(timespec="seconds"), check_error=None)
            return latest
        except UpdateError as exc:
            self.state["check_error"] = str(exc)
            log.info("update check: %s", exc)
            return None
        finally:
            self._save()

    def latest(self) -> dict | None:
        return self.state.get("latest")

    def available(self) -> str | None:
        """The newer version, if GitHub has one."""
        lt = self.latest()
        if not lt or not is_newer(lt["version"], self.version):
            return None
        m = self.pending()
        return None if m and m.get("to") == lt["version"] and m.get("from") == self.version else lt["version"]

    def status(self) -> dict:
        m = self.pending()
        installed = m["to"] if m and m.get("to") != self.version else None  # switched, waiting for the restart
        return {"version": self.version, "kind": self.kind, "installed": installed, "checked": self.state.get("checked"),
                "check_error": self.state.get("check_error"), "latest": self.latest(), "available": self.available(),
                "busy": self.busy, "progress": self.progress, "error": self.error,
                "rolled_back": self.rolled_back(), "repo": self.repo}

    # ------------------------------------------------------------------ installing

    def _step(self, text: str) -> None:
        self.progress = text
        log.info("update: %s", text)

    def install(self, data_root: Path, restart: bool = True) -> str:
        """Install the available version next to this one and switch to it (blocking). Returns the new version."""
        with self._lock:
            if self.busy:
                raise UpdateError("an update is already running")
            self.busy, self.error = True, None
        staging = None
        try:
            if self.kind != "release":
                raise UpdateError("this copy was installed from git – update it with git pull and deploy/install.sh")
            new = self.available()
            if not new:
                raise UpdateError("no newer version available")
            lt = self.latest()
            releases, dest = self.base / "releases", self.base / "releases" / new
            if dest.resolve() == self.program:
                raise UpdateError("that version is already running")
            downloads = self.base / "downloads"
            shutil.rmtree(downloads, ignore_errors=True)
            downloads.mkdir(parents=True)
            archive = downloads / f"azaanhome-{new}.tar.gz"

            self._step(f"Downloading AzaanHome {new}…")
            self.download(lt["archive"], archive)
            self.download(lt["sums"], downloads / "SHA256SUMS")
            want = expected_sum((downloads / "SHA256SUMS").read_text(errors="replace"), archive.name)
            if want is None or sha256(archive) != want:
                raise UpdateError("the download is damaged (checksum does not match) – nothing was changed")

            self._step("Unpacking…")
            staging = releases / f".{new}.partial"
            shutil.rmtree(staging, ignore_errors=True)
            extract_release(archive, staging)
            init = (staging / "backend" / "azaan" / "__init__.py").read_text(encoding="utf-8", errors="replace")
            if f'__version__ = "{new}"' not in init:
                raise UpdateError("the downloaded archive is not AzaanHome " + new)
            shutil.rmtree(dest, ignore_errors=True)
            staging.rename(dest)
            staging = dest  # removed again if a later step fails

            self._step("Installing the Python packages (this can take a few minutes)…")
            python = getattr(sys, "_base_executable", None) or shutil.which("python3") or "python3"
            for args, timeout in (([python, "-m", "venv", str(dest / ".venv")], 300),
                                  ([str(dest / ".venv" / "bin" / "python"), "-m", "pip", "install", "--quiet",
                                    "--disable-pip-version-check", "-e", str(dest)], 1800)):
                code, out = self.run(args, timeout=timeout)
                if code != 0:
                    raise UpdateError(f"installing the packages failed: {out.strip()[-300:]}")

            self._step("Testing the new version…")
            code, out = self.run([str(dest / ".venv" / "bin" / "python"), "-m", "azaan", "--status",
                                  "--root", str(data_root)], env={"PYTHONPATH": str(dest / "backend")}, timeout=300)
            if code != 0:
                raise UpdateError(f"the new version does not start: {out.strip()[-300:]}")

            self._step("Backing up the settings…")
            self.backup_config(data_root / "config", new)

            self._step("Switching to the new version…")
            self.marker.write_text(f"from={self.version}\nto={new}\nattempts=0\n")
            tmp = self.base / ".current.new"
            if tmp.is_symlink() or tmp.exists():
                tmp.unlink()
            os.symlink(f"releases/{new}", tmp)
            os.replace(tmp, self.base / "current")
            staging = None
            shutil.rmtree(downloads, ignore_errors=True)
            if self.rollback_file.exists():
                self.rollback_file.unlink()
            if restart:
                self._step(f"Restarting with AzaanHome {new}…")
                code, _ = self.run(["systemctl", "--user", "--no-block", "restart", "azaan"], timeout=30)
                if code != 0:
                    self._step(f"AzaanHome {new} is installed – restart the device to start it.")
            return new
        except Exception as exc:
            self.error = str(exc) if isinstance(exc, UpdateError) else f"unexpected error: {exc}"
            self.progress = ""
            log.warning("update failed: %s", self.error)
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
            raise UpdateError(self.error) from exc
        finally:
            self.busy = False

    def backup_config(self, config: Path, new: str) -> Path:
        out = config / "backups" / f"before-update-{self.version}-to-{new}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(config.glob("*.json")):
                z.write(f, f.name)
        return out

    # ------------------------------------------------------------------ after a switch

    def pending(self) -> dict | None:
        return read_marker(self.marker) if self.kind == "release" else None

    def confirm(self) -> str | None:
        """This (new) version has run long enough: keep it, remove older releases. Returns the old version."""
        m = self.pending()
        if not m or m.get("to") != self.version:
            return None
        self.marker.unlink(missing_ok=True)
        self.prune(keep={self.version, m["from"]})
        launcher = self.program / "deploy" / "launcher.sh"  # launcher fixes ship with the release
        if launcher.is_file():
            try:
                shutil.copy2(launcher, self.base / "launcher.sh")
            except OSError as exc:
                log.warning("launcher not updated: %s", exc)
        return m["from"]

    def prune(self, keep: set[str]) -> None:
        for d in (self.base / "releases").iterdir():
            if d.is_dir() and d.name not in keep and (VERSION_RE.match(d.name) or d.name.endswith(".partial")):
                shutil.rmtree(d, ignore_errors=True)

    def rolled_back(self) -> dict | None:
        m = read_marker(self.rollback_file) if self.kind == "release" else None
        return {"failed": m["to"], "running": m["from"]} if m else None

    def dismiss_rollback(self) -> None:
        self.rollback_file.unlink(missing_ok=True)
