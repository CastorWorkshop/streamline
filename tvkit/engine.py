"""Everything the app does to a TV, as plain functions that either work or raise a Problem.

The low-level pieces (the developer connection, signing, Samsung sign-in, running the
Home helper) come from AeroTizen's MIT-licensed code in vendor/aerotizen. This module
decides the order of steps, checks each result, and turns failures into instructions.

Nothing here talks to a Frame's art service. That lives in the art tool, which is far
more careful about it than a setup wizard needs to be.
"""
from __future__ import annotations

import errno
import ipaddress
import json
import logging
import re
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import brand, layout as layouts, sites, store
from .problems import Problem
from .vendor.aerotizen import catalog, certs, sdk, signer
from .vendor.aerotizen.sdb import Sdb, SdbError

log = logging.getLogger("tvkit.engine")

HELPER_DIR = Path(__file__).parent / "helper"
LAUNCHER_DIR_CANDIDATES = (Path(__file__).parent / "launcher", Path(__file__).parent.parent / "launcher")
SAMSUNG_HOME = "com.samsung.tv.csfs"
AEROTIZEN_CERTS = Path.home() / ".config" / "aerotizen" / "certs"
SSDP = (b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\n'
        b"MX: 2\r\nST: upnp:rootdevice\r\n\r\n")

_host_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(host: str) -> threading.Lock:
    with _locks_guard:
        return _host_locks.setdefault(host, threading.Lock())


def launcher_dir() -> Path:
    for path in LAUNCHER_DIR_CANDIDATES:
        if (path / "config.xml").is_file():
            return path
    raise Problem("unexpected", detail="The home screen files are missing from this copy of the app. Download it again.")


