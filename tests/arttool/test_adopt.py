"""Adopting the user's own images already on a TV."""
import pytest

PHONE = [f"MY_F00{i:02d}" for i in range(28, 39)]  # the 11 on the living room TV


def setup_paintings(lib, pusher):
    slug = lib.create("Paintings", "painting")
    pusher.adopt_from_tv(slug, "living")
    return slug


def test_adopt_reads_only_and_saves_previews(lib, pusher, tvs):
    slug = setup_paintings(lib, pusher)
    adopted = lib.adopted(slug, "living")
    assert [a["content_id"] for a in adopted] == PHONE   # only MY-C0002 items, not Art Store
    assert all(a["file"] for a in adopted)
    assert lib.adopted_preview_path(slug, "living", "MY_F0030").read_bytes().startswith(b"\xff\xd8")
    assert tvs["living"].writes() == []
    assert lib.images(slug) == []   # nothing to upload


def test_adopt_specific_ids_and_unknown_id(lib, pusher):
    slug = lib.create("P", "painting")
    pusher.adopt_from_tv(slug, "living", ["MY_F0028", "MY_F0029"])
    assert len(lib.adopted(slug, "living")) == 2
    with pytest.raises(KeyError):
        pusher.adopt_from_tv(slug, "living", ["MY_F9999"])


def test_dry_run_plan_for_paintings(lib, pusher, tvs):
    slug = setup_paintings(lib, pusher)
    plan = pusher.plan_tv(slug, "living")
    assert plan.uploads == [] and plan.deletes == []
    assert plan.adopt == PHONE and plan.adopt_favourite == PHONE
    assert plan.adopt_matte == []  # full screen by default: mattes left alone
    assert plan.slideshow["category_id"] == "MY-C0004"
    res = pusher.push(slug, ["living"], dry_run=True)
    assert res["results"]["living"]["status"] == "dry-run"
    assert tvs["living"].writes() == []


def test_make_paintings_live(lib, pusher, tvs):
    slug = setup_paintings(lib, pusher)
    res = pusher.push(slug, ["living"])
    assert res["results"]["living"]["status"] == "done"
    living = tvs["living"]
    assert living.favourites == set(PHONE)
    assert all(living.items[c]["matte_id"] == "none" for c in PHONE)
    assert not [c for c in living.writes() if c[0] == "change_matte"]
    assert living.slideshow_state["category_id"] == "MY-C0004"
    assert living.brightness == 3 and living.color_temperature == 2
    assert not [c for c in living.writes() if c[0] in ("upload", "delete")]
    assert tvs["bedroom"].writes() == []
    st = pusher.state.load()["tvs"]["living"]["adopted"]
    assert st["MY_F0030"]["favourite"] is True
    # re-push is a no-op for the images
    n = len(living.writes())
    pusher.push(slug, ["living"])
    new = [c[0] for c in living.writes()[n:]]
    assert "set_favourite" not in new and "change_matte" not in new


def test_adopted_never_deleted_when_other_collection_goes_live(lib, pusher, tvs, jpeg):
    slug = setup_paintings(lib, pusher)
    pusher.push(slug, ["living"])
    other = lib.create("Photos", "photo")
    lib.add_image(other, "x.jpg", jpeg())
    pusher.push(other, ["living"])
    living = tvs["living"]
    assert all(c in living.items for c in PHONE)              # still on the TV
    assert not (living.favourites & set(PHONE))                # just unfavourited
    assert all(set(args[0]).isdisjoint(PHONE) for n, args in living.writes() if n == "delete")
    # and back again
    pusher.push(slug, ["living"])
    assert set(PHONE) <= living.favourites


def test_adopted_id_in_uploaded_state_still_protected(lib, pusher, tvs, state):
    """Even if state somehow lists an adopted id as 'uploaded', it isn't deleted."""
    slug = setup_paintings(lib, pusher)
    s = state.load()
    state.tv(s, "living")["uploaded"]["MY_F0028"] = {"collection": "x", "image": "x", "key": "k"}
    state.save(s)
    plan = pusher.plan_tv(slug, "living")
    assert "MY_F0028" not in plan.deletes
    pusher.push(slug, ["living"])
    assert "MY_F0028" in tvs["living"].items


