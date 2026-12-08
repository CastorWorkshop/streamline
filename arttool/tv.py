"""TV access with hard timeouts.

The Frame's art service only attaches to the websocket channel while the TV is
in Art Mode (or at least awake with the art app loaded). Otherwise the TV
accepts the connection and then never answers, and samsungtvws waits forever.
So every call here runs in a worker thread with a hard deadline; on timeout we
close the socket to unstick the thread and report the TV as unavailable.

`TV` is the interface the rest of the app uses. `RealTV` talks to the TV via
samsungtvws; tests use a fake with the same methods.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from typing import Any, Callable

log = logging.getLogger(__name__)


class TVError(Exception):
    """A TV call failed (unreachable, art service not answering, error reply)."""


class TVTimeout(TVError):
    pass


def run_with_deadline(fn: Callable[[], Any], timeout: float,
                      on_timeout: Callable[[], None] | None = None) -> Any:
    """Run fn() in a daemon thread; raise TVTimeout if it exceeds `timeout`."""
    box: dict = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001 - re-raised in caller
            box["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        if on_timeout:
            try:
                on_timeout()
            except Exception:  # noqa: BLE001
                pass
        raise TVTimeout(f"timed out after {timeout:.0f}s")
    if "error" in box:
        err = box["error"]
        if isinstance(err, TVError):
            raise err
        raise TVError(f"{type(err).__name__}: {err}") from err
    return box.get("value")


class TV:
    """Interface. All methods may raise TVError."""

    key: str
    name: str
    width: int
    height: int

    # --- reads
    def reachable(self) -> bool: ...
    def device_info(self) -> dict: ...
    def artmode(self) -> str: ...
    def current(self) -> dict: ...
    def my_photos(self) -> list[dict]: ...
    def slideshow(self) -> dict: ...
    def settings(self) -> dict: ...
    def thumbnails(self, content_ids: list[str]) -> dict[str, bytes]: ...
    def art_status(self) -> dict:
        """artmode/current/slideshow/settings in one go (default: separate calls)."""
        return {"artmode": self.artmode(), "current": self.current(),
                "slideshow": self.slideshow(), "settings": self.settings()}

    # --- writes
    def upload(self, data: bytes, matte: str, portrait_matte: str) -> str: ...
    def delete(self, content_ids: list[str]) -> None: ...
    def select(self, content_id: str) -> None: ...
    def set_favourite(self, content_id: str, on: bool) -> None: ...
    def change_matte(self, content_id: str, matte: str, portrait_matte: str | None) -> None: ...
    def set_slideshow(self, minutes: int, shuffle: bool, category_id: str) -> None: ...
    def set_brightness(self, value: int) -> None: ...
    def set_color_temperature(self, value: int) -> None: ...


class ArtServiceNotReady(TVError):
    """The art channel connected, but the TV's art service never said 'ready'.
    Happens when the TV isn't in Art Mode, and also when its art service is
    stuck."""


_TOLERANT_CLS = None


class ArtServiceBlocked(TVError):
    """Circuit breaker open: the art service failed to say 'ready' repeatedly,
    so this tool leaves it alone for a while instead of retrying."""


def _make_tolerant_art_class():
    """SamsungTVArt subclass that tolerates the TV's unsolicited events.

    The TV pushes events on the art channel at any time (image_selected,
    art_mode_changed, recently_set_updated ...). samsungtvws 3.0.5 treats an
    unexpected frame during connect as a failure; here we skip them and wait
    for ms.channel.ready. Responses are matched by request_id by
    samsungtvws' own _wait_for_d2d (unrelated events are skipped); we also make
    socket read timeouts retry until the call's deadline instead of failing.
    """
    global _TOLERANT_CLS
    if _TOLERANT_CLS is not None:
        return _TOLERANT_CLS
    import websocket
    from samsungtvws import exceptions, helper
    from samsungtvws.art import SamsungTVArt
    from samsungtvws.event import (MS_CHANNEL_CONNECT_EVENT, MS_CHANNEL_READY_EVENT,
                                   MS_CHANNEL_UNAUTHORIZED)

    class TolerantArt(SamsungTVArt):
        deadline: float = 0.0
        ready_timeout: float = 6.0
        ignored_events: list

        def open(self):
            if self.connection:
                return self.connection
            self.ignored_events = []
            url = self._format_websocket_url(self.endpoint)
            sslopt = {"cert_reqs": __import__("ssl").CERT_NONE} if self._is_ssl_connection() else {}
            conn = websocket.create_connection(url, self.timeout, sslopt=sslopt,
                                               connection="Connection: Upgrade")
            end = time.time() + self.ready_timeout
            connected = False
            try:
                while time.time() < end:
                    try:
                        raw = conn.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    frame = helper.process_api_response(raw)
                    event = frame.get("event", "*")
                    if event == MS_CHANNEL_UNAUTHORIZED:
                        raise exceptions.UnauthorizedError(frame)
                    if event == MS_CHANNEL_CONNECT_EVENT:
                        connected = True
                        self.clients = (frame.get("data") or {}).get("clients", [])
                        self._check_for_token(frame)
                        continue
                    if event == MS_CHANNEL_READY_EVENT and connected:
                        self.connection = conn
                        return conn
                    self.ignored_events.append(event)  # unsolicited: skip
            except BaseException:
                conn.close(status=1000, timeout=2)
                raise
            conn.close(status=1000, timeout=2)
            raise ArtServiceNotReady(
                "art service didn't answer (connected=%s): TV not in Art Mode, or its art service is stuck" % connected)

        def _recv_frame(self):
            # Socket timeouts are short so a dead TV is noticed; keep waiting
            # until this call's deadline, then fail.
            while True:
                try:
                    return super()._recv_frame()
                except exceptions.ConnectionFailure as e:
                    timed_out = isinstance(e.__cause__, websocket.WebSocketTimeoutException)
                    if timed_out and time.time() < self.deadline:
                        continue
                    if timed_out:
                        raise TVTimeout("no answer from the art service before the deadline") from e
                    raise

        def close(self):
            # Always end with a proper WebSocket close frame (status 1000),
            # never a bare TCP drop: abandoned art-channel clients are the
            # prime suspect for the TV's art service freezing.
            ws, self.connection = self.connection, None
            if ws is not None:
                try:
                    ws.close(status=1000, timeout=2)
                except Exception:  # noqa: BLE001
                    try:
                        ws.shutdown()
                    except Exception:  # noqa: BLE001
                        pass

        def set_artmode(self, mode):  # noqa: ARG002
            # Switching Art Mode from outside froze the TV's art service once;
            # this tool never does it.
            raise RuntimeError("set_artmode is disabled in this tool")

    _TOLERANT_CLS = TolerantArt
    return TolerantArt


class RealTV(TV):
    """One shared art connection per TV, used strictly one request at a time.

    Each call gets a short deadline. On failure the connection is dropped and
    the call is retried on a fresh connection with backoff (1 s, 2 s, ...).
    A connection idle for more than `idle_reconnect` seconds is replaced
    before use, so we never talk over a stale socket.
    """

    idle_reconnect = 60.0
    # Close the shared connection cleanly once it has been idle this long, so
    # no socket is left open while the Mac sleeps or the Wi-Fi drops (which
    # would leave the TV with a half-open client).
    idle_close = 20.0

    def __init__(self, key: str, conf: dict, timeout: float = 12,
                 upload_timeout: float = 120, retries: int = 3):
        self.key = key
        self.name = conf.get("name", key)
        self.host = conf["host"]
        self.width = int(conf["width"])
        self.height = int(conf["height"])
        self.token_file = conf.get("token_file")
        self.timeout = timeout
        self.upload_timeout = upload_timeout
        self.retries = max(1, retries)
        self._lock = threading.Lock()   # serialises every request to this TV
        self._conn = None
        self._last_used = 0.0
        self._idle_timer: threading.Timer | None = None
        # Circuit breaker + last known art state (shown on the TVs page,
        # which itself never opens the art channel).
        self.breaker_threshold = 2
        self.breaker_seconds = 30 * 60
        self.art_state: dict = {"not_ready_in_a_row": 0, "blocked_until": None,
                                "last_ok": None, "last_error": None, "last_status": None}
        self.stats = {"ok": 0, "failed": 0, "reconnects": 0, "last_error": None,
                      "last_ok": None}

    # ---------- plumbing
    def _new_conn(self):
        cls = _make_tolerant_art_class()
        # Short socket timeout; the per-call deadline decides when to give up.
        return cls(self.host, port=8002, token_file=self.token_file, timeout=3,
                   name="FrameArtTool")

    def _drop(self) -> None:
        """Close the connection cleanly (WebSocket close frame) and forget it."""
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        """Clean shutdown: waits for any request in flight, then closes."""
        if self._idle_timer:
            self._idle_timer.cancel()
        got = self._lock.acquire(timeout=self.upload_timeout + 10)
        try:
            self._drop()
        finally:
            if got:
                self._lock.release()

    def _close_if_idle(self) -> None:
        if not self._lock.acquire(blocking=False):
            return  # busy; the call in flight will schedule another check
        try:
            if self._conn is not None and time.time() - self._last_used >= self.idle_close:
                self._drop()
        finally:
            self._lock.release()

    def _schedule_idle_close(self) -> None:
        if self._idle_timer:
            self._idle_timer.cancel()
        self._idle_timer = threading.Timer(self.idle_close, self._close_if_idle)
        self._idle_timer.daemon = True
        self._idle_timer.start()

    def _call(self, fn: Callable[[Any], Any], timeout: float | None = None,
              retries: int | None = None) -> Any:
        timeout = timeout or self.timeout
        attempts = retries or self.retries
        # Wait for our turn, but not forever.
        self._check_breaker()
        if not self._lock.acquire(timeout=timeout * attempts + 5):
            raise TVTimeout("TV busy with another request")
        try:
            self._check_breaker()
            last: Exception | None = None
            for attempt in range(attempts):
                if self._conn is not None and time.time() - self._last_used > self.idle_reconnect:
                    self._drop()
                if self._conn is None:
                    self._conn = self._new_conn()
                    if attempt or self.stats["ok"] or self.stats["failed"]:
                        self.stats["reconnects"] += 1
                conn = self._conn
                conn.deadline = time.time() + timeout
                try:
                    # The worker gives up by itself at conn.deadline, so the
                    # close below happens after it has stopped reading, in this
                    # thread, with a proper close frame. The outer limit is only
                    # a safety net for a call stuck somewhere else.
                    out = run_with_deadline(lambda: fn(conn), timeout + 5, on_timeout=self._drop)
                    self._last_used = time.time()
                    self.stats["ok"] += 1
                    self.stats["last_ok"] = int(time.time())
                    self.art_state.update(not_ready_in_a_row=0, blocked_until=None,
                                          last_ok=int(time.time()), last_error=None)
                    return out
                except TVError as e:
                    last = e
                    self._drop()
                    self.stats["failed"] += 1
                    self.stats["last_error"] = str(e)[:200]
                    log.info("%s: attempt %d/%d failed: %s", self.key, attempt + 1, attempts, e)
                    self.art_state["last_error"] = str(e)[:200]
                    if isinstance(e, ArtServiceNotReady):
                        # Never hammer a stuck art service: no retry within
                        # this call, and trip the breaker after N in a row.
                        n = self.art_state["not_ready_in_a_row"] + 1
                        self.art_state["not_ready_in_a_row"] = n
                        if n >= self.breaker_threshold:
                            self.art_state["blocked_until"] = int(time.time() + self.breaker_seconds)
                            log.warning("%s: art service not answering; leaving it alone "
                                        "for %d min", self.key, self.breaker_seconds // 60)
                        break
                    if attempt + 1 < attempts:
                        time.sleep(min(4.0, 1.0 * 2 ** attempt))
            raise last or TVError("unknown failure")
        finally:
            self._last_used = time.time()
            self._lock.release()
            if self._conn is not None:
                self._schedule_idle_close()

    def _check_breaker(self) -> None:
        until = self.art_state.get("blocked_until")
        if until and time.time() < until:
            raise ArtServiceBlocked(
                "art service not answering, leaving it alone until "
                + time.strftime("%H:%M", time.localtime(until)))

    def health(self) -> dict:
        """REST only. Never opens the art channel."""
        return {"reachable": self.reachable(), "art": dict(self.art_state)}

    # ---------- reads
    def device_info(self) -> dict:
        try:
            with urllib.request.urlopen(f"http://{self.host}:8001/api/v2/", timeout=3) as r:
                return json.load(r).get("device", {})
        except Exception as e:  # noqa: BLE001
            raise TVError(f"unreachable: {e}") from e

    def reachable(self) -> bool:
        # Any answer counts: in Art Mode the 2022 Frame reports
        # PowerState "standby" while its art service works fine. A TV that's
        # really off doesn't answer the REST call at all.
        try:
            self.device_info()
            return True
        except TVError:
            return False

    def artmode(self) -> str:
        return self._call(lambda a: a.get_artmode())

    def current(self) -> dict:
        return self._call(lambda a: a.get_current())

    def my_photos(self) -> list[dict]:
        return self._call(lambda a: a.available("MY-C0002")) or []

    def slideshow(self) -> dict:
        return self._call(lambda a: a.get_slideshow_status())

    @staticmethod
    def _parse_settings(raw) -> dict:
        out = {}
        data = raw.get("data") if isinstance(raw, dict) else raw
        if isinstance(data, str):
            data = json.loads(data)
        for item in data or []:
            if isinstance(item, dict):
                out[item.get("item")] = item.get("value")
        return out

    def settings(self) -> dict:
        return self._parse_settings(self._call(lambda a: a.get_artmode_settings()))

    def thumbnails(self, content_ids: list[str]) -> dict[str, bytes]:
        """Read-only: {content_id: jpeg bytes}. Keys from the TV look like
        'MY_F0028.jpg'; normalised to the content_id."""
        if not content_ids:
            return {}
        raw = self._call(lambda a: a.get_thumbnail_list(list(content_ids)),
                         timeout=self.upload_timeout, retries=1)
        return {name.rsplit(".", 1)[0]: bytes(data) for name, data in (raw or {}).items()}

    def art_status(self) -> dict:
        def all_reads(a):
            return {"artmode": a.get_artmode(), "current": a.get_current(),
                    "slideshow": a.get_slideshow_status(),
                    "settings": self._parse_settings(a.get_artmode_settings())}
        out = self._call(all_reads, timeout=self.timeout * 2, retries=2)
        self.art_state["last_status"] = {"at": int(time.time()), **out}
        return out

    # ---------- writes (never called while allow_tv_writes is false)
    def upload(self, data: bytes, matte: str, portrait_matte: str) -> str:
        # No automatic retry: a timed-out upload may still have landed.
        return self._call(lambda a: a.upload(data, matte=matte, portrait_matte=portrait_matte,
                                             file_type="JPEG"),
                          timeout=self.upload_timeout, retries=1)

    def delete(self, content_ids: list[str]) -> None:
        if content_ids:
            self._call(lambda a: a.delete_list(content_ids))

    def select(self, content_id: str) -> None:
        self._call(lambda a: a.select_image(content_id, show=True))

    def set_favourite(self, content_id: str, on: bool) -> None:
        self._call(lambda a: a.set_favourite(content_id, "on" if on else "off"))

    def change_matte(self, content_id: str, matte: str, portrait_matte: str | None) -> None:
        self._call(lambda a: a.change_matte(content_id, matte, portrait_matte))

    def set_slideshow(self, minutes: int, shuffle: bool, category_id: str) -> None:
        self._call(lambda a: a.set_slideshow_status(duration=int(minutes), type=bool(shuffle),
                                                    category_id=category_id))

    def set_brightness(self, value: int) -> None:
        self._call(lambda a: a.set_brightness(int(value)))

    def set_color_temperature(self, value: int) -> None:
        self._call(lambda a: a.set_color_temperature(int(value)))


_TV_CACHE: dict = {}


def close_all() -> None:
    """Close every TV connection cleanly. Registered with atexit, and called
    from the server's SIGTERM/SIGINT handler."""
    for tv in list(_TV_CACHE.values()):
        try:
            tv.close()
        except Exception:  # noqa: BLE001
            pass


import atexit  # noqa: E402
atexit.register(close_all)


def build_tvs(cfg: dict) -> dict[str, TV]:
    """One RealTV (and so one connection) per TV per process."""
    out = {}
    for key, conf in cfg["tvs"].items():
        if not conf.get("enabled", True):
            continue
        ck = (key, conf["host"])
        if ck not in _TV_CACHE:
            _TV_CACHE[ck] = RealTV(key, conf, timeout=cfg["tv_timeout"],
                                   upload_timeout=cfg["tv_upload_timeout"],
                                   retries=cfg["tv_retries"])
        out[key] = _TV_CACHE[ck]
    return out