# ---------------------------------------------------------------- network
def my_ip(toward: str | None = None) -> str | None:
    """This Mac's address on the network that reaches `toward` (or the internet)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((toward or "192.0.2.1", 9))
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") or ip == "0.0.0.0" else ip
    except OSError:
        return None


def valid_ip(text: str) -> str:
    value = (text or "").strip()
    try:
        addr = ipaddress.IPv4Address(value)
    except ValueError:
        raise Problem("bad_ip", value=value or "(nothing)") from None
    if addr.is_loopback or addr.is_multicast or addr.is_unspecified:
        raise Problem("bad_ip", value=value)
    return str(addr)


def _blocked_by_macos(error: BaseException) -> bool:
    """macOS answers "no route to host" when the app lacks Local Network permission."""
    reason = getattr(error, "reason", error)
    return isinstance(reason, OSError) and reason.errno in (errno.EHOSTUNREACH, errno.EPERM)


def _rest(host: str, timeout: float = 4) -> dict:
    try:
        with urllib.request.urlopen(f"http://{host}:8001/api/v2/", timeout=timeout) as r:
            data = json.load(r)
    except (OSError, ValueError) as e:
        if _blocked_by_macos(e) and _same_subnet(host):
            raise Problem("local_network_blocked", host=host) from e
        raise Problem("tv_unreachable", host=host) from e
    device = data.get("device") if isinstance(data, dict) else None
    if not isinstance(device, dict) or "samsung" not in str(device.get("type", "")).lower():
        raise Problem("not_samsung", host=host)
    return data


def _same_subnet(host: str) -> bool:
    mine = my_ip(host)
    return bool(mine) and mine.rsplit(".", 1)[0] == host.rsplit(".", 1)[0]


def summarize(host: str, data: dict) -> dict:
    d = data["device"]
    year = None
    m = re.match(r"(\d\d)_", str(d.get("model", "")))
    if m:
        year = 2000 + int(m.group(1))
    width, height = 1920, 1080
    m = re.match(r"(\d+)x(\d+)", str(d.get("resolution", "")))
    if m:
        width, height = int(m.group(1)), int(m.group(2))
    return {
        "host": host,
        "name": str(d.get("name", "Samsung TV")).replace("&quot;", '"'),
        "model": d.get("modelName") or "Samsung TV",
        "year": year,
        "frame": str(d.get("FrameTVSupport", "")).lower() == "true",
        "width": width,
        "height": height,
        "rest_id": data.get("id") or d.get("id") or "",
        "dev_mode": str(d.get("developerMode", "0")) == "1",
        "dev_ip": d.get("developerIP") or "",
        "tizen": str(d.get("OS", "")).lower() == "tizen",
        "home_outlook": home_outlook(year),
    }


def home_outlook(year: int | None) -> str:
    """How likely the Home button change is to work, from what owners of each model year report.

    "likely": 2022 to 2024 models. "unlikely": 2021 and older. "mixed": 2025 and newer, where
    Samsung's newest software sometimes refuses it. "unknown": the TV did not say its year.
    The real answer comes from trying: the change is checked, and undone if it does not hold.
    """
    if not year:
        return "unknown"
    if year <= 2021:
        return "unlikely"
    return "likely" if year <= 2024 else "mixed"


def look(host: str) -> dict:
    tv = summarize(host, _rest(host))
    if not tv["tizen"] or (tv["year"] and tv["year"] < 2019):
        raise Problem("tv_too_old", model=tv["model"])
    return tv


def discover(seconds: float = 3.0) -> list[dict]:
    """Samsung TVs on this network: ask (SSDP), then knock on every address (many routers drop SSDP)."""
    mine = my_ip()
    if not mine:
        raise Problem("no_network")
    hosts: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.settimeout(0.5)
            sock.sendto(SSDP, ("239.255.255.250", 1900))
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                try:
                    data, (ip, _port) = sock.recvfrom(4096)
                except (TimeoutError, socket.timeout):
                    continue
                if re.search(rb"samsung", data, re.I):
                    hosts.add(ip)
    except OSError as e:
        log.info("ssdp failed: %s", e)

    blocked = []

    def knock(ip: str):
        try:
            with socket.create_connection((ip, 8001), timeout=0.6):
                return ip
        except OSError as e:
            if e.errno in (errno.EHOSTUNREACH, errno.EPERM):
                blocked.append(ip)
            return None

    prefix = mine.rsplit(".", 1)[0]
    candidates = [f"{prefix}.{n}" for n in range(1, 255) if f"{prefix}.{n}" != mine]
    with ThreadPoolExecutor(max_workers=64) as pool:
        hosts.update(ip for ip in pool.map(knock, candidates) if ip)

    found = []
    for ip in sorted(hosts, key=lambda h: tuple(int(p) for p in h.split("."))):
        try:
            found.append(summarize(ip, _rest(ip, timeout=3)))
        except Problem:
            continue
    if not found and len(blocked) > 200:
        # Every single address refused instantly: that is macOS, not an empty network.
        raise Problem("local_network_blocked", host="your TV")
    return [tv for tv in found if tv["tizen"]]


# ---------------------------------------------------------------- developer connection
class Session:
    """One developer connection to one TV, with failures translated."""

    def __init__(self, host: str, timeout: float = 15):
        self.host, self.timeout = host, timeout
        self._sdb: Sdb | None = None
        self._lock = _lock_for(host)

    def __enter__(self) -> Sdb:
        if not self._lock.acquire(timeout=40):
            raise Problem("sdb_busy")
        try:
            self._sdb = Sdb(self.host, timeout=self.timeout)
            self._sdb.connect()
            return self._sdb
        except BaseException as e:
            self._close()
            if isinstance(e, (SdbError, OSError)):
                raise _connect_problem(self.host, e) from e
            raise

    def __exit__(self, exc_type, exc, tb):
        self._close()
        if exc is not None and isinstance(exc, (SdbError, OSError)) and not isinstance(exc, Problem):
            log.warning("sdb failure on %s: %s", self.host, exc)
            raise Problem("connection_lost", detail=str(exc)) from exc
        return False

    def _close(self):
        try:
            if self._sdb is not None:
                self._sdb.close()
        finally:
            self._sdb = None
            self._lock.release()


def _connect_problem(host: str, error: BaseException) -> Problem:
    text = str(error)
    mine = my_ip(host) or "(unknown)"
    if _blocked_by_macos(error.__cause__ or error) and "No route" in text:
        return Problem("local_network_blocked", host=host)
    if "handshake" in text:
        return Problem("sdb_refused", my_ip=mine)
    if "cannot reach" in text or isinstance(error, OSError):
        try:
            tv = summarize(host, _rest(host))
        except Problem as p:
            return p
        if not tv["dev_mode"]:
            return Problem("dev_off", my_ip=mine)
        if tv["dev_ip"] != mine:
            return Problem("dev_wrong_ip", tv_has=tv["dev_ip"] or "nothing", my_ip=mine)
        return Problem("dev_needs_restart")
    if "key authentication" in text:
        return Problem("unexpected", detail="This TV asks for a kind of developer login that the app does not support yet.")
    return Problem("connection_lost", detail=text)


def dev_status(host: str) -> dict:
    """Where the person is in the Developer Mode steps. Never raises for the expected states."""
    mine = my_ip(host)
    if not mine:
        raise Problem("no_network")
    tv = look(host)
    out = {"my_ip": mine, "tv_has": tv["dev_ip"], "tv": tv}
    if not tv["dev_mode"]:
        return dict(out, state="off")
    if tv["dev_ip"] != mine:
        return dict(out, state="wrong_ip")
    try:
        with Session(host, timeout=4):
            pass
    except Problem as p:
        if p.code in ("dev_needs_restart", "sdb_refused", "connection_lost"):
            return dict(out, state="needs_restart", why=p.code)
        raise
    return dict(out, state="ready")


def connect(host: str) -> dict:
    """First real connection: learn the TV's ID and remember the TV."""
    tv = look(host)
    with Session(host) as s:
        duid = s.duid()
    if not re.fullmatch(r"[A-Za-z0-9]{6,64}", duid or ""):
        raise Problem("connection_lost", detail=f"The TV gave an ID the app cannot use: {duid!r}")
    known = store.tv(duid) or {}
    record = store.save_tv(
        duid, host=host, name=tv["name"], model=tv["model"], year=tv["year"], frame=tv["frame"],
        width=tv["width"], height=tv["height"], rest_id=tv["rest_id"], mac_ip=my_ip(host),
        installed=known.get("installed"), home=known.get("home", "samsung"),
    )
    return record