def test_failure_rolls_back_favourites_and_mattes(lib, pusher, tvs):
    slug = setup_paintings(lib, pusher)
    lib.update(slug, matte="modern_warm")
    living = tvs["living"]
    before_slideshow = dict(living.slideshow_state)
    living.fail_on = "set_brightness"
    res = pusher.push(slug, ["living"], queue_on_failure=False)
    r = res["results"]["living"]
    assert r["status"] == "failed" and r["rolled_back"] is True and r["rollback_errors"] == []
    living.fail_on = None
    assert living.favourites == set()
    assert all(living.items[c]["matte_id"] == "none" for c in PHONE)
    assert living.slideshow_state == before_slideshow
    assert pusher.queue() == {}   # not queued when asked not to


def test_per_tv_write_permission(cfg, lib, tvs, state):
    from arttool.push import Pusher
    cfg["allow_tv_writes"] = ["living"]
    p = Pusher(cfg, lib, tvs, state)
    slug = lib.create("Paintings", "painting")
    p.adopt_from_tv(slug, "living")
    res = p.push(slug)
    assert res["results"]["living"]["status"] == "done"
    assert res["results"]["bedroom"]["status"] == "dry-run"
    assert tvs["bedroom"].writes() == []


def test_show_now_adopted(lib, pusher, tvs):
    slug = setup_paintings(lib, pusher)
    assert pusher.show_now(slug, "MY_F0031", "living")["status"] == "done"
    assert tvs["living"].selected == "MY_F0031"


def test_rollback_restores_slideshow_that_was_off(lib, pusher, tvs):
    slug = setup_paintings(lib, pusher)
    living = tvs["living"]
    living.slideshow_state = {"value": "off", "category_id": "", "type": ""}
    living.fail_on = "set_color_temperature"
    res = pusher.push(slug, ["living"], queue_on_failure=False)
    living.fail_on = None
    assert res["results"]["living"]["rolled_back"] is True
    assert living.slideshow_state["value"] == "off"
    assert living.brightness == 5 and living.favourites == set()


def test_collection_matte_only_on_non_16x9_adopted(lib, pusher, tvs):
    slug = setup_paintings(lib, pusher)
    lib.update(slug, matte="flexible_warm")
    plan = pusher.plan_tv(slug, "living")
    assert [m[0] for m in plan.adopt_matte] == ["MY_F0038"]  # the 3840x2805 one
    pusher.push(slug, ["living"])
    living = tvs["living"]
    assert living.items["MY_F0038"]["matte_id"] == "flexible_warm"
    assert all(living.items[c]["matte_id"] == "none" for c in PHONE if c != "MY_F0038")


def test_delete_adopted_is_confirm_gated_and_refused_while_live(lib, pusher, tvs, jpeg):
    slug = setup_paintings(lib, pusher)
    assert pusher.push(slug, ["living"])["results"]["living"]["status"] == "done"
    info = pusher.adopted_for_delete("living")
    assert info["ids"] == PHONE and info["blocked_by_live"] == PHONE
    # Not confirmed / wrong list / still live: refused, nothing deleted.
    assert pusher.delete_adopted("living", "yes", PHONE)["status"] == "refused"
    assert pusher.delete_adopted("living", "DELETE", PHONE[:3])["status"] == "refused"
    assert pusher.delete_adopted("living", "DELETE", PHONE)["status"] == "refused"
    assert not [c for c in tvs["living"].writes() if c[0] == "delete"]
    # Replacement goes live, then the explicit delete works.
    other = lib.create("New", "painting")
    lib.add_image(other, "a.jpg", jpeg(1920, 1080))
    assert pusher.push(other, ["living"])["results"]["living"]["status"] == "done"
    assert all(cid in tvs["living"].items for cid in PHONE)   # push never deletes them
    res = pusher.delete_adopted("living", "DELETE", PHONE)
    assert res["status"] == "done" and res["deleted"] == PHONE
    assert not any(cid in tvs["living"].items for cid in PHONE)
    assert lib.adopted(slug, "living") == [] and pusher.adopted_for_delete("living")["ids"] == []
