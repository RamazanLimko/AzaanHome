"""Updates from GitHub releases: check, install next to the running version, switch, confirm, roll back."""

import hashlib
import io
import subprocess
import tarfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from azaan.updater import UpdateError, Updater, is_newer

TZ = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 11, 28, 3, 0, tzinfo=TZ)
REPO = Path(__file__).resolve().parent.parent
LAUNCHER = REPO / "deploy" / "launcher.sh"


def make_archive(path: Path, version: str, extra: dict | None = None) -> bytes:
    """A release archive like the release workflow builds: one top folder azaanhome-<version>/."""
    files = {"backend/azaan/__init__.py": f'__version__ = "{version}"\n', "deploy/launcher.sh": f"# launcher {version}\n",
             **(extra or {})}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name if name.startswith("../") else f"azaanhome-{version}/{name}")
            info.size, info.mode = len(data), 0o755 if name.endswith(".sh") else 0o644
            tar.addfile(info, io.BytesIO(data))
    path.write_bytes(buf.getvalue())
    return buf.getvalue()


class FakeGitHub:
    def __init__(self, tmp: Path, version="1.1.0", corrupt=False, archive_extra=None):
        self.files = {}
        archive = tmp / f"azaanhome-{version}.tar.gz"
        data = make_archive(archive, version, archive_extra)
        digest = hashlib.sha256(data + (b"x" if corrupt else b"")).hexdigest()
        self.files["https://dl/archive"] = data
        self.files["https://dl/sums"] = f"{digest}  azaanhome-{version}.tar.gz\n".encode()
        self.release = {"tag_name": f"v{version}", "name": f"AzaanHome {version}", "body": "- New things",
                        "published_at": "2026-11-27T10:00:00Z", "html_url": "https://github.com/x/y/releases/v",
                        "assets": [{"name": f"azaanhome-{version}.tar.gz", "browser_download_url": "https://dl/archive"},
                                   {"name": "SHA256SUMS", "browser_download_url": "https://dl/sums"}]}
        self.calls = []

    def json(self, url):
        self.calls.append(url)
        if isinstance(self.release, Exception):
            raise self.release
        return self.release

    def download(self, url, dest):
        dest.write_bytes(self.files[url])


class FakeRun:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, args, env=None, timeout=0):
        self.calls.append(args)
        return (1, "boom") if self.fail_on and any(self.fail_on in a for a in args) else (0, "")


@pytest.fixture
def layout(tmp_path):
    base = tmp_path / "app"
    old = base / "releases" / "1.0.0"
    (old / "deploy").mkdir(parents=True)
    (old / "deploy" / "launcher.sh").write_text("# launcher 1.0.0\n")
    (base / "current").symlink_to("releases/1.0.0")
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    (data / "config" / "settings.json").write_text('{"x": 1}')
    return base, old, data


def updater(program, data, gh, run=None, version="1.0.0"):
    return Updater(program, data / "config" / "update.json", version=version, repo="x/y",
                   http_json=gh.json, download=gh.download, run=run or FakeRun())


def test_versions():
    assert is_newer("1.1.0", "1.0.0") and is_newer("v2.0.0", "1.9.9") and is_newer("1.0.10", "1.0.9")
    assert not is_newer("1.0.0", "1.0.0") and not is_newer("0.9.0", "1.0.0") and not is_newer("1.1.0-beta", "1.0.0")


def test_check_finds_the_newer_release_and_checks_daily(tmp_path, layout):
    base, old, data = layout
    gh = FakeGitHub(tmp_path)
    up = updater(old, data, gh)
    assert up.kind == "release" and up.due(NOW)
    assert up.check(NOW)["version"] == "1.1.0" and up.available() == "1.1.0"
    assert gh.calls == ["https://api.github.com/repos/x/y/releases/latest"]
    assert not up.due(NOW + timedelta(hours=23)) and up.due(NOW + timedelta(hours=24))
    again = updater(old, data, gh)  # remembered across restarts
    assert again.available() == "1.1.0" and again.status()["latest"]["notes"] == "- New things"
    gh.release = UpdateError("GitHub is not reachable (no internet?)")
    assert again.check(NOW) is None and again.status()["check_error"].startswith("GitHub is not reachable")
    assert again.available() == "1.1.0"  # the last known release stays
    assert not again.due(NOW + timedelta(hours=1)) and again.due(NOW + timedelta(hours=2))


def test_release_without_archive_is_not_offered(tmp_path, layout):
    base, old, data = layout
    gh = FakeGitHub(tmp_path)
    gh.release["assets"] = gh.release["assets"][:1]
    up = updater(old, data, gh)
    assert up.check(NOW) is None and up.available() is None and "SHA256SUMS" in up.status()["check_error"]


