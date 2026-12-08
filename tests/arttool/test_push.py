from arttool.push import Pusher


def add(lib, slug, jpeg, n, prefix="img"):
    for i in range(n):
        lib.add_image(slug, f"{prefix}{i}.jpg", jpeg(600 + i, 400))


def test_push_uploads_and_sets_slideshow(lib, pusher, tvs, jpeg):
    slug = lib.create("Paintings", "painting", interval_minutes=20, shuffle=False)
    add(lib, slug, jpeg, 3)
    res = pusher.push(slug)
    assert {r["status"] for r in res["results"].values()} == {"done"}
    for tv in tvs.values():
        ours = [v for v in tv.items.values() if v["ours"]]
        assert len(ours) == 3
        assert all(v["matte"] == "none" for v in ours)  # full screen by default
        assert tv.slideshow_state == {"value": "20", "category_id": "MY-C0004", "type": "slideshow"}
        assert tv.brightness == 3 and tv.color_temperature == 2
    s = pusher.state.load()
    assert s["tvs"]["living"]["live_collection"] == slug


def test_per_tv_resolution(lib, pusher, tvs, jpeg):
    slug = lib.create("Photos", "photo")
    add(lib, slug, jpeg, 1)
    pusher.push(slug)
    sizes = {k: next(v["size"] for v in tv.items.values() if v["ours"]) for k, tv in tvs.items()}
    assert sizes["living"] > sizes["bedroom"]  # 4K vs FHD JPEG
    assert all(v.get("matte") == "none" for tv in tvs.values() for v in tv.items.values() if v["ours"])


def test_repush_is_idempotent(lib, pusher, tvs, jpeg):
    slug = lib.create("P", "photo")
    add(lib, slug, jpeg, 2)
    pusher.push(slug)
    before = len(tvs["living"].writes())
    pusher.push(slug)
    uploads = [c for c in tvs["living"].writes()[before:] if c[0] == "upload"]
    deletes = [c for c in tvs["living"].writes()[before:] if c[0] == "delete"]
    assert uploads == [] and deletes == []


def test_switch_collection_deletes_only_ours(lib, pusher, tvs, jpeg):
    a = lib.create("A", "painting")
    b = lib.create("B", "photo")
    add(lib, a, jpeg, 2, "a")
    add(lib, b, jpeg, 1, "b")
    pusher.push(a)
    a_ids = {cid for cid, v in tvs["living"].items.items() if v["ours"]}
    pusher.push(b)
    living = tvs["living"]
    # user's 11 phone photos + Art Store item untouched
    for i in range(28, 39):
        assert f"MY_F00{i:02d}" in living.items
    assert "SAM-S1112601" in living.items
    assert not (a_ids & set(living.items))  # A's uploads removed
    ours_now = [v for v in living.items.values() if v["ours"]]
    assert len(ours_now) == 1
    # every delete call only contained ids we uploaded
    for name, args in living.writes():
        if name == "delete":
            assert set(args[0]) <= a_ids


def test_never_deletes_ids_not_in_state(lib, pusher, tvs, jpeg, state):
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    pusher.push(slug)
    # someone hand-edits state to claim a user photo — still only deleted if in state;
    # but a user photo NOT in state must never be deleted
    lib.remove_image(slug, "img0.jpg")
    pusher.push(slug)
    assert all(f"MY_F00{i:02d}" in tvs["living"].items for i in range(28, 39))


def test_image_removed_from_library_is_deleted_from_tv(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "photo")
    add(lib, slug, jpeg, 2)
    pusher.push(slug)
    lib.remove_image(slug, "img1.jpg")
    pusher.push(slug)
    assert len([v for v in tvs["living"].items.values() if v["ours"]]) == 1


