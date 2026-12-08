"""Flask web app. Run with:  python -m arttool  (see README)."""
from __future__ import annotations

import io
import json
import logging
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from flask import (Flask, abort, flash, jsonify, redirect, render_template, request,
                   send_file, url_for)

from .config import load_config
from .library import TYPES, Library
from .prep import check_image, thumbnail
from .push import Pusher, StateStore, plan_to_dict
from .scheduler import DAY_NAMES, Scheduler, describe, parse_schedule
from .tv import TVError, build_tvs

log = logging.getLogger(__name__)

# Named matte colours (RGB) from the TVs' matte list, for the painting preview.
MATTE_COLORS = {
    "black": (34, 34, 33), "neutral": (137, 136, 134), "antique": (224, 219, 210),
    "warm": (231, 231, 223), "polar": (232, 230, 231), "sand": (164, 145, 117),
    "seafoam": (176, 191, 182), "sage": (150, 158, 132), "burgandy": (100, 35, 40),
    "navy": (40, 46, 66), "apricot": (232, 181, 150), "byzantine": (110, 70, 120),
    "lavender": (190, 180, 210), "redorange": (200, 80, 50), "skyblue": (150, 190, 220),
    "turquoise": (60, 160, 160),
}


def matte_css(matte: str) -> dict:
    """Approximate look of a matte id like 'modern_warm' for the preview."""
    if not matte or matte == "none":
        return {"pad": 0, "color": "rgb(0,0,0)"}
    style, _, color = matte.partition("_")
    rgb = MATTE_COLORS.get(color, (230, 228, 222))
    pad = {"modernthin": 4, "modern": 8, "modernwide": 13, "flexible": 8, "shadowbox": 9,
           "panoramic": 8, "triptych": 8, "mix": 8, "squares": 8}.get(style, 8)
    return {"pad": pad, "color": "rgb(%d,%d,%d)" % rgb, "shadow": style == "shadowbox"}


