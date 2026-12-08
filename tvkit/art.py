"""Frame art: runs the bundled art tool for the Frame TVs that are set up.

By default the art page is only reachable from this Mac. Turning on sharing also
serves it to phones and laptops on the home network at http://<local_host> (for
example http://tv.local), using a Bonjour name that lasts while the app is open.
The page has no password, so sharing is something the person switches on.
"""
from __future__ import annotations

import logging
import socket
import subprocess
import threading
from pathlib import Path

from . import brand, store
from .problems import Problem

log = logging.getLogger("tvkit.art")
PORT = 8042
STARTER_CANDIDATES = (Path(__file__).parent / "collections", Path(__file__).parent.parent / "collections")

_lock = threading.RLock()
_running: dict = {}
IN_BACKGROUND = False     # True in the windowless copy that macOS keeps running (see background.py)


def _hosted_elsewhere() -> bool:
    """Is the page served by the background copy of the app, not by this window?"""
    if IN_BACKGROUND:
        return False
    from . import background
    return background.wanted() and background.loaded()


def _ask_background(shared: bool) -> dict:
    """Hand a start (a new TV, or a sharing change) to the background copy and wait for it."""
    import time

    from . import background
    _save_settings(shared=shared)
    before = background.state().get("at")
    background.restart()
    for _ in range(60):
        time.sleep(0.5)
        now = background.state()
        if now and now.get("at") != before:
            if now.get("problem"):
                raise Problem(now["problem"])
            if now.get("running"):
                break
    return status()


def _settings() -> dict:
    found = store.read_json(store.root() / "art-settings.json", {})
    return found if isinstance(found, dict) else {}


def _save_settings(**changes) -> None:
    store.write_json(store.root() / "art-settings.json", dict(_settings(), **changes))


def frame_tvs() -> dict:
    return {tv_id: tv for tv_id, tv in store.tvs().items() if tv.get("frame")}


def _config(shared: bool) -> dict:
    from arttool.config import load_config

    tvs = {}
    for tv_id, tv in frame_tvs().items():
        tvs["tv-" + tv_id[:8].lower()] = {
            "name": tv.get("name") or tv.get("model") or "Frame TV", "host": tv["host"],
            "width": int(tv.get("width") or 3840), "height": int(tv.get("height") or 2160),
            "token_file": str(store.sub("tokens") / f"{tv_id}.txt"), "enabled": True,
            # Playing "My Photos" is the route proven on 2022 and 2023 Frames.
            "slideshow_source": "my_photos",
        }
    inbox = Path.home() / "Pictures" / f"{brand.NAME} Art"
    return load_config(path=None, overrides={
        "data_dir": str(store.sub("art")), "host": "0.0.0.0" if shared else "127.0.0.1", "port": PORT,
        "extra_ports": [80] if shared else [], "inbox_dir": str(inbox),
        # The starter collection, plus any folders of ready-made collections listed in
        # art-settings.json under "collections_dirs" (there is no screen for this yet).
        "collections_dirs": [str(p) for p in STARTER_CANDIDATES if p.is_dir()][:1]
        + [str(d) for d in _settings().get("collections_dirs") or [] if isinstance(d, str) and Path(d).is_dir()],
        "allow_tv_writes": True, "tvs": tvs,
    })


def _can_bind(host: str, port: int) -> bool:
    with socket.socket() as s:
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
            return True
        except OSError:
            return False


def status() -> dict:
    with _lock:
        from . import background, engine
        ip = engine.my_ip()
        here = dict(_running)
        hosted = _hosted_elsewhere()
        if hosted:
            there = background.state()
            here = {"shared": there.get("shared"), "port80": there.get("port80")} if there.get("running") else {}
        shared = bool(here.get("shared"))
        _port80 = bool(here.get("port80"))
        return {
            "background": hosted or (IN_BACKGROUND and bool(here)), "keep_running": background.wanted(),
            "running": bool(here), "shared": shared, "frames": len(frame_tvs()), "port": PORT,
            "local_url": f"http://127.0.0.1:{PORT}/",
            "share_url": (f"http://{brand.LOCAL_HOST}/" if _port80 else f"http://{ip}:{PORT}/") if shared and ip else None,
            "share_ip_url": f"http://{ip}:{PORT}/" if shared and ip else None,
            "inbox": str(Path.home() / "Pictures" / f"{brand.NAME} Art"),
        }


def start(shared: bool | None = None) -> dict:
    """Start (or restart) the art page. Called when a Frame is set up and when sharing changes."""
    with _lock:
        if shared is None:
            shared = bool(_settings().get("shared"))
        if not store.tvs():
            raise Problem("unexpected", detail="Set up a TV first.")
        if _hosted_elsewhere():
            return _ask_background(shared)
        stop()
        cfg = _config(shared)
        if not _can_bind(cfg["host"], PORT):
            raise Problem("art_port_busy")
        from waitress.server import create_server

        from arttool.app import create_app

        from . import local
        if frame_tvs():
            app = create_app(cfg, start_background=True)
            app.register_blueprint(local.blueprint())     # adds the Home screen page at /home
        else:
            app = local.bare_app()                        # no Frame: the site is just the Home screen page
        ports = [PORT] + ([80] if shared and _can_bind("0.0.0.0", 80) else [])
        server = create_server(app, listen=" ".join(f"{cfg['host']}:{p}" for p in ports), threads=8)
        thread = threading.Thread(target=server.run, daemon=True, name="art-server")
        thread.start()
        _running.update(server=server, app=app, shared=shared, port80=80 in ports)
        if shared:
            _advertise()
        _save_settings(shared=shared)
        log.info("art page on %s (shared=%s)", ports, shared)
        return status()


def _advertise() -> None:
    """Answer to <local_host> on the home network without renaming the Mac."""
    from . import engine
    ip = engine.my_ip()
    if not ip or not _running.get("port80"):
        return
    try:
        _running["bonjour"] = subprocess.Popen(
            ["/usr/bin/dns-sd", "-P", f"{brand.NAME} Art", "_http._tcp", "local", "80", brand.LOCAL_HOST, ip, "path=/"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        log.warning("could not advertise %s: %s", brand.LOCAL_HOST, e)


def stop() -> None:
    """Stop serving and close every TV connection cleanly (a dropped art connection can hang a Frame)."""
    with _lock:
        proc = _running.pop("bonjour", None)
        if proc and proc.poll() is None:
            proc.terminate()
        app = _running.pop("app", None)
        if app is not None:
            ext = app.extensions.get("arttool", {})
            for part in ("scheduler", "inbox"):
                try:
                    ext[part].stop()
                except Exception:  # noqa: BLE001
                    pass
        server = _running.pop("server", None)
        if server is not None:
            try:
                server.close()
            except Exception:  # noqa: BLE001
                pass
        _running.clear()
        try:
            from arttool.tv import close_all
            close_all()
        except Exception:  # noqa: BLE001
            pass
