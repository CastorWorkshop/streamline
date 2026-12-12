"""Websites as apps on the TV: addresses, packages, tiles, and what gets installed and removed."""
import io
import xml.etree.ElementTree as ET

import pytest
from PIL import Image

from test_engine import TV_ID, FakeSession, tv, use_session  # noqa: F401 (tv is a fixture)
from tvkit import brand, engine, layout as L, sites, store
from tvkit.problems import Problem

LP = "https://lp.example.com/"


def png(color=(32, 25, 18, 255)):
    out = io.BytesIO()
    Image.new("RGBA", (180, 180), color).save(out, "PNG")
    return out.getvalue()


class Session(FakeSession):
    """A TV that installs what it is sent, unless told to refuse it."""
    def __init__(self, apps, refuse_install=()):
        super().__init__(apps)
        self.refuse_install, self.installed = set(refuse_install), []

    def capability(self): return {}
    def push(self, data, path): pass

    def install(self, app_id, package, tool_path):
        if app_id in self.refuse_install:
            return "install failed"
        self.apps[app_id] = app_id
        self.installed.append(app_id)
        return f"app_id[{app_id}] install completed"


@pytest.fixture
def ready(tv, monkeypatch):  # noqa: F811
    monkeypatch.setattr(engine, "has_certs", lambda tv_id: True)
    monkeypatch.setattr(engine.signer, "sign_wgt", lambda src, out, certs: open(out, "wb").close())
    monkeypatch.setattr(sites, "fetch_icon", lambda url: png())
    directory = store.cert_dir(TV_ID)
    directory.mkdir(parents=True)
    (directory / "device-profile.xml").write_text("<x/>")


def test_addresses():
    assert sites.clean_url(" lp.example.com ") == LP
    assert sites.clean_url("http://nas.local:8096/web?a=1#x") == "http://nas.local:8096/web?a=1#x"
    for bad in ("", None, "lp", "javascript:alert(1)", "file:///etc/passwd", "https://u:p@x.com", 'https://x.com/"><script>', "http://x.com:99999"):
        assert sites.clean_url(bad) == "", bad


def test_ids_are_steady_valid_and_recognised():
    assert sites.app_id(LP) == sites.app_id(LP) != sites.app_id(LP + "other")
    assert len(sites.package_id(LP)) == 10 and sites.package_id(LP).isalnum()
    assert sites.is_site_app(sites.app_id(LP)) and not sites.is_site_app(brand.TV_APP_ID)


def test_package_is_filled_in_and_escaped(tmp_path):
    work = sites.build({"name": "Tom & <Jerry>", "url": LP}, "1.0.3", png(), tmp_path)
    root = ET.parse(work / "config.xml").getroot()
    assert root.find("{http://www.w3.org/ns/widgets}name").text == "Tom & <Jerry>" and root.get("version") == "1.0.3"
    assert root.find("{http://tizen.org/ns/widgets}application").get("id") == sites.app_id(LP)
    assert LP in (work / "site.js").read_text() and (work / "icon.png").is_file()
    assert "{{" not in (work / "config.xml").read_text()


def test_layout_takes_sites_and_gives_them_tiles_after_the_apps():
    clean = L.clean({"apps": [{"appId": "org.tizen.netflix-app", "label": "Netflix"}],
                     "sites": [{"url": "lp.example.com", "name": "<LP>"}, {"url": LP}, {"url": "nope"}, "x"]}, {})
    assert clean["sites"] == [{"url": LP, "name": "LP"}]
    sites.icon_file(LP).write_bytes(png())
    tiles = L.build_config(clean, {}, "1")["rows"][0]["tiles"]
    assert [t["label"] for t in tiles] == ["Netflix", "LP"]
    assert tiles[1]["appId"] == sites.app_id(LP) and tiles[1]["color"] == "#201912"
    assert tiles[1]["icon"].startswith("data:image/png;base64,")
    assert L.clean({"apps": []}, {})["sites"] == []       # layouts saved before websites existed
    assert L.pickable_apps([{"appid": sites.app_id(LP), "name": "LP"}]) == []


def test_install_adds_keeps_and_removes_site_apps(ready, monkeypatch):
    session = Session({})
    use_session(monkeypatch, session)
    layout = {"apps": [], "sites": [{"url": LP, "name": "LP"}]}
    engine.install(TV_ID, layout)
    assert session.installed == [sites.app_id(LP), brand.TV_APP_ID]
    engine.install(TV_ID, layout)                         # already there: only the home screen is sent again
    assert session.installed[2:] == [brand.TV_APP_ID]
    session.apps.pop(sites.app_id(LP))                    # removed on the TV itself: put back
    engine.install(TV_ID, layout)
    assert sites.app_id(LP) in session.installed[3:]
    record = engine.install(TV_ID, {"apps": [], "sites": []})
    assert session.removed == [sites.app_id(LP)] and record["sites"] == {}


def test_a_refused_site_stops_before_the_home_screen_changes(ready, monkeypatch):
    session = Session({}, refuse_install=[sites.app_id(LP)])
    use_session(monkeypatch, session)
    with pytest.raises(Problem) as e:
        engine.install(TV_ID, {"apps": [], "sites": [{"url": LP, "name": "LP"}]})
    assert e.value.code == "install_failed" and session.installed == []
    assert store.tv(TV_ID).get("installed") is None


def test_site_apps_are_not_offered_for_removal():
    assert engine._never_remove({"pkgid": sites.package_id(LP), "appid": sites.app_id(LP)})
