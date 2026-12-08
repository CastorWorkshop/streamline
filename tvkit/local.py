"""The "Home screen" page of the local site (http://tv.local/home).

Lets anyone at home change which apps are on the TV's home screen, from a phone or laptop,
while the app is running on this Mac. It reuses the same engine as the setup screens: saving
rebuilds the home screen for that TV, signs it, and sends it over.

Like the art page, it has no password. It is only reachable from other devices when the
person has switched sharing on, and it can only do what is on the page: choose tiles and
send them to a TV that is already set up.
"""
from __future__ import annotations

import os
from pathlib import Path

from flask import Blueprint, Flask, jsonify, redirect, request

from . import brand, jobs, layout as layouts, store
from .problems import Problem

UI = Path(__file__).parent / "ui"
if os.environ.get("TVKIT_DEMO"):
    from . import demo as tv
else:
    from . import engine as tv


def blueprint() -> Blueprint:
    bp = Blueprint("homescreen", __name__)

    def problem(p: Problem):
        return jsonify(ok=False, problem=p.to_dict())

    def record():
        found = store.tv(str((request.get_json(silent=True) or {}).get("tv", "")))
        if not found:
            raise Problem("unexpected", detail="That TV is no longer set up on the Mac. Reload this page.")
        return found

    @bp.errorhandler(Problem)
    def on_problem(p):
        return problem(p)

    @bp.get("/home")
    def page():
        html = (UI / "home.html").read_text()
        return html.replace("__NAME__", brand.NAME).replace("__HELP__", brand.HELP)

    @bp.get("/home/wordmark.svg")
    def wordmark():
        return (UI / "wordmark.svg").read_text(), 200, {"Content-Type": "image/svg+xml"}

    @bp.get("/home/api/tvs")
    def tvs():
        return jsonify(ok=True, max_apps=layouts.MAX_APPS, tvs=[
            {"id": r["id"], "name": r.get("name") or r.get("model"), "model": r.get("model"), "frame": bool(r.get("frame")),
             "installed": bool(r.get("installed")), "ready": bool(r.get("installed")) and tv.has_certs(r["id"])}
            for r in store.tvs().values()])

    @bp.post("/home/api/apps")
    def apps():
        r = record()
        found = tv.tv_apps(r["id"])
        chosen = r.get("layout") or layouts.default_layout(found, r)
        return jsonify(ok=True, apps=found, layout=layouts.clean(chosen, r), frame=bool(r.get("frame")))

    @bp.post("/home/api/save")
    def save():
        r = record()
        chosen = (request.get_json(silent=True) or {}).get("layout") or {}
        # The watcher choice belongs to setup on the Mac; keep whatever was chosen there.
        chosen["watcher"] = bool((r.get("layout") or {}).get("watcher"))
        target = r["id"]
        job = jobs.start("install", lambda say, cancelled: bool(tv.install(target, chosen, say)))
        return jsonify(ok=True, job=job.to_dict())

    @bp.get("/home/api/job/<job_id>")
    def job(job_id):
        found = jobs.get(job_id)
        if not found or found.kind != "install":
            raise Problem("unexpected", detail="That step is no longer running. Press Send to TV again.")
        return jsonify(ok=True, job=found.to_dict())

    return bp


def bare_app() -> Flask:
    """The local site when no Frame is set up: just the Home screen page."""
    app = Flask(__name__, static_folder=None)
    app.register_blueprint(blueprint())

    @app.get("/")
    def index():
        return redirect("/home")

    return app