def _tv(tv_id: str) -> dict:
    record = store.tv(tv_id)
    if not record:
        raise Problem("unexpected", detail="That TV is not set up on this Mac any more. Add it again from the first screen.")
    return record


def _session(tv_id: str) -> Session:
    record = _tv(tv_id)
    mine = my_ip(record["host"])
    if mine and record.get("mac_ip") and mine != record["mac_ip"]:
        try:
            tv = look(record["host"])
        except Problem:
            tv = None
        if tv and tv["dev_ip"] == mine:
            store.save_tv(tv_id, mac_ip=mine)
        elif tv:
            raise Problem("ip_changed", was=record["mac_ip"], my_ip=mine)
    return Session(record["host"])


def find_again(tv_id: str) -> dict:
    """The TV's address changed: look for the same TV elsewhere on the network."""
    record = _tv(tv_id)
    for tv in discover():
        if tv["rest_id"] and tv["rest_id"] == record.get("rest_id"):
            return store.save_tv(tv_id, host=tv["host"])
    raise Problem("tv_unreachable", host=record["host"])


# ---------------------------------------------------------------- signing certificates
def has_certs(tv_id: str) -> bool:
    directory = store.cert_dir(tv_id)
    if (directory / "distributor.p12").is_file():
        return True
    # Someone who already used AeroTizen on this Mac has a certificate for this TV. Reuse it:
    # an app can only be updated with the certificate it was first installed with.
    existing = AEROTIZEN_CERTS / tv_id
    if (existing / "distributor.p12").is_file() and (existing / "author.p12").is_file():
        shutil.copytree(existing, directory, dirs_exist_ok=True)
        directory.chmod(0o700)
        return True
    return False


def sign_in(tv_id: str, cancelled=lambda: False, open_url=webbrowser.open) -> None:
    """Samsung account sign-in in the browser, then a signing certificate for this one TV."""
    _tv(tv_id)
    if has_certs(tv_id):
        return
    target = store.cert_dir(tv_id)
    staging = Path(tempfile.mkdtemp(prefix="certs-", dir=store.sub("certs")))
    try:
        auth = certs.samsung_login(open_url=open_url, cancelled=cancelled)
        certs.create_profile(tv_id, str(staging), auth=auth, author_name=brand.SLUG)
        if target.exists():
            shutil.rmtree(target)
        staging.replace(target)
        target.chmod(0o700)
    except certs.CertError as e:
        code = {"port_busy": "signin_port_busy", "cancelled": "signin_cancelled"}.get(e.kind, e.kind)
        raise Problem(code, detail=e.detail) from e
    except (KeyError, ValueError) as e:
        raise Problem("samsung_refused", detail=f"an answer the app could not read ({type(e).__name__})") from e
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# ---------------------------------------------------------------- apps on the TV
def tv_apps(tv_id: str) -> list[dict]:
    with _session(tv_id) as s:
        text = s.applist()
    return layouts.pickable_apps(catalog.parse_applist(text), _launcher_package_id(_tv(tv_id)))


def _installed_version(applist_text: str, app_id: str = brand.TV_APP_ID) -> str | None:
    for app in catalog.parse_applist(applist_text):
        if app["appid"] == app_id:
            return app.get("version") or "installed"
    return None


def _launcher_app_id(tv: dict) -> str:
    """Which app id Streamline's launcher occupies on this TV.

    Normally Streamline's own id. On a TV whose Home button is already held by another
    launcher that we cannot re-point (the native Home helper is unavailable on that TV's
    software), we install our launcher into that same slot instead, so the Home button
    keeps working and now opens Streamline. The slot is a per-TV value, not a baked-in
    special case: it defaults to Streamline's own id for every normal TV.
    """
    return tv.get("launcher_app_id") or brand.TV_APP_ID


def _launcher_package_id(tv: dict) -> str:
    return tv.get("launcher_package_id") or brand.TV_PACKAGE_ID


def _next_version(tv: dict, build: int) -> str:
    """A version to install that is always higher than whatever is on this TV.

    Streamline's own versions are small (0.1.x). A TV that adopted another launcher's
    slot may already carry that launcher's higher number, so climb above it rather than
    hand the TV an apparent downgrade, which it can refuse.
    """
    base = f"{brand.VERSION.rsplit('.', 1)[0]}.{build}"
    current = tv.get("installed")
    if current and _version_tuple(current) >= _version_tuple(base):
        parts = list(_version_tuple(current)) or [0, 0, 0]
        while len(parts) < 3:
            parts.append(0)
        parts[-1] += 1
        return ".".join(str(p) for p in parts)
    return base