def test_focus_change_reuploads_photo(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "photo")
    add(lib, slug, jpeg, 1)
    pusher.push(slug)
    old = {c for c, v in tvs["living"].items.items() if v["ours"]}
    lib.set_focus(slug, "img0.jpg", 0.2, 0.8)
    pusher.push(slug)
    new = {c for c, v in tvs["living"].items.items() if v["ours"]}
    assert len(new) == 1 and new != old


def test_user_deleted_our_image_on_tv_is_forgotten_and_reuploaded(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "photo")
    add(lib, slug, jpeg, 1)
    pusher.push(slug)
    cid = next(c for c, v in tvs["living"].items.items() if v["ours"])
    del tvs["living"].items[cid]  # user deleted it with the remote
    plan = pusher.plan_tv(slug, "living")
    assert plan.forget == [cid] and len(plan.uploads) == 1 and plan.deletes == []
    pusher.push(slug)
    assert len([v for v in tvs["living"].items.values() if v["ours"]]) == 1


def test_dry_run_makes_no_writes(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 2)
    res = pusher.push(slug, dry_run=True)
    assert res["dry_run"] is True
    assert all(tv.writes() == [] for tv in tvs.values())
    assert any("upload img0.jpg" in line for line in res["results"]["living"]["plan"])


def test_writes_disabled_forces_dry_run(cfg, lib, tvs, state, jpeg):
    cfg["allow_tv_writes"] = False
    p = Pusher(cfg, lib, tvs, state)
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    res = p.push(slug)
    assert res["dry_run"] is True and "disabled" in res["note"]
    assert p.show_now(slug, "img0.jpg", "living")["status"] == "refused"
    assert all(tv.writes() == [] for tv in tvs.values())


def test_offline_tv_is_skipped_and_queued(lib, pusher, tvs, jpeg):
    tvs["bedroom"].online = False
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    res = pusher.push(slug)
    assert res["results"]["living"]["status"] == "done"
    assert res["results"]["bedroom"]["status"] == "queued"
    q = pusher.queue()
    assert q["bedroom"]["collection"] == slug and q["bedroom"]["fails"] == 1
    # comes back online; backoff not elapsed yet -> nothing
    tvs["bedroom"].online = True
    assert pusher.process_queue(now=q["bedroom"]["queued_at"] + 10) == {}
    done = pusher.process_queue(now=q["bedroom"]["next_try"] + 1)
    assert done["bedroom"]["status"] == "done"
    assert pusher.queue() == {}
    assert len([v for v in tvs["bedroom"].items.values() if v["ours"]]) == 1


def test_art_service_silent_is_treated_as_offline(lib, pusher, tvs, jpeg):
    tvs["living"].art_service = False  # TV on, but not in Art Mode
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    res = pusher.push(slug)
    assert res["results"]["living"]["status"] == "queued"
    assert res["results"]["bedroom"]["status"] == "done"


def test_hanging_tv_times_out(lib, pusher, tvs, jpeg):
    tvs["living"].hang = True
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    res = pusher.push(slug, ["living"])
    assert res["results"]["living"]["status"] == "queued"
    assert "timed out" in res["results"]["living"]["plan"][1]


def test_backoff_grows(lib, pusher, tvs, jpeg):
    tvs["living"].online = False
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    gaps = []
    for _ in range(4):
        pusher.push(slug, ["living"])
        q = pusher.queue()["living"]
        gaps.append(round(q["next_try"] - __import__("time").time()))
    assert gaps[0] < gaps[1] < gaps[2] < gaps[3]


def test_failure_midway_rolls_back(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 3)
    tvs["living"].fail_uploads_after = 1
    res = pusher.push(slug, ["living"])
    r = res["results"]["living"]
    assert r["status"] == "queued" and r["rolled_back"] is True
    s = pusher.state.load()
    assert s["tvs"]["living"]["uploaded"] == {}
    assert not [v for v in tvs["living"].items.values() if v["ours"]]  # the one that landed was removed
    assert tvs["living"].favourites == set()
    tvs["living"].fail_uploads_after = None
    pusher.push(slug, ["living"])
    assert len([v for v in tvs["living"].items.values() if v["ours"]]) == 3


