"""Planning and executing a push of a collection to the TVs.

State (<data>/state.json), per TV:

  "uploaded": {content_id: {"collection", "image", "key", "at", "favourite"}}
      images THIS TOOL uploaded. Only these are ever deleted.
  "adopted":  {content_id: {"collection", "favourite", "orig_matte", "orig_portrait_matte"}}
      the user's own images already on the TV that a collection references.
      The tool may favourite them and change their matte, but NEVER deletes them.
  "live_collection", "last_push"

  plus "queue": {tv: {"collection", "queued_at", "reason", "fails", "next_try"}}

Nothing else on a TV (phone photos that weren't adopted, Art Store items) is
ever touched.

If a push fails part-way, the changes it already made are rolled back (best
effort; deleting our own uploads is the only step that can't be undone, so it
runs last before the slideshow settings).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .library import Library
from PIL import Image

from .prep import PrepCache, file_sha, is_screen_aspect, prep_key, prepare
from .tv import TV, TVError

log = logging.getLogger(__name__)

# slideshow_source -> TV category the slideshow plays
SLIDESHOW_CATEGORIES = {"favourites": "MY-C0004", "my_photos": "MY-C0002"}


class StateStore:
    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / "state.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def load(self) -> dict:
        with self._lock:
            try:
                s = json.loads(self.path.read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                s = {}
            s.setdefault("tvs", {})
            s.setdefault("queue", {})
            return s

    def save(self, s: dict) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(s, indent=2, sort_keys=True))
            tmp.replace(self.path)

    def tv(self, s: dict, key: str) -> dict:
        t = s["tvs"].setdefault(key, {})
        t.setdefault("uploaded", {})
        t.setdefault("adopted", {})
        t.setdefault("live_collection", None)
        return t


@dataclass
class Upload:
    image: str
    key: str
    matte: str
    portrait_matte: str


REFUSED_RETRY_MIN = 30


def tv_refused(e: Exception) -> bool:
    """The TV answered but said no (art API error -2, e.g. on send_image):
    not a connection fault, so don't hammer it with quick retries."""
    return "error number -2" in str(e)


@dataclass
class TVPlan:
    tv: str
    tv_name: str
    online: bool
    collection: str
    uploads: list = field(default_factory=list)          # [Upload]
    keep: list = field(default_factory=list)             # [content_id] ours, already there
    deletes: list = field(default_factory=list)          # [content_id] ours only
    forget: list = field(default_factory=list)           # ours in state but gone from TV
    favourite: list = field(default_factory=list)        # ours on TV, need favouriting
    adopt: list = field(default_factory=list)            # adopted ids present on TV
    adopt_missing: list = field(default_factory=list)    # adopted ids not found on TV
    adopt_favourite: list = field(default_factory=list)  # adopted, need favouriting
    adopt_matte: list = field(default_factory=list)      # [(cid, current, current_portrait)]
    adopt_unfavourite: list = field(default_factory=list)  # adopted by other collections
    favourites_mode: bool = False
    matte: str | None = None
    portrait_matte: str | None = None
    slideshow: dict = field(default_factory=dict)
    brightness: int | None = None
    color_temperature: int | None = None
    note: str = ""
    on_tv_count: int | None = None   # My Photos items on the TV when planned

    def summary_lines(self) -> list[str]:
        lines = [f"{self.tv_name} ({self.tv}): {'online' if self.online else 'OFFLINE'}"]
        if self.note:
            lines.append(f"  note: {self.note}")
        fav = ", favourite" if self.favourites_mode else ""
        for u in self.uploads:
            lines.append(f"  upload {u.image} (matte {u.matte}{fav})")
        for cid in self.favourite:
            lines.append(f"  favourite {cid} (ours, not yet favourited)")
        if self.keep:
            lines.append(f"  keep {len(self.keep)} uploaded earlier, already on TV")
        if self.adopt:
            lines.append(f"  use {len(self.adopt)} of your images already on the TV (never deleted)")
        for cid, cur, _ in self.adopt_matte:
            lines.append(f"  change matte {cid}: {cur} -> {self.matte}")
        for cid in self.adopt_favourite:
            lines.append(f"  favourite {cid} (your image)")
        for cid in self.adopt_missing:
            lines.append(f"  missing on TV: {cid} (skipped)")
        for cid in self.adopt_unfavourite:
            lines.append(f"  unfavourite {cid} (your image, not in this collection; kept on TV)")
        unfav = "unfavourite + " if self.favourites_mode else ""
        for cid in self.deletes:
            lines.append(f"  {unfav}delete {cid} (uploaded earlier by this tool)")
        for cid in self.forget:
            lines.append(f"  forget {cid} (no longer on TV)")
        ss = self.slideshow
        lines.append(f"  slideshow {ss.get('category_id')} every {ss.get('minutes')} min, "
                     f"{'shuffle' if ss.get('shuffle') else 'in order'}")
        lines.append(f"  art mode brightness {self.brightness}, colour temperature {self.color_temperature}")
        return lines


