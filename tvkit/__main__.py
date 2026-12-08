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

    if store.tvs() and "--no-art" not in sys.argv:
        try:
            art.start()
        except Exception as e:  # noqa: BLE001
            log.warning("art page not started: %s", e)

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


if __name__ == "__main__":
    sys.exit(main())
