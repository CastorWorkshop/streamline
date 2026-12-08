"""Per-collection overlay: add/hide on folder collections without touching the source."""
import io
import json

import pytest
from PIL import Image

from arttool.app import create_app
from arttool.inbox import Inbox
from arttool.prep import check_image, load_image


@pytest.fixture
def setup(cfg, tvs, tmp_path, jpeg):
    app = create_app(cfg, tvs=tvs, start_background=False)
    app.testing = True
    from arttool.library import Library
    lib = Library(cfg["data_dir"])
    # a curated, manifest-driven folder collection
    src = tmp_path / "curated" / "dutch"
    src.mkdir(parents=True)
    for n in ("a.jpg", "b.jpg", "c.jpg"):
        (src / n).write_bytes(jpeg())
    (src / "manifest.json").write_text(json.dumps({"name": "Dutch", "type": "painting", "items": [
        {"file": "c.jpg", "title": "Third"}, {"file": "a.jpg", "title": "First"}, {"file": "b.jpg"}]}))
    t = [10_000.0]
    ib = Inbox(tmp_path / "named", lib, cfg["data_dir"], manifest_roots=[src.parent], clock=lambda: t[0])
    import os
    for p in src.iterdir():
        os.utime(p, (1000, 1000))
    ib.scan(); ib.scan()
    before = {p.name: p.read_bytes() for p in src.iterdir()}
    return app.test_client(), lib, src, before


def test_folder_collection_add_hide_unhide(setup, jpeg):
    client, lib, src, before = setup
    slug = "dutch"
    assert lib.images(slug) == ["c.jpg", "a.jpg", "b.jpg"]
    page = client.get(f"/c/{slug}").data.decode()
    assert 'id="add"' in page and 'id="s-remove"' in page

    r = client.post(f"/c/{slug}/upload?json=1", data={"files": [(io.BytesIO(jpeg(900, 700)), "mine.jpg")]},
                    content_type="multipart/form-data").get_json()
    assert r == {"added": ["mine.jpg"], "errors": []}
    assert lib.images(slug) == ["c.jpg", "a.jpg", "b.jpg", "mine.jpg"]

    r = client.post(f"/c/{slug}/hide/a.jpg?json=1").get_json()
    assert r["ok"] and r["hidden"] == 1
    assert lib.images(slug) == ["c.jpg", "b.jpg", "mine.jpg"]
    page = client.get(f"/c/{slug}").data.decode()
    assert "Show removed (1)" in page

    client.post(f"/c/{slug}/unhide/a.jpg?json=1")
    assert lib.images(slug) == ["c.jpg", "a.jpg", "b.jpg", "mine.jpg"]
    assert client.post(f"/c/{slug}/hide/nope.jpg?json=1").status_code == 404

    # caption edits only for added items
    assert client.post(f"/c/{slug}/caption/mine.jpg", data={"title": "Mine", "year": "2026"}).status_code == 200
    assert lib.meta(slug)["mine.jpg"]["caption"] == {"title": "Mine", "year": "2026"}
    assert client.post(f"/c/{slug}/caption/a.jpg", data={"title": "x"}).status_code == 403

    # the curator's folder is untouched
    assert {p.name: p.read_bytes() for p in src.iterdir()} == before


def test_hide_mentions_play_when_live(setup, cfg):
    client, lib, src, _ = setup
    from arttool.push import StateStore
    st = StateStore(cfg["data_dir"])
    data = st.load(); data["tvs"].setdefault("living", {})["live_collection"] = "dutch"; st.save(data)
    msg = client.post("/c/dutch/hide/b.jpg?json=1").get_json()["message"]
    assert "Press Play" in msg


def test_new_curator_files_still_appear_and_hidden_survive_rescan(setup, cfg, tvs, jpeg, tmp_path):
    client, lib, src, _ = setup
    client.post("/c/dutch/hide/a.jpg?json=1")
    import os
    (src / "d.jpg").write_bytes(jpeg())
    os.utime(src / "d.jpg", (1000, 1000))
    ib = Inbox(tmp_path / "named", lib, cfg["data_dir"], manifest_roots=[src.parent], clock=lambda: 10_000.0)
    ib.scan(); ib.scan()
    assert "d.jpg" in lib.images("dutch") and "a.jpg" not in lib.images("dutch")


def test_upload_rejects_too_large(setup, monkeypatch):
    client, lib, src, _ = setup
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    buf = io.BytesIO(); Image.new("RGB", (400, 300)).save(buf, "JPEG")
    r = client.post("/c/dutch/upload?json=1", data={"files": [(io.BytesIO(buf.getvalue()), "huge.jpg")]},
                    content_type="multipart/form-data").get_json()
    assert r["added"] == [] and len(r["errors"]) == 1
    assert "huge.jpg" not in lib.all_images("dutch")


