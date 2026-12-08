"""Where the app keeps its files: ~/Library/Application Support/<name>/.

  tvs.json            the TVs you have set up, and each one's home-screen layout
  certs/<tv id>/      the signing certificate for each TV (keep these: updates need them)
  backups/<tv id>.json  what each TV's Home button opened before we changed it
  tokens/             pairing tokens for Frame art
  art/                the art library
  logs/app.log
"""
from __future__ import annotations

import json
import logging
import os
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import brand

_lock = threading.RLock()


def root() -> Path:
    base = os.environ.get("TVKIT_HOME")
    path = Path(base) if base else Path.home() / "Library" / "Application Support" / brand.NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def sub(*parts: str) -> Path:
    path = root().joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    tmp.replace(path)


# ---------- the TVs the person has set up, keyed by the TV's own ID
def tvs() -> dict:
    with _lock:
        return read_json(root() / "tvs.json", {})


def tv(tv_id: str) -> dict | None:
    return tvs().get(tv_id)


def save_tv(tv_id: str, **fields) -> dict:
    with _lock:
        all_tvs = tvs()
        record = all_tvs.setdefault(tv_id, {"id": tv_id})
        record.update(fields)
        write_json(root() / "tvs.json", all_tvs)
        return record


def forget_tv(tv_id: str) -> None:
    with _lock:
        all_tvs = tvs()
        all_tvs.pop(tv_id, None)
        write_json(root() / "tvs.json", all_tvs)


def cert_dir(duid: str) -> Path:
    return root() / "certs" / duid


def backup_path(duid: str) -> Path:
    return sub("backups") / f"{duid}.json"


def setup_logging() -> Path:
    path = sub("logs") / "app.log"
    handler = RotatingFileHandler(path, maxBytes=512 * 1024, backupCount=2)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()])
    logging.getLogger("samsungtvws").setLevel(logging.WARNING)
    logging.getLogger("waitress").setLevel(logging.WARNING)
    return path
