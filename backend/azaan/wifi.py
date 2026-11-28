"""Wi-Fi through NetworkManager (``nmcli``), for Settings → Wi-Fi and the setup guide.

Raspberry Pi OS (Bookworm and newer) manages networks with NetworkManager. deploy/install.sh adds a polkit rule so
the app's background service may scan, connect and forget networks, and a sudoers line for
``raspi-config nonint do_wifi_country`` (on a fresh Pi, Wi-Fi stays switched off until a country is chosen).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
ISO3166 = Path("/usr/share/zoneinfo/iso3166.tab")


class WifiError(RuntimeError):
    pass


def run_command(args: list[str], timeout: float = 30) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "LC_ALL": "C"})
        return p.returncode, (p.stdout if p.returncode == 0 else (p.stderr or p.stdout)).strip()
    except FileNotFoundError:
        return 127, f"{args[0]} not found"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def split_terse(line: str) -> list[str]:
    """One line of ``nmcli -t`` output: fields separated by ":", with "\\:" and "\\\\" escaped."""
    fields, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if c == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    fields.append("".join(cur))
    return fields


def friendly(message: str) -> str:
    """nmcli's error text in words a non-technical user understands."""
    m = message.lower()
    if "secrets were required" in m or "802-1x" in m or "psk" in m and "invalid" in m:
        return "The password is not right – please check it and try again."
    if "no network with ssid" in m:
        return "This network was not found – move closer to the router or check the name."
    if "not authorized" in m or "insufficient privileges" in m:
        return ("The app may not change Wi-Fi yet – run the installer again (it adds the permission), "
                "or use the Wi-Fi icon of the Raspberry Pi desktop.")
    if "timeout" in m or "timed out" in m:
        return "The router did not answer in time – please try again."
    if "nmcli not found" in m:
        return "Wi-Fi can only be managed on Raspberry Pi OS (NetworkManager is missing)."
    return message.splitlines()[-1] if message else "Connecting did not work."


def countries() -> list[dict]:
    try:
        rows = [line.split("\t") for line in ISO3166.read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")]
        return sorted(({"code": r[0], "name": r[1]} for r in rows if len(r) >= 2 and COUNTRY_RE.match(r[0])),
                      key=lambda c: c["name"])
    except OSError:
        return []


class WiFi:
    def __init__(self, run: Callable[..., tuple[int, str]] = run_command, rfkill: Path = Path("/sys/class/rfkill")):
        self.run = run
        self.rfkill = rfkill

    # ------------------------------------------------------------------ state

    def device(self) -> dict | None:
        code, out = self.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"])
        if code != 0:
            return None
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) >= 4 and f[1] == "wifi":
                return {"name": f[0], "state": f[2], "connection": f[3] or None}
        return None

    def blocked(self) -> bool:
        """Wi-Fi switched off by the system (rfkill), e.g. because no Wi-Fi country is set yet."""
        try:
            for d in self.rfkill.iterdir():
                if (d / "type").read_text().strip() == "wlan" and (d / "soft").read_text().strip() == "1":
                    return True
        except OSError:
            pass
        return False

    def country(self) -> str | None:
        if not shutil.which("raspi-config"):
            return None
        code, out = self.run(["raspi-config", "nonint", "get_wifi_country"])
        out = out.strip().upper()
        return out if code == 0 and COUNTRY_RE.match(out) else None

    def status(self) -> dict:
        dev = self.device()
        if dev is None:
            return {"available": False, "message": friendly("nmcli not found") if not shutil.which("nmcli")
                    else "No Wi-Fi adapter found."}
        connected = dev["state"] == "connected" and bool(dev["connection"])
        info = {"available": True, "device": dev["name"], "state": dev["state"], "connected": connected,
                "network": None, "signal": None, "address": None, "blocked": self.blocked(), "country": self.country(),
                "saved": self.saved()}
        if connected:
            for n in self.networks(rescan=False):
                if n["active"]:
                    info["network"], info["signal"] = n["ssid"], n["signal"]
            if info["network"] is None:
                info["network"] = dev["connection"]
            code, out = self.run(["nmcli", "-g", "IP4.ADDRESS", "device", "show", dev["name"]])
            if code == 0 and out:
                info["address"] = out.splitlines()[0].split("/")[0].strip() or None
        return info

    def saved(self) -> list[str]:
        code, out = self.run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"])
        if code != 0:
            return []
        return [f[0] for f in map(split_terse, out.splitlines()) if len(f) >= 2 and f[1] == "802-11-wireless"]

    def networks(self, rescan: bool = True) -> list[dict]:
        """Networks in range, strongest first (one entry per name; hidden networks left out)."""
        code, out = self.run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                              "--rescan", "yes" if rescan else "no"], timeout=40)
        if code != 0:
            raise WifiError(friendly(out))
        best: dict[str, dict] = {}
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) < 4 or not f[1]:
                continue
            security = f[3].strip()
            n = {"ssid": f[1], "signal": int(f[2]) if f[2].isdigit() else 0, "secure": security not in ("", "--"),
                 "security": security if security not in ("", "--") else "", "active": f[0].strip() == "*"}
            old = best.get(n["ssid"])
            if old is None or n["active"] or (not old["active"] and n["signal"] > old["signal"]):
                best[n["ssid"]] = n
        saved = set(self.saved())
        nets = sorted(best.values(), key=lambda n: (not n["active"], -n["signal"]))
        for n in nets:
            n["saved"] = n["ssid"] in saved
        return nets

    # ------------------------------------------------------------------ changes

    def connect(self, ssid: str, password: str = "", hidden: bool = False) -> dict:
        ssid = ssid.strip("\n")
        if not ssid or len(ssid.encode()) > 32:
            raise WifiError("A network name has 1 to 32 characters.")
        if password and not 8 <= len(password) <= 63:
            raise WifiError("Wi-Fi passwords have 8 to 63 characters.")
        dev = self.device()
        if dev is None:
            raise WifiError("No Wi-Fi adapter found.")
        args = ["nmcli", "--wait", "45", "device", "wifi", "connect", ssid]
        if password:
            args += ["password", password]
        if hidden:
            args += ["hidden", "yes"]
        args += ["ifname", dev["name"]]
        code, out = self.run(args, timeout=60)
        if code != 0:
            raise WifiError(friendly(out))
        return self.status()

    def forget(self, name: str) -> dict:
        if name not in self.saved():
            raise WifiError("This network is not saved.")
        code, out = self.run(["nmcli", "connection", "delete", "id", name])
        if code != 0:
            raise WifiError(friendly(out))
        return self.status()

    def set_country(self, code: str) -> dict:
        code = code.strip().upper()
        if not COUNTRY_RE.match(code) or code not in {c["code"] for c in countries()}:
            raise WifiError("Unknown country.")
        rc, out = self.run(["sudo", "-n", "raspi-config", "nonint", "do_wifi_country", code], timeout=30)
        if rc != 0:
            raise WifiError("The Wi-Fi country could not be set – run the installer again (it adds the permission)."
                            if "password" in out.lower() or "sudo" in out.lower() else friendly(out))
        return self.status()