def test_install_switches_to_the_new_release(tmp_path, layout):
    base, old, data = layout
    gh, run = FakeGitHub(tmp_path), FakeRun()
    up = updater(old, data, gh, run)
    up.check(NOW)
    assert up.install(data) == "1.1.0"
    new = base / "releases" / "1.1.0"
    assert (base / "current").resolve() == new.resolve() and old.is_dir()  # the old one stays for a rollback
    assert (base / "update-pending").read_text() == "from=1.0.0\nto=1.1.0\nattempts=0\n"
    steps = [" ".join(a) for a in run.calls]
    assert any("-m venv" in s for s in steps) and any("pip install" in s for s in steps)
    assert any("-m azaan --status --root " + str(data) in s for s in steps)
    assert steps[-1] == "systemctl --user --no-block restart azaan"
    backups = list((data / "config" / "backups").glob("before-update-1.0.0-to-1.1.0-*.zip"))
    assert len(backups) == 1 and "settings.json" in zipfile.ZipFile(backups[0]).namelist()
    assert not (base / "downloads").exists() and not up.busy and up.error is None
    # until the restart, the old version says it is installed and does not offer it again
    assert up.status()["installed"] == "1.1.0" and up.available() is None


@pytest.mark.parametrize("problem", ["checksum", "smoke", "pip", "unsafe"])
def test_failed_update_changes_nothing(tmp_path, layout, problem):
    base, old, data = layout
    gh = FakeGitHub(tmp_path, corrupt=problem == "checksum",
                    archive_extra={"../evil.txt": "x"} if problem == "unsafe" else None)
    run = FakeRun(fail_on={"smoke": "--status", "pip": "pip"}.get(problem))
    up = updater(old, data, gh, run)
    up.check(NOW)
    with pytest.raises(UpdateError) as exc:
        up.install(data)
    assert (base / "current").resolve() == old.resolve()
    assert not (base / "releases" / "1.1.0").exists() and not (base / "update-pending").exists()
    assert not list((base / "releases").glob(".*partial"))
    assert up.error == str(exc.value) and not up.busy
    assert not any(a[0] == "systemctl" for a in run.calls)


def test_git_checkout_is_never_updated(tmp_path):
    gh = FakeGitHub(tmp_path)
    up = Updater(REPO, tmp_path / "update.json", version="1.0.0", http_json=gh.json, download=gh.download, run=FakeRun())
    assert up.kind == "checkout" and up.check(NOW)["version"] == "1.1.0"
    with pytest.raises(UpdateError, match="git pull"):
        up.install(tmp_path)


def test_new_version_confirms_itself_and_prunes(tmp_path, layout):
    base, old, data = layout
    gh = FakeGitHub(tmp_path)
    up = updater(old, data, gh)
    up.check(NOW)
    up.install(data, restart=False)
    (base / "releases" / "0.9.0").mkdir()
    (base / "launcher.sh").write_text("# launcher 1.0.0\n")
    new = updater(base / "releases" / "1.1.0", data, gh, version="1.1.0")
    assert new.pending() == {"from": "1.0.0", "to": "1.1.0", "attempts": "0"}
    assert new.confirm() == "1.0.0"
    assert not (base / "update-pending").exists() and not (base / "releases" / "0.9.0").exists()
    assert (base / "releases" / "1.0.0").is_dir()  # previous version kept
    assert (base / "launcher.sh").read_text() == "# launcher 1.1.0\n"
    assert new.confirm() is None


def _fake_release(base, version):
    py = base / "releases" / version / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text(f"#!/bin/sh\necho {version}\n")
    py.chmod(0o755)
    (base / "releases" / version / "backend").mkdir(exist_ok=True)


def test_launcher_rolls_back_after_three_failed_starts(tmp_path, layout):
    base, old, data = layout
    for v in ("1.0.0", "1.1.0"):
        _fake_release(base, v)
    (base / "current").unlink()
    (base / "current").symlink_to("releases/1.1.0")
    (base / "update-pending").write_text("from=1.0.0\nto=1.1.0\nattempts=0\n")
    (base / "launcher.sh").write_bytes(LAUNCHER.read_bytes())
    (base / "launcher.sh").chmod(0o755)
    start = lambda: subprocess.run([str(base / "launcher.sh")], capture_output=True, text=True, timeout=30).stdout.strip()
    for n in (1, 2, 3):  # the new version keeps crashing: systemd starts it again
        assert start() == "1.1.0"
        assert f"attempts={n}" in (base / "update-pending").read_text()
    assert start() == "1.0.0"  # fourth start: back to the previous release
    assert (base / "current").resolve() == (base / "releases" / "1.0.0").resolve()
    assert not (base / "update-pending").exists()
    up = updater(old, data, FakeGitHub(tmp_path))
    assert up.rolled_back() == {"failed": "1.1.0", "running": "1.0.0"}
    up.dismiss_rollback()
    assert up.rolled_back() is None


