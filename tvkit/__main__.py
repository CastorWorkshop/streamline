"""Start the app: a small server on this Mac, shown in its own window.

  python -m tvkit              the app
  python -m tvkit --browser    the same pages in your browser (for development)
  TVKIT_DEMO=1 python -m tvkit --browser    with a pretend TV
"""
from __future__ import annotations

import logging
import socket
import sys
import threading
import webbrowser


def main() -> int:
    from . import art, brand, store
    from .server import create_app

    store.setup_logging()
    log = logging.getLogger("tvkit")
    if "--background" in sys.argv:
        return background_main(log)
    app = create_app()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])

    from waitress.server import create_server
    server = create_server(app, host="127.0.0.1", port=port, threads=8)
    threading.Thread(target=server.run, daemon=True, name="ui-server").start()
    url = f"http://127.0.0.1:{port}/"
    log.info("%s %s on %s", brand.NAME, brand.VERSION, url)

    import os
    if "--no-art" not in sys.argv and not os.environ.get("TVKIT_DEMO"):
        # The local page lives in a windowless copy of the app that macOS keeps running, so it
        # is still there after this window closes. If that is switched off, it runs in here.
        try:
            from . import background
            hosted = background.ensure()
            if store.tvs() and not hosted:
                art.start()
        except Exception as e:  # noqa: BLE001
            log.warning("local page not started: %s", e)

    try:
        if "--browser" in sys.argv or "--headless" in sys.argv:
            if "--browser" in sys.argv:
                webbrowser.open(url)
            print(url, flush=True)
            threading.Event().wait()
        else:
            import webview
            webview.create_window(brand.NAME, url, width=1040, height=780, min_size=(820, 640))
            webview.start()
    except KeyboardInterrupt:
        pass
    finally:
        art.stop()
        server.close()
    return 0


def background_main(log) -> int:
    """No window: serve the local page until macOS stops us, closing TV connections cleanly."""
    import os
    import signal
    import time

    from . import art, background, store
    from .problems import Problem

    art.IN_BACKGROUND = True
    state = store.root() / background.STATE
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())

    def tell(**what):
        store.write_json(state, dict(what, pid=os.getpid(), at=time.time()))

    started = False
    try:
        while not stopping.is_set():
            if not started and store.tvs():
                try:
                    now = art.start()
                    started = True
                    tell(running=True, shared=now["shared"], port80=bool(art._running.get("port80")))
                    log.info("background page running")
                except Problem as p:
                    tell(running=False, problem=p.code)
                    log.warning("background page not started: %s", p.code)
                except Exception as e:  # noqa: BLE001
                    tell(running=False, problem="unexpected")
                    log.warning("background page not started: %s", e)
            elif not started:
                tell(running=False)
            stopping.wait(60 if not started else 3600)
    finally:
        art.stop()
        state.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
