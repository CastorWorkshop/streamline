"""Configuration: defaults, overridable by a JSON file.

Config file lookup order:
  1. $ARTTOOL_CONFIG (path to a JSON file)
  2. <project>/config.local.json
Values in the file are deep-merged over DEFAULTS.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    # Where collections, prepped images and state live.
    "data_dir": str(PROJECT_DIR / "data"),
    "host": "0.0.0.0",
    "port": 8042,
    # Also listen on these ports (80 = a plain http://name.local address). A port that
    # can't be bound is skipped with a warning; `port` always works.
    "extra_ports": [80],
    # Watched import folders: <inbox_dir>/<Collection name>/*.jpg ... are
    # imported automatically (new collections are paintings).
    "inbox_dir": str(PROJECT_DIR / "library"),
    "inbox_interval": 30,
    # Curated collections from another workstream: <dir>/<slug>/ with
    # 3840x2160 JPEGs and manifest.json. Read-only to this tool.
    "collections_dirs": [str(PROJECT_DIR.parent / "collections")],
    # SAFETY: while False, every push is forced to a dry run and "show now" is
    # refused, so the tool never writes to a TV. Flip to true once you've done
    # the first supervised upload test.
    "allow_tv_writes": False,
    # Deadline for one TV request (seconds) and attempts (each on a fresh
    # connection, with 1 s, 2 s, 4 s backoff). Uploads have their own limit.
    "tv_timeout": 12,
    "tv_upload_timeout": 120,
    "tv_retries": 2,
    # How often (seconds) the background worker retries queued pushes.
    "retry_interval": 300,
    # The Frame TVs to manage, filled in by the app from the TVs you have set up:
    #   "<key>": {"name": "Living room", "host": "192.168.1.23", "width": 3840, "height": 2160,
    #             "token_file": "/path/to/token.txt", "enabled": true, "slideshow_source": "my_photos"}
    "tvs": {},
    # Per collection-type behaviour.
    "types": {
        "painting": {
            # Full screen, no matte by default. A collection can set its own
            # matte (e.g. "flexible_warm"); it's skipped automatically for
            # images that already fill a 16:9 screen.
            "matte": "none",
            "portrait_matte": "none",
            # Non-16:9 paintings are never cropped: they're fitted whole and
            # the rest of the screen is filled with this colour. "auto" =
            # sampled from the image's edges; or "#RRGGBB"; or "none" to send
            # the fitted image as is (the TV then letterboxes in black).
            "border": "auto",
            "brightness": 3,
            "color_temperature": 2,
            "sharpen": True,
        },
        "photo": {
            "matte": "none",
            "portrait_matte": "none",
            "brightness": 5,
            "color_temperature": 0,
            "autolevel": True,
        },
    },
    # What the TV slideshow plays:
    #   "favourites" (default): the tool favourites each image it uploads and
    #       plays Favourites (MY-C0004), so your own phone photos in My Photos
    #       stay out of the rotation. It only ever (un)favourites its own uploads.
    #   "my_photos": plays My Photos (MY-C0002), which includes your phone photos.
    "slideshow_source": "favourites",
    "jpeg_quality": 92,
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | None = None, overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    path = path or os.environ.get("ARTTOOL_CONFIG")
    if not path and (PROJECT_DIR / "config.local.json").exists():
        path = str(PROJECT_DIR / "config.local.json")
    if path:
        with open(path) as f:
            cfg = _deep_merge(cfg, json.load(f))
    if overrides:
        cfg = _deep_merge(cfg, overrides)
    return cfg