# ---------------------------------------------------------------- install the home screen
def build_package(tv: dict, layout: dict, version: str, out_dir: Path) -> Path:
    """Copy the launcher, bake this TV's layout into it, and return the folder to sign."""
    src = launcher_dir()
    work = out_dir / "app"
    shutil.copytree(src, work, ignore=shutil.ignore_patterns(".*", "author-signature.xml", "signature1.xml"))
    config = layouts.build_config(layout, tv, version)
    (work / "tiles.js").write_text(
        "/* Written by the installer for this TV. */\nwindow.FRAME_HOME_DEFAULTS = "
        + json.dumps(config, ensure_ascii=False, indent=1) + ";\n")
    xml_path = work / "config.xml"
    xml = xml_path.read_text()
    xml, n1 = re.subn(r'(<widget\b[^>]*\bid=")[^"]*(")', rf"\g<1>http://castorworkshop.com/{brand.SLUG}\g<2>", xml, count=1)
    xml, n2 = re.subn(r'(<widget\b[^>]*\bversion=")[^"]*(")', rf"\g<1>{version}\g<2>", xml, count=1)
    xml, n3 = re.subn(r"<name>[^<]*</name>", f"<name>{brand.NAME}</name>", xml, count=1)
    app_id, package = _launcher_app_id(tv), _launcher_package_id(tv)
    xml, n4 = re.subn(r'(<tizen:application\b[^>]*\bid=")[^"]*(")', rf"\g<1>{app_id}\g<2>", xml, count=1)
    xml, n5 = re.subn(r'(<tizen:application\b[^>]*\bpackage=")[^"]*(")', rf"\g<1>{package}\g<2>", xml, count=1)
    xml, n6 = re.subn(r'(<tizen:service\b[^>]*\bid=")[^"]*(")', rf"\g<1>{package}.Watcher\g<2>", xml, count=1)
    if not all((n1, n2, n3, n4, n5, n6)):
        raise Problem("unexpected", detail="The home screen's config.xml is not in the expected shape.")
    xml_path.write_text(xml)
    html = work / "index.html"
    html.write_text(re.sub(r"<title>[^<]*</title>", f"<title>{brand.NAME}</title>", html.read_text(), count=1))
    return work


def _install_reply_problem(reply: str, was_installed: bool, app_id: str = brand.TV_APP_ID) -> Problem | None:
    lines = [ln for ln in reply.splitlines()
             if not re.fullmatch(rf"\s*install\s+{re.escape(app_id)}\s*", ln)
             and not re.fullmatch(r"\s*package_path\s+\S+\s*", ln)]
    text = re.sub(r"app_id\[[A-Za-z0-9_.-]+\]", "", "\n".join(lines))
    if not re.search(r"\b(?:fail(?:ed|ure)?|error|denied|cannot)\b|\bcan\s+not\b", text, re.I):
        return None
    tail = " ".join(text.split())[-220:]
    if re.search(r"cert|signature|author|sign", text, re.I) and was_installed:
        return Problem("install_cert_mismatch")
    if re.search(r"space|storage|memory full", text, re.I):
        return Problem("install_no_space")
    return Problem("install_failed", detail=tail)


def _sign(tv_id: str, folder: Path, out: Path) -> bytes:
    try:
        signer.sign_wgt(str(folder), str(out), str(store.cert_dir(tv_id)))
    except (OSError, ValueError) as e:
        raise Problem("unexpected", detail=f"The saved certificate for this TV could not be read ({e}). "
                      "Remove this TV from the app and set it up again.") from e
    return out.read_bytes()


def _send(s: Sdb, tv_id: str, app_id: str, package: bytes, version: str, say=lambda text: None) -> None:
    """Install one signed app over an open connection, and check that the TV has it."""
    was_installed = _installed_version(s.applist(), app_id) is not None
    tool_path = s.capability().get("sdk_toolpath", "/home/owner/share/tmp/sdk_tools").rstrip("/")
    if not re.fullmatch(r"(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)+", tool_path):
        raise Problem("unexpected", detail="The TV reported a folder name the app does not trust.")
    say("Sending it to the TV")
    s.push((store.cert_dir(tv_id) / "device-profile.xml").read_bytes(), f"{tool_path}/device-profile.xml")
    reply = s.install(app_id, package, tool_path)
    log.info("install reply: %s", reply.strip()[-600:])
    say("Checking the TV installed it")
    problem = _install_reply_problem(reply, was_installed, app_id)
    if problem:
        raise problem
    now = _installed_version(s.applist(), app_id)
    confirmed = re.search(rf"app_id\[{re.escape(app_id)}\]\s+install completed\b", reply, re.I)
    if now is None or (now not in (version, "installed") and not confirmed):
        raise Problem("install_unconfirmed")