class PushFailed(TVError):
    def __init__(self, msg: str, rolled_back: bool, rollback_errors: list[str]):
        super().__init__(msg)
        self.rolled_back = rolled_back
        self.rollback_errors = rollback_errors


class Pusher:
    def __init__(self, cfg: dict, library: Library, tvs: dict[str, TV], state: StateStore):
        # Live per-TV push progress, read by the web UI (no TV contact):
        # {tv_key: {"slug", "phase", "done", "total", "error", "at"}}
        self.progress: dict[str, dict] = {}
        self.cfg = cfg
        self.lib = library
        self.tvs = tvs
        self.state = state
        self.cache = PrepCache(cfg["data_dir"])
        self._push_lock = threading.Lock()

    # ---------- settings
    def writes_allowed_for(self, tv_key: str) -> bool:
        """allow_tv_writes: false | true | ["<tv key>", ...]"""
        w = self.cfg.get("allow_tv_writes")
        if isinstance(w, (list, tuple)):
            return tv_key in w
        return bool(w)

    @property
    def writes_allowed(self) -> bool:
        return any(self.writes_allowed_for(k) for k in self.tvs)

    def slideshow_source(self, tv_key: str) -> str:
        """Per-TV tvs.<key>.slideshow_source, else the global setting."""
        src = (self.cfg["tvs"].get(tv_key, {}).get("slideshow_source")
               or self.cfg.get("slideshow_source", "favourites"))
        if src not in SLIDESHOW_CATEGORIES:
            raise ValueError(f"slideshow_source must be one of {list(SLIDESHOW_CATEGORIES)}")
        return src

    def favourites_mode(self, tv_key: str) -> bool:
        return self.slideshow_source(tv_key) == "favourites"

    def slideshow_category(self, tv_key: str) -> str:
        return SLIDESHOW_CATEGORIES[self.slideshow_source(tv_key)]

    # ---------- desired content
    def type_conf(self, coll: dict) -> dict:
        """Type defaults with the collection's own overrides (e.g. its matte)."""
        conf = dict(self.cfg["types"][coll["type"]])
        if coll.get("matte"):
            conf["matte"] = coll["matte"]
            conf["portrait_matte"] = coll.get("portrait_matte") or coll["matte"]
        return conf

    @staticmethod
    def _no_matte(m) -> bool:
        return not m or str(m).lower() == "none"

    def desired(self, slug: str, tv: TV) -> list[Upload]:
        coll = self.lib.get(slug)
        ctype = coll["type"]
        tconf = self.type_conf(coll)
        meta = self.lib.meta(slug)
        out = []
        for name in coll["images"]:
            path = self.lib.original_path(slug, name)
            sha = file_sha(path)
            matte = tconf.get("matte", "none")
            pmatte = tconf.get("portrait_matte", "none")
            if ctype == "photo":
                matte = pmatte = "none"  # photos are cropped to fill the screen
            elif not self._no_matte(matte):
                with Image.open(path) as im:
                    w, h = im.size
                if is_screen_aspect(w, h, tv.width, tv.height):
                    matte = pmatte = "none"  # already fills the screen
            key = prep_key(sha, ctype, tv.width, tv.height, {**tconf, "matte": matte,
                                                              "portrait_matte": pmatte},
                           meta.get(name, {}), self.cfg["jpeg_quality"])
            out.append(Upload(image=name, key=key, matte=matte, portrait_matte=pmatte))
        return out

    def prepped_bytes(self, slug: str, tv: TV, up: Upload) -> bytes:
        coll = self.lib.get(slug)
        ctype = coll["type"]
        tconf = self.type_conf(coll)

        if not self._no_matte(up.matte):
            tconf = {**tconf, "border": "none"}  # the TV's matte frames it instead

        def make():
            return prepare(self.lib.original_path(slug, up.image), ctype, tv.width, tv.height,
                           tconf, self.lib.image_meta(slug, up.image), self.cfg["jpeg_quality"])

        return self.cache.get_or_make(tv.key, up.key, make)

    def all_adopted_ids(self, tv_key: str) -> set[str]:
        """Every content_id any collection adopts on this TV (never deletable)."""
        ids = set()
        for c in self.lib.list():
            ids |= {a["content_id"] for a in self.lib.adopted(c["slug"], tv_key)}
        s = self.state.load()
        ids |= set(self.state.tv(s, tv_key)["adopted"])
        return ids

    # ---------- planning
    def plan_tv(self, slug: str, tv_key: str, check_online: bool = True) -> TVPlan:
        tv = self.tvs[tv_key]
        coll = self.lib.get(slug)
        ctype = coll["type"]
        tconf = self.type_conf(coll)
        s = self.state.load()
        t = self.state.tv(s, tv_key)
        ours = dict(t["uploaded"])
        adopted_state = dict(t["adopted"])

        online, on_tv, note = False, None, ""
        if check_online:
            try:
                if not tv.reachable():
                    raise TVError("not reachable")
                on_tv = {item["content_id"]: item for item in tv.my_photos()}
                online = True
            except TVError as e:
                note = f"offline ({e}); plan is based on saved state"

        forget = []
        if on_tv is not None:
            forget = [cid for cid in ours if cid not in on_tv]
            for cid in forget:
                ours.pop(cid)

        by_key = {}
        for cid, rec in ours.items():
            by_key.setdefault(rec.get("key"), cid)

        uploads, keep = [], []
        for up in self.desired(slug, tv):
            if up.key in by_key:
                keep.append(by_key[up.key])
            else:
                uploads.append(up)
        keep_set = set(keep)
        protected = self.all_adopted_ids(tv_key)
        deletes = [cid for cid in ours if cid not in keep_set and cid not in protected]
        favourite = ([cid for cid in keep if not ours[cid].get("favourite")]
                     if self.favourites_mode(tv_key) else [])

        # adopted images
        house = tconf.get("matte") if ctype == "painting" else None
        house_p = tconf.get("portrait_matte") if ctype == "painting" else None
        if self._no_matte(house):
            house = house_p = None  # full screen: leave adopted images' mattes alone
        adopt, missing, adopt_fav, adopt_matte = [], [], [], []
        for a in self.lib.adopted(slug, tv_key):
            cid = a["content_id"]
            if on_tv is not None and cid not in on_tv:
                missing.append(cid)
                continue
            adopt.append(cid)
            if self.favourites_mode(tv_key) and not adopted_state.get(cid, {}).get("favourite"):
                adopt_fav.append(cid)
            item = (on_tv or {}).get(cid, {})
            w, h = int(item.get("width") or 0), int(item.get("height") or 0)
            if house and w and h and is_screen_aspect(w, h, tv.width, tv.height):
                pass  # fills a 16:9 screen already (and the TV refuses mattes on these)
            elif house:
                cur = item.get("matte_id", a.get("matte_id"))
                cur_p = item.get("portrait_matte_id", a.get("portrait_matte_id"))
                if (cur or "").lower() != house.lower():
                    adopt_matte.append((cid, cur, cur_p))
        adopt_set = set(adopt)
        adopt_unfav = [cid for cid, rec in adopted_state.items()
                       if rec.get("favourite") and cid not in adopt_set]

        return TVPlan(
            tv=tv_key, tv_name=tv.name, online=online, collection=slug,
            on_tv_count=len(on_tv) if on_tv is not None else None,
            uploads=uploads, keep=keep, deletes=deletes, forget=forget, favourite=favourite,
            adopt=adopt, adopt_missing=missing, adopt_favourite=adopt_fav,
            adopt_matte=adopt_matte, adopt_unfavourite=adopt_unfav,
            favourites_mode=self.favourites_mode(tv_key), matte=house, portrait_matte=house_p,
            slideshow={"minutes": int(coll["interval_minutes"]), "shuffle": bool(coll["shuffle"]),
                       "category_id": self.slideshow_category(tv_key)},
            brightness=tconf.get("brightness"), color_temperature=tconf.get("color_temperature"),
            note=note,
        )

    def plan(self, slug: str, tv_keys: list[str] | None = None) -> list[TVPlan]:
        return [self.plan_tv(slug, k) for k in (tv_keys or list(self.tvs))]

    # ---------- execution
    def push(self, slug: str, tv_keys: list[str] | None = None, dry_run: bool = False,
             queue_on_failure: bool = True) -> dict:
        """Push `slug` to the TVs. Returns {"dry_run", "results": {tv: {...}}}."""
        results = {}
        any_forced = False
        with self._push_lock:
            for key in (tv_keys or list(self.tvs)):
                forced = not dry_run and not self.writes_allowed_for(key)
                any_forced |= forced
                plan = self.plan_tv(slug, key)
                res = {"plan": plan.summary_lines(), "online": plan.online}
                if dry_run or forced:
                    res["status"] = "dry-run"
                    if forced:
                        res["note"] = "TV writes are disabled for this TV."
                elif not plan.online:
                    if queue_on_failure:
                        self._enqueue(key, slug, plan.note or "offline")
                        res["status"] = "queued"
                    else:
                        res["status"] = "offline"
                else:
                    try:
                        self._execute(plan)
                        self._dequeue(key)
                        res["status"] = "done"
                    except TVError as e:
                        log.warning("push to %s failed: %s", key, e)
                        res["error"] = str(e)
                        refused = tv_refused(e)
                        if refused:
                            res["refused"] = True
                            res["note"] = (f"The TV refused the upload (it may be full or busy). "
                                           f"The app will try again in {REFUSED_RETRY_MIN} minutes.")
                        if isinstance(e, PushFailed):
                            res["rolled_back"] = e.rolled_back
                            res["rollback_errors"] = e.rollback_errors
                        if queue_on_failure:
                            self._enqueue(key, slug, str(e),
                                          min_minutes=REFUSED_RETRY_MIN if refused else 0)
                            res["status"] = "queued"
                        else:
                            res["status"] = "failed"
                results[key] = res
        out = {"dry_run": dry_run or all(r["status"] == "dry-run" for r in results.values()),
               "results": results}
        if any_forced:
            out["note"] = "TV writes are disabled (allow_tv_writes); those TVs got a dry run."
        return out

    def _set_progress(self, key: str, **kw) -> None:
        p = self.progress.setdefault(key, {})
        p.update(kw, at=int(time.time()))

    def _execute(self, plan: TVPlan) -> None:
        try:
            self._execute_inner(plan)
        except Exception as e:
            self._set_progress(plan.tv, phase="failed", error=str(e))
            raise
        self._set_progress(plan.tv, phase="done", error=None)

    def _execute_inner(self, plan: TVPlan) -> None:
        tv = self.tvs[plan.tv]
        undo: list[tuple[str, Callable[[], None]]] = []
        n = len(plan.uploads)
        self._set_progress(plan.tv, slug=plan.collection, phase="starting", done=0, total=n, error=None)
        ours_on_tv = len(plan.keep) + len(plan.deletes)
        log.info("%s: push %s: %s photos on the TV (%d ours, %s others); %d to upload, "
                 "%d to delete after", plan.tv, plan.collection,
                 plan.on_tv_count if plan.on_tv_count is not None else "?", ours_on_tv,
                 (plan.on_tv_count - ours_on_tv) if plan.on_tv_count is not None else "?",
                 n, len(plan.deletes))

        # Read what we're about to change so it can be restored on failure.
        prev_slideshow = tv.slideshow() or {}
        prev_settings = tv.settings() or {}

        s = self.state.load()
        t = self.state.tv(s, plan.tv)
        for cid in plan.forget:
            t["uploaded"].pop(cid, None)
        self.state.save(s)

        try:
            # 1. Uploads first so the slideshow is never empty.
            self._set_progress(plan.tv, phase="uploading")
            for i, up in enumerate(plan.uploads, 1):
                try:
                    data_len = len(self.prepped_bytes(plan.collection, tv, up))
                except Exception:  # noqa: BLE001
                    data_len = -1
                try:
                    cid = self._upload_one(tv, plan.collection, up, undo)
                except TVError as e:
                    log.warning("%s: upload %d/%d failed: %s (%d bytes): %s",
                                plan.tv, i, n, up.image, data_len, e)
                    raise
                log.info("%s: uploaded %d/%d %s (%d bytes) -> %s", plan.tv, i, n, up.image,
                         data_len, cid)
                self._set_progress(plan.tv, done=i)
            self._set_progress(plan.tv, phase="settings")

            # 1b. Ours already on the TV but not yet favourited.
            for cid in plan.favourite:
                self._favourite(tv, cid, True, undo)

            # 2. Adopted images: record, matte, favourite. Never deleted.
            for cid in plan.adopt:
                self._mark_adopted(plan.tv, cid, plan.collection)
            for cid, cur, cur_p in plan.adopt_matte:
                self._record_orig_matte(plan.tv, cid, cur, cur_p)
                tv.change_matte(cid, plan.matte, plan.portrait_matte)
                undo.append((f"restore matte {cid}",
                             lambda c=cid, m=cur, p=cur_p: tv.change_matte(c, m or "none", p)))
            for cid in plan.adopt_favourite:
                self._favourite(tv, cid, True, undo)
            for cid in plan.adopt_unfavourite:
                self._favourite(tv, cid, False, undo)

            # 3. Slideshow + art mode picture settings (restorable).
            ss = plan.slideshow
            tv.set_slideshow(ss["minutes"], ss["shuffle"], ss["category_id"])
            undo.append(("restore slideshow", lambda: self._restore_slideshow(tv, prev_slideshow)))
            if plan.brightness is not None:
                tv.set_brightness(plan.brightness)
                if prev_settings.get("brightness") is not None:
                    undo.append(("restore brightness",
                                 lambda: tv.set_brightness(int(prev_settings["brightness"]))))
            if plan.color_temperature is not None:
                tv.set_color_temperature(plan.color_temperature)
                if prev_settings.get("color_temperature") is not None:
                    undo.append(("restore colour temperature",
                                 lambda: tv.set_color_temperature(int(prev_settings["color_temperature"]))))
        except TVError as e:
            errors = self._rollback(undo)
            raise PushFailed(f"{e}", rolled_back=not errors, rollback_errors=errors) from e

        # 4. Finally delete our own uploads that aren't wanted (can't be undone,
        #    so only after everything else succeeded). Unfavourite first.
        s = self.state.load()
        t = self.state.tv(s, plan.tv)
        ours = t["uploaded"]
        protected = self.all_adopted_ids(plan.tv)
        to_delete = [cid for cid in plan.deletes if cid in ours and cid not in protected]
        for cid in to_delete:
            if ours[cid].get("favourite"):
                self._favourite(tv, cid, False)
        if to_delete:
            tv.delete(to_delete)
            s = self.state.load()
            ours = self.state.tv(s, plan.tv)["uploaded"]
            for cid in to_delete:
                ours.pop(cid, None)
            self.state.save(s)

        s = self.state.load()
        t = self.state.tv(s, plan.tv)
        t["live_collection"] = plan.collection
        t["last_push"] = {"collection": plan.collection, "at": int(time.time()),
                          "uploaded": len(plan.uploads), "deleted": len(to_delete),
                          "adopted": len(plan.adopt)}
        self.state.save(s)

    def _rollback(self, undo) -> list[str]:
        errors = []
        for label, fn in reversed(undo):
            try:
                fn()
                log.info("rollback: %s", label)
            except Exception as e:  # noqa: BLE001
                log.warning("rollback step failed: %s: %s", label, e)
                errors.append(f"{label}: {e}")
        return errors

    def _restore_slideshow(self, tv: TV, prev: dict) -> None:
        if not prev:
            return
        val = str(prev.get("value", "off"))
        minutes = int(val) if val.isdigit() else 0
        # A TV with the slideshow off reports no category; turning it off
        # needs one, so use ours with duration 0 (= "off").
        category = prev.get("category_id") or self.slideshow_category(tv.key)
        tv.set_slideshow(minutes, prev.get("type") == "shuffleslideshow", category)

    def _upload_one(self, tv: TV, slug: str, up: Upload, undo: list | None = None) -> str:
        data = self.prepped_bytes(slug, tv, up)
        cid = tv.upload(data, matte=up.matte, portrait_matte=up.portrait_matte)
        s = self.state.load()
        self.state.tv(s, tv.key)["uploaded"][cid] = {
            "collection": slug, "image": up.image, "key": up.key,
            "at": int(time.time()), "favourite": False}
        self.state.save(s)
        if undo is not None:
            undo.append((f"delete new upload {cid}", lambda: self._undo_upload(tv, cid)))
        if self.favourites_mode(tv.key):
            self._favourite(tv, cid, True, undo)
        return cid

    def _undo_upload(self, tv: TV, cid: str) -> None:
        tv.delete([cid])
        s = self.state.load()
        self.state.tv(s, tv.key)["uploaded"].pop(cid, None)
        self.state.save(s)

    def _mark_adopted(self, tv_key: str, cid: str, slug: str) -> None:
        s = self.state.load()
        rec = self.state.tv(s, tv_key)["adopted"].setdefault(cid, {"favourite": False})
        rec["collection"] = slug
        self.state.save(s)

    def _record_orig_matte(self, tv_key: str, cid: str, matte, portrait) -> None:
        s = self.state.load()
        rec = self.state.tv(s, tv_key)["adopted"].setdefault(cid, {"favourite": False})
        rec.setdefault("orig_matte", matte)
        rec.setdefault("orig_portrait_matte", portrait)
        self.state.save(s)

    def _favourite(self, tv: TV, cid: str, on: bool, undo: list | None = None) -> None:
        """Favourite/unfavourite one of our uploads or an adopted image.
        Refuses anything else."""
        s = self.state.load()
        t = self.state.tv(s, tv.key)
        kind = "uploaded" if cid in t["uploaded"] else "adopted" if cid in t["adopted"] else None
        if kind is None:
            raise ValueError(f"refusing to change favourite on {cid}: not managed by this tool")
        before = bool(t[kind][cid].get("favourite"))
        tv.set_favourite(cid, on)
        s = self.state.load()
        rec = self.state.tv(s, tv.key)[kind].get(cid)
        if rec is not None:
            rec["favourite"] = on
            self.state.save(s)
        if undo is not None and before != on:
            undo.append((f"{'un' if on else ''}favourite {cid}",
                         lambda: self._favourite(tv, cid, before)))

    # ---------- adopt images already on a TV
    def adopt_from_tv(self, slug: str, tv_key: str, content_ids: list[str] | None = None,
                      category: str = "MY-C0002") -> list[dict]:
        """Read-only on the TV: list its images, pull thumbnails as previews,
        and reference them from the collection."""
        tv = self.tvs[tv_key]
        self.lib.get(slug)
        # Only the user's own uploads (MY_...), never Art Store items.
        items = {i["content_id"]: i for i in tv.my_photos()
                 if i.get("category_id", category) == category
                 and str(i.get("content_id", "")).startswith("MY_")}
        wanted = content_ids if content_ids is not None else sorted(items)
        missing = [c for c in wanted if c not in items]
        if missing:
            raise KeyError(f"not on {tv_key}: {', '.join(missing)}")
        try:
            thumbs = tv.thumbnails(wanted)
        except TVError as e:
            log.warning("thumbnails failed (%s); adopting without previews", e)
            thumbs = {}
        out = []
        for cid in wanted:
            it = items[cid]
            out.append(self.lib.adopt(slug, tv_key, cid, preview=thumbs.get(cid),
                                      matte_id=it.get("matte_id"),
                                      portrait_matte_id=it.get("portrait_matte_id")))
        return out

    # ---------- delete adopted images (explicit, confirm-gated; never automatic)
    def adopted_for_delete(self, tv_key: str) -> dict:
        """What 'Delete adopted images' would do on this TV. Local only."""
        s = self.state.load()
        t = self.state.tv(s, tv_key)
        ids = sorted(self.all_adopted_ids(tv_key))
        live = t.get("live_collection")
        blocking = []
        if live:
            try:
                blocking = [a["content_id"] for a in self.lib.adopted(live, tv_key)]
            except KeyError:
                blocking = []
        return {"tv": tv_key, "ids": ids, "live_collection": live,
                "blocked_by_live": sorted(set(blocking) & set(ids))}

    def delete_adopted(self, tv_key: str, confirm: str, expected_ids: list[str]) -> dict:
        """Permanently delete the user's adopted images from one TV.

        Only runs when called with confirm == "DELETE" and the exact id list
        the user was shown. Refuses if the live collection still uses any of
        them (play the replacement first). One art-channel request sequence,
        closed cleanly (tv.delete -> RealTV._call)."""
        if confirm != "DELETE":
            return {"status": "refused", "note": "not confirmed"}
        if not self.writes_allowed_for(tv_key):
            return {"status": "refused", "note": "TV writes are off for this TV"}
        info = self.adopted_for_delete(tv_key)
        if sorted(expected_ids) != info["ids"]:
            return {"status": "refused", "note": "the list changed; review it again"}
        if not info["ids"]:
            return {"status": "done", "deleted": []}
        if info["blocked_by_live"]:
            return {"status": "refused",
                    "note": "the collection playing now still uses these; play another first"}
        tv = self.tvs[tv_key]
        with self._push_lock:
            try:
                tv.delete(info["ids"])
            except TVError as e:
                return {"status": "error", "note": str(e)}
            s = self.state.load()
            t = self.state.tv(s, tv_key)
            for cid in info["ids"]:
                t["adopted"].pop(cid, None)
            self.state.save(s)
            for c in self.lib.list():
                for a in self.lib.adopted(c["slug"], tv_key):
                    if a["content_id"] in info["ids"]:
                        self.lib.unadopt(c["slug"], tv_key, a["content_id"])
        log.info("%s: deleted %d adopted image(s): %s", tv_key, len(info["ids"]), info["ids"])
        return {"status": "done", "deleted": info["ids"]}

    # ---------- show one image now
    def show_now(self, slug: str, image: str, tv_key: str) -> dict:
        if not self.writes_allowed_for(tv_key):
            return {"status": "refused", "note": "TV writes are disabled for this TV."}
        tv = self.tvs[tv_key]
        with self._push_lock:
            adopted = {a["content_id"] for a in self.lib.adopted(slug, tv_key)}
            if image in adopted:
                if not tv.reachable():
                    return {"status": "offline"}
                tv.select(image)
                return {"status": "done", "content_id": image}
            up = next((u for u in self.desired(slug, tv) if u.image == image), None)
            if up is None:
                raise KeyError(image)
            if not tv.reachable():
                return {"status": "offline"}
            s = self.state.load()
            ours = self.state.tv(s, tv_key)["uploaded"]
            on_tv = {item["content_id"] for item in tv.my_photos()}
            cid = next((c for c, r in ours.items() if r.get("key") == up.key and c in on_tv), None)
            if cid is None:
                cid = self._upload_one(tv, slug, up)
            tv.select(cid)
            return {"status": "done", "content_id": cid}

    # ---------- offline queue
    def _enqueue(self, tv_key: str, slug: str, reason: str, now: float | None = None,
                 min_minutes: int = 0) -> None:
        now = time.time() if now is None else now
        s = self.state.load()
        prev = s["queue"].get(tv_key) or {}
        fails = prev.get("fails", 0) + 1 if prev.get("collection") == slug else 1
        s["queue"][tv_key] = {
            "collection": slug, "queued_at": prev.get("queued_at", int(now)) if fails > 1 else int(now),
            "reason": reason, "fails": fails,
            # exponential backoff: 1, 2, 4 ... 60 minutes
            "next_try": now + 60 * max(min_minutes, min(60, 2 ** (fails - 1))),
        }
        self.state.save(s)

    def _dequeue(self, tv_key: str) -> None:
        s = self.state.load()
        if s["queue"].pop(tv_key, None) is not None:
            self.state.save(s)

    def queue(self) -> dict:
        return self.state.load()["queue"]

    def process_queue(self, now: float | None = None) -> dict:
        """Retry queued pushes whose backoff has elapsed, for reachable TVs."""
        now = time.time() if now is None else now
        done = {}
        for tv_key, item in list(self.queue().items()):
            if not self.writes_allowed_for(tv_key):
                continue
            tv = self.tvs.get(tv_key)
            if now < item.get("next_try", 0):
                continue
            if tv is None or not tv.reachable():
                continue
            try:
                self.lib.get(item["collection"])
            except KeyError:
                self._dequeue(tv_key)
                continue
            done[tv_key] = self.push(item["collection"], [tv_key])["results"][tv_key]
        return done


def plan_to_dict(p: TVPlan) -> dict:
    d = asdict(p)
    d["summary"] = p.summary_lines()
    return d
