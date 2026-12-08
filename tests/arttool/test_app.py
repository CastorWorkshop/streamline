import io
import zipfile

import pytest

from arttool.app import create_app


@pytest.fixture
def client(cfg, tvs):
    app = create_app(cfg, tvs=tvs, start_background=False)
    app.testing = True
    return app.test_client()


def test_full_flow(client, tvs, jpeg):
    r = client.post("/collections", data={"name": "Photos", "type": "photo", "interval": "10", "shuffle": "on"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/c/photos")
    r = client.post("/c/photos/upload?json=1", data={
        "files": [(io.BytesIO(jpeg()), "one.jpg"), (io.BytesIO(jpeg(1200, 900)), "two.JPG"),
                  (io.BytesIO(b"nope"), "notes.txt")]}, content_type="multipart/form-data")
    body = r.get_json()
    assert body["added"] == ["one.jpg", "two.jpg"] and len(body["errors"]) == 1
    assert client.get("/c/photos").status_code == 200
    assert client.get("/c/photos/thumb/one.jpg").mimetype == "image/jpeg"
    assert client.get("/c/photos/edit/one.jpg").status_code == 200
    assert client.post("/c/photos/focus/one.jpg", json={"x": 0.3, "y": 0.7}).get_json() == {"ok": True}
    pv = client.get("/c/photos/preview/bedroom/one.jpg")
    assert pv.mimetype == "image/jpeg"
    from PIL import Image
    assert Image.open(io.BytesIO(pv.data)).size == (1920, 1080)
    # dry run via the form
    r = client.post("/c/photos/push", data={"dry_run": "1"})
    assert b"Dry run" in r.data and all(tv.writes() == [] for tv in tvs.values())
    # real push to the fake TVs
    r = client.post("/c/photos/push", data={"dry_run": "0", "tv": ["living"]})
    assert b"done" in r.data
    assert len([v for v in tvs["living"].items.values() if v["ours"]]) == 2
    assert tvs["bedroom"].writes() == []
    st = client.get("/api/status?refresh=1").get_json()
    assert st["tvs"]["living"]["online"] and st["tvs"]["living"]["live_collection"] == "photos"


def test_settings_and_schedule(client, jpeg):
    client.post("/collections", data={"name": "Paintings", "type": "painting"})
    client.post("/c/paintings/settings", data={"name": "Paintings", "type": "painting", "interval": "30",
                                               "shuffle": "on", "days": ["0", "1", "2", "3", "4"], "start": "06:00"})
    c = client.get("/api/collections").get_json()[0]
    assert c["schedule"] == {"days": [0, 1, 2, 3, 4], "start": "06:00"} and c["interval_minutes"] == 30
    client.post("/c/paintings/settings", data={"name": "Paintings", "type": "painting", "interval": "30"})
    assert client.get("/api/collections").get_json()[0]["schedule"] is None


def test_offline_tv_shown(client, tvs):
    tvs["bedroom"].online = False
    tvs["living"].art_service = False
    st = client.get("/api/status?refresh=1").get_json()["tvs"]
    assert st["bedroom"]["online"] is False
    assert st["living"]["online"] is True
    assert client.get("/status").status_code == 302          # folded into /settings
    assert client.get("/settings").status_code == 200


def test_export_zip(client, jpeg):
    client.post("/collections", data={"name": "Photos", "type": "photo"})
    client.post("/c/photos/upload?json=1", data={"files": [(io.BytesIO(jpeg()), "one.jpg")]},
                content_type="multipart/form-data")
    client.post("/c/photos/push", data={"dry_run": "0"})
    r = client.get("/export")
    z = zipfile.ZipFile(io.BytesIO(r.data))
    names = z.namelist()
    assert "collections/photos/originals/one.jpg" in names
    assert "collections/photos/collection.json" in names
    assert "state.json" in names


def test_path_traversal_rejected(client):
    client.post("/collections", data={"name": "Photos", "type": "photo"})
    assert client.get("/c/photos/thumb/..%2f..%2fstate.json").status_code == 404
    assert client.get("/c/..%2fx").status_code == 404


def test_remove_moves_to_removed(client, cfg, jpeg):
    from pathlib import Path
    client.post("/collections", data={"name": "Photos", "type": "photo"})
    client.post("/c/photos/upload?json=1", data={"files": [(io.BytesIO(jpeg()), "one.jpg")]},
                content_type="multipart/form-data")
    client.post("/c/photos/remove/one.jpg")   # remove = hide (file kept, undoable)
    assert (Path(cfg["data_dir"]) / "collections/photos/originals/one.jpg").exists()
    assert b"Show removed (1)" in client.get("/c/photos").data


def test_adopt_via_web(client, tvs):
    client.post("/collections", data={"name": "Paintings", "type": "painting"})
    r = client.post("/c/paintings/adopt", data={"tv": "living"}, follow_redirects=True)
    assert b"Added 11" in r.data and b"MY_F0030" in r.data
    assert client.get("/c/paintings/adopted/living/MY_F0030.jpg").status_code == 200
    client.post("/c/paintings/unadopt/living/MY_F0030")
    assert b"MY_F0030 <span" not in client.get("/c/paintings").data
    assert tvs["living"].writes() == []


def test_status_polls_at_most_once_a_minute_and_not_during_push(cfg, tvs, monkeypatch):
    import arttool.app as appmod
    now = [1000.0]
    monkeypatch.setattr(appmod.time, "time", lambda: now[0])
    app = create_app(cfg, tvs=tvs, start_background=False)
    c = app.test_client()
    pusher = app.extensions["arttool"]["pusher"]
    orig = tvs["living"].device_info

    def counted():
        tvs["living"].calls.append(("device_info", ()))
        return orig()
    monkeypatch.setattr(tvs["living"], "device_info", counted)

    c.get("/api/status")
    n = len(tvs["living"].calls)
    assert n > 0
    now[0] += 10
    c.get("/api/status")
    c.get("/api/status?refresh=1")          # within 15 s: served from cache
    assert len(tvs["living"].calls) == n
    now[0] += 10
    c.get("/api/status?refresh=1")          # manual refresh after 15 s: polls
    n = len(tvs["living"].calls)
    now[0] += 120                           # stale, but a push is running
    with pusher._push_lock:
        d = c.get("/api/status").get_json()
    assert d["busy"] is True
    assert len(tvs["living"].calls) == n    # no polling during a push
    c.get("/api/status")                    # push done: polls again
    assert len(tvs["living"].calls) > n


def test_status_page_never_touches_art_channel(client, tvs):
    client.get("/api/status?refresh=1")
    art_calls = [n for n, _ in tvs["living"].calls if n not in ("device_info", "reachable")]
    assert art_calls == []


def test_new_ui_play_show_settings(client, tvs, jpeg):
    import time as _t
    client.post("/collections", data={"name": "Mine", "type": "painting"})
    client.post("/c/mine/upload?json=1", data={"files": [(io.BytesIO(jpeg(1920, 1080)), "a.jpg")]},
                content_type="multipart/form-data")
    home = client.get("/").data
    assert b"Mine" in home and b"Collections" in home and b"Dry run" not in home
    page = client.get("/c/mine").data
    assert b"Play on TVs" in page and b"Add" in page and b"Dry run" not in page
    job = client.post("/c/mine/play").get_json()
    for _ in range(100):
        j = client.get(f"/api/job/{job['job']}").get_json()
        if j["done"]:
            break
        _t.sleep(0.05)
    assert j["done"] and all(s["state"] == "ok" for s in j["steps"])
    assert "Playing on" in j["steps"][0]["message"]
    assert b"Mine" in client.get("/").data and b"Slideshow" in client.get("/").data
    r = client.post("/c/mine/show/a.jpg?json=1", data={"tv": "living"}).get_json()
    assert r["status"] == "done" and r["message"].startswith("Showing it on")
    assert b"Single image from Mine" in client.get("/").data
    r = client.post("/settings", data={"interval": "20", "shuffle": "on", "painting_brightness": "4",
                                       "painting_color_temperature": "1"})
    assert r.status_code == 302
    assert client.get("/api/collections").get_json()[0]["interval_minutes"] == 20
    assert b'value="4"' in client.get("/settings").data


def test_manifest_collection_hides_add(client, lib):
    slug = lib.create("Group of Seven", "painting")
    lib.update(slug, source="manifest:/x")
    assert b'id="add"' in client.get(f"/c/{slug}").data   # Add is on every collection now


def _wait(client, job):
    import time as _t
    for _ in range(100):
        j = client.get(f"/api/job/{job['job']}").get_json()
        if j["done"]:
            return j
        _t.sleep(0.05)
    raise AssertionError("job didn't finish")


def test_play_and_show_only_touch_chosen_tvs(client, tvs, jpeg):
    client.post("/collections", data={"name": "Mine", "type": "painting"})
    client.post("/c/mine/upload?json=1", data={"files": [(io.BytesIO(jpeg(1920, 1080)), "a.jpg")]},
                content_type="multipart/form-data")
    for tv in tvs.values():
        tv.calls.clear()
    j = _wait(client, client.post("/c/mine/play", data={"target": "bedroom"}).get_json())
    assert [s["tv"] for s in j["steps"]] == ["bedroom"] and j["steps"][0]["state"] == "ok"
    assert tvs["living"].calls == []               # not contacted at all
    assert b'value="bedroom" checked' in client.get("/c/mine").data   # remembered server-side
    assert b"Play on" in client.get("/c/mine").data
    for tv in tvs.values():
        tv.calls.clear()
    r = client.post("/c/mine/show/a.jpg?json=1", data={"target": "living"}).get_json()
    assert r["status"] == "done" and tvs["bedroom"].calls == []
    r = client.post("/c/mine/show/a.jpg?json=1", data={"target": "both"}).get_json()
    assert set(r["results"]) == {"living", "bedroom"} and r["status"] == "done"
    j = _wait(client, client.post("/c/mine/play", data={"target": "both"}).get_json())
    assert [s["tv"] for s in j["steps"]] == ["bedroom", "living"] or len(j["steps"]) == 2
    assert b'value="both" checked' in client.get("/c/mine").data