def _install_sites(tv_id: str, wanted: list[dict], build: int, tmp: Path, say=lambda text: None) -> None:
    """Put the chosen websites on the TV as apps. One that is already there as chosen is left alone."""
    if not wanted:
        return
    with _session(tv_id) as s:
        present = {a["appid"] for a in catalog.parse_applist(s.applist())}
    for site in wanted:
        app_id, mark = sites.app_id(site["url"]), f"{sites.TEMPLATE}:{site['name']}"
        icon = sites.refresh_icon(site["url"])
        if app_id in present and _tv(tv_id).get("sites", {}).get(app_id) == mark:
            continue
        say(f"Adding {site['name']}")
        version = f"1.0.{build}"
        package = _sign(tv_id, sites.build(site, version, icon, tmp), tmp / f"{sites.package_id(site['url'])}.wgt")
        try:
            with _session(tv_id) as s:
                _send(s, tv_id, app_id, package, version)
        except Problem as p:
            if p.code in ("install_unconfirmed", "install_cert_mismatch"):   # their advice is about the home screen
                raise Problem("install_failed", detail=f"{site['name']}: {p.code}") from p
            raise
        store.save_tv(tv_id, sites={**_tv(tv_id).get("sites", {}), app_id: mark})


def _remove_sites(tv_id: str, keep: set[str] = frozenset()) -> None:
    """Take our website apps off the TV, except those in `keep`. Best effort: a leftover harms nothing."""
    ours = [a for a in _tv(tv_id).get("sites", {}) if a not in keep]
    if not ours:
        return
    with _session(tv_id) as s:
        for app_id in ours:
            log.info("remove %s: %s", app_id, " ".join(s.uninstall(app_id).split())[-200:])
        left = {a["appid"] for a in catalog.parse_applist(s.applist())}
    store.save_tv(tv_id, sites={k: v for k, v in _tv(tv_id)["sites"].items() if k in keep or k in left})


def install(tv_id: str, layout: dict, say=lambda text: None) -> dict:
    """Build, sign, send and verify the home screen. Safe to repeat."""
    tv = _tv(tv_id)
    if not has_certs(tv_id):
        raise Problem("no_certs")
    layout = layouts.clean(layout, tv)
    build = int(tv.get("build", 0)) + 1
    version = _next_version(tv, build)
    with tempfile.TemporaryDirectory(prefix="tvkit-") as tmp:
        tmp_path = Path(tmp)
        _install_sites(tv_id, layout["sites"], build, tmp_path, say)     # first, so no tile is ever left without its app
        say("Preparing your home screen")
        folder = build_package(tv, layout, version, tmp_path)
        say("Signing it for this TV")
        package = _sign(tv_id, folder, tmp_path / "signed.wgt")
        say("Connecting to the TV")
        with _session(tv_id) as s:
            _send(s, tv_id, _launcher_app_id(tv), package, version, say)
    store.save_tv(tv_id, installed=version, build=build, layout=layout, launcher=brand.VERSION)
    try:
        _remove_sites(tv_id, keep={sites.app_id(s["url"]) for s in layout["sites"]})
    except Problem as p:
        log.info("old website apps not removed: %s", p)
    return _tv(tv_id)


def mark_installed(tv_id: str) -> dict:
    """The person looked at the TV and confirmed the app is there."""
    tv = _tv(tv_id)
    return store.save_tv(tv_id, installed=tv.get("installed") or "installed")


def open_on_tv(tv_id: str) -> None:
    with _session(tv_id) as s:
        s.launch(_launcher_app_id(_tv(tv_id)))


def remove_old_copy(tv_id: str) -> None:
    """For a certificate mismatch: take the old copy off so a fresh one can go on."""
    state = home_status(tv_id, quiet=True)
    if state and state["ours"]:
        raise Problem("home_still_assigned")
    with _session(tv_id) as s:
        s.uninstall(_launcher_app_id(_tv(tv_id)))
    store.save_tv(tv_id, installed=None)


# ---------------------------------------------------------------- the Home button
def _helper_files() -> dict[str, bytes]:
    files = {}
    for name in ("HomeSet.dll", "HomeSet.runtimeconfig.json"):
        path = HELPER_DIR / name
        if not path.is_file():
            raise Problem("unexpected", detail="The Home button helper is missing from this copy of the app. Download it again.")
        files[name] = path.read_bytes()
    return files


def _run_helper(tv_id: str, args: list[str]) -> dict:
    tv = _tv(tv_id)
    try:
        with _session(tv_id) as s:
            result = sdk.run(s, _helper_files(), "HomeSet.dll", args)
    except Problem as p:
        cause = str(p.__cause__ or "")
        if "dotnet is missing" in cause or "Native Home is unavailable" in cause:
            raise Problem("home_unsupported", model=tv["model"]) from p
        if "SDK query transport failed" in cause or "completion or staging cleanup" in cause:
            raise Problem("home_remap_blocked") from p
        raise
    out = result["stdout"]
    states = {m.group(1): {"main": m.group(2), "home": m.group(3),
                           "autostart": int(m.group(4)) if (m.group(4) or "").isdigit() else None}
              for m in re.finditer(
                  r"^HOMESET (before|after|now) main=(\S*) home_appid=(\S*)(?: autostart=(\S*))?\s*$", out, re.M)}
    error = re.search(r"^HOMESET error: (.*)$", out, re.M)
    if error or result["exit_code"] != 0 or "before" not in states:
        detail = error.group(1).strip() if error else " ".join(out.split())[-200:] or "no reply"
        if re.search(r"DllNotFound|libvconf|libcapi|EntryPointNotFound|Unable to load", out):
            raise Problem("home_unsupported", model=tv["model"])
        raise Problem("home_helper_failed", detail=detail)
    return states.get("after") or states["before"]