def create_app(cfg: dict | None = None, tvs=None, clock=datetime.now,
               start_background: bool = True) -> Flask:
    cfg = cfg or load_config()
    data_dir = Path(cfg["data_dir"])
    data_dir.mkdir(parents=True, exist_ok=True)

    app = Flask(__name__)
    app.secret_key = "frame-art-tool-local"  # flash messages only; LAN-only app
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024  # 1 GB per request

    settings_path = data_dir / "settings.json"
    try:
        saved = json.loads(settings_path.read_text())
        for t, vals in (saved.get("types") or {}).items():
            if t in cfg["types"]:
                cfg["types"][t].update({k: v for k, v in vals.items()
                                        if k in ("brightness", "color_temperature")})
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    def load_ui_settings() -> dict:
        try:
            return json.loads(settings_path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def save_ui_settings(**fields) -> None:
        d = load_ui_settings()
        d.update(fields)
        tmp = settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2))
        tmp.replace(settings_path)

    lib = Library(data_dir)
    state = StateStore(data_dir)
    tvs = tvs if tvs is not None else build_tvs(cfg)
    pusher = Pusher(cfg, lib, tvs, state)
    scheduler = Scheduler(lib, pusher, state, clock=clock)
    from .inbox import Inbox
    inbox = Inbox(cfg.get("inbox_dir") or (data_dir / "inbox"), lib, data_dir, pusher,
                  manifest_roots=cfg.get("collections_dirs") or [])
    app.extensions["arttool"] = {"cfg": cfg, "lib": lib, "state": state, "tvs": tvs,
                                 "pusher": pusher, "scheduler": scheduler, "inbox": inbox}

    status_cache: dict = {"at": 0, "data": None}
    status_lock = threading.Lock()

    def tv_status(key):
        """REST only (port 8001). The TVs page never opens the art channel:
        that's reserved for explicit actions (Make live, Show now) and
        scheduled swaps. Art details shown are the last ones seen."""
        tv = tvs[key]
        out = {"key": key, "name": tv.name, "resolution": f"{tv.width}x{tv.height}",
               "online": False}
        try:
            info = tv.device_info()
            out["online"] = True
            out["model"] = info.get("modelName")
            out["power"] = info.get("PowerState")
        except TVError as e:
            out["error"] = str(e)
        art = dict(getattr(tv, "art_state", None) or {})
        until = art.get("blocked_until")
        if until and until > time.time():
            out["art_blocked"] = ("art service not answering, leave it alone "
                                  f"(no attempts until {time.strftime('%H:%M', time.localtime(until))})")
        last = art.get("last_status") or {}
        out["last_seen"] = last.get("at")
        for k in ("artmode", "current", "slideshow", "settings"):
            if k in last:
                out[k] = last[k]
        out["art_last_ok"] = art.get("last_ok")
        out["art_last_error"] = art.get("last_error")
        return out

    # Status polling is deliberately lazy: at most one poll of the TVs per
    # STATUS_TTL seconds (a manual refresh may poll after MIN_REFRESH), only
    # one poll in flight, and none while a push is talking to the TVs.
    STATUS_TTL, MIN_REFRESH = 60, 15
    poll_lock = threading.Lock()

    def all_status(force=False):
        with status_lock:
            age = time.time() - status_cache["at"]
            cached = status_cache["data"]
        fresh_enough = age < (MIN_REFRESH if force else STATUS_TTL)
        if cached and (fresh_enough or pusher._push_lock.locked()):
            return cached
        if not poll_lock.acquire(blocking=False):
            # Another request is already polling; don't pile on.
            if cached:
                return cached
            poll_lock.acquire()
            poll_lock.release()
            return status_cache["data"] or {}
        try:
            with ThreadPoolExecutor(max(1, len(tvs))) as ex:   # one thread per TV
                data = dict(zip(tvs, ex.map(tv_status, tvs)))
        finally:
            poll_lock.release()
        s = state.load()
        for k, d in data.items():
            t = s["tvs"].get(k, {})
            d["live_collection"] = t.get("live_collection")
            d["last_push"] = t.get("last_push")
            d["ours"] = len(t.get("uploaded", {}))
            d["queued"] = s["queue"].get(k)
            d["checked_at"] = int(time.time())
            stats = getattr(tvs[k], "stats", None)
            if stats:
                d["link"] = dict(stats)
        with status_lock:
            status_cache.update(at=time.time(), data=data)
        return data

    @app.context_processor
    def inject():
        return {"cfg": cfg, "writes_allowed": pusher.writes_allowed, "tvs": tvs,
                "describe": describe, "DAY_NAMES": DAY_NAMES, "TYPES": TYPES}

    def get_coll(slug):
        try:
            return lib.get(slug)
        except KeyError:
            abort(404)

    # ---------------- pages
    def cover_url(c):
        if c["images"]:
            return url_for("thumb", slug=c["slug"], name=c["images"][0])
        ad = [a for a in lib.adopted(c["slug"]) if a.get("file")]
        if ad:
            return url_for("adopted_thumb", slug=c["slug"], tv_key=ad[0]["tv"],
                           cid=ad[0]["content_id"])
        return None

    def user_made(c):
        return not str(c.get("source") or "").startswith(("manifest:", "folder:"))

    def now_showing():
        """From local state only (what this tool last put on each TV)."""
        s = state.load()
        out = []
        for k, tv in tvs.items():
            t = s["tvs"].get(k, {})
            item = {"key": k, "name": tv.name, "label": "Nothing from this app yet",
                    "img": None, "sub": ""}
            sh = t.get("showing") or {}
            live = t.get("live_collection")
            try:
                if sh.get("image") and sh.get("slug"):
                    lib.original_path(sh["slug"], sh["image"])
                    c = lib.get(sh["slug"])
                    cap = (lib.image_meta(sh["slug"], sh["image"]).get("caption") or {})
                    item.update(img=url_for("thumb", slug=sh["slug"], name=sh["image"]),
                                label=cap.get("title") or sh["image"],
                                sub=f"Single image from {c['name']}")
                elif live:
                    c = lib.get(live)
                    item.update(img=cover_url(c), label=c["name"], slug=live,
                                sub=f"Slideshow · every {c.get('interval_minutes', 15)} min"
                                    + (" · shuffled" if c.get("shuffle", True) else ""))
            except KeyError:
                pass
            out.append(item)
        return out

    @app.get("/")
    def index():
        cols = [c for c in lib.list() if not c.get("hidden_collection")]
        for c in cols:
            c["cover"] = cover_url(c)
            c["count"] = len(c["images"]) + len(lib.adopted(c["slug"]))
        return render_template("index.html", collections=cols, showing=now_showing())

    @app.get("/status")
    def status_page():
        return redirect(url_for("settings") + "#tvs")

    @app.get("/settings")
    def settings():
        info = {k: pusher.adopted_for_delete(k) for k in tvs}
        previews = {}
        for k in tvs:
            previews[k] = []
            for c in lib.list():
                for a in lib.adopted(c["slug"], k):
                    if a.get("file"):
                        previews[k].append(url_for("adopted_thumb", slug=c["slug"], tv_key=k,
                                                   cid=a["content_id"]))
        cols = lib.list()
        first = cols[0] if cols else {}
        hidden_cols = [c for c in cols if c.get("hidden_collection")]
        return render_template("settings.html", adopted=info, previews=previews,
                               hidden_cols=hidden_cols,
                               interval=first.get("interval_minutes", 15),
                               shuffle=first.get("shuffle", True), types=cfg["types"],
                               inbox_dirs=[str(r) for r, _ in inbox.roots])

    @app.post("/settings")
    def save_settings():
        f = request.form
        if "interval" in f:
            iv = max(1, int(f.get("interval") or 15))
            sh = f.get("shuffle") == "on"
            for c in lib.list():
                lib.update(c["slug"], interval_minutes=iv, shuffle=sh)
        saved_types = {}
        for t in TYPES:
            vals = {}
            for k in ("brightness", "color_temperature"):
                v = f.get(f"{t}_{k}")
                if v not in (None, ""):
                    vals[k] = max(-5 if k == "color_temperature" else 0,
                                  min(10 if k == "brightness" else 5, int(v)))
            if vals:
                cfg["types"][t].update(vals)
                saved_types[t] = {k: cfg["types"][t][k] for k in ("brightness", "color_temperature")}
        if saved_types:
            save_ui_settings(types=saved_types)
        flash("Saved. Picture settings apply the next time a collection plays.")
        return redirect(url_for("settings"))

    @app.post("/tv/<tv_key>/delete-adopted")
    def delete_adopted(tv_key):
        if tv_key not in tvs:
            abort(404)
        ids = [x for x in request.form.get("ids", "").split(",") if x]
        res = pusher.delete_adopted(tv_key, request.form.get("confirm", "").strip(), ids)
        if res["status"] == "done":
            flash(f"Deleted {len(res['deleted'])} image(s) from {tvs[tv_key].name}.")
        else:
            flash(f"Nothing deleted from {tvs[tv_key].name}: {res.get('note')}.")
        return redirect(url_for("settings") + "#delete")

    @app.post("/collections")
    def create_collection():
        name = request.form.get("name", "").strip()
        ctype = request.form.get("type", "photo")
        if not name or ctype not in TYPES:
            flash("Give the collection a name and a type.")
            return redirect(url_for("index"))
        slug = lib.create(name, ctype, int(request.form.get("interval", 15) or 15),
                          request.form.get("shuffle", "on") == "on")
        return redirect(url_for("collection", slug=slug))

    @app.get("/c/<slug>")
    def collection(slug):
        coll = get_coll(slug)
        sched = parse_schedule(coll.get("schedule"))
        info_added = set(lib.get(slug).get("added") or [])
        return render_template("collection.html", c=coll, meta=lib.meta(slug),
                               adopted=lib.adopted(slug), user_made=user_made(coll),
                               hidden=lib.hidden(slug), added=info_added,
                               sched_days=sched[0] if sched else [],
                               sched_start=f"{sched[1]:02d}:{sched[2]:02d}" if sched else "",
                               live={k: state.load()["tvs"].get(k, {}).get("live_collection")
                                     for k in tvs})

    @app.post("/c/<slug>/settings")
    def collection_settings(slug):
        get_coll(slug)
        f = request.form
        fields = {
            "name": f.get("name", "").strip() or slug,
            "type": f.get("type"),
            "interval_minutes": int(f.get("interval", 15) or 15),
            "shuffle": f.get("shuffle") == "on",
        }
        days = [int(d) for d in f.getlist("days")]
        start = f.get("start", "").strip()
        sched = {"days": days, "start": start} if days and start else None
        if sched and not parse_schedule(sched):
            flash("Schedule ignored: pick at least one day and a time like 06:30.")
            sched = None
        fields["schedule"] = sched
        matte = f.get("matte", "").strip().lower()
        fields["matte"] = None if matte in ("", "default") else matte
        try:
            lib.update(slug, **fields)
        except ValueError as e:
            flash(str(e))
        flash("Saved.")
        return redirect(url_for("collection", slug=slug))

    @app.post("/c/<slug>/upload")
    def upload(slug):
        get_coll(slug)
        added, errors = [], []
        for fs in request.files.getlist("files"):
            if not fs or not fs.filename:
                continue
            try:
                name = lib.add_image(slug, fs.filename, fs.read(), mark_added=True)
            except ValueError as e:
                errors.append(str(e))
                continue
            path = lib.original_path(slug, name)
            try:
                check_image(path)
            except ValueError as e:   # not an image, or too big to handle safely
                path.unlink(missing_ok=True)
                errors.append(f"{fs.filename}: {e}")
                continue
            added.append(name)
        if added:   # previews + per-TV prep in the background (local work only)
            def warm(names=list(added)):
                for n in names:
                    try:
                        inbox._warm(slug, n)
                    except Exception:  # noqa: BLE001
                        log.exception("prep after upload failed: %s", n)
            threading.Thread(target=warm, daemon=True).start()
        if request.accept_mimetypes.best == "application/json" or request.args.get("json"):
            return jsonify({"added": added, "errors": errors})
        flash(f"Added {len(added)} image(s)." + (f" Skipped: {'; '.join(errors)}" if errors else ""))
        return redirect(url_for("collection", slug=slug))

    @app.get("/c/<slug>/thumb/<path:name>")
    def thumb(slug, name):
        size = 1600 if request.args.get("size") == "large" else 480
        try:
            p = thumbnail(lib.original_path(slug, name), data_dir / "cache", size)
        except KeyError:
            abort(404)
        return send_file(p, mimetype="image/jpeg", max_age=3600)

    @app.get("/c/<slug>/adopted/<tv_key>/<cid>.jpg")
    def adopted_thumb(slug, tv_key, cid):
        try:
            p = lib.adopted_preview_path(slug, tv_key, cid)
        except KeyError:
            abort(404)
        return send_file(p, mimetype="image/jpeg", max_age=3600)

    @app.post("/c/<slug>/adopt")
    def adopt(slug):
        get_coll(slug)
        tv_key = request.form.get("tv")
        if tv_key not in tvs:
            abort(400)
        try:
            recs = pusher.adopt_from_tv(slug, tv_key)
            flash(f"Added {len(recs)} of your images already on {tvs[tv_key].name}. "
                  "They stay on the TV and are never deleted by this tool.")
        except TVError as e:
            flash(f"Couldn't read {tvs[tv_key].name}: {e}. Is it in Art Mode?")
        return redirect(url_for("collection", slug=slug))

    @app.post("/c/<slug>/unadopt/<tv_key>/<cid>")
    def unadopt(slug, tv_key, cid):
        get_coll(slug)
        lib.unadopt(slug, tv_key, cid)
        flash(f"{cid} is no longer part of this collection (it stays on the TV).")
        return redirect(url_for("collection", slug=slug))

    @app.get("/c/<slug>/edit/<path:name>")
    def edit(slug, name):
        coll = get_coll(slug)
        if name not in coll["images"]:
            abort(404)
        m = lib.image_meta(slug, name)
        tconf = pusher.type_conf(coll)
        return render_template("edit.html", c=coll, name=name,
                               focus=m.get("focus") or [0.5, 0.5],
                               matte=tconf.get("matte"), mcss=matte_css(tconf.get("matte")))

    @app.post("/c/<slug>/focus/<path:name>")
    def set_focus(slug, name):
        body = request.get_json(silent=True) or request.form
        try:
            lib.set_focus(slug, name, float(body["x"]), float(body["y"]))
        except (KeyError, ValueError):
            abort(400)
        return jsonify({"ok": True})

    @app.get("/c/<slug>/preview/<tv_key>/<path:name>")
    def preview(slug, tv_key, name):
        get_coll(slug)
        tv = tvs.get(tv_key)
        if tv is None:
            abort(404)
        up = next((u for u in pusher.desired(slug, tv) if u.image == name), None)
        if up is None:
            abort(404)
        data = pusher.prepped_bytes(slug, tv, up)
        return send_file(io.BytesIO(data), mimetype="image/jpeg", max_age=0)

    def live_on(slug):
        st = state.load()
        return [tvs[k].name for k in tvs if st["tvs"].get(k, {}).get("live_collection") == slug]

    @app.post("/c/<slug>/remove/<path:name>")
    @app.post("/c/<slug>/hide/<path:name>")
    def hide(slug, name):
        """Remove = hide from this collection (undoable). Never deletes files,
        never writes to a watched source folder, never pushes by itself."""
        get_coll(slug)
        try:
            lib.set_hidden(slug, name, True)
        except KeyError:
            abort(404)
        live = live_on(slug)
        msg = "Removed." + (f" Press Play to update {' and '.join(live)}." if live else "")
        if request.args.get("json"):
            return jsonify({"ok": True, "message": msg, "hidden": len(lib.hidden(slug))})
        flash(msg)
        return redirect(url_for("collection", slug=slug))

    @app.post("/c/<slug>/delete")
    def delete_collection(slug):
        """User-made: move to the app's trash folder. Folder/curated: hide in
        the app (the source folder is never touched). Never contacts a TV."""
        coll = get_coll(slug)
        if request.form.get("confirm") != slug:
            abort(400)
        if user_made(coll):
            lib.trash(slug)
            flash(f"Deleted {coll['name']}. Its files are in the app's trash folder.")
        else:
            lib.update(slug, hidden_collection=True)
            flash(f"Hid {coll['name']}. Restore it from Settings.")
        return redirect(url_for("index"))

    @app.post("/c/<slug>/restore-collection")
    def restore_collection(slug):
        get_coll(slug)
        lib.update(slug, hidden_collection=False)
        flash("Restored.")
        return redirect(url_for("collection", slug=slug))

    @app.post("/c/<slug>/unhide/<path:name>")
    def unhide(slug, name):
        get_coll(slug)
        try:
            lib.set_hidden(slug, name, False)
        except KeyError:
            abort(404)
        if request.args.get("json"):
            return jsonify({"ok": True, "hidden": len(lib.hidden(slug))})
        flash("Restored.")
        return redirect(url_for("collection", slug=slug))

    @app.post("/c/<slug>/caption/<path:name>")
    def set_caption(slug, name):
        get_coll(slug)
        if name not in lib.all_images(slug):
            abort(404)
        if not lib.is_added(slug, name):
            abort(403)   # captions of folder items come from the curator's manifest
        f = request.get_json(silent=True) or request.form
        cap = {k: str(f.get(k, "")).strip()[:200] for k in ("title", "artist", "year")}
        lib.set_caption(slug, name, {k: v for k, v in cap.items() if v} or None)
        return jsonify({"ok": True, "caption": cap})

    @app.post("/c/<slug>/push")
    def push(slug):
        get_coll(slug)
        dry = request.form.get("dry_run") == "1"
        targets = request.form.getlist("tv") or None
        result = pusher.push(slug, targets, dry_run=dry)
        status_cache["at"] = time.time() - STATUS_TTL + MIN_REFRESH  # re-read soon, not now
        return render_template("push_result.html", c=lib.get(slug), result=result)

    jobs: dict = {}

    def plain_result(tv_name, res, ok_text="Playing"):
        st = res.get("status")
        if st == "done":
            return f"{ok_text} on {tv_name}."
        if st in ("queued", "offline"):
            return f"{tv_name} isn't reachable right now; it'll be retried automatically."
        if st == "refused":
            return f"{tv_name}: {res.get('note') or 'not allowed'}."
        note = res.get("note") or res.get("error") or "something went wrong"
        if "art service" in str(note):
            return f"{tv_name}'s art service isn't answering. Leave it for a while and try again."
        return f"{tv_name}: {note}"

    def default_target() -> str:
        t = load_ui_settings().get("play_target")
        return t if t in list(tvs) + ["both"] else "both"

    def parse_targets() -> list[str] | None:
        """A TV key or 'both' (form 'target'), or repeated 'tv'.
        Only the chosen TVs are contacted; others are left untouched."""
        body = request.get_json(silent=True) or {}
        target = request.form.get("target") or body.get("target")
        keys = request.form.getlist("tv") or body.get("tvs") or []
        if target:
            keys = list(tvs) if target == "both" else [target]
        keys = [k for k in keys if k in tvs]
        return keys or None

    @app.context_processor
    def inject_target():
        return {"play_target": default_target(),
                "tvs_names": {k: tv.name for k, tv in tvs.items()}}

    @app.post("/c/<slug>/play")
    def play(slug):
        get_coll(slug)
        job_id = f"{slug}-{int(time.time() * 1000)}"
        keys = parse_targets()
        if keys is None:
            t = default_target()
            keys = list(tvs) if t == "both" else [t]
        else:
            save_ui_settings(play_target="both" if len(keys) == len(tvs) and len(tvs) > 1
                             else keys[0])
        job = {"slug": slug, "done": False, "at": int(time.time()), "steps": [
            {"tv": k, "name": tvs[k].name, "state": "waiting", "message": ""} for k in keys]}
        jobs[job_id] = job

        def run():
            for step in job["steps"]:
                step["state"] = "running"
                step["message"] = f"Sending to {step['name']}…"
                try:
                    res = pusher.push(slug, [step["tv"]])["results"].get(step["tv"], {})
                except Exception as e:  # noqa: BLE001
                    res = {"status": "error", "note": str(e)}
                step["state"] = "ok" if res.get("status") == "done" else "problem"
                step["message"] = plain_result(step["name"], res)
                if res.get("status") == "done":
                    st = state.load()
                    state.tv(st, step["tv"]).pop("showing", None)
                    state.save(st)
            job["done"] = True

        threading.Thread(target=run, daemon=True, name=f"play-{slug}").start()
        return jsonify({"job": job_id, **job})

    @app.get("/api/job/<job_id>")
    def job_status(job_id):
        job = jobs.get(job_id)
        if not job:
            abort(404)
        return jsonify(job)

    @app.post("/c/<slug>/show/<path:name>")
    def show_now(slug, name):
        get_coll(slug)
        keys = parse_targets()
        if not keys:
            abort(400)
        results, messages = {}, []
        for tv_key in keys:   # one TV at a time; untargeted TVs aren't contacted
            try:
                res = pusher.show_now(slug, name, tv_key)
            except TVError as e:
                res = {"status": "error", "note": str(e)}
            except KeyError:
                abort(404)
            if res.get("status") == "done":
                st = state.load()
                state.tv(st, tv_key)["showing"] = {"slug": slug, "image": name, "at": int(time.time())}
                state.save(st)
            results[tv_key] = res
            messages.append(plain_result(tvs[tv_key].name, res, "Showing it"))
        if request.args.get("json"):
            ok = all(r.get("status") == "done" for r in results.values())
            return jsonify({"status": "done" if ok else "problem", "results": results,
                            "message": " ".join(messages)})
        flash(" ".join(messages))
        return redirect(url_for("collection", slug=slug))

    @app.get("/launcher")
    def launcher():
        # Hook: the TV launcher / HDMI tile editor will live here later.
        # It is owned by a separate project (../launcher); nothing is done here yet.
        return render_template("launcher.html")

    # ---------------- JSON API
    @app.get("/api/status")
    def api_status():
        return jsonify({"tvs": all_status(force=request.args.get("refresh") == "1"),
                        "busy": pusher._push_lock.locked(),
                        "writes_allowed": pusher.writes_allowed,
                        "schedule": scheduler.status(), "queue": pusher.queue()})

    @app.get("/api/collections")
    def api_collections():
        return jsonify(lib.list())

    @app.get("/api/plan/<slug>")
    def api_plan(slug):
        get_coll(slug)
        return jsonify([plan_to_dict(p) for p in pusher.plan(slug)])

    @app.get("/healthz")
    def healthz():
        return "ok"

    # ---------------- export / backup
    @app.get("/export")
    def export():
        exports = data_dir / "exports"
        exports.mkdir(exist_ok=True)
        for old in exports.glob("*.zip"):  # keep the folder from growing
            if time.time() - old.stat().st_mtime > 3600:
                old.unlink(missing_ok=True)
        tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False, dir=exports)
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:  # JPEGs don't compress
            coll_root = data_dir / "collections"
            for p in sorted(coll_root.rglob("*")):
                if p.is_file() and not p.name.endswith(".tmp"):
                    z.write(p, Path("collections") / p.relative_to(coll_root))
            if state.path.exists():
                z.write(state.path, "state.json")
        tmp.close()
        name = f"frame-art-backup-{datetime.now():%Y%m%d-%H%M}.zip"
        return send_file(tmp.name, mimetype="application/zip", as_attachment=True,
                         download_name=name)

    @app.get("/api/progress")
    def api_progress():
        """Per TV: the latest Play job's progress (local state only, no TV contact).
        {tv: {name, running, phase, slug, collection, done, total, message}}"""
        out = {}
        for k, tv in tvs.items():
            step, job = None, None
            for j in sorted(jobs.values(), key=lambda j: j.get("at", 0)):
                for st in j["steps"]:
                    if st["tv"] == k:
                        step, job = st, j
            p = {"name": tv.name, "running": False}
            if step:
                live = pusher.progress.get(k) or {}
                fresh = live.get("slug") == job["slug"] and live.get("at", 0) >= job.get("at", 0)
                p.update(slug=job["slug"], running=step["state"] in ("waiting", "running"),
                         done=live.get("done", 0) if fresh else 0,
                         total=live.get("total", 0) if fresh else 0,
                         phase=("waiting" if step["state"] == "waiting" else
                                (live.get("phase") if fresh else "starting")
                                if step["state"] == "running" else step["state"]),
                         message=step["message"] if step["state"] in ("ok", "problem") else "")
                try:
                    p["collection"] = lib.get(job["slug"])["name"]
                except KeyError:
                    p["collection"] = job["slug"]
            out[k] = p
        return jsonify(out)

    @app.get("/api/inbox")
    def api_inbox():
        return jsonify({"dir": str(inbox.root), "last_scan": inbox.last_scan})

    if start_background:
        scheduler.start(interval=60)
        inbox.start(interval=cfg.get("inbox_interval", 30))

    return app