def test_launcher_without_update_just_starts(tmp_path, layout):
    base, old, data = layout
    _fake_release(base, "1.0.0")
    (base / "launcher.sh").write_bytes(LAUNCHER.read_bytes())
    (base / "launcher.sh").chmod(0o755)
    out = subprocess.run([str(base / "launcher.sh")], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "1.0.0" and not (base / "update-rolled-back").exists()


# ---------------------------------------------------------------- in the app: when to update, confirmation, API

class _FakeUp:
    kind, busy, attempted = "release", False, None

    def __init__(self):
        self.started = 0
        self.confirmed = 0

    def available(self):
        return "1.1.0"

    def rolled_back(self):
        return None

    def pending(self):
        return None

    def confirm(self):
        self.confirmed += 1
        return "1.0.0"


@pytest.fixture
def svc(tmp_path):
    import shutil
    from azaan.audio import AudioManager
    from azaan.service import AzaanService, Paths
    from fakes import FakeBackend
    (tmp_path / "data" / "audio").mkdir(parents=True)
    shutil.copy(REPO / "defaults" / "prayer_times_sample.csv", tmp_path / "data" / "prayer_times.csv")
    (tmp_path / "data" / "audio" / "fajr.mp3").write_bytes(b"x")
    s = AzaanService(Paths(tmp_path), AudioManager(FakeBackend()), TZ)
    s.updater = _FakeUp()
    return s


def at(h, m):
    return datetime(2026, 11, 8, h, m, tzinfo=TZ)  # fajr 05:03 in the sample


def test_automatic_updates_only_at_night_and_when_quiet(svc):
    assert not svc.auto_update_due(at(3, 0))  # default: manual
    s = svc.settings
    s.updates.mode = "automatic"
    svc.apply_settings(s)
    assert svc.auto_update_due(at(3, 0))
    assert not svc.auto_update_due(at(4, 40))  # Fajr azaan at 05:03 is less than 40 minutes away
    assert not svc.auto_update_due(at(12, 0))  # daytime
    svc.alarm_clock.start_timer(600, at(2, 55), "Tea")
    assert not svc.auto_update_due(at(3, 0))  # a timer runs
    svc.alarm_clock.cancel_timer()
    svc.updater.attempted = "1.1.0"
    assert not svc.auto_update_due(at(3, 0))  # once per version (a failed one is not retried in a loop)


def test_new_version_is_kept_after_two_minutes(svc):
    svc._update_pending = True
    svc.tick(at(12, 0))
    svc.tick(at(12, 1))
    assert svc.updater.confirmed == 0
    svc.tick(at(12, 2))
    svc.tick(at(12, 3))
    assert svc.updater.confirmed == 1 and any("updated from AzaanHome 1.0.0" in m for _, m in svc.events)


def test_update_state_on_the_home_screen_and_rollback_banner(svc):
    snap = svc.snapshot(at(12, 0))
    assert snap["version"] and snap["update_available"] == "1.1.0"
    svc.updater.rolled_back = lambda: {"failed": "1.1.0", "running": "1.0.0"}
    banners = svc.snapshot(at(12, 0))["banners"]
    assert any(b["code"] == "update" and b["level"] == "error" and "1.1.0 did not start" in b["message"] for b in banners)


def test_update_api(svc):
    from fastapi.testclient import TestClient
    from azaan.server import create_app
    clock = {"now": at(12, 0)}
    app = create_app(svc, None, run_loop=False, now=lambda: clock["now"])
    started = []
    svc.start_update = lambda: started.append(True)
    svc.updater.status = lambda: {"version": "1.0.0", "available": "1.1.0", "kind": "release"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert c.get("/api/update").json() == {"version": "1.0.0", "available": "1.1.0", "kind": "release",
                                              "mode": "manual"}
        clock["now"] = at(5, 0)  # Fajr at 05:03
        r = c.post("/api/update/install")
        assert r.status_code == 409 and "within 5 minutes" in r.json()["detail"] and not started
        clock["now"] = at(12, 0)
        assert c.post("/api/update/install").status_code == 200 and started == [True]
        svc.updater.kind = "checkout"
        assert c.post("/api/update/install").status_code == 409
    with TestClient(app, client=("192.168.1.50", 5000)) as remote:
        assert remote.get("/api/update").status_code == 401