def home_status(tv_id: str, quiet: bool = False) -> dict | None:
    """What the Home button opens right now. With quiet=True, an unsupported TV gives None."""
    try:
        now = _run_helper(tv_id, ["status"])
    except Problem as p:
        if quiet and p.code in ("home_unsupported", "home_helper_failed", "home_remap_blocked"):
            return None
        raise
    ours_pkgs = {_launcher_package_id(_tv(tv_id)), brand.TV_PACKAGE_ID}
    ours = bool(ours_pkgs & {now["home"].split(".")[0], now["main"].split(".")[0]})
    store.save_tv(tv_id, home="ours" if ours else "samsung")
    return {"home": now["home"], "main": now["main"], "ours": ours, "start_screen": now["autostart"],
            "backup": store.read_json(store.backup_path(tv_id), None)}


def home_remap_check(tv_id: str) -> dict:
    """Read-only re-test: can Streamline run the Home helper on this TV right now?

    Uses the same developer transport the Home helper needs, but runs a trivial command
    and changes nothing. {"works": True} means a Home remap would go through; False means
    the TV currently blocks it (usually after a Samsung software update). Lets you re-test
    later without committing to any change.
    """
    with _session(tv_id) as s:
        try:
            sdk.run_shell(s, "echo streamline-remap-check")
            return {"works": True}
        except SdbError:
            return {"works": False}


def _set_start_screen(tv_id: str, on: bool) -> bool:
    """Turn "Start with Smart Hub Home" on or off. True if the TV now reports the value we asked for.

    With the Home button changed, this setting is what makes the TV open our home screen when
    it powers on. Some TVs do not let the app change it; then the app shows where it is in
    Settings instead, so a failure here is never an error.
    """
    want = 1 if on else 0
    try:
        after = _run_helper(tv_id, ["autostart", str(want)])
    except Problem as p:
        log.info("start screen setting not changed: %s", p)
        return False
    return after["autostart"] == want


def _looks_original(app_id: str) -> bool:
    return app_id.startswith(("com.samsung.", "org.tizen."))


def home_apply(tv_id: str, say=lambda text: None) -> dict:
    """Point the Home button at Streamline's own app, after saving what it opened before."""
    tv = _tv(tv_id)
    real_app = brand.TV_APP_ID
    slot_app = _launcher_app_id(tv)
    say("Checking the home screen is installed")
    with _session(tv_id) as s:
        if _installed_version(s.applist(), real_app) is None:
            raise Problem("home_not_installed")
    say("Reading the current Home button setting")
    now = _run_helper(tv_id, ["status"])
    if now["home"] == real_app and now["main"] == real_app:
        start = now["autostart"] == 1 or _set_start_screen(tv_id, True)
        store.save_tv(tv_id, home="ours", start_screen_done=bool(start))
        return {"changed": False, "start_screen": "on" if start else "manual"}
    # This TV adopted another launcher's slot because the Home button could not be re-pointed
    # when it was set up. If the helper works now, move Home onto Streamline's own app and drop
    # the slot override, so this TV becomes a normal install.
    if slot_app != real_app and now["home"] == slot_app and now["main"] == slot_app:
        say("Changing the Home button")
        after = _run_helper(tv_id, ["apply", real_app, slot_app, slot_app])
        if after["home"] != real_app or after["main"] != real_app:
            raise Problem("home_helper_failed", detail="the TV accepted the change but still reports the old setting")
        start = after["autostart"] == 1 or _set_start_screen(tv_id, True)
        store.save_tv(tv_id, home="ours", start_screen_done=bool(start),
                      launcher_app_id=None, launcher_package_id=None)
        return {"changed": True, "start_screen": "on" if start else "manual"}
    backup_file = store.backup_path(tv_id)
    backup = store.read_json(backup_file, None)
    if not backup:
        if not (_looks_original(now["home"]) and _looks_original(now["main"])):
            other = now["home"] if not _looks_original(now["home"]) else now["main"]
            raise Problem("home_changed_elsewhere", current=other)
        backup = {"home": now["home"], "main": now["main"], "autostart": now["autostart"], "model": tv["model"],
                  "saved": time.strftime("%Y-%m-%d %H:%M:%S")}
        store.write_json(backup_file, backup)
        say("Saved the original setting on this Mac")
    if (now["home"], now["main"]) != (backup["home"], backup["main"]):
        other = now["home"] if now["home"] != backup["home"] else now["main"]
        raise Problem("home_changed_elsewhere", current=other)
    say("Changing the Home button")
    after = _run_helper(tv_id, ["apply", real_app, backup["home"], backup["main"]])
    if after["home"] != real_app or after["main"] != real_app:
        raise Problem("home_helper_failed", detail="the TV accepted the change but still reports the old setting")
    say("Making the TV start on your home screen")
    start = after["autostart"] == 1 or _set_start_screen(tv_id, True)
    store.save_tv(tv_id, home="ours", start_screen_done=bool(start))
    return {"changed": True, "start_screen": "on" if start else "manual"}


