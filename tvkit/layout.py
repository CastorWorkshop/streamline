"""Turn the person's choices (apps, inputs, weather) into the home screen's layout.

The TV app reads one object, window.FRAME_HOME_DEFAULTS, from tiles.js. The installer
writes that file for each TV, so the home screen needs nothing from the Mac afterwards.
"""
from __future__ import annotations

import hashlib
import re
import time

from . import brand, sites

MAX_APPS = 10
SCENES = {"fireplace": "Fireplace", "rain": "Rainy window", "snow": "Snowy window"}
# Each scene tile opens one long ambience video in the TV's YouTube app. These are other
# people's videos, chosen for being long and calm; swap an ID to change one.
SCENE_VIDEOS = {
    "fireplace": "L_LUpnjgPso",   # "Fireplace Ambience", Fireplace Atmosphere
    "rain": "mPZkdNFkNps",        # "Rain Sound On Window with Thunder Sounds", Relaxing Ambience ASMR
    "snow": "rJeM7ETd1bw",        # "4K 10 hours - Snowing Outside Window", Relaxation Windows 4K Nature
}
PER_ROW = 5

# Apps we have a logo and a tile colour for. Matched on the name the TV reports.
KNOWN = [
    (r"^netflix", {"key": "netflix", "label": "Netflix", "logo": "logos/netflix.svg", "color": "#141414"}),
    (r"^youtube$|^youtube\b(?! (tv|kids|music))", {"key": "youtube", "label": "YouTube", "logo": "logos/youtube.svg", "color": "#1f1f1f"}),
    (r"prime video", {"key": "prime", "label": "Prime Video", "logo": "logos/prime.svg", "color": "#0f1b2a"}),
    (r"^disney\+?", {"key": "disney", "label": "Disney+", "logo": "logos/disney-white.svg", "color": "#0b1a3a"}),
    (r"^apple tv", {"key": "appletv", "label": "Apple TV", "logo": "logos/appletv.svg", "color": "#161616"}),
    (r"^spotify", {"key": "spotify", "label": "Spotify", "logo": "logos/spotify.svg", "color": "#121212"}),
    (r"^tubi", {"key": "tubi", "label": "Tubi", "logo": "logos/tubi.svg", "color": "#1b0a33"}),
    (r"^crave", {"key": "crave", "label": "Crave", "logo": "logos/crave.svg", "color": "#0a1220"}),
    (r"^cbc gem|^gem$", {"key": "cbcgem", "label": "CBC Gem", "logo": "logos/cbcgem-white.svg", "color": "#b5121b"}),
    (r"^nebula", {"key": "nebula", "label": "Nebula", "logo": "logos/nebula-white.svg", "color": "#1a2440"}),
    # The mark alone, so the name goes under it.
    (r"^crunchyroll", {"key": "crunchyroll", "label": "Crunchyroll", "logo": "logos/crunchyroll.svg", "color": "#1c1512", "named": True}),
]
# Things nobody wants as a tile on their home screen.
NOT_TILES = re.compile(r"e-?manual|user guide|security center|^browser$|samsung promotion|tips", re.I)
PLAIN_COLORS = ["#1f2a30", "#2a2330", "#30261f", "#1f3028", "#2b2620", "#232a3a", "#33222a", "#22302f"]

def _known(name: str) -> dict | None:
    lowered = name.lower().replace("＆", "&").strip()
    for pattern, info in KNOWN:
        if re.search(pattern, lowered):
            return info
    return None


def _short(name: str) -> str:
    """'Tubi - Free Movies & TV' is a poor tile label; 'Tubi' is a good one."""
    name = name.replace("＆", "&").strip()
    return re.split(r"\s+[-–:|]\s+", name, maxsplit=1)[0][:24] or name[:24]


def pickable_apps(parsed: list[dict], launcher_pkg: str = brand.TV_PACKAGE_ID) -> list[dict]:
    """The TV's own app list, tidied into what the person chooses tiles from."""
    out, seen = [], set()
    own_pkgs = {launcher_pkg, brand.TV_PACKAGE_ID}
    for app in parsed:
        app_id, name = app["appid"], app.get("name") or app["appid"]
        if app_id in seen or app_id.split(".")[0] in own_pkgs or sites.is_site_app(app_id) or NOT_TILES.search(name):
            continue
        seen.add(app_id)
        known = _known(name)
        out.append({"appId": app_id, "label": known["label"] if known else _short(name),
                    "storeId": str(app.get("store_id") or ""),
                    "known": bool(known), "uses": int(app.get("uses") or 0)})
    # Familiar apps first, then by how often the TV says they are opened.
    out.sort(key=lambda a: (not a["known"], -a["uses"], a["label"].lower()))
    return out


