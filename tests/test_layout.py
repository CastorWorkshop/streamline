import time

from tvkit import brand, layout as L
from tvkit.engine import launcher_dir

TV = {"frame": True, "model": "QN55LS03B"}
APPS = [{"appid": "org.tizen.netflix-app", "name": "Netflix", "store_id": "11101200001"},
        {"appid": "3KA0pm7a7V.TubiTV", "name": "Tubi - Free Movies ＆ TV"},
        {"appid": "abc.emanual", "name": "e-Manual"},
        {"appid": brand.TV_APP_ID, "name": brand.NAME},
        {"appid": "xYz1234567.Odd", "name": "Some Unknown App"}]


def test_pickable_apps_hides_junk_and_our_own_app():
    labels = [a["label"] for a in L.pickable_apps(APPS)]
    assert labels[:2] == ["Netflix", "Tubi"] and "Some Unknown App" in labels
    assert "e-Manual" not in labels and brand.NAME not in labels


def test_clean_drops_anything_unsafe():
    dirty = {"apps": [{"appId": "org.tizen.netflix-app", "label": "<b>Net</b>", "storeId": "11101200001"},
                      {"appId": "bad id!"}, {"appId": "org.tizen.netflix-app"}, "nonsense"],
             "scenes": ["rain", "volcano"], "weather": {"lat": "200", "lon": 1}, "artAfterMin": "soon", "watcher": "yes"}
    clean = L.clean(dirty, TV)
    assert [a["appId"] for a in clean["apps"]] == ["org.tizen.netflix-app"]
    assert "<" not in clean["apps"][0]["label"]
    assert clean["scenes"] == ["rain"] and clean["weather"] is None and clean["artAfterMin"] == 5
    assert clean["watcher"] is False            # only a real True switches it on
    assert L.clean({}, {"frame": False})["art"] is False


def test_limits_apps_to_the_maximum():
    many = {"apps": [{"appId": f"app{i:03d}.x", "label": str(i)} for i in range(30)]}
    assert len(L.clean(many, TV)["apps"]) == L.MAX_APPS


def test_build_config_rows():
    chosen = L.clean(L.default_layout(L.pickable_apps(APPS), TV), TV)
    config = L.build_config(chosen, TV, "0.1.3")
    rows = {r["id"]: r["tiles"] for r in config["rows"]}
    assert [t["label"] for t in rows["apps1"]] == ["Netflix", "Tubi"]
    assert rows["apps1"][0]["storeId"] == "11101200001"
    assert [t["type"] for t in rows["inputs"]] == ["inputs"]
    assert [t["type"] for t in rows["backgrounds"]] == ["art", "scene", "scene", "scene", "samsung"]
    assert all(t["video"] for t in rows["backgrounds"] if t["type"] == "scene")
    assert [r.get("label") for r in config["rows"] if r.get("label")] == ["Apps", "Inputs", "Backgrounds"]
    assert config["appVersion"] == "0.1.3" and config["configUrl"] == "" and config["watcher"] is False
    plain = L.build_config(L.clean({"apps": chosen["apps"], "scenes": []}, {"frame": False}), {"frame": False}, "1")
    assert [t["type"] for r in plain["rows"] if r["id"] == "backgrounds" for t in r["tiles"]] == ["samsung"]


def test_scene_videos_take_pasted_links():
    tv = {"frame": True}
    assert L.video_id("https://www.youtube.com/watch?v=abcdefghijk&t=30s") == "abcdefghijk"
    assert L.video_id("https://youtu.be/abcdefghijk?si=x") == "abcdefghijk"
    assert L.video_id("https://www.youtube.com/watch?feature=share&v=abcdefghijk") == "abcdefghijk"
    assert L.video_id("abcdefghijk") == "abcdefghijk"
    assert L.video_id("https://example.com/watch?v=abcdefghijk") == "" and L.video_id("<script>") == ""
    clean = L.clean({"apps": [], "sceneVideos": {"rain": "https://youtu.be/abcdefghijk", "snow": "nonsense", "volcano": "abcdefghijk"}}, tv)
    assert clean["sceneVideos"] == {"rain": "abcdefghijk"}
    tiles = {t["id"]: t for r in L.build_config(clean, tv, "1")["rows"] for t in r["tiles"]}
    assert tiles["scene-rain"]["video"] == "abcdefghijk" and tiles["scene-snow"]["video"] == L.SCENE_VIDEOS["snow"]


def test_crunchyroll_has_its_logo_and_name():
    tile = L._app_tile({"appId": "OGLLvqej7u.CrunchyrollWebApp", "label": "Crunchyroll"})
    assert tile["fallback"] == "logos/crunchyroll.svg" and tile["showLabel"] is True
    for _, info in L.KNOWN:
        assert (launcher_dir() / info["logo"]).is_file()


def test_clock_rules_follow_this_computer(monkeypatch):
    winter = 1797366660      # 2026-12-15 20:31 UTC
    try:
        monkeypatch.setenv("TZ", "America/New_York")
        rules = L.utc_offsets(winter, years=1)
        assert rules == [[winter, -300], [1805007600, -240], [1825567200, -300]]
        monkeypatch.setenv("TZ", "Asia/Kolkata")
        assert L.utc_offsets(winter) == [[winter, 330]]
    finally:
        monkeypatch.undo()
        time.tzset()
