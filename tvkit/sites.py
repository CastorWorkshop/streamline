"""Websites as apps on the TV: each one is a tiny TV app that opens a single address.

The TV runs the site in its own web engine, so the site keeps its own sign-in on that TV.
Each address gets its own app, with an ID made from the address, so installing it again
updates it in place.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import shutil
import urllib.parse
import urllib.request
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path

from . import store

log = logging.getLogger("tvkit.sites")

MAX_SITES = 5
PREFIX = "CwS"          # our package IDs: CwS + 7 characters (Tizen wants exactly 10)
DIR_CANDIDATES = (Path(__file__).parent / "siteapp", Path(__file__).parent.parent / "siteapp")
AGENT = "Mozilla/5.0 (compatible; tvkit)"


TEMPLATE = 1            # raise when siteapp/ changes, so TVs get the new one on the next send


def clean_url(value) -> str:
    """A pasted address as a plain https link, or "" when it is not one."""
    text = str(value or "").strip()
    if not text or len(text) > 400 or re.search(r"[\s<>\"'\\\x00-\x1f]", text):
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host, port = (parts.hostname or "").encode("idna").decode(), parts.port
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or parts.username or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host):
        return ""
    return urllib.parse.urlunsplit((parts.scheme, host + (f":{port}" if port else ""), parts.path or "/", parts.query, parts.fragment))


def package_id(url: str) -> str:
    return PREFIX + hashlib.sha1(url.encode()).hexdigest()[:7]


def app_id(url: str) -> str:
    return package_id(url) + ".Site"


def is_site_app(any_id: str) -> bool:
    return bool(re.fullmatch(rf"{PREFIX}[0-9a-f]{{7}}(?:\.Site)?", any_id))


def template_dir() -> Path:
    for path in DIR_CANDIDATES:
        if (path / "config.xml").is_file():
            return path
    raise FileNotFoundError("siteapp")


def build(site: dict, version: str, icon: bytes | None, out_dir: Path) -> Path:
    """The folder to sign for one site ({"name", "url"}, already cleaned)."""
    work = out_dir / package_id(site["url"])
    shutil.copytree(template_dir(), work, ignore=shutil.ignore_patterns(".*"))
    xml = (work / "config.xml").read_text()
    for key, value in (("PACKAGE", package_id(site["url"])), ("VERSION", version), ("NAME", site["name"])):
        xml = xml.replace("{{" + key + "}}", escape(value))
    (work / "config.xml").write_text(xml)
    (work / "site.js").write_text("window.SITE_URL = " + json.dumps(site["url"]) + ";\n")
    if icon:
        (work / "icon.png").write_bytes(icon)
    else:
        from .engine import launcher_dir
        shutil.copy(launcher_dir() / "icon.png", work / "icon.png")
    return work


# ---------------------------------------------------------------- the site's own icon
class _Icons(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found: list[tuple[int, str]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        rel = (a.get("rel") or "").lower().split()
        if tag == "link" and a.get("href") and ("apple-touch-icon" in rel or "icon" in rel):
            size = int((re.match(r"\d+", a.get("sizes") or "") or ["0"])[0])
            self.found.append((size or (180 if "apple-touch-icon" in rel else 16), a["href"]))


def _get(url: str, limit: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=6) as response:
        return response.read(limit)


def fetch_icon(url: str) -> bytes | None:
    """The site's largest icon as a PNG. None if it has none the TV could show."""
    from PIL import Image
    try:
        parser = _Icons()
        parser.feed(_get(url, 400_000).decode("utf-8", "replace"))
    except (OSError, ValueError) as e:
        log.info("no icon for %s: %s", url, e)
        return None
    for _size, href in sorted(parser.found, key=lambda f: -f[0])[:4]:
        target = urllib.parse.urljoin(url, href)
        if not target.startswith(("http://", "https://")):
            continue
        try:
            image = Image.open(io.BytesIO(_get(target, 2_000_000)))
            image.thumbnail((256, 256))
            out = io.BytesIO()
            image.convert("RGBA").save(out, "PNG")
            return out.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return None


def icon_file(url: str) -> Path:
    return store.sub("site-icons") / f"{package_id(url)}.png"


def saved_icon(url: str) -> bytes | None:
    try:
        return icon_file(url).read_bytes()
    except OSError:
        return None


def refresh_icon(url: str) -> bytes | None:
    """The site's icon as it is now, or the one saved last time if the site cannot be reached."""
    icon = fetch_icon(url)
    if icon:
        icon_file(url).write_bytes(icon)
    return icon or saved_icon(url)


def look(value) -> dict | None:
    """A typed address, checked: where it is, what it calls itself. None if it is not an address."""
    url = clean_url(value)
    if not url:
        return None
    refresh_icon(url)
    name = urllib.parse.urlsplit(url).hostname.removeprefix("www.")
    reached = True
    try:
        title = re.search(r"<title[^>]*>(.*?)</title>", _get(url, 400_000).decode("utf-8", "replace"), re.I | re.S)
        if title:
            name = re.split(r"\s+[-–—:|·]\s+", unescape(" ".join(title.group(1).split())))[0] or name
    except (OSError, ValueError):
        reached = False
    return {"url": url, "name": name[:24], "reached": reached}


def tile_look(url: str) -> dict:
    """The icon for the home screen tile, and a tile colour that carries on from the icon's edge."""
    from PIL import Image
    icon = saved_icon(url)
    if not icon:
        return {}
    out = {"icon": "data:image/png;base64," + base64.b64encode(icon).decode()}
    r, g, b, a = Image.open(io.BytesIO(icon)).convert("RGBA").getpixel((0, 0))
    if a == 255 and r + g + b < 380:      # the label on the tile is light
        out["color"] = f"#{r:02x}{g:02x}{b:02x}"
    return out