def test_load_image_drafts_big_jpeg(tmp_path):
    p = tmp_path / "big.jpg"
    Image.new("RGB", (4000, 3000), (10, 20, 30)).save(p, "JPEG")
    assert check_image(p) == (4000, 3000)
    im = load_image(p, 1000)
    assert 1000 <= max(im.size) < 4000


def test_manifest_collection_drops_files_curator_removed(setup, cfg, tmp_path, jpeg):
    client, lib, src, _ = setup
    import os
    client.post("/c/dutch/upload?json=1", data={"files": [(io.BytesIO(jpeg()), "mine.jpg")]},
                content_type="multipart/form-data")
    # curator renames a.jpg -> a2.jpg and rewrites the manifest
    (src / "a.jpg").rename(src / "a2.jpg")
    (src / "manifest.json").write_text(json.dumps({"name": "Dutch", "type": "painting", "items": [
        {"file": "b.jpg"}, {"file": "a2.jpg", "title": "First"}, {"file": "c.jpg", "title": "Third"}]}))
    for p in src.iterdir():
        os.utime(p, (2000, 2000))
    ib = Inbox(tmp_path / "named", lib, cfg["data_dir"], manifest_roots=[src.parent], clock=lambda: 10_000.0)
    ib.scan(); ib.scan()
    assert lib.images("dutch") == ["b.jpg", "a2.jpg", "c.jpg", "mine.jpg"]
    orig = lib.original_path("dutch", "b.jpg").parent
    assert (orig / "a.jpg").exists()          # leftover kept on disk


def test_delete_user_collection_moves_to_trash(cfg, tvs, jpeg):
    from pathlib import Path
    app = create_app(cfg, tvs=tvs, start_background=False); app.testing = True
    c = app.test_client()
    c.post("/collections", data={"name": "Mine", "type": "painting"})
    c.post("/c/mine/upload?json=1", data={"files": [(io.BytesIO(jpeg()), "x.jpg")]},
           content_type="multipart/form-data")
    page = c.get("/c/mine").data.decode()
    assert "Delete collection" in page and "Delete “Mine”?" in page and "1 painting" in page
    assert c.post("/c/mine/delete", data={"confirm": "wrong"}).status_code == 400
    assert c.post("/c/mine/delete", data={"confirm": "mine"}).status_code == 302
    assert c.get("/c/mine").status_code == 404
    trash = list((Path(cfg["data_dir"]) / "trash").glob("mine-*/originals/x.jpg"))
    assert len(trash) == 1
    assert all(tv.writes() == [] for tv in tvs.values())


def test_delete_curated_collection_hides_and_survives_rescan(setup, cfg, tmp_path):
    client, lib, src, before = setup
    from arttool.push import StateStore
    st = StateStore(cfg["data_dir"]); d = st.load()
    d["tvs"].setdefault("living", {})["live_collection"] = "dutch"; st.save(d)
    assert "It stays on Living room until you play something else" in client.get("/c/dutch").data.decode()
    client.post("/c/dutch/delete", data={"confirm": "dutch"})
    assert b"class=\"coll\" href=\"/c/dutch\"" not in client.get("/").data
    ib = Inbox(tmp_path / "named", lib, cfg["data_dir"], manifest_roots=[src.parent], clock=lambda: 10_000.0)
    ib.scan()
    assert b"class=\"coll\" href=\"/c/dutch\"" not in client.get("/").data
    assert b"Show hidden collections (1)" in client.get("/settings").data
    assert {p.name: p.read_bytes() for p in src.iterdir()} == before
    client.post("/c/dutch/restore-collection")
    assert b"class=\"coll\" href=\"/c/dutch\"" in client.get("/").data


def test_progress_endpoint_tracks_play(cfg, tvs, jpeg):
    import time as _t
    app = create_app(cfg, tvs=tvs, start_background=False); app.testing = True
    c = app.test_client()
    c.post("/collections", data={"name": "P", "type": "painting"})
    c.post("/c/p/upload?json=1", data={"files": [(io.BytesIO(jpeg()), f"{i}.jpg") for i in range(3)]},
           content_type="multipart/form-data")
    assert c.get("/api/progress").get_json()["living"]["running"] is False
    c.post("/c/p/play", data={"target": "living"})
    for _ in range(100):
        p = c.get("/api/progress").get_json()["living"]
        if not p["running"]:
            break
        _t.sleep(0.1)
    assert p["phase"] == "ok" and p["collection"] == "P" and p["total"] == 3 and p["done"] == 3
    assert "Playing" in p["message"]