def home_restore(tv_id: str, say=lambda text: None, use_default: bool = False) -> dict:
    """Put the Home button back the way it was."""
    backup = store.read_json(store.backup_path(tv_id), None)
    if not backup:
        if not use_default:
            raise Problem("home_no_backup")
        backup = {"home": SAMSUNG_HOME, "main": SAMSUNG_HOME}
    say("Putting the Home button back")
    after = _run_helper(tv_id, ["restore", backup["home"], backup["main"]])
    if (after["home"], after["main"]) != (backup["home"], backup["main"]):
        raise Problem("home_helper_failed", detail="the TV accepted the change but still reports the old setting")
    original = backup.get("autostart")
    if original in (0, 1) and after["autostart"] != original:
        _set_start_screen(tv_id, bool(original))
    store.save_tv(tv_id, home="samsung", start_screen_done=False)
    return {"changed": True}


# ---------------------------------------------------------------- remove everything
def uninstall(tv_id: str, say=lambda text: None) -> None:
    """Take the home screen off the TV. Refuses while the Home button still points at it."""
    say("Checking the Home button")
    state = home_status(tv_id, quiet=True)
    if state and state["ours"]:
        raise Problem("home_still_assigned")
    say("Removing the home screen from the TV")
    app_id = _launcher_app_id(_tv(tv_id))
    with _session(tv_id) as s:
        if _installed_version(s.applist(), app_id) is not None:
            reply = s.uninstall(app_id)
            if _installed_version(s.applist(), app_id) is not None:
                raise Problem("install_failed", detail=" ".join(reply.split())[-200:] or "no reply")
    _remove_sites(tv_id)
    store.save_tv(tv_id, installed=None, home="samsung")


# ---------------------------------------------------------------- updates
def tv_update(tv_id: str) -> dict:
    """Does this copy of the app carry a newer home screen than the one on the TV?"""
    tv = _tv(tv_id)
    on_tv = tv.get("launcher")
    return {"installed": bool(tv.get("installed")), "on_tv": on_tv, "latest": brand.VERSION,
            "available": bool(tv.get("installed")) and on_tv != brand.VERSION}


def update_tv(tv_id: str, say=lambda text: None) -> dict:
    """Send the newest home screen to the TV, keeping the layout the person chose."""
    tv = _tv(tv_id)
    return install(tv_id, tv.get("layout") or layouts.default_layout([], tv), say)