def test_show_now_uploads_if_needed_and_selects(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "photo")
    add(lib, slug, jpeg, 1)
    res = pusher.show_now(slug, "img0.jpg", "living")
    assert res["status"] == "done"
    assert tvs["living"].selected == res["content_id"]
    # second time reuses the upload
    n = len([c for c in tvs["living"].writes() if c[0] == "upload"])
    pusher.show_now(slug, "img0.jpg", "living")
    assert len([c for c in tvs["living"].writes() if c[0] == "upload"]) == n


# ---------------- favourites mode (default) ----------------

def ours_ids(tv):
    return {c for c, v in tv.items.items() if v["ours"]}


def test_favourites_mode_favourites_each_upload(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 2)
    pusher.push(slug)
    for tv in tvs.values():
        assert tv.favourites == ours_ids(tv) and len(tv.favourites) == 2
        assert tv.slideshow_state["category_id"] == "MY-C0004"
    rec = pusher.state.load()["tvs"]["living"]["uploaded"]
    assert all(r["favourite"] is True for r in rec.values())


def test_switch_unfavourites_before_delete_and_never_touches_user_favourites(lib, pusher, tvs, jpeg):
    living = tvs["living"]
    living.favourites = {"MY_F0030", "SAM-S1112601"}  # the user's own favourites
    a = lib.create("A", "painting")
    b = lib.create("B", "photo")
    add(lib, a, jpeg, 2, "a")
    add(lib, b, jpeg, 1, "b")
    pusher.push(a)
    a_ids = ours_ids(living)
    pusher.push(b)
    b_ids = ours_ids(living)
    assert living.favourites == {"MY_F0030", "SAM-S1112601"} | b_ids
    fav_calls = [args for name, args in living.writes() if name == "set_favourite"]
    assert all(args[0] in a_ids | b_ids for args in fav_calls)   # only ours, ever
    # each removed image was unfavourited before the delete call
    names = [(n, a) for n, a in living.writes() if n in ("set_favourite", "delete")]
    del_idx = next(i for i, (n, _) in enumerate(names) if n == "delete")
    unfav = {a[0] for n, a in names[:del_idx] if n == "set_favourite" and a[1] is False}
    assert unfav == a_ids


