"""Keeps the local page (tv.local) running when the app's window is closed.

Opening the app once installs a small per-user launch agent. macOS then starts the same
app with `--background` at login and keeps it running: no window, no Dock icon, just the
local page. Nothing is installed system-wide and no password is asked for. Turning the
option off in the app removes the agent again.
"""
from __future__ import annotations

import logging
import os
import plistlib
import subprocess
import sys
from pathlib import Path

from . import brand, store

log = logging.getLogger("tvkit.background")
LABEL = brand.BUNDLE_ID + ".local"
SETTINGS = "background.json"
STATE = "background-state.json"


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def command() -> tuple[list[str], str | None]:
    """How to start this same copy of the app without a window."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--background"], None
    return [sys.executable, "-m", "tvkit", "--background"], str(Path(__file__).resolve().parent.parent)


def plist() -> dict:
    args, cwd = command()
    logs = Path.home() / "Library" / "Logs" / f"{brand.NAME}-background.log"
    out = {
        "Label": LABEL, "ProgramArguments": args, "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 30, "ProcessType": "Background",
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
        "StandardOutPath": str(logs), "StandardErrorPath": str(logs),
    }
    if cwd:
        out["WorkingDirectory"] = cwd
    if os.environ.get("TVKIT_HOME"):
        out["EnvironmentVariables"]["TVKIT_HOME"] = os.environ["TVKIT_HOME"]
    return out


def wanted() -> bool:
    return store.read_json(store.root() / SETTINGS, {}).get("enabled", True) is not False


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=20)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def loaded() -> bool:
    return _launchctl("print", f"{_domain()}/{LABEL}").returncode == 0


def state() -> dict:
    """What the background copy last said about itself; {} when it is not running."""
    found = store.read_json(store.root() / STATE, {})
    try:
        os.kill(int(found.get("pid", 0)) or -1, 0)
    except (OSError, ValueError):
        return {}
    return found


def ensure() -> bool:
    """Install and start the agent if the person wants it. Safe to call on every launch."""
    if not wanted():
        return False
    path, want = plist_path(), plist()
    current = None
    if path.exists():
        try:
            current = plistlib.loads(path.read_bytes())
        except Exception:  # noqa: BLE001
            current = None
    if current != want:
        if loaded():
            _launchctl("bootout", f"{_domain()}/{LABEL}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps(want))
    if not loaded():
        done = _launchctl("bootstrap", _domain(), str(path))
        if done.returncode != 0:
            log.warning("could not start the background page: %s", (done.stderr or done.stdout).strip())
            return False
    return True


def restart() -> None:
    """Make the background copy pick up a new TV or a changed sharing choice."""
    if loaded():
        _launchctl("kickstart", "-k", f"{_domain()}/{LABEL}")


def set_enabled(enabled: bool) -> bool:
    store.write_json(store.root() / SETTINGS, {"enabled": bool(enabled)})
    if enabled:
        return ensure()
    if loaded():
        _launchctl("bootout", f"{_domain()}/{LABEL}")
    plist_path().unlink(missing_ok=True)
    return False
