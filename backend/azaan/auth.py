"""PIN protection for the settings when they are opened from another device on the network.

The touch screen (requests from the Pi itself) needs no PIN. Other devices log in with the PIN and get a
session cookie. The PIN is stored as a salted PBKDF2 hash in ``config/auth.json``. If no PIN exists yet,
the first visitor is asked to create one. Repeated wrong PINs lock that address for a while.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

PIN_MIN, PIN_MAX = 4, 12
ITERATIONS = 200_000
SESSION_SECONDS = 30 * 24 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 60
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class AuthError(ValueError):
    pass


def _hash(pin: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, ITERATIONS).hex()


def check_pin_format(pin: str) -> None:
    if not (pin.isdigit() and PIN_MIN <= len(pin) <= PIN_MAX):
        raise AuthError(f"The PIN must be {PIN_MIN}-{PIN_MAX} digits")


@dataclass
class Auth:
    path: Path
    clock: callable = time.monotonic
    sessions: dict[str, float] = field(default_factory=dict)  # token -> expiry
    failures: dict[str, tuple[int, float]] = field(default_factory=dict)  # host -> (count, locked_until)

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @property
    def pin_set(self) -> bool:
        return "pin_hash" in self._load()

    def set_pin(self, new_pin: str) -> None:
        check_pin_format(new_pin)
        salt = secrets.token_bytes(16)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"salt": salt.hex(), "pin_hash": _hash(new_pin, salt)}), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)
        self.sessions.clear()  # everybody logs in again with the new PIN

    def verify(self, pin: str) -> bool:
        data = self._load()
        if "pin_hash" not in data:
            return False
        return hmac.compare_digest(_hash(pin, bytes.fromhex(data["salt"])), data["pin_hash"])

    def login(self, pin: str, host: str) -> str:
        count, locked_until = self.failures.get(host, (0, 0.0))
        now = self.clock()
        if locked_until > now:
            raise AuthError(f"Too many wrong PINs. Try again in {int(locked_until - now) + 1} s")
        if not self.verify(pin):
            count += 1
            self.failures[host] = (0, now + LOCK_SECONDS) if count >= MAX_FAILURES else (count, 0.0)
            raise AuthError("Wrong PIN")
        self.failures.pop(host, None)
        return self.new_session()

    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        self.sessions[token] = self.clock() + SESSION_SECONDS
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        expiry = self.sessions.get(token)
        if expiry is None or expiry < self.clock():
            self.sessions.pop(token, None)
            return False
        return True

    def logout(self, token: str | None) -> None:
        if token:
            self.sessions.pop(token, None)
