"""A pretend TV, so every screen can be tried (and tested) without touching a real one.

Start the app with TVKIT_DEMO=1. The pretend TV walks through Developer Mode the way a
real one does: off, then the wrong address, then waiting for a restart, then ready.
TVKIT_DEMO=frame (the default) pretends to be a Frame; TVKIT_DEMO=plain a regular TV;
TVKIT_DEMO=old a TV whose Home button cannot be changed.
"""
from __future__ import annotations

import os
import time

from . import brand, layout as layouts, store
from .problems import Problem

KIND = os.environ.get("TVKIT_DEMO", "frame")
HOST = "192.168.1.23"
MY_IP = "192.168.1.40"
TV_ID = "DEMOTV0000001"
_dev_checks = {"n": 0}
_state = {"home": "com.samsung.tv.csfs", "installed": None, "fail_install_once": KIND == "flaky",
          "autostart": 0, "removed": set()}

APPS = [
    {"appid": "9Ur5IzDKqV.TizenYouTube", "name": "YouTube", "uses": 500},
    {"appid": "org.tizen.netflix-app", "name": "Netflix", "uses": 300},
    {"appid": "org.tizen.primevideo", "name": "Prime Video", "uses": 200},
    {"appid": "MCmYXNxgcu.DisneyPlus", "name": "Disney+", "uses": 150},
    {"appid": "com.samsung.tv.aria-video", "name": "Apple TV", "uses": 60},
    {"appid": "rJeHak5zRg.Spotify", "name": "Spotify - Music and Podcasts", "uses": 40},
    {"appid": "3KA0pm7a7V.TubiTV", "name": "Tubi - Free Movies ＆ TV", "uses": 3},
    {"appid": "OGLLvqej7u.CrunchyrollWebApp", "name": "Crunchyroll", "uses": 20},
    {"appid": "d0m1lV1nt2.emanual", "name": "e-Manual", "uses": 0},
    {"appid": "sHoPpInG01.SamsungShop", "name": "Samsung Shop", "uses": 0},
    {"appid": "gAmEhUb001.GamingHub", "name": "Gaming Hub", "uses": 1},
    {"appid": "tVpLuS0001.TVPlus", "name": "Samsung TV Plus", "uses": 2},
]
STUBBORN = {"tVpLuS0001.TVPlus"}   # the pretend TV refuses to remove this one, as real ones do


def _apps():
    return [a for a in APPS if a["appid"] not in _state["removed"]]


def _summary() -> dict:
    frame = KIND != "plain" and KIND != "old"
    return {"host": HOST, "name": "Living Room TV", "model": "QN55LS03BAFXZA" if frame else "UN55CU7000FXZA",
            "year": 2020 if KIND == "old" else 2022, "frame": frame, "width": 3840, "height": 2160,
            "rest_id": "uuid:demo", "dev_mode": _dev_checks["n"] > 2, "dev_ip": MY_IP if _dev_checks["n"] > 4 else "192.168.1.4",
            "tizen": True, "home_outlook": "unlikely" if KIND == "old" else "likely"}


def my_ip(toward=None):
    return MY_IP


def valid_ip(text):
    from . import engine
    return engine.valid_ip(text)


def discover(seconds=3.0):
    time.sleep(1.2)
    return [_summary()]


def look(host):
    if host != HOST:
        raise Problem("tv_unreachable", host=host)
    return _summary()


def dev_status(host):
    look(host)
    _dev_checks["n"] += 1
    n = _dev_checks["n"]
    tv = _summary()
    out = {"my_ip": MY_IP, "tv_has": tv["dev_ip"], "tv": tv}
    if n <= 2:
        return dict(out, state="off")
    if n <= 4:
        return dict(out, state="wrong_ip")
    if n <= 6:
        return dict(out, state="needs_restart")
    return dict(out, state="ready")


def connect(host):
    tv = look(host)
    known = store.tv(TV_ID) or {}
    return store.save_tv(TV_ID, host=host, name=tv["name"], model=tv["model"], year=tv["year"], frame=tv["frame"],
                         width=tv["width"], height=tv["height"], rest_id=tv["rest_id"], mac_ip=MY_IP,
                         installed=known.get("installed"), home=known.get("home", "samsung"))


def find_again(tv_id):
    return store.tv(tv_id)


def has_certs(tv_id):
    return (store.cert_dir(tv_id) / "distributor.p12").is_file()


def sign_in(tv_id, cancelled=lambda: False, open_url=None):
    for _ in range(12):
        if cancelled():
            raise Problem("signin_cancelled")
        time.sleep(0.25)
    directory = store.cert_dir(tv_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "distributor.p12").write_bytes(b"demo")


def tv_apps(tv_id):
    time.sleep(0.4)
    return layouts.pickable_apps(_apps())


