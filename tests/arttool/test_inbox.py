import json
import os
import time
from pathlib import Path

from conftest import make_jpeg

from arttool.inbox import Inbox
from arttool.prep import prepare


class Clock:
    def __init__(self):
        self.t = time.time() + 3600   # files look old enough

    def __call__(self):
        return self.t


def two_scans(inbox):
    inbox.scan()          # first sight: wait for a stable size
    return inbox.scan()


def test_named_folder_creates_painting_collection(cfg, lib, pusher):
    root = Path(cfg["inbox_dir"])
    (root / "Old Masters").mkdir(parents=True)
    (root / "Old Masters" / "a.jpg").write_bytes(make_jpeg())
    (root / "Old Masters" / ".hidden.jpg").write_bytes(make_jpeg())
    (root / "Old Masters" / "notes.txt").write_text("x")
    inbox = Inbox(root, lib, cfg["data_dir"], pusher, clock=Clock())
    out = two_scans(inbox)
    assert len(out["imported"]) == 1
    c = next(c for c in lib.list() if c["name"] == "Old Masters")
    assert c["type"] == "painting" and c["images"] == ["a.jpg"]
    assert inbox.scan()["imported"] == []          # unchanged: nothing to do
    # previews and per-TV prep are ready
    assert list((Path(cfg["data_dir"]) / "cache" / "thumbs").glob("*.jpg"))
    assert list((Path(cfg["data_dir"]) / "cache" / "living").glob("*.jpg"))


def test_file_still_being_written_waits(cfg, lib):
    root = Path(cfg["inbox_dir"])
    (root / "X").mkdir(parents=True)
    f = root / "X" / "a.jpg"
    f.write_bytes(make_jpeg())
    inbox = Inbox(root, lib, cfg["data_dir"], clock=time.time)   # mtime is "now"
    assert inbox.scan()["imported"] == [] and inbox.scan()["imported"] == []


def test_changed_file_replaces_library_copy(cfg, lib):
    root = Path(cfg["inbox_dir"])
    (root / "X").mkdir(parents=True)
    f = root / "X" / "a.jpg"
    f.write_bytes(make_jpeg(color=(1, 2, 3)))
    clock = Clock()
    inbox = Inbox(root, lib, cfg["data_dir"], clock=clock)
    two_scans(inbox)
    slug = lib.list()[0]["slug"]
    new = make_jpeg(w=640, h=480)
    f.write_bytes(new)
    os.utime(f, (time.time() + 5, time.time() + 5))
    two_scans(inbox)
    assert lib.images(slug) == ["a.jpg"]
    assert lib.original_path(slug, "a.jpg").read_bytes() == new


def test_manifest_collection_name_order_captions_readonly(cfg, lib):
    root = Path(cfg["collections_dirs"][0]) / "group-of-seven"
    root.mkdir(parents=True)
    for n in ("01-harris.jpg", "02-thomson.jpg", "99-extra.jpg"):
        (root / n).write_bytes(make_jpeg())
    (root / "manifest.json").write_text(json.dumps({
        "name": "Group of Seven", "type": "painting",
        "items": [{"file": "02-thomson.jpg", "title": "The Jack Pine", "artist": "Tom Thomson",
                   "year": "1916", "license": "public domain"},
                  {"file": "01-harris.jpg", "title": "Lake and Mountains",
                   "artist": "Lawren Harris", "year": "1928"}]}))
    before = {p.name: (p.stat().st_mtime, p.read_bytes()) for p in root.iterdir()}
    inbox = Inbox(cfg["inbox_dir"], lib, cfg["data_dir"], clock=Clock(),
                  manifest_roots=cfg["collections_dirs"])
    two_scans(inbox)
    c = next(c for c in lib.list() if c["name"] == "Group of Seven")
    assert c["images"] == ["02-thomson.jpg", "01-harris.jpg", "99-extra.jpg"]
    assert lib.image_meta(c["slug"], "02-thomson.jpg")["caption"]["artist"] == "Tom Thomson"
    assert c["source"].startswith("manifest:")
    after = {p.name: (p.stat().st_mtime, p.read_bytes()) for p in root.iterdir()}
    assert before == after                          # source folder untouched