def default_layout(apps: list[dict], tv: dict) -> dict:
    return {
        "apps": [{"appId": a["appId"], "label": a["label"], "storeId": a.get("storeId", "")}
                 for a in apps if a["known"]][:MAX_APPS] or
                [{"appId": a["appId"], "label": a["label"], "storeId": a.get("storeId", "")} for a in apps[:5]],
        "sites": [],
        "scenes": list(SCENES),
        "continueWatching": True,
        "watcher": False,
        "art": bool(tv.get("frame")),
        "artAfterMin": 5 if tv.get("frame") else 0,
        "weather": None,
    }


def clean(layout: dict, tv: dict) -> dict:
    """Whatever came from the screen, reduced to values that are safe to bake into the TV app."""
    layout = layout if isinstance(layout, dict) else {}
    apps, seen = [], set()
    for a in layout.get("apps") or []:
        app_id = str(a.get("appId", "")) if isinstance(a, dict) else ""
        if re.fullmatch(r"[A-Za-z0-9._-]{3,128}", app_id) and app_id not in seen:
            seen.add(app_id)
            store_id = str(a.get("storeId") or "")
            apps.append({"appId": app_id, "label": _text(a.get("label"), 24) or app_id,
                         "storeId": store_id if re.fullmatch(r"[0-9]{6,20}", store_id) else ""})
    web, urls = [], set()
    for s in layout.get("sites") or []:
        url = sites.clean_url(s.get("url")) if isinstance(s, dict) else ""
        if url and url not in urls:
            urls.add(url)
            web.append({"url": url, "name": _text(s.get("name"), 24) or url.split("/")[2]})
    weather = None
    w = layout.get("weather")
    if isinstance(w, dict):
        try:
            lat, lon = round(float(w["lat"]), 2), round(float(w["lon"]), 2)
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                weather = {"lat": lat, "lon": lon, "place": _text(w.get("place"), 60),
                           "unit": "fahrenheit" if w.get("unit") == "fahrenheit" else "celsius"}
        except (KeyError, TypeError, ValueError):
            weather = None
    frame = bool(tv.get("frame"))
    try:
        idle = max(0, min(120, int(layout.get("artAfterMin", 5))))
    except (TypeError, ValueError):
        idle = 5
    scenes = layout.get("scenes")
    scenes = [k for k in SCENES if k in scenes] if isinstance(scenes, list) else list(SCENES)
    videos = {}
    given = layout.get("sceneVideos")
    for key in SCENES:
        video = video_id(given.get(key)) if isinstance(given, dict) else ""
        if video and video != SCENE_VIDEOS[key]:
            videos[key] = video
    return {"apps": apps[:MAX_APPS], "sites": web[:sites.MAX_SITES], "scenes": scenes, "sceneVideos": videos,
            "continueWatching": layout.get("continueWatching", True) is not False,
            "watcher": layout.get("watcher") is True,
            "art": frame and layout.get("art", True) is not False,
            "artAfterMin": idle if frame else 0, "weather": weather}


