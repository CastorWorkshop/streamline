"""The app's own pages and the small JSON API behind them. Listens on this Mac only."""
from __future__ import annotations

import json
import logging
import os
import secrets
import subprocess
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from . import art, brand, jobs, layout as layouts, sites, store
from .problems import Problem

log = logging.getLogger("tvkit.server")
UI = Path(__file__).parent / "ui"
DEMO = bool(os.environ.get("TVKIT_DEMO"))
if DEMO:
    from . import demo as tv
else:
    from . import engine as tv


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    token = secrets.token_urlsafe(24)
    app.config["TOKEN"] = token

    @app.before_request
    def guard():
        # Only pages served by this app, on this Mac, may call the API.
        host = (request.host or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return jsonify(ok=False), 403
        if request.path.startswith("/api/") and request.headers.get("X-Token") != token:
            return jsonify(ok=False), 403
        return None

    @app.errorhandler(Problem)
    def on_problem(p: Problem):
        log.info("problem: %s", p)
        return jsonify(ok=False, problem=p.to_dict())

    @app.errorhandler(Exception)
    def on_crash(e: Exception):
        log.exception("unexpected failure")
        return jsonify(ok=False, problem=Problem("unexpected", detail=f"{type(e).__name__}: {e}").to_dict())

    def body() -> dict:
        return request.get_json(silent=True) or {}

    def tv_id() -> str:
        value = str(body().get("tv", ""))
        if not store.tv(value):
            raise Problem("unexpected", detail="That TV is not set up on this Mac any more. Add it again from the first screen.")
        return value

    def public(record: dict) -> dict:
        out = {k: record.get(k) for k in ("id", "host", "name", "model", "year", "frame", "installed", "home", "layout",
                                             "start_screen_done", "settings_done", "width", "height")}
        from .engine import home_outlook
        out["home_outlook"] = home_outlook(record.get("year"))
        out["update"] = bool(record.get("installed")) and record.get("launcher") != brand.VERSION
        out["signed_in"] = tv.has_certs(record["id"])
        return out

    # ---------- pages
    @app.get("/")
    def index():
        html = (UI / "index.html").read_text()
        boot = {"token": token, "brand": brand.as_dict(), "demo": DEMO}
        return html.replace("__BOOT__", json.dumps(boot).replace("</", "<\\/")).replace("__NAME__", brand.NAME)

    @app.get("/ui/<path:name>")
    def ui(name):
        return send_from_directory(UI, name)

    @app.get("/preview/<path:name>")
    def preview(name):
        """The TV home screen itself, for the live preview while choosing tiles."""
        from .engine import launcher_dir
        if name == "index.html":
            # Same page the TV runs, told it is a preview (so it opens nothing and reports nowhere),
            # given four pretend HDMI ports, and handed the layout being edited.
            html = (launcher_dir() / "index.html").read_text()
            before = ('<script>window.FRAME_HOME_PREVIEW=true;try{localStorage.setItem("fh.src.v1",'
                      '\'[{"number":1,"name":"Apple TV"},{"number":2,"name":"PlayStation 5"},{"number":3,"name":""},{"number":4,"name":""}]\')}catch(e){}</script>')
            after = ('<script>try{var c=sessionStorage.getItem("preview.config");'
                     'if(c)window.FRAME_HOME_DEFAULTS=JSON.parse(c)}catch(e){}</script>')
            tag = '<script src="tiles.js"></script>'
            return html.replace(tag, before + tag + after, 1)
        return send_from_directory(launcher_dir(), name)

    # ---------- API
    @app.get("/api/state")
    def state():
        return jsonify(ok=True, my_ip=tv.my_ip(), tvs=[public(r) for r in store.tvs().values()], art=art.status())

    @app.post("/api/discover")
    def discover():
        return jsonify(ok=True, tvs=tv.discover())

    @app.post("/api/look")
    def look():
        return jsonify(ok=True, tv=tv.look(tv.valid_ip(body().get("host"))))

    @app.post("/api/dev-status")
    def dev_status():
        return jsonify(ok=True, **tv.dev_status(tv.valid_ip(body().get("host"))))

    @app.post("/api/connect")
    def connect():
        return jsonify(ok=True, tv=public(tv.connect(tv.valid_ip(body().get("host")))))

    @app.post("/api/sign-in")
    def sign_in():
        target = tv_id()
        job = jobs.start("sign-in", lambda say, cancelled: tv.sign_in(target, cancelled=cancelled))
        return jsonify(ok=True, job=job.to_dict())

    @app.get("/api/jobs/<job_id>")
    def job(job_id):
        found = jobs.get(job_id)
        if not found:
            raise Problem("unexpected", detail="That step is no longer running. Start it again.")
        return jsonify(ok=True, job=found.to_dict())

    @app.post("/api/jobs/<job_id>/cancel")
    def cancel(job_id):
        found = jobs.get(job_id)
        if found:
            found.cancel.set()
        return jsonify(ok=True)

    @app.post("/api/apps")
    def apps():
        target = tv_id()
        record = store.tv(target)
        found = tv.tv_apps(target)
        chosen = record.get("layout") or layouts.default_layout(found, record)
        return jsonify(ok=True, apps=found, layout=layouts.clean(chosen, record), max_apps=layouts.MAX_APPS, max_sites=sites.MAX_SITES)

    @app.post("/api/site")
    def site():
        """Look at a website someone wants as a tile: its name and icon. Only that site is contacted."""
        return jsonify(ok=True, site=sites.look(body().get("url")))

    @app.post("/api/preview-config")
    def preview_config():
        record = store.tv(tv_id())
        return jsonify(ok=True, config=layouts.build_config(layouts.clean(body().get("layout"), record), record, "preview"))

    @app.post("/api/install")
    def install():
        target, chosen = tv_id(), body().get("layout") or {}
        job = jobs.start("install", lambda say, cancelled: public(tv.install(target, chosen, say)))
        return jsonify(ok=True, job=job.to_dict())

    @app.post("/api/open-on-tv")
    def open_on_tv():
        tv.open_on_tv(tv_id())
        return jsonify(ok=True)

    @app.post("/api/confirm-installed")
    def confirm_installed():
        return jsonify(ok=True, tv=public(tv.mark_installed(tv_id())))

    @app.post("/api/remove-old-copy")
    def remove_old_copy():
        tv.remove_old_copy(tv_id())
        return jsonify(ok=True)

    @app.post("/api/home/status")
    def home_status():
        return jsonify(ok=True, home=tv.home_status(tv_id()))

    @app.post("/api/home/apply")
    def home_apply():
        target = tv_id()
        job = jobs.start("home-apply", lambda say, cancelled: tv.home_apply(target, say))
        return jsonify(ok=True, job=job.to_dict())

    @app.post("/api/home/recheck")
    def home_recheck():
        """Read-only re-test of whether a Home-button change would work on this TV now."""
        return jsonify(ok=True, result=tv.home_remap_check(tv_id()))

    @app.post("/api/home/restore")
    def home_restore():
        target, use_default = tv_id(), bool(body().get("use_default"))
        job = jobs.start("home-restore", lambda say, cancelled: tv.home_restore(target, say, use_default=use_default))
        return jsonify(ok=True, job=job.to_dict())

    @app.post("/api/start-screen-done")
    def start_screen_done():
        return jsonify(ok=True, tv=public(store.save_tv(tv_id(), start_screen_done=True)))

    @app.post("/api/settings-done")
    def settings_done():
        """Remember which of the Samsung settings the person has ticked off."""
        done = [str(x)[:40] for x in (body().get("done") or [])][:40]
        return jsonify(ok=True, tv=public(store.save_tv(tv_id(), settings_done=done)))

    @app.post("/api/update-tv")
    def update_tv():
        target = tv_id()
        job = jobs.start("install", lambda say, cancelled: public(tv.update_tv(target, say)))
        return jsonify(ok=True, job=job.to_dict())

    @app.get("/api/app-update")
    def app_update():
        return jsonify(ok=True, update=tv.app_update())

    @app.post("/api/removable")
    def removable():
        return jsonify(ok=True, apps=tv.removable_apps(tv_id()))

    @app.post("/api/remove-apps")
    def remove_apps():
        target, chosen = tv_id(), [str(x) for x in (body().get("apps") or [])][:60]
        job = jobs.start("remove-apps", lambda say, cancelled: tv.remove_apps(target, chosen, say))
        return jsonify(ok=True, job=job.to_dict())

    @app.post("/api/report")
    def report():
        """Save the problem report to Downloads and show it in Finder."""
        path = tv.write_report()
        if not DEMO:
            subprocess.Popen(["open", "-R", str(path)])
        return jsonify(ok=True, name=path.name, folder="Downloads")

    @app.post("/api/uninstall")
    def uninstall():
        target = tv_id()
        job = jobs.start("uninstall", lambda say, cancelled: tv.uninstall(target, say))
        return jsonify(ok=True, job=job.to_dict())

    @app.post("/api/forget")
    def forget():
        store.forget_tv(tv_id())
        return jsonify(ok=True)

    @app.post("/api/find-again")
    def find_again():
        return jsonify(ok=True, tv=public(tv.find_again(tv_id())))

    @app.get("/api/place")
    def place():
        """City search for the weather tile (Open-Meteo, no account). Only the typed name is sent."""
        query = (request.args.get("q") or "").strip()[:60]
        if len(query) < 2:
            return jsonify(ok=True, places=[])
        url = "https://geocoding-api.open-meteo.com/v1/search?count=6&name=" + urllib.parse.quote(query)
        try:
            with urllib.request.urlopen(url, timeout=6) as r:
                results = json.load(r).get("results") or []
        except (OSError, ValueError):
            return jsonify(ok=True, places=[], offline=True)
        return jsonify(ok=True, places=[
            {"place": ", ".join(x for x in (p.get("name"), p.get("admin1"), p.get("country")) if x),
             "lat": p["latitude"], "lon": p["longitude"],
             "unit": "fahrenheit" if p.get("country_code") in ("US", "BS", "KY", "LR", "PW", "FM", "MH") else "celsius"}
            for p in results if "latitude" in p])

    @app.post("/api/art/start")
    def art_start():
        if DEMO:
            return jsonify(ok=True, art=dict(art.status(), running=True, shared=bool(body().get("shared")),
                                             share_url=f"http://{brand.LOCAL_HOST}/" if body().get("shared") else None))
        shared = body().get("shared")
        return jsonify(ok=True, art=art.start(None if shared is None else bool(shared)))

    @app.post("/api/art/keep-running")
    def art_keep_running():
        """Keep the local page running after the window closes (a per-user launch agent), or stop doing so."""
        from . import background
        enabled = bool(body().get("enabled"))
        if DEMO:
            return jsonify(ok=True, art=dict(art.status(), keep_running=enabled))
        if enabled:
            art.stop()                       # free the port for the background copy
            background.set_enabled(True)
        else:
            background.set_enabled(False)
        if store.tvs():
            return jsonify(ok=True, art=art.start())
        return jsonify(ok=True, art=art.status())

    @app.post("/api/open-url")
    def open_url():
        """Open a link in the person's browser. Only our own site, our repo and the art page."""
        url = str(body().get("url", ""))
        allowed = (brand.SITE, brand.HELP, brand.REPO, f"http://127.0.0.1:{art.PORT}/", "https://account.samsung.com")
        if any(url.startswith(prefix) for prefix in allowed):
            webbrowser.open(url)
            return jsonify(ok=True)
        return jsonify(ok=False), 400

    @app.get("/api/details")
    def details():
        """What "Copy details" puts on the clipboard: recent log lines, no secrets."""
        path = store.sub("logs") / "app.log"
        try:
            lines = path.read_text(errors="replace").splitlines()[-60:]
        except OSError:
            lines = []
        return jsonify(ok=True, text=f"{brand.NAME} {brand.VERSION}\n" + "\n".join(lines))

    return app