def install(tv_id, layout, say=lambda text: None):
    tv = store.tv(tv_id)
    layout = layouts.clean(layout, tv)
    for text in ("Preparing your home screen", "Signing it for this TV", "Connecting to the TV",
                 "Sending it to the TV", "Checking the TV installed it"):
        say(text)
        time.sleep(0.5)
        if text.startswith("Sending") and _state["fail_install_once"]:
            _state["fail_install_once"] = False
            raise Problem("connection_lost", detail="demo")
    build = int(tv.get("build", 0)) + 1
    _state["installed"] = True
    return store.save_tv(tv_id, installed=f"0.1.{build}", build=build, layout=layout, launcher=brand.VERSION)


def mark_installed(tv_id):
    return store.save_tv(tv_id, installed="installed")


def open_on_tv(tv_id):
    time.sleep(0.3)


def remove_old_copy(tv_id):
    store.save_tv(tv_id, installed=None)


def home_status(tv_id, quiet=False):
    if KIND == "old":
        if quiet:
            return None
        raise Problem("home_unsupported", model=store.tv(tv_id)["model"])
    ours = _state["home"] == brand.TV_APP_ID
    return {"home": _state["home"], "main": _state["home"], "ours": ours, "start_screen": _state["autostart"],
            "backup": None}


def home_remap_check(tv_id):
    return {"works": KIND != "old"}


def home_apply(tv_id, say=lambda text: None):
    if not store.tv(tv_id).get("installed"):
        raise Problem("home_not_installed")
    for text in ("Checking the home screen is installed", "Reading the current Home button setting"):
        say(text)
        time.sleep(0.5)
    if KIND == "old":
        raise Problem("home_unsupported", model=store.tv(tv_id)["model"])
    say("Saved the original setting on this Mac")
    say("Changing the Home button")
    time.sleep(0.5)
    _state["home"] = brand.TV_APP_ID
    say("Making the TV start on your home screen")
    time.sleep(0.4)
    start = KIND != "plain"            # the pretend regular TV makes you do this one by hand
    _state["autostart"] = 1 if start else 0
    store.save_tv(tv_id, home="ours", start_screen_done=start)
    return {"changed": True, "start_screen": "on" if start else "manual"}


def home_restore(tv_id, say=lambda text: None, use_default=False):
    say("Putting the Home button back")
    time.sleep(0.5)
    _state["home"] = "com.samsung.tv.csfs"
    _state["autostart"] = 0
    store.save_tv(tv_id, home="samsung", start_screen_done=False)
    return {"changed": True}


def uninstall(tv_id, say=lambda text: None):
    say("Checking the Home button")
    if _state["home"] == brand.TV_APP_ID:
        raise Problem("home_still_assigned")
    say("Removing the home screen from the TV")
    time.sleep(0.5)
    store.save_tv(tv_id, installed=None, home="samsung")


def tv_update(tv_id):
    tv = store.tv(tv_id)
    return {"installed": bool(tv.get("installed")), "on_tv": tv.get("launcher"), "latest": brand.VERSION,
            "available": bool(tv.get("installed")) and tv.get("launcher") != brand.VERSION}


def update_tv(tv_id, say=lambda text: None):
    return install(tv_id, store.tv(tv_id).get("layout") or {}, say)


def app_update(timeout=4):
    return {"available": False, "current": brand.VERSION}


def removable_apps(tv_id):
    time.sleep(0.4)
    on_home = {a.get("appId") for a in (store.tv(tv_id).get("layout") or {}).get("apps", [])}
    out = [{"appId": a["appid"], "label": a["name"],
            "suggested": any(w in a["name"].lower() for w in ("manual", "shop", "gaming", "tv plus")),
            "onHome": a["appid"] in on_home} for a in _apps() if not a["appid"].startswith(("org.tizen.", "com.samsung."))]
    return sorted(out, key=lambda a: (not a["suggested"], a["label"].lower()))


def remove_apps(tv_id, app_ids, say=lambda text: None):
    names = {a["appid"]: a["name"] for a in APPS}
    removed, refused = [], []
    for app_id in app_ids:
        say(f"Removing {names.get(app_id, app_id)}")
        time.sleep(0.4)
        if app_id in STUBBORN:
            refused.append({"appId": app_id, "label": names.get(app_id, app_id), "why": "tv_refused"})
        else:
            _state["removed"].add(app_id)
            removed.append({"appId": app_id, "label": names.get(app_id, app_id)})
    gone = {a["appId"] for a in removed}
    layout = store.tv(tv_id).get("layout")
    changed = bool(layout) and any(a.get("appId") in gone for a in layout.get("apps", []))
    if changed:
        store.save_tv(tv_id, layout=dict(layout, apps=[a for a in layout["apps"] if a.get("appId") not in gone]))
    return {"removed": removed, "refused": refused, "layout_changed": changed}


def write_report(folder=None):
    from . import engine
    return engine.write_report(folder)
