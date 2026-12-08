"""Watched import folders. Two kinds of root:

- "named" (default <art-tool>/library/): <root>/<Collection name>/<images>.
  The folder name is the collection name; new collections are paintings.
- "manifest" (the bundled starter collection, or your own): <root>/<slug>/ with images and
  an optional manifest.json {"name", "type", "items": [{"file", "title",
  "artist", "year", "source", "license"}]}. Name and type come from the
  manifest, images are ordered as in "items" (files not listed come after),
  and title/artist/year are shown as captions.

Source folders are read-only: files are copied, never moved or changed. Every 30 s the folder is scanned:
new or changed files are copied into the collection's originals/, a preview
thumbnail is made, and each TV's prepared JPEG is built into the prep cache, so
the collection is ready to push. Nothing here talks to a TV.

- Files still being written (modified in the last 10 s, or size changed since
  the previous scan) wait for the next scan.
- A file replaced with new content (same name) replaces the library copy.
- Deleting a file from the inbox does NOT remove it from the collection
  (use the web UI's remove button; that keeps it in removed/).
- Hidden files, *.tmp, *.part, *.download and unsupported types are ignored.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from .library import IMAGE_EXTS, Library, safe_filename
from .prep import thumbnail

log = logging.getLogger(__name__)
IGNORE_SUFFIXES = {".tmp", ".part", ".download", ".crdownload"}


def ignored_name(name: str) -> bool:
    """Folders/files starting with '_' or '.' are never scanned or imported
    (e.g. collections/_candidates/ holds raw downloads)."""
    return name.startswith(("_", "."))


class Inbox:
    def __init__(self, root: str | Path, lib: Library, data_dir: str | Path,
                 pusher=None, default_type: str = "painting", clock=time.time,
                 manifest_roots: list | None = None):
        self.root = Path(root)
        self.roots = [(self.root, "named")] + [(Path(r), "manifest") for r in manifest_roots or []]
        self.lib = lib
        self.data_dir = Path(data_dir)
        self.pusher = pusher
        self.default_type = default_type
        self.clock = clock
        self.manifest_path = self.data_dir / "inbox.json"
        self._lock = threading.Lock()
        self._sizes: dict[str, int] = {}   # size seen at the previous scan
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.last_scan: dict = {}

    # ---------- manifest: {folder: {"slug": s, "files": {name: {"sig", "as"}}}}
    def _load(self) -> dict:
        try:
            return json.loads(self.manifest_path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save(self, m: dict) -> None:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(m, indent=2, sort_keys=True))
        tmp.replace(self.manifest_path)

    def _slug_for(self, folder: str, m: dict, key: str | None = None,
                  name: str | None = None, ctype: str | None = None) -> str:
        key = key or folder
        name = name or folder
        rec = m.get(key)
        if rec:
            try:
                self.lib.get(rec["slug"])
                return rec["slug"]
            except KeyError:
                pass
        for c in self.lib.list():   # existing collection with the same name
            if c["name"].strip().lower() == name.strip().lower():
                return c["slug"]
        ctype = ctype if ctype in ("painting", "photo") else self.default_type
        slug = self.lib.create(name, ctype)
        log.info("inbox: created %s collection %r (%s)", ctype, name, slug)
        return slug

    @staticmethod
    def _walk(d: Path):
        """Files under d, skipping any '_' or '.' file or folder at any depth."""
        import os
        for root, dirnames, filenames in os.walk(d):
            dirnames[:] = [x for x in dirnames if not ignored_name(x)]
            for fn in filenames:
                if not ignored_name(fn):
                    yield Path(root) / fn

    def purge_ignored(self) -> list[str]:
        """Remove collections the app made from folders it now ignores, plus
        their previews and prepared copies. Only the app's own data is
        touched; source folders are never modified."""
        removed = []
        with self._lock:
            m = self._load()
            for key, rec in list(m.items()):
                folder = key.split(":", 1)[1] if key.startswith("manifest:") else key
                if not any(ignored_name(part) for part in Path(folder).parts[-1:]):
                    continue
                slug = rec.get("slug")
                try:
                    coll = self.lib.get(slug) if slug else None
                except KeyError:
                    coll = None
                src = str((coll or {}).get("source") or "")
                if coll and (src.endswith(folder) or src.endswith("/" + Path(folder).name)
                             or coll["name"] == Path(folder).name):
                    self._delete_derived(slug)
                    removed.append(slug)
                del m[key]
            self._save(m)
        if removed:
            log.info("inbox: removed collections from ignored folders: %s", removed)
        return removed

    def _delete_derived(self, slug: str) -> None:
        import shutil
        from .prep import file_sha
        cache = self.data_dir / "cache"
        for name in self.lib.all_images(slug):
            try:
                sha16 = file_sha(self.lib.original_path(slug, name))[:16]
                for t in (cache / "thumbs").glob(f"{sha16}-*.jpg"):
                    t.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
        if self.pusher:
            for tv in self.pusher.tvs.values():   # one pass per TV
                try:
                    for up in self.pusher.desired(slug, tv):
                        (cache / tv.key / f"{up.key}.jpg").unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
        shutil.rmtree(self.lib.root / slug, ignore_errors=True)

    @staticmethod
    def _read_manifest(d: Path) -> dict:
        try:
            m = json.loads((d / "manifest.json").read_text())
            return m if isinstance(m, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def scan(self) -> dict:
        """One pass. Returns {"imported": [...], "waiting": [...], "errors": [...]}."""
        out = {"imported": [], "waiting": [], "errors": []}
        self.purge_ignored()
        if not self.root.exists():
            self.root.mkdir(parents=True, exist_ok=True)
        with self._lock:
            m = self._load()
            now = self.clock()
            dirs = []
            for root, kind in self.roots:
                if root.is_dir():
                    dirs += [(p, kind) for p in sorted(root.iterdir())
                             if p.is_dir() and not ignored_name(p.name)]
            for d, kind in dirs:
                man = {}
                if kind == "manifest":
                    # Curated folders are ready only once manifest.json exists
                    # and parses (the curator writes it last). Skip quietly.
                    man = self._read_manifest(d)
                    if not man:
                        continue
                files = sorted(p for p in self._walk(d)
                               if p.suffix.lower() in IMAGE_EXTS
                               and p.suffix.lower() not in IGNORE_SUFFIXES)
                if not files:
                    continue
                mkey = d.name if kind == "named" else f"manifest:{d.resolve()}"
                try:
                    slug = self._slug_for(d.name, m, key=mkey, name=man.get("name"),
                                          ctype=man.get("type"))
                except Exception as e:  # noqa: BLE001
                    out["errors"].append(f"{d.name}: {e}")
                    continue
                rec = m.setdefault(mkey, {"slug": slug, "files": {}})
                rec["slug"] = slug
                for f in files:
                    rel = str(f.relative_to(d))
                    try:
                        st = f.stat()
                    except OSError:
                        continue   # vanished between listing and now
                    sig = f"{st.st_size}:{int(st.st_mtime)}"
                    prev = rec["files"].get(rel)
                    if prev and prev["sig"] == sig:
                        continue
                    key = f"{d.name}/{rel}"
                    # Still being written? Wait for a quiet, stable file.
                    if now - st.st_mtime < 10 or self._sizes.get(key) != st.st_size:
                        self._sizes[key] = st.st_size
                        out["waiting"].append(key)
                        continue
                    try:
                        name = self._import(slug, f, prev)
                        rec["files"][rel] = {"sig": sig, "as": name}
                        out["imported"].append(f"{slug}/{name}")
                        if kind == "manifest":
                            rec["manifest_sig"] = None   # re-apply captions/order
                        self._warm(slug, name)
                    except Exception as e:  # noqa: BLE001
                        out["errors"].append(f"{key}: {e}")
                        log.warning("inbox: %s: %s", key, e)
                if kind == "manifest":
                    present_rel = {str(f.relative_to(d)) for f in files}
                    present = sorted(v["as"] for rel, v in rec["files"].items() if rel in present_rel)
                    if self.lib.get(slug).get("present") != present:
                        self.lib.update(slug, present=present)
                    self._apply_manifest(d, slug, man, rec)
                elif not rec.get("source"):
                    rec["source"] = True
                    self.lib.update(slug, source=f"folder:{d}")
                self._save(m)   # progress survives a crash later in the scan
            self._save(m)
        if out["imported"]:
            log.info("inbox: imported %d file(s): %s", len(out["imported"]),
                     ", ".join(out["imported"][:10]))
        self.last_scan = {"at": int(self.clock()), **{k: len(v) for k, v in out.items()}}
        return out

    def _apply_manifest(self, d: Path, slug: str, man: dict, rec: dict) -> None:
        """Order, captions, name and type from manifest.json (when it changed)."""
        mp = d / "manifest.json"
        sig = f"{mp.stat().st_size}:{int(mp.stat().st_mtime)}" if mp.exists() else "none"
        if rec.get("manifest_sig") == sig:
            return
        as_name = {rel: v["as"] for rel, v in rec["files"].items()}
        order, items = [], man.get("items") or []
        for it in items:
            if not isinstance(it, dict) or not it.get("file"):
                continue
            lib_name = as_name.get(it["file"])
            if not lib_name:
                continue
            order.append(lib_name)
            self.lib.set_caption(slug, lib_name, it)
        fields = {"order": order, "source": f"manifest:{d}"}
        if man.get("name"):
            fields["name"] = str(man["name"])
        if man.get("type") in ("painting", "photo"):
            fields["type"] = man["type"]
        self.lib.update(slug, **fields)
        rec["manifest_sig"] = sig

    def _import(self, slug: str, f: Path, prev: dict | None) -> str:
        data = f.read_bytes()
        if prev and prev.get("as"):
            try:   # same inbox file changed: replace the library copy in place
                target = self.lib.original_path(slug, prev["as"])
                tmp = target.with_suffix(target.suffix + ".tmp")
                tmp.write_bytes(data)
                tmp.replace(target)
                return target.name
            except KeyError:
                pass   # removed from the library meanwhile: import as new
        return self.lib.add_image(slug, safe_filename(f.name), data)

    def _warm(self, slug: str, name: str) -> None:
        """Preview thumbnail + each TV's prepared JPEG (local work only)."""
        path = self.lib.original_path(slug, name)
        thumbnail(path, self.data_dir / "cache", 480)
        if not self.pusher:
            return
        for tv in self.pusher.tvs.values():
            try:
                for up in self.pusher.desired(slug, tv):
                    if up.image == name:
                        self.pusher.prepped_bytes(slug, tv, up)
            except Exception as e:  # noqa: BLE001
                log.warning("inbox: prep %s for %s failed: %s", name, tv.key, e)

    # ---------- background
    def start(self, interval: float = 30) -> None:
        if self._thread:
            return

        def loop():
            while not self._stop.is_set():
                try:
                    self.scan()
                except Exception:  # noqa: BLE001
                    log.exception("inbox scan failed")
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="inbox", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
