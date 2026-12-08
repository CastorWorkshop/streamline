import json
import threading
import time

import pytest
import websocket

from arttool.tv import ArtServiceBlocked, ArtServiceNotReady, RealTV, TVError, TVTimeout, run_with_deadline

CONF = {"host": "192.0.2.1", "width": 10, "height": 10}


def test_run_with_deadline():
    assert run_with_deadline(lambda: 42, 1) == 42
    with pytest.raises(TVTimeout):
        run_with_deadline(lambda: time.sleep(2), 0.2)
    with pytest.raises(TVError):
        run_with_deadline(lambda: 1 / 0, 1)


def test_realtv_unreachable_rest():
    tv = RealTV("x", CONF)  # TEST-NET, never routes
    assert tv.reachable() is False


def test_realtv_reachable_in_art_mode_standby(monkeypatch):
    tv = RealTV("x", CONF)
    monkeypatch.setattr(tv, "device_info", lambda: {"PowerState": "standby"})
    assert tv.reachable() is True


# ---------------------------------------------------------------- fake socket
def ev(event, **kw):
    return json.dumps({"event": event, **kw})


def d2d(payload):
    return ev("d2d_service_message", data=json.dumps(payload))


class FakeSocket:
    """Scripted art channel. `on_send(req)` returns frames to queue."""

    def __init__(self, startup, on_send=None, log=None):
        self.frames = list(startup)
        self.on_send = on_send or (lambda req: [])
        self.sent = []
        self.closed = False
        self.log = log if log is not None else []
        self.cv = threading.Condition()
        self.close_statuses = []

    def recv(self):
        end = time.time() + 0.2   # short socket timeout, like the real one
        with self.cv:
            while not self.frames:
                if self.closed:
                    raise websocket.WebSocketConnectionClosedException("closed")
                left = end - time.time()
                if left <= 0:
                    raise websocket.WebSocketTimeoutException("timed out")
                self.cv.wait(left)
            return self.frames.pop(0)

    def send(self, raw):
        msg = json.loads(raw)
        req = json.loads(msg["params"]["data"])
        self.sent.append(req)
        self.log.append(("start", req["request"]))
        out = self.on_send(req)
        self.log.append(("end", req["request"]))
        with self.cv:
            self.frames.extend(out)
            self.cv.notify_all()

    def close(self, status=None, timeout=None, **kw):
        self.close_statuses.append(status)
        with self.cv:
            self.closed = True
            self.cv.notify_all()

    def shutdown(self):
        self.closed = True


GOOD_STARTUP = [
    ev("ms.channel.connect", data={"clients": []}),
    # Unsolicited events the TV pushes at any time:
    d2d({"event": "image_selected", "content_id": "MY_F0029"}),
    d2d({"event": "art_mode_changed", "status": "on"}),
    ev("ms.channel.clientConnect", data={}),
    ev("ms.channel.ready", data={}),
]


def answer_with_noise(req):
    rid = req["request_id"]
    return [
        d2d({"event": "recently_set_updated", "content_id": "MY_F0030"}),
        d2d({"event": "image_selected", "content_id": "MY_F0030"}),
        d2d({"event": "get_artmode_status", "request_id": "someone-elses-request",
             "value": "off"}),
        d2d({"event": "get_artmode_status", "request_id": rid, "id": rid, "value": "on"}),
    ]


def install(monkeypatch, factory):
    sockets = []

    def create_connection(url, timeout=None, **kw):
        s = factory()
        sockets.append(s)
        return s

    monkeypatch.setattr(websocket, "create_connection", create_connection)
    return sockets


def test_unsolicited_events_before_ready_and_response(monkeypatch):
    sockets = install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP, answer_with_noise))
    tv = RealTV("x", CONF, timeout=3, retries=1)
    assert tv.artmode() == "on"            # not the 'off' meant for another request
    assert tv.artmode() == "on"
    assert len(sockets) == 1               # one shared connection, reused
    assert [r["request"] for r in sockets[0].sent] == ["get_artmode_status"] * 2


def test_art_service_never_ready_is_reported_and_retried(monkeypatch):
    startup = [ev("ms.channel.connect", data={"clients": []}),
               d2d({"event": "image_selected", "content_id": "MY_F0029"})]
    sockets = install(monkeypatch, lambda: FakeSocket(startup))
    tv = RealTV("x", CONF, timeout=1.5, retries=2)
    monkeypatch.setattr("arttool.tv.time.sleep", lambda s: None)
    from arttool import tv as tvmod
    cls = tvmod._make_tolerant_art_class()
    monkeypatch.setattr(cls, "ready_timeout", 0.5)
    with pytest.raises(TVError) as ei:
        tv.artmode()
    assert isinstance(ei.value, ArtServiceNotReady)
    assert len(sockets) == 1               # a stuck art service is not retried
    assert all(s.closed for s in sockets)