def video_id(value) -> str:
    """The YouTube video ID in a pasted link (or a bare ID); "" when there is none."""
    text = str(value or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|live/|shorts/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", text)
    return m.group(1) if m else ""


def _text(value, limit: int) -> str:
    return re.sub(r"[\x00-\x1f<>]", "", str(value or "")).strip()[:limit]


def _app_tile(app: dict) -> dict:
    known = _known(app["label"])
    tile_id = "app-" + hashlib.sha1(app["appId"].encode()).hexdigest()[:8]
    tile = {"id": tile_id, "type": "app", "label": app["label"], "appId": app["appId"], "names": [app["label"]]}
    if app.get("storeId"):
        tile["storeId"] = app["storeId"]   # lets the TV app ask for this app's "continue watching" list
    if known:
        tile.update(icon="official", fallback=known["logo"], color=known["color"])
        if known.get("named"):
            tile["showLabel"] = True
    else:
        digest = int(hashlib.sha1(app["appId"].encode()).hexdigest(), 16)
        tile.update(icon="play", color=PLAIN_COLORS[digest % len(PLAIN_COLORS)])
    return tile


def _site_tile(site: dict) -> dict:
    tile = _app_tile({"appId": sites.app_id(site["url"]), "label": site["name"]})
    tile.update(sites.tile_look(site["url"]))
    tile.pop("fallback", None)
    tile.pop("showLabel", None)
    return tile


def utc_offsets(now: float | None = None, years: int = 15) -> list[list[int]]:
    """This Mac's clock rules for the years ahead: [[from, minutes ahead of UTC], ...].

    A TV's own time zone rules can be out of date (Alberta stopped changing its clocks in
    2026, and TVs still do), while macOS keeps its rules current. Each clock change is
    listed, so the TV's clock stays right without the Mac.
    """
    time.tzset()
    def offset(t: int) -> int:
        return time.localtime(t).tm_gmtoff // 60
    start = int(time.time() if now is None else now)
    day = 86400
    out = [[start, offset(start)]]
    for t in range(start, start + years * 365 * day, day):
        if offset(t + day) == offset(t):
            continue
        low, high = t, t + day                   # the change is in (low, high]
        while high - low > 1:
            mid = (low + high) // 2
            low, high = (mid, high) if offset(mid) == offset(t) else (low, mid)
        out.append([high, offset(high)])
    return out


def build_config(layout: dict, tv: dict, version: str) -> dict:
    """The object the TV app reads. `layout` must already be clean()."""
    rows = []
    tiles = [_app_tile(a) for a in layout["apps"]] + [_site_tile(s) for s in layout.get("sites", [])]
    for start in range(0, len(tiles), PER_ROW):
        rows.append({"id": f"apps{start // PER_ROW + 1}", "tiles": tiles[start:start + PER_ROW]})
    if rows:
        rows[0]["label"] = "Apps"
    # One tile per HDMI device, on or recently seen. The TV app fills these in itself, puts a
    # "Continue watching" section above them when there is something to resume, and leaves
    # out any section that turns out to be empty.
    rows.append({"id": "inputs", "label": "Inputs", "tiles": [{"id": "inputs", "type": "inputs"}]})
    # Backgrounds: Art Mode and the scenes. Samsung's own screen (settings, sources, everything
    # else) sits at the end so it is always one press away.
    videos = dict(SCENE_VIDEOS, **layout.get("sceneVideos", {}))
    back = [{"id": "art", "type": "art", "label": "Art Mode", "icon": "art", "color": "#2b2620"}] if layout["art"] else []
    back += [{"id": "scene-" + key, "type": "scene", "scene": key, "video": videos[key], "label": SCENES[key], "icon": key,
              "color": {"fireplace": "#3a1c10", "rain": "#16202e", "snow": "#1c2740"}[key]} for key in layout["scenes"]]
    back.append({"id": "samsung", "type": "samsung", "label": "TV menu", "icon": "gear", "color": "#1f2430",
                 "appId": tv.get("original_home") or "com.samsung.tv.csfs"})
    rows.append({"id": "backgrounds", "label": "Backgrounds", "tiles": back})
    return {
        "version": 1,
        "stamp": int(time.time()),
        "appVersion": version,
        "configUrl": "",
        "utcOffsets": utc_offsets(),
        "backgrounds": BACKGROUNDS,
        "backgroundRotate": "daily",
        "backgroundDim": 0.3,
        "artAfterMin": layout["artAfterMin"],
        "continueWatching": layout["continueWatching"],
        "watcher": layout["watcher"],
        "weather": ({"lat": layout["weather"]["lat"], "lon": layout["weather"]["lon"], "unit": layout["weather"]["unit"]}
                    if layout["weather"] else False),
        "font": "fraunces",
        "labelFont": "figtree",
        "rows": rows,
        "hidden": [],
    }


# Bundled with the TV app (launcher/bg). ESA/Webb images are CC BY 4.0; the credit shows on screen.
BACKGROUNDS = [
    {"url": "bg/webb-weic2619a.jpg", "title": "Star-forming region IC 348", "credit": "ESA/Webb, NASA & CSA"},
    {"url": "bg/webb-potm2609a.jpg", "title": "Galaxies in a cosmic house of mirrors", "credit": "ESA/Webb, NASA & CSA"},
    {"url": "bg/webb-weic2620a.jpg", "title": "NGC 7129", "credit": "ESA/Webb, NASA & CSA"},
    {"url": "bg/webb-weic2621d.jpg", "title": "FRB 20240304B", "credit": "ESA/Webb, NASA & CSA"},
    {"url": "bg/webb-potm2610b.jpg", "title": "N159 (wide view)", "credit": "ESA/Webb, NASA & CSA"},
    {"url": "bg/webb-potm2610a.jpg", "title": "Stars brewing in a nebulous cauldron", "credit": "ESA/Webb, NASA & CSA"},
    {"url": "bg/webb-weic2622c.jpg", "title": "Cat’s Head Nebula", "credit": "ESA/Webb, NASA & CSA"},
]