def test_exact_4k_painting_passes_through_untouched(tmp_path, cfg):
    from PIL import Image
    p = tmp_path / "w.jpg"
    Image.new("RGB", (3840, 2160), (10, 120, 200)).save(p, "JPEG", quality=95)
    tconf = cfg["types"]["painting"]
    assert prepare(p, "painting", 3840, 2160, tconf) == p.read_bytes()
    small = prepare(p, "painting", 1920, 1080, tconf)
    import io
    im = Image.open(io.BytesIO(small))
    assert im.size == (1920, 1080)
    px = im.getpixel((0, 0))
    assert abs(px[0] - 10) < 6 and abs(px[2] - 200) < 6   # plain resize, no border


def test_underscore_and_dot_folders_are_ignored(cfg, lib):
    croot = Path(cfg["collections_dirs"][0])
    for name in ("_candidates", ".cache"):
        (croot / name).mkdir(parents=True)
        (croot / name / "x.jpg").write_bytes(make_jpeg())
        (croot / name / "manifest.json").write_text('{"name": "Raw"}')
    (Path(cfg["inbox_dir"]) / "_scratch").mkdir(parents=True)
    (Path(cfg["inbox_dir"]) / "_scratch" / "y.jpg").write_bytes(make_jpeg())
    good = croot / "set"
    (good / "_raw").mkdir(parents=True)
    (good / "_raw" / "skip.jpg").write_bytes(make_jpeg())
    (good / "01-a.jpg").write_bytes(make_jpeg())
    (good / "manifest.json").write_text('{"name": "Set", "items": []}')
    inbox = Inbox(cfg["inbox_dir"], lib, cfg["data_dir"], clock=Clock(),
                  manifest_roots=cfg["collections_dirs"])
    two_scans(inbox)
    assert [c["name"] for c in lib.list()] == ["Set"]
    assert lib.list()[0]["images"] == ["01-a.jpg"]


def test_manifest_folder_waits_for_a_valid_manifest(cfg, lib):
    d = Path(cfg["collections_dirs"][0]) / "pending"
    d.mkdir(parents=True)
    (d / "01.jpg").write_bytes(make_jpeg())
    inbox = Inbox(cfg["inbox_dir"], lib, cfg["data_dir"], clock=Clock(),
                  manifest_roots=cfg["collections_dirs"])
    assert two_scans(inbox) == {"imported": [], "waiting": [], "errors": []}
    (d / "manifest.json").write_text("{ not json")
    two_scans(inbox)
    assert lib.list() == []
    (d / "manifest.json").write_text('{"name": "Pending", "items": [{"file": "01.jpg"}]}')
    two_scans(inbox)
    assert [c["name"] for c in lib.list()] == ["Pending"]


def test_previously_imported_ignored_folder_is_purged(cfg, lib, pusher):
    src = Path(cfg["collections_dirs"][0]) / "_candidates"
    src.mkdir(parents=True)
    (src / "a.jpg").write_bytes(make_jpeg())
    # Simulate the old behaviour: the app imported it as a collection.
    slug = lib.create("_candidates", "painting")
    lib.update(slug, source=f"manifest:{src}")
    lib.add_image(slug, "a.jpg", (src / "a.jpg").read_bytes())
    inbox = Inbox(cfg["inbox_dir"], lib, cfg["data_dir"], pusher, clock=Clock(),
                  manifest_roots=cfg["collections_dirs"])
    inbox._warm(slug, "a.jpg")
    thumbs = list((Path(cfg["data_dir"]) / "cache" / "thumbs").glob("*.jpg"))
    assert thumbs
    m = {f"manifest:{src.resolve()}": {"slug": slug, "files": {}}}
    inbox._save(m)
    other = lib.create("Keep", "painting")
    inbox.scan()
    assert [c["slug"] for c in lib.list()] == [other]
    assert not any(t.exists() for t in thumbs)
    assert (src / "a.jpg").exists()                 # source untouched
    assert inbox._load() == {}