def test_timeout_drops_connection_and_reconnects(monkeypatch):
    calls = {"n": 0}

    def flaky(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return []                      # TV never answers the first time
        return answer_with_noise(req)

    sockets = install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP, flaky))
    monkeypatch.setattr("arttool.tv.time.sleep", lambda s: None)
    tv = RealTV("x", CONF, timeout=1, retries=2)
    assert tv.artmode() == "on"
    assert len(sockets) == 2 and sockets[0].closed
    assert tv.stats["failed"] == 1 and tv.stats["ok"] == 1


def test_requests_are_serialised(monkeypatch):
    log = []

    def slow(req):
        time.sleep(0.1)
        return answer_with_noise(req)

    install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP, slow, log))
    tv = RealTV("x", CONF, timeout=5, retries=1)
    threads = [threading.Thread(target=tv.artmode) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Strictly start,end,start,end...: never two requests in flight.
    assert [k for k, _ in log] == ["start", "end"] * 4


def test_set_artmode_is_refused():
    from arttool import tv as tvmod
    cls = tvmod._make_tolerant_art_class()
    with pytest.raises(RuntimeError):
        cls.set_artmode(object.__new__(cls), "on")


# ------------------------------------------------ clean close on every path
def clean(sock):
    return sock.closed and sock.close_statuses and sock.close_statuses[0] == 1000


def test_clean_close_after_success_when_idle(monkeypatch):
    sockets = install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP, answer_with_noise))
    tv = RealTV("x", CONF, timeout=3, retries=1)
    tv.idle_close = 0.2
    assert tv.artmode() == "on"
    assert not sockets[0].closed           # kept briefly for a burst of calls
    time.sleep(0.6)
    assert clean(sockets[0])               # then closed with a close frame
    assert tv._conn is None


def test_clean_close_on_ready_timeout(monkeypatch):
    startup = [ev("ms.channel.connect", data={"clients": []})]
    sockets = install(monkeypatch, lambda: FakeSocket(startup))
    from arttool import tv as tvmod
    monkeypatch.setattr(tvmod._make_tolerant_art_class(), "ready_timeout", 0.3)
    monkeypatch.setattr("arttool.tv.time.sleep", lambda s: None)
    tv = RealTV("x", CONF, timeout=1, retries=2)
    with pytest.raises(TVError):
        tv.artmode()
    assert len(sockets) == 1 and all(clean(s) for s in sockets)


def test_clean_close_on_request_timeout_and_retry(monkeypatch):
    sockets = install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP))  # never answers
    monkeypatch.setattr("arttool.tv.time.sleep", lambda s: None)
    tv = RealTV("x", CONF, timeout=0.8, retries=2)
    t0 = time.time()
    with pytest.raises(TVTimeout):
        tv.artmode()
    assert time.time() - t0 < 4            # worker stops at its own deadline
    assert len(sockets) == 2 and all(clean(s) for s in sockets)


def test_close_all_closes_cleanly(monkeypatch):
    from arttool import tv as tvmod
    sockets = install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP, answer_with_noise))
    tv = RealTV("x", CONF, timeout=3, retries=1)
    monkeypatch.setattr(tvmod, "_TV_CACHE", {("x", "h"): tv})
    tv.artmode()
    tvmod.close_all()
    assert clean(sockets[0]) and tv._conn is None


def test_circuit_breaker_after_two_not_ready(monkeypatch):
    startup = [ev("ms.channel.connect", data={"clients": []})]
    sockets = install(monkeypatch, lambda: FakeSocket(startup))
    from arttool import tv as tvmod
    monkeypatch.setattr(tvmod._make_tolerant_art_class(), "ready_timeout", 0.3)
    tv = RealTV("x", CONF, timeout=1, retries=3)
    for _ in range(2):
        with pytest.raises(ArtServiceNotReady):
            tv.artmode()
    assert len(sockets) == 2
    assert tv.art_state["blocked_until"] > time.time() + 29 * 60
    with pytest.raises(ArtServiceBlocked):
        tv.artmode()
    assert len(sockets) == 2               # no connection attempted while blocked
    tv.art_state["blocked_until"] = time.time() - 1   # 30 min later
    with pytest.raises(ArtServiceNotReady):
        tv.artmode()
    assert len(sockets) == 3


def test_success_resets_breaker_count(monkeypatch):
    sockets = install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP, answer_with_noise))
    tv = RealTV("x", CONF, timeout=3, retries=1)
    tv.art_state["not_ready_in_a_row"] = 1
    assert tv.artmode() == "on"
    assert tv.art_state["not_ready_in_a_row"] == 0 and tv.art_state["blocked_until"] is None


def test_health_is_rest_only(monkeypatch):
    sockets = install(monkeypatch, lambda: FakeSocket(GOOD_STARTUP, answer_with_noise))
    tv = RealTV("x", CONF)
    monkeypatch.setattr(tv, "reachable", lambda: True)
    assert tv.health()["reachable"] is True
    assert sockets == []