def _version_tuple(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", str(text))[:3])


def app_update(timeout: float = 4) -> dict:
    """Ask the website whether a newer copy of this app exists. Sends nothing about you or your TV.

    Any failure (offline, site down) simply means "no news": this must never get in the way.
    """
    try:
        with urllib.request.urlopen(f"{brand.SITE}/version.json", timeout=timeout) as response:
            data = json.loads(response.read(4096))
        latest = str(data["version"])
        if not re.fullmatch(r"\d+(?:\.\d+){1,2}", latest):
            raise ValueError(latest)
    except (OSError, ValueError, KeyError, TypeError):
        return {"available": False, "current": brand.VERSION}
    return {"available": _version_tuple(latest) > _version_tuple(brand.VERSION), "current": brand.VERSION,
            "latest": latest, "url": f"{brand.SITE}/#download"}


# ---------------------------------------------------------------- remove apps from the TV
def _on_home_screen(tv: dict) -> set[str]:
    return {a.get("appId") for a in (tv.get("layout") or {}).get("apps", [])}


def _never_remove(app: dict, launcher_pkg: str = brand.TV_PACKAGE_ID) -> bool:
    """Our own home screen (including an adopted launcher slot), anything the TV or AeroTizen's
    list marks as needed, and every app in Samsung's or Tizen's own namespace: those are parts
    of the TV, not things you downloaded."""
    return (app["pkgid"] in (launcher_pkg, brand.TV_PACKAGE_ID) or sites.is_site_app(app["appid"])
            or app["appid"] in catalog.PROTECTED_PKGS
            or app["appid"].startswith(("org.tizen.", "com.samsung.")) or catalog.classify(app) == "protected")


def removable_apps(tv_id: str) -> list[dict]:
    """Apps the TV says can be removed, with the ones nobody asked for listed first.

    Anything the TV marks as built in, anything Samsung's own services lean on, and our own
    home screen are left out entirely, so they cannot be picked by mistake.
    """
    tv = _tv(tv_id)
    with _session(tv_id) as s:
        parsed = catalog.parse_applist(s.applist())
    shown, seen = [], set()
    on_home = _on_home_screen(tv)
    launcher_pkg = _launcher_package_id(tv)
    for app in parsed:
        if app["pkgid"] in seen or _never_remove(app, launcher_pkg):
            continue
        kind = catalog.classify(app)
        seen.add(app["pkgid"])
        # Never nudge someone to remove an app they put on their own home screen.
        shown.append({"appId": app["appid"], "label": app["name"],
                      "suggested": kind == "bloat" and app["appid"] not in on_home,
                      "onHome": app["appid"] in on_home})
    shown.sort(key=lambda a: (not a["suggested"], a["label"].lower()))
    return shown


def remove_apps(tv_id: str, app_ids: list[str], say=lambda text: None) -> dict:
    """Remove the chosen apps one by one. Each either goes, or is reported with what to do on the TV.

    Samsung lets the developer connection remove most downloaded apps, and refuses some of the
    ones it preloads. A refusal is normal, not a fault, so it comes back as a list rather than
    stopping the rest.
    """
    wanted = [a for a in dict.fromkeys(app_ids) if isinstance(a, str) and re.fullmatch(r"[A-Za-z0-9._-]{3,128}", a)]
    removed, refused = [], []
    launcher_pkg = _launcher_package_id(_tv(tv_id))
    with _session(tv_id) as s:
        parsed = {a["appid"]: a for a in catalog.parse_applist(s.applist())}
        for app_id in wanted:
            app = parsed.get(app_id)
            if not app:
                removed.append({"appId": app_id, "label": app_id})   # already gone
                continue
            label = app["name"]
            if _never_remove(app, launcher_pkg):
                refused.append({"appId": app_id, "label": label, "why": "protected"})
                continue
            say(f"Removing {label}")
            reply = s.uninstall(app_id)
            log.info("remove %s: %s", app_id, " ".join(reply.split())[-200:])
            still = any(a["appid"] == app_id for a in catalog.parse_applist(s.applist()))
            (refused if still else removed).append(
                {"appId": app_id, "label": label, **({"why": "tv_refused"} if still else {})})
    gone = {a["appId"] for a in removed}
    tv = _tv(tv_id)
    layout = tv.get("layout")
    needs_save = bool(layout) and any(a.get("appId") in gone for a in layout.get("apps", []))
    if needs_save:
        layout = dict(layout, apps=[a for a in layout["apps"] if a.get("appId") not in gone])
        store.save_tv(tv_id, layout=layout)
    return {"removed": removed, "refused": refused, "layout_changed": needs_save}


# ---------------------------------------------------------------- problem report
def _redact(text: str) -> str:
    text = text.replace(str(Path.home()), "~")
    text = re.sub(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b", "[mac address]", text)
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[email]", text)
    text = re.sub(r"(?i)\b(access_token|token|code|password|passwd|secret|authorization)\b(\s*[=:]\s*|\W{1,3})\S+", r"\1\2[hidden]", text)
    for tv_id in store.tvs():
        if len(tv_id) > 8:
            text = text.replace(tv_id, tv_id[:4] + "…")
    return text


def write_report(folder: Path | None = None) -> Path:
    """Save a zip with what someone helping you would need, and nothing private.

    It holds the app's recent log and a summary of each TV (model, year, what is installed).
    It leaves out certificates, Samsung account details, pairing tokens and your pictures, and
    hides your Mac's user name, the TVs' long IDs, network card addresses and e-mail addresses.
    """
    import platform
    import zipfile

    folder = folder or Path.home() / "Downloads"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{brand.NAME} report {time.strftime('%Y-%m-%d %H%M%S')}.zip"
    lines = [f"{brand.NAME} {brand.VERSION}", f"macOS {platform.mac_ver()[0] or 'unknown'} ({platform.machine()})",
             f"Written {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
    for tv_id, tv in store.tvs().items():
        lines += [f"TV: {tv.get('model')} ({tv.get('year') or 'year unknown'})" + (", The Frame" if tv.get("frame") else ""),
                  f"  address: {tv.get('host')}",
                  f"  home screen on TV: {tv.get('installed') or 'not installed'} (from {tv.get('launcher') or 'n/a'})",
                  f"  Home button: {tv.get('home') or 'not changed'}",
                  f"  start screen step done: {bool(tv.get('start_screen_done'))}",
                  f"  signed in: {has_certs(tv_id)}",
                  f"  tiles: {', '.join(a.get('label', '?') for a in (tv.get('layout') or {}).get('apps', [])) or 'none'}",
                  f"  watcher: {bool((tv.get('layout') or {}).get('watcher'))}", ""]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("summary.txt", _redact("\n".join(lines)))
        for log_file in sorted((store.sub("logs")).glob("app.log*")):
            try:
                z.writestr(log_file.name + ".txt", _redact(log_file.read_text(errors="replace")[-400_000:]))
            except OSError:
                continue
        z.writestr("README.txt",
                   f"This report was made by {brand.NAME}. It is safe to share with someone helping you.\n"
                   "It contains no passwords, certificates or pictures.\n")
    return out
