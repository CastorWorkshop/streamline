"""Library: collections are folders under <data>/collections/<slug>/.

  collection.json   {"name", "type": "painting"|"photo", "interval_minutes",
                     "shuffle", "schedule": null}
  originals/        uploaded files, never modified
  meta.json         per-image settings, e.g. {"IMG_1.jpg": {"focus": [0.5, 0.4]}}
"""
from __future__ import annotations

import json
import re
import threading
import unicodedata
from pathlib import Path

TYPES = ("painting", "photo")
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp", ".gif", ".heic", ".heif"}

_lock = threading.RLock()


def slugify(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s or "collection"


def safe_filename(name: str) -> str:
    name = Path(name).name
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", stem).strip(" .") or "image"
    return f"{stem}{ext}"


def _read_json(p: Path, default):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write_json(p: Path, data) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    tmp.replace(p)


class Library:
    def __init__(self, data_dir: str | Path):
        self.root = Path(data_dir) / "collections"
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- collections
    def list(self) -> list[dict]:
        out = []
        for d in sorted(self.root.iterdir()):
            if (d / "collection.json").exists():
                out.append(self.get(d.name))
        return out

    def get(self, slug: str) -> dict:
        d = self._dir(slug)
        info = _read_json(d / "collection.json", None)
        if info is None:
            raise KeyError(slug)
        info["slug"] = slug
        info["images"] = self.images(slug)
        return info

    def trash(self, slug: str) -> Path:
        """Move a collection (files and all) into <data>/trash/; recoverable by
        moving the folder back. Nothing is deleted."""
        import time as _t
        with _lock:
            d = self._dir(slug)
            if not (d / "collection.json").exists():
                raise KeyError(slug)
            dest = self.root.parent / "trash" / f"{slug}-{_t.strftime('%Y%m%d-%H%M%S')}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            d.rename(dest)
            return dest

    def create(self, name: str, ctype: str, interval_minutes: int = 15,
               shuffle: bool = True) -> str:
        if ctype not in TYPES:
            raise ValueError(f"type must be one of {TYPES}")
        with _lock:
            base = slugify(name)
            slug, n = base, 2
            while (self.root / slug).exists():
                slug, n = f"{base}-{n}", n + 1
            d = self.root / slug
            (d / "originals").mkdir(parents=True)
            _write_json(d / "collection.json", {
                "name": name.strip() or slug, "type": ctype,
                "interval_minutes": int(interval_minutes), "shuffle": bool(shuffle),
                # v1.1 hook: {"days": [...], "start": "HH:MM"}; unused in v1.
                "schedule": None,
            })
            _write_json(d / "meta.json", {})
        return slug

    def update(self, slug: str, **fields) -> None:
        allowed = {"name", "type", "interval_minutes", "shuffle", "schedule", "matte",
                   "portrait_matte", "order", "source", "added", "hidden", "present",
                   "hidden_collection"}
        with _lock:
            p = self._dir(slug) / "collection.json"
            info = _read_json(p, None)
            if info is None:
                raise KeyError(slug)
            for k, v in fields.items():
                if k not in allowed:
                    continue
                if k == "type" and v not in TYPES:
                    raise ValueError("bad type")
                if k == "interval_minutes":
                    v = max(1, int(v))
                info[k] = v
            _write_json(p, info)

    # ---------- adopted images (already on a TV, referenced by content_id)
    def adopted(self, slug: str, tv_key: str | None = None) -> list[dict]:
        """[{"tv", "content_id", "file", "matte_id", "portrait_matte_id"}]"""
        info = _read_json(self._dir(slug) / "collection.json", {})
        items = info.get("adopted", [])
        return [a for a in items if tv_key is None or a["tv"] == tv_key]

    def adopt(self, slug: str, tv_key: str, content_id: str, preview: bytes | None = None,
              matte_id: str | None = None, portrait_matte_id: str | None = None) -> dict:
        """Reference an image that already lives on a TV. It is never uploaded,
        and never deleted from the TV by this tool."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", content_id):
            raise ValueError("bad content_id")
        with _lock:
            d = self._dir(slug)
            p = d / "collection.json"
            info = _read_json(p, None)
            if info is None:
                raise KeyError(slug)
            items = [a for a in info.get("adopted", [])
                     if not (a["tv"] == tv_key and a["content_id"] == content_id)]
            rec = {"tv": tv_key, "content_id": content_id, "file": None,
                   "matte_id": matte_id, "portrait_matte_id": portrait_matte_id}
            if preview:
                pd = d / "adopted" / tv_key
                pd.mkdir(parents=True, exist_ok=True)
                (pd / f"{content_id}.jpg").write_bytes(preview)
                rec["file"] = f"{content_id}.jpg"
            items.append(rec)
            info["adopted"] = sorted(items, key=lambda a: (a["tv"], a["content_id"]))
            _write_json(p, info)
            return rec

    def unadopt(self, slug: str, tv_key: str, content_id: str) -> None:
        with _lock:
            p = self._dir(slug) / "collection.json"
            info = _read_json(p, None)
            if info is None:
                raise KeyError(slug)
            info["adopted"] = [a for a in info.get("adopted", [])
                               if not (a["tv"] == tv_key and a["content_id"] == content_id)]
            _write_json(p, info)

    def adopted_preview_path(self, slug: str, tv_key: str, content_id: str) -> Path:
        rec = next((a for a in self.adopted(slug, tv_key) if a["content_id"] == content_id), None)
        if not rec or not rec.get("file"):
            raise KeyError(content_id)
        return self._dir(slug) / "adopted" / tv_key / rec["file"]

    # ---------- images
    def all_images(self, slug: str) -> list[str]:
        """Every image in originals/, including hidden ones, in display order:
        the collection's "order" (folder manifest) first, then other folder
        images by name, then images added in the app, in the order added."""
        d = self._dir(slug) / "originals"
        if not d.exists():
            return []
        names = sorted(p.name for p in d.iterdir()
                       if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("."))
        info = _read_json(d.parent / "collection.json", {})
        order = info.get("order") or []
        added = info.get("added") or []
        rank = {n: i for i, n in enumerate(order)}
        arank = {n: i for i, n in enumerate(added)}
        present = info.get("present")
        if present is not None:
            # Curated folder collections: only files still in the curator's
            # folder (plus the user's own additions). Copies of files the curator
            # removed or renamed stay on disk but are not shown or pushed.
            present = set(present)
            names = [n for n in names if n in present or n in arank]
        return sorted(names, key=lambda n: (1 if n in arank else 0,
                                            arank.get(n, rank.get(n, len(rank))), n))

    def images(self, slug: str) -> list[str]:
        """What the collection shows and plays: all images minus hidden."""
        hidden = set(self.hidden(slug))
        return [n for n in self.all_images(slug) if n not in hidden]

    def hidden(self, slug: str) -> list[str]:
        return list(_read_json(self._dir(slug) / "collection.json", {}).get("hidden") or [])

    def set_hidden(self, slug: str, filename: str, hide: bool) -> None:
        """Hide/restore an image (by filename). Nothing is deleted, and for
        folder collections the source folder is never touched."""
        with _lock:
            p = self._dir(slug) / "collection.json"
            info = _read_json(p, None)
            if info is None:
                raise KeyError(slug)
            if filename not in self.all_images(slug):
                raise KeyError(filename)
            hidden = [h for h in info.get("hidden") or [] if h != filename]
            if hide:
                hidden.append(filename)
            info["hidden"] = hidden
            _write_json(p, info)

    def is_added(self, slug: str, filename: str) -> bool:
        return filename in (_read_json(self._dir(slug) / "collection.json", {}).get("added") or [])

    def set_caption(self, slug: str, filename: str, caption: dict | None) -> None:
        """caption: {"title", "artist", "year", "source", "license"} or None."""
        with _lock:
            meta = self.meta(slug)
            entry = meta.setdefault(filename, {})
            if caption:
                entry["caption"] = {k: str(v) for k, v in caption.items()
                                    if k in ("title", "artist", "year", "source", "license") and v}
            else:
                entry.pop("caption", None)
            _write_json(self._dir(slug) / "meta.json", meta)

    def original_path(self, slug: str, filename: str) -> Path:
        p = (self._dir(slug) / "originals" / filename).resolve()
        if p.parent != (self._dir(slug) / "originals").resolve() or not p.exists():
            raise KeyError(filename)
        return p

    def add_image(self, slug: str, filename: str, data: bytes, mark_added: bool = False) -> str:
        name = safe_filename(filename)
        if Path(name).suffix.lower() not in IMAGE_EXTS:
            raise ValueError(f"unsupported file type: {filename}")
        with _lock:
            d = self._dir(slug) / "originals"
            if not d.exists():
                raise KeyError(slug)
            stem, ext = Path(name).stem, Path(name).suffix
            target, n = d / name, 2
            while target.exists():
                target, n = d / f"{stem}-{n}{ext}", n + 1
            target.write_bytes(data)
            if mark_added:
                p = self._dir(slug) / "collection.json"
                info = _read_json(p, {})
                info["added"] = [a for a in info.get("added") or [] if a != target.name] + [target.name]
                _write_json(p, info)
            return target.name

    def remove_image(self, slug: str, filename: str) -> None:
        """Remove from the library (moves to <collection>/removed/, not deleted)."""
        with _lock:
            p = self.original_path(slug, filename)
            trash = self._dir(slug) / "removed"
            trash.mkdir(exist_ok=True)
            p.replace(trash / p.name)
            meta = self.meta(slug)
            meta.pop(filename, None)
            _write_json(self._dir(slug) / "meta.json", meta)

    def meta(self, slug: str) -> dict:
        return _read_json(self._dir(slug) / "meta.json", {})

    def image_meta(self, slug: str, filename: str) -> dict:
        return self.meta(slug).get(filename, {})

    def set_focus(self, slug: str, filename: str, x: float, y: float) -> None:
        x = min(1.0, max(0.0, float(x)))
        y = min(1.0, max(0.0, float(y)))
        with _lock:
            self.original_path(slug, filename)
            meta = self.meta(slug)
            meta.setdefault(filename, {})["focus"] = [round(x, 4), round(y, 4)]
            _write_json(self._dir(slug) / "meta.json", meta)

    def _dir(self, slug: str) -> Path:
        if not re.fullmatch(r"[a-z0-9-]+", slug or ""):
            raise KeyError(slug)
        return self.root / slug
