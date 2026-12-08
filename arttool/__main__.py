"""Entry point:  python -m arttool [--config path] [--port N] [--dev]

Also has a small CLI for checks without the web UI:
  python -m arttool status              # read-only status of each TV
  python -m arttool plan <collection>   # dry-run plan for a push
  python -m arttool adopt <collection> --tv <key> [--ids MY_F0028,...]
                                        # reference images already on a TV (read-only)
  python -m arttool push <collection> --tv <key> [--dry-run] [--no-queue]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import load_config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="arttool")
    ap.add_argument("--config", help="path to a JSON config file")
    ap.add_argument("--port", type=int)
    ap.add_argument("--host")
    ap.add_argument("--dev", action="store_true", help="Flask dev server with reload")
    ap.add_argument("--no-scheduler", action="store_true")
    ap.add_argument("command", nargs="?", choices=["serve", "status", "plan", "adopt", "push", "inbox"],
                    default="serve")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--tv", action="append", help="TV key (repeatable); default all")
    ap.add_argument("--ids", help="comma-separated content_ids for adopt")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-queue", action="store_true", help="don't queue a retry on failure")
    ap.add_argument("--create", choices=["painting", "photo"],
                    help="adopt: create the collection with this type if missing")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("samsungtvws").setLevel(logging.WARNING)
    cfg = load_config(a.config)
    if a.port:
        cfg["port"] = a.port
    if a.host:
        cfg["host"] = a.host

    if a.command == "inbox":
        from pathlib import Path

        from .inbox import Inbox
        from .library import Library
        from .push import Pusher, StateStore
        from .tv import build_tvs

        lib = Library(cfg["data_dir"])
        pusher = Pusher(cfg, lib, build_tvs(cfg), StateStore(cfg["data_dir"]))
        inbox = Inbox(cfg["inbox_dir"], lib, Path(cfg["data_dir"]), pusher,
                      manifest_roots=cfg.get("collections_dirs") or [])
        print("watching:", [str(r) for r, _ in inbox.roots])
        print(json.dumps(inbox.scan(), indent=2))
        return 0

    if a.command in ("status", "plan", "adopt", "push"):
        from .library import Library
        from .push import Pusher, StateStore
        from .tv import TVError, build_tvs

        tvs = build_tvs(cfg)
        if a.command == "status":
            for key, tv in tvs.items():
                print(f"== {tv.name} ({key}, {tv.host})")
                try:
                    info = tv.device_info()
                    print(f"  reachable: model {info.get('modelName')}, power {info.get('PowerState')}")
                    st = tv.art_status()
                    print("  " + json.dumps(st, default=str)[:800])
                except TVError as e:
                    print(f"  unavailable: {e}")
            return 0
        if not a.arg:
            print(f"usage: python -m arttool {a.command} <collection-slug>")
            return 2
        lib = Library(cfg["data_dir"])
        pusher = Pusher(cfg, lib, tvs, StateStore(cfg["data_dir"]))
        if a.command == "plan":
            for p in pusher.plan(a.arg, a.tv):
                print("\n".join(p.summary_lines()))
            return 0
        if a.command == "adopt":
            from .library import slugify
            slug = slugify(a.arg)
            try:
                lib.get(slug)
            except KeyError:
                if not a.create:
                    print(f"no collection '{slug}' (use --create painting|photo)")
                    return 2
                slug = lib.create(a.arg, a.create)
            ids = a.ids.split(",") if a.ids else None
            for tv_key in (a.tv or list(cfg["tvs"])[:1]):
                recs = pusher.adopt_from_tv(slug, tv_key, ids)
                print(f"{tv_key}: adopted {len(recs)} into '{slug}': "
                      + ", ".join(f"{r['content_id']}{'' if r['file'] else ' (no preview)'}" for r in recs))
            return 0
        res = pusher.push(a.arg, a.tv, dry_run=a.dry_run, queue_on_failure=not a.no_queue)
        if res.get("note"):
            print(res["note"])
        for key, r in res["results"].items():
            print(f"[{key}] {r['status']}" + (f": {r.get('error')}" if r.get("error") else ""))
            if "rolled_back" in r:
                print(f"  rolled back: {r['rolled_back']} {r.get('rollback_errors') or ''}")
            print("\n".join(r["plan"]))
        return 0 if all(r["status"] in ("done", "dry-run") for r in res["results"].values()) else 1

    from .app import create_app

    app = create_app(cfg, start_background=not a.no_scheduler)
    if a.dev:
        app.run(host=cfg["host"], port=cfg["port"], debug=True, use_reloader=False)
    else:
        from waitress import serve

        logging.info("Frame art tool on http://%s:%s (TV writes %s)", cfg["host"], cfg["port"],
                     "ENABLED" if cfg.get("allow_tv_writes") else "disabled")
        import signal

        from .tv import close_all

        def shutdown(signum, frame):  # noqa: ARG001
            # Close TV connections with a proper WebSocket close frame before
            # exiting; never leave the TV with a half-open client.
            logging.info("signal %s: closing TV connections", signum)
            close_all()
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, shutdown)
        signal.signal(signal.SIGINT, shutdown)
        import socket

        ports = [int(cfg["port"])]
        for p in cfg.get("extra_ports") or []:
            p = int(p)
            if p in ports:
                continue
            s = socket.socket()
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((cfg["host"], p))
                ports.append(p)
            except OSError as e:
                logging.warning("not listening on port %d: %s", p, e)
            finally:
                s.close()
        listen = " ".join(f"{cfg['host']}:{p}" for p in ports)
        logging.info("listening on %s", listen)
        serve(app, listen=listen, threads=8)
    return 0


if __name__ == "__main__":
    sys.exit(main())