def test_favourite_failure_rolls_back_then_retry_succeeds(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    tvs["living"].fail_favourite = True
    res = pusher.push(slug, ["living"])
    assert res["results"]["living"]["status"] == "queued"
    assert not [v for v in tvs["living"].items.values() if v["ours"]]
    tvs["living"].fail_favourite = False
    pusher.push(slug, ["living"])
    assert tvs["living"].favourites == ours_ids(tvs["living"]) and len(tvs["living"].favourites) == 1


def test_missing_favourite_on_kept_image_is_fixed(lib, pusher, tvs, jpeg, state):
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    pusher.push(slug, ["living"])
    cid = next(iter(ours_ids(tvs["living"])))
    s = state.load()
    s["tvs"]["living"]["uploaded"][cid]["favourite"] = False
    state.save(s)
    assert pusher.plan_tv(slug, "living").favourite == [cid]


def test_refuses_to_favourite_foreign_item(pusher, tvs):
    import pytest
    with pytest.raises(ValueError):
        pusher._favourite(tvs["living"], "MY_F0030", True)
    assert tvs["living"].writes() == []


def test_my_photos_mode_never_favourites(cfg, lib, tvs, state, jpeg):
    cfg["slideshow_source"] = "my_photos"
    p = Pusher(cfg, lib, tvs, state)
    a = lib.create("A", "painting")
    b = lib.create("B", "photo")
    add(lib, a, jpeg, 1, "a")
    add(lib, b, jpeg, 1, "b")
    p.push(a)
    p.push(b)
    assert all(not [c for c in tv.writes() if c[0] == "set_favourite"] for tv in tvs.values())
    assert tvs["living"].slideshow_state["category_id"] == "MY-C0002"


def test_show_now_favourites_in_favourites_mode(lib, pusher, tvs, jpeg):
    slug = lib.create("A", "photo")
    add(lib, slug, jpeg, 1)
    res = pusher.show_now(slug, "img0.jpg", "living")
    assert res["content_id"] in tvs["living"].favourites


def test_collection_matte_override_and_16x9_skip(lib, pusher, tvs, jpeg):
    slug = lib.create("Framed", "painting")
    lib.update(slug, matte="modern_warm")
    lib.add_image(slug, "square.jpg", jpeg(800, 800))
    lib.add_image(slug, "wide.jpg", jpeg(1600, 900))
    pusher.push(slug, ["living"])
    mattes = {v["matte"] for v in tvs["living"].items.values() if v["ours"]}
    assert mattes == {"modern_warm", "none"}  # square framed; 16:9 skipped
    from PIL import Image
    import io
    up = next(u for u in pusher.desired(slug, tvs["living"]) if u.image == "square.jpg")
    im = Image.open(io.BytesIO(pusher.prepped_bytes(slug, tvs["living"], up)))
    assert im.size == (800, 800)  # with a matte, no border padding


def test_default_painting_is_full_screen(lib, pusher, tvs, jpeg):
    slug = lib.create("P", "painting")
    lib.add_image(slug, "square.jpg", jpeg(800, 800))
    from PIL import Image
    import io
    up = pusher.desired(slug, tvs["living"])[0]
    assert up.matte == "none"
    assert Image.open(io.BytesIO(pusher.prepped_bytes(slug, tvs["living"], up))).size == (3840, 2160)


def test_per_tv_slideshow_source(cfg, lib, tvs, state, jpeg):
    cfg["tvs"]["living"]["slideshow_source"] = "my_photos"
    p = Pusher(cfg, lib, tvs, state)
    slug = lib.create("A", "painting")
    add(lib, slug, jpeg, 1)
    p.push(slug)
    assert tvs["living"].slideshow_state["category_id"] == "MY-C0002"
    assert not [c for c in tvs["living"].writes() if c[0] == "set_favourite"]
    assert tvs["bedroom"].slideshow_state["category_id"] == "MY-C0004"
    assert tvs["bedroom"].favourites == ours_ids(tvs["bedroom"])


def test_adopted_my_photos_mode_only_sets_slideshow(cfg, lib, tvs, state):
    cfg["tvs"]["living"]["slideshow_source"] = "my_photos"
    p = Pusher(cfg, lib, tvs, state)
    slug = lib.create("Paintings", "painting")
    p.adopt_from_tv(slug, "living")
    p.push(slug, ["living"])
    names = [c[0] for c in tvs["living"].writes()]
    assert names == ["set_slideshow", "set_brightness", "set_color_temperature"]


def test_tv_refusal_minus2_waits_30_minutes_and_says_so(pusher, lib, tvs, state, jpeg, caplog):
    import logging
    import time as _t
    from arttool.tv import TVError
    slug = lib.create("R", "painting")
    lib.add_image(slug, "a.jpg", jpeg())
    tv = tvs["living"]
    orig = tv.upload
    def refuse(*a, **k):
        raise TVError("ResponseError: `send_image` request failed with error number -2")
    tv.upload = refuse
    with caplog.at_level(logging.INFO, logger="arttool.push"):
        res = pusher.push(slug, ["living"])["results"]["living"]
    assert res["status"] == "queued" and res["refused"]
    assert "refused the upload" in res["note"] and "30 minutes" in res["note"]
    q = state.load()["queue"]["living"]
    assert q["next_try"] - _t.time() > 29 * 60
    assert any("photos on the TV" in r.getMessage() for r in caplog.records)
    tv.upload = orig
