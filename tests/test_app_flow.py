"""The whole setup, start to finish, through the app's own API against the pretend TV."""
import time

import pytest

from tvkit import brand


@pytest.fixture
def client(home):
    from tvkit import demo, server
    demo._dev_checks["n"] = 0
    demo._state.update(home="com.samsung.tv.csfs", installed=None, autostart=0, removed=set())
    app = server.create_app()
    c = app.test_client()
    c.token = app.config["TOKEN"]
    return c


def call(c, path, body=None, method="post"):
    r = getattr(c, method)("/api/" + path, json=body, headers={"X-Token": c.token})
    return r.get_json()


def finish(c, started):
    assert started["ok"], started
    for _ in range(100):
        job = call(c, "jobs/" + started["job"]["id"], method="get")["job"]
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job never finished")


def test_api_needs_the_token_and_a_local_address(client):
    assert client.get("/api/state").status_code == 403
    assert client.get("/api/state", headers={"X-Token": client.token, "Host": "evil.example"}).status_code == 403
    assert client.get("/api/state", headers={"X-Token": client.token}).status_code == 200


def test_whole_setup(client):
    c = client
    page = c.get("/").get_data(as_text=True)
    assert brand.NAME in page and "__BOOT__" not in page
    found = call(c, "discover")["tvs"][0]
    assert found["frame"] and found["home_outlook"] == "likely"

    states = []
    while not states or states[-1] != "ready":
        states.append(call(c, "dev-status", {"host": found["host"]})["state"])
        assert len(states) < 20
    assert states[0] == "off" and "wrong_ip" in states and "needs_restart" in states

    tv = call(c, "connect", {"host": found["host"]})["tv"]
    assert not tv["signed_in"]
    assert finish(c, call(c, "sign-in", {"tv": tv["id"]}))["status"] == "done"

    apps = call(c, "apps", {"tv": tv["id"]})
    layout = apps["layout"]
    assert layout["apps"] and layout["continueWatching"] and layout["art"]
    preview = call(c, "preview-config", {"tv": tv["id"], "layout": layout})["config"]
    assert preview["rows"][0]["tiles"][0]["type"] == "app"

    installed = finish(c, call(c, "install", {"tv": tv["id"], "layout": layout}))
    assert installed["status"] == "done" and installed["result"]["installed"] and not installed["result"]["update"]

    applied = finish(c, call(c, "home/apply", {"tv": tv["id"]}))
    assert applied["result"] == {"changed": True, "start_screen": "on"}
    assert call(c, "home/status", {"tv": tv["id"]})["home"]["ours"]

    # Cannot remove the home screen while the Home button still points at it.
    blocked = finish(c, call(c, "uninstall", {"tv": tv["id"]}))
    assert blocked["status"] == "failed" and blocked["problem"]["code"] == "home_still_assigned"
    assert blocked["problem"]["steps"]

    removable = call(c, "removable", {"tv": tv["id"]})["apps"]
    assert removable[0]["suggested"]
    result = finish(c, call(c, "remove-apps", {"tv": tv["id"], "apps": [a["appId"] for a in removable if a["suggested"]]}))["result"]
    assert result["removed"] and [a["why"] for a in result["refused"]] == ["tv_refused"]

    assert call(c, "settings-done", {"tv": tv["id"], "done": ["privacy", "dns"]})["tv"]["settings_done"] == ["privacy", "dns"]
    assert finish(c, call(c, "home/restore", {"tv": tv["id"]}))["status"] == "done"
    assert finish(c, call(c, "uninstall", {"tv": tv["id"]}))["status"] == "done"
    state = call(c, "state", method="get")["tvs"][0]
    assert state["installed"] is None and state["home"] == "samsung"


def test_unknown_tv_gets_a_readable_problem(client):
    reply = call(client, "apps", {"tv": "nope"})
    assert reply["ok"] is False and reply["problem"]["title"] and reply["problem"]["steps"]


def test_open_url_only_opens_our_own_links(client, monkeypatch):
    opened = []
    from tvkit import server
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    assert client.post("/api/open-url", json={"url": "https://evil.example/"}, headers={"X-Token": client.token}).status_code == 400
    assert call(client, "open-url", {"url": brand.HELP + "#dev_off"})["ok"] and opened == [brand.HELP + "#dev_off"]


def test_preview_page_is_marked_as_a_preview(client):
    html = client.get("/preview/index.html").get_data(as_text=True)
    assert "FRAME_HOME_PREVIEW=true" in html and html.index("FRAME_HOME_PREVIEW") < html.index('src="tiles.js"')


def test_home_screen_page_on_the_local_site(client):
    from tvkit import local
    tv = call(client, "connect", {"host": "192.168.1.23"})["tv"]
    finish(client, call(client, "sign-in", {"tv": tv["id"]}))
    layout = call(client, "apps", {"tv": tv["id"]})["layout"]
    finish(client, call(client, "install", {"tv": tv["id"], "layout": layout}))
    site = local.bare_app().test_client()
    assert site.get("/").status_code == 302 and "not secure" in site.get("/home").get_data(as_text=True)
    assert site.get("/home/api/tvs").get_json()["tvs"][0]["ready"]
    got = site.post("/home/api/apps", json={"tv": tv["id"]}).get_json()
    got["layout"]["apps"] = got["layout"]["apps"][:2]
    got["layout"]["watcher"] = True          # the phone page must not be able to switch this on
    job = site.post("/home/api/save", json={"tv": tv["id"], "layout": got["layout"]}).get_json()["job"]
    for _ in range(100):
        status = site.get("/home/api/job/" + job["id"]).get_json()["job"]["status"]
        if status != "running":
            break
        time.sleep(0.1)
    assert status == "done"
    from tvkit import store
    saved = store.tv(tv["id"])["layout"]
    assert len(saved["apps"]) == 2 and saved["watcher"] is False
