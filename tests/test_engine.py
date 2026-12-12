"""The engine against a fake TV connection: no network, no real TV."""
import zipfile

import pytest

from tvkit import brand, engine, layout as layouts, store
from tvkit.problems import Problem

TV_ID = "FAKEDUID00000001"
SAMSUNG = "com.samsung.tv.csfs"


def block(appid, name, removable=True):
    return (f"-----app_id = x-----\n-----app_tizen_id = {appid}-----\n-----app_title = {name}-----\n"
            f"-----is_removable = {1 if removable else 0}-----\n-----app_version = 0.1.1-----\n" + "-" * 40 + "\n")


class FakeSession:
    """Stands in for the developer connection. `apps` is what the TV has installed."""
    def __init__(self, apps, refuse=()):
        self.apps, self.refuse, self.removed = dict(apps), set(refuse), []

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def applist(self): return "".join(block(i, n) for i, n in self.apps.items())

    def uninstall(self, app_id):
        if app_id in self.refuse:
            return "can not uninstall app"
        self.apps.pop(app_id, None)
        self.removed.append(app_id)
        return "uninstall completed"


@pytest.fixture
def tv(monkeypatch):
    store.save_tv(TV_ID, host="192.168.1.50", model="QN55LS03B", year=2022, frame=True, name="Den")
    return store.tv(TV_ID)


def use_session(monkeypatch, session):
    monkeypatch.setattr(engine, "_session", lambda tv_id: session)


def helper(monkeypatch, state, fail_autostart=False):
    """A fake Home helper that keeps `state` the way the TV would."""
    calls = []

    def run(session, files, entry, args):
        calls.append(args)
        line = lambda label: f"HOMESET {label} main={state['main']} home_appid={state['home']} autostart={state['auto']}\n"
        out = line("before")
        if args[0] == "apply":
            if (state["home"], state["main"]) != (args[2], args[3]):
                return {"stdout": out + "HOMESET error: Home is not the expected original; nothing changed\n" + line("now"), "exit_code": 1}
            state["home"] = state["main"] = args[1]
        elif args[0] == "restore":
            state["home"], state["main"] = args[1], args[2]
        elif args[0] == "autostart":
            if fail_autostart:
                return {"stdout": out + "HOMESET error: set db/menu failed: -1\n" + line("now"), "exit_code": 1}
            state["auto"] = int(args[1])
        return {"stdout": out + line("after") + "HOMESET ok\n", "exit_code": 0}

    monkeypatch.setattr(engine.sdk, "run", run)
    monkeypatch.setattr(engine, "_helper_files", lambda: {})
    return calls


def test_home_outlook_by_year():
    assert [engine.home_outlook(y) for y in (2020, 2021, 2022, 2024, 2025, None)] == \
        ["unlikely", "unlikely", "likely", "likely", "mixed", "unknown"]


def test_apply_saves_original_turns_start_screen_on_and_restore_undoes_both(tv, monkeypatch):
    state = {"home": SAMSUNG, "main": SAMSUNG, "auto": 0}
    use_session(monkeypatch, FakeSession({brand.TV_APP_ID: brand.NAME}))
    helper(monkeypatch, state)
    result = engine.home_apply(TV_ID)
    assert result == {"changed": True, "start_screen": "on"}
    assert state == {"home": brand.TV_APP_ID, "main": brand.TV_APP_ID, "auto": 1}
    backup = store.read_json(store.backup_path(TV_ID), None)
    assert (backup["home"], backup["main"], backup["autostart"]) == (SAMSUNG, SAMSUNG, 0)
    assert store.tv(TV_ID)["home"] == "ours" and store.tv(TV_ID)["start_screen_done"] is True
    engine.home_restore(TV_ID)
    assert state == {"home": SAMSUNG, "main": SAMSUNG, "auto": 0}
    assert store.tv(TV_ID)["home"] == "samsung"


def test_start_screen_refusal_is_a_manual_step_not_a_failure(tv, monkeypatch):
    state = {"home": SAMSUNG, "main": SAMSUNG, "auto": 0}
    use_session(monkeypatch, FakeSession({brand.TV_APP_ID: brand.NAME}))
    helper(monkeypatch, state, fail_autostart=True)
    assert engine.home_apply(TV_ID) == {"changed": True, "start_screen": "manual"}
    assert state["home"] == brand.TV_APP_ID and store.tv(TV_ID)["start_screen_done"] is False


def test_apply_refuses_when_another_tool_already_changed_home(tv, monkeypatch):
    state = {"home": "FrHome0001.Home", "main": "FrHome0001.Home", "auto": 1}
    use_session(monkeypatch, FakeSession({brand.TV_APP_ID: brand.NAME}))
    calls = helper(monkeypatch, state)
    with pytest.raises(Problem) as e:
        engine.home_apply(TV_ID)
    assert e.value.code == "home_changed_elsewhere"
    assert calls == [["status"]] and state["home"] == "FrHome0001.Home"      # looked, changed nothing


def test_apply_needs_the_home_screen_installed(tv, monkeypatch):
    use_session(monkeypatch, FakeSession({}))
    with pytest.raises(Problem) as e:
        engine.home_apply(TV_ID)
    assert e.value.code == "home_not_installed"


def test_old_helper_output_without_autostart_still_parses(tv, monkeypatch):
    monkeypatch.setattr(engine, "_helper_files", lambda: {})
    use_session(monkeypatch, FakeSession({}))
    monkeypatch.setattr(engine.sdk, "run", lambda *a: {"stdout": f"HOMESET before main={SAMSUNG} home_appid={SAMSUNG}\nHOMESET ok\n", "exit_code": 0})
    assert engine.home_status(TV_ID)["start_screen"] is None


def test_missing_runtime_means_unsupported(tv, monkeypatch):
    monkeypatch.setattr(engine, "_helper_files", lambda: {})
    use_session(monkeypatch, FakeSession({}))
    monkeypatch.setattr(engine.sdk, "run", lambda *a: {"stdout": "Unhandled exception. System.DllNotFoundException: libvconf.so.0", "exit_code": 134})
    with pytest.raises(Problem) as e:
        engine.home_status(TV_ID)
    assert e.value.code == "home_unsupported"
    assert engine.home_status(TV_ID, quiet=True) is None


def test_transport_failure_reports_remap_blocked_not_the_firewall(tv, monkeypatch):
    """A dead developer transport is the TV blocking the helper, not the Mac firewall."""
    class Dropping:
        def __enter__(self): return self
        def __exit__(self, et, e, tb):
            if e is not None and isinstance(e, engine.SdbError):
                raise Problem("connection_lost", detail=str(e)) from e      # as the real Session does
            return False
        def applist(self): return ""
    monkeypatch.setattr(engine, "_session", lambda tv_id: Dropping())
    monkeypatch.setattr(engine, "_helper_files", lambda: {})

    def boom(*a):
        raise engine.SdbError("SDK query transport failed; temporary-file cleanup is unconfirmed.")
    monkeypatch.setattr(engine.sdk, "run", boom)
    with pytest.raises(Problem) as e:
        engine.home_status(TV_ID)
    assert e.value.code == "home_remap_blocked"
    assert engine.home_status(TV_ID, quiet=True) is None        # quiet callers just see "cannot read"


def test_remap_recheck_is_read_only(tv, monkeypatch):
    use_session(monkeypatch, FakeSession({}))
    monkeypatch.setattr(engine.sdk, "run_shell", lambda s, script: {"stdout": "ok", "exit_code": 0})
    assert engine.home_remap_check(TV_ID) == {"works": True}

    def boom(*a):
        raise engine.SdbError("SDK query transport failed")
    monkeypatch.setattr(engine.sdk, "run_shell", boom)
    assert engine.home_remap_check(TV_ID) == {"works": False}


def test_next_version_climbs_above_whatever_is_on_the_tv(tv):
    assert engine._next_version(store.tv(TV_ID), 2) == "0.1.2"          # fresh TV uses the normal scheme
    store.save_tv(TV_ID, installed="1.0.0")                            # an adopted slot may start high
    assert engine._version_tuple(engine._next_version(store.tv(TV_ID), 2)) > (1, 0, 0)


def test_adopted_slot_builds_and_installs_under_the_slot_id(tv, monkeypatch, tmp_path):
    store.save_tv(TV_ID, launcher_app_id="FrHome0001.Home", launcher_package_id="FrHome0001")
    rec = store.tv(TV_ID)
    folder = engine.build_package(rec, layouts.clean({}, rec), "1.0.1", tmp_path)
    cfg = (folder / "config.xml").read_text()
    assert 'id="FrHome0001.Home"' in cfg and 'package="FrHome0001"' in cfg
    assert 'id="FrHome0001.Watcher"' in cfg and 'version="1.0.1"' in cfg
    assert f'<name>{brand.NAME}</name>' in cfg                          # still shows Streamline


def test_retry_remap_moves_home_off_the_adopted_slot(tv, monkeypatch):
    """When the helper works again, a retry points Home at Streamline's own app and clears the slot."""
    store.save_tv(TV_ID, launcher_app_id="FrHome0001.Home", launcher_package_id="FrHome0001")
    store.write_json(store.backup_path(TV_ID), {"home": SAMSUNG, "main": SAMSUNG, "autostart": 1})
    state = {"home": "FrHome0001.Home", "main": "FrHome0001.Home", "auto": 1}
    use_session(monkeypatch, FakeSession({brand.TV_APP_ID: brand.NAME, "FrHome0001.Home": brand.NAME}))
    calls = helper(monkeypatch, state)
    result = engine.home_apply(TV_ID)
    assert result["changed"] is True
    assert state["home"] == brand.TV_APP_ID and state["main"] == brand.TV_APP_ID
    assert ["apply", brand.TV_APP_ID, "FrHome0001.Home", "FrHome0001.Home"] in calls
    rec = store.tv(TV_ID)
    assert rec["home"] == "ours" and rec.get("launcher_app_id") is None and rec.get("launcher_package_id") is None


def test_uninstall_refuses_while_home_button_points_at_us(tv, monkeypatch):
    state = {"home": brand.TV_APP_ID, "main": brand.TV_APP_ID, "auto": 1}
    session = FakeSession({brand.TV_APP_ID: brand.NAME})
    use_session(monkeypatch, session)
    helper(monkeypatch, state)
    with pytest.raises(Problem) as e:
        engine.uninstall(TV_ID)
    assert e.value.code == "home_still_assigned" and session.removed == []


def test_removable_apps_never_offers_protected_or_our_own(tv, monkeypatch):
    use_session(monkeypatch, FakeSession({brand.TV_APP_ID: brand.NAME, "org.tizen.browser": "Internet",
                                          "aBcDeFgHiJ.emanual": "e-Manual", "kLmNoPqRsT.Tubi": "Tubi"}))
    shown = engine.removable_apps(TV_ID)
    assert sorted(a["label"] for a in shown) == ["Tubi", "e-Manual"]
    assert next(a for a in shown if a["label"] == "e-Manual")["suggested"]


def test_remove_apps_reports_refusals_and_tidies_the_layout(tv, monkeypatch):
    store.save_tv(TV_ID, layout={"apps": [{"appId": "kLmNoPqRsT.Tubi", "label": "Tubi"}, {"appId": "zZzZzZzZzZ.Keep", "label": "Keep"}]})
    session = FakeSession({brand.TV_APP_ID: brand.NAME, "kLmNoPqRsT.Tubi": "Tubi", "uVwXyZaBcD.TVPlus": "TV Plus",
                           "org.tizen.browser": "Internet"}, refuse={"uVwXyZaBcD.TVPlus"})
    use_session(monkeypatch, session)
    result = engine.remove_apps(TV_ID, ["kLmNoPqRsT.Tubi", "uVwXyZaBcD.TVPlus", "org.tizen.browser", brand.TV_APP_ID, "rm -rf /"])
    assert [a["label"] for a in result["removed"]] == ["Tubi"]
    assert {a["label"]: a["why"] for a in result["refused"]} == {"TV Plus": "tv_refused", "Internet": "protected", brand.NAME: "protected"}
    assert session.removed == ["kLmNoPqRsT.Tubi"]
    assert result["layout_changed"] and [a["label"] for a in store.tv(TV_ID)["layout"]["apps"]] == ["Keep"]


@pytest.mark.parametrize("reply,was,code", [
    ("app_id[CwHome0001.Home] install completed", False, None),
    ("install failed: signature author certificate mismatch", True, "install_cert_mismatch"),
    ("install failed: not enough storage space", False, "install_no_space"),
    ("install failed[118]", False, "install_failed"),
])
def test_install_replies_map_to_problems(reply, was, code):
    problem = engine._install_reply_problem(reply, was)
    assert (problem.code if problem else None) == code


def test_update_is_offered_when_the_app_carries_a_newer_home_screen(tv):
    store.save_tv(TV_ID, installed="0.1.4", launcher="0.0.9")
    assert engine.tv_update(TV_ID)["available"] is True
    store.save_tv(TV_ID, launcher=brand.VERSION)
    assert engine.tv_update(TV_ID)["available"] is False


def test_app_update_never_fails_when_offline(monkeypatch):
    def offline(*a, **k):
        raise OSError("no network")
    monkeypatch.setattr(engine.urllib.request, "urlopen", offline)
    assert engine.app_update() == {"available": False, "current": brand.VERSION}


def test_report_has_no_private_details(tv, tmp_path, home):
    import logging
    from pathlib import Path
    (store.sub("logs") / "app.log").write_text(
        f"INFO connect {TV_ID} from {Path.home()}/x token=SECRET123 mac aa:bb:cc:dd:ee:ff user person@example.com\n")
    (store.cert_dir(TV_ID)).mkdir(parents=True)
    (store.cert_dir(TV_ID) / "distributor.p12").write_bytes(b"PRIVATEKEY")
    report = engine.write_report(tmp_path / "out")
    with zipfile.ZipFile(report) as z:
        text = "\n".join(z.read(n).decode() for n in z.namelist())
        assert not any(n.endswith(".p12") for n in z.namelist())
    for secret in (TV_ID, str(Path.home()), "SECRET123", "aa:bb:cc:dd:ee:ff", "person@example.com", "PRIVATEKEY"):
        assert secret not in text, secret
    assert "QN55LS03B" in text and brand.NAME in text


def test_background_agent_plist_and_switch(tmp_path, monkeypatch):
    """Opening the app installs a per-user launch agent; switching it off removes it."""
    import plistlib

    from tvkit import background
    calls, loaded = [], {"on": False}

    def fake(*args):
        calls.append(args)
        if args[0] == "print":
            return type("R", (), {"returncode": 0 if loaded["on"] else 1, "stderr": "", "stdout": ""})()
        loaded["on"] = args[0] in ("bootstrap", "kickstart")
        return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    monkeypatch.setattr(background, "_launchctl", fake)
    monkeypatch.setattr(background, "plist_path", lambda: tmp_path / "agent.plist")
    assert background.ensure() is True and loaded["on"]
    saved = plistlib.loads((tmp_path / "agent.plist").read_bytes())
    assert saved["ProgramArguments"][-1] == "--background" and saved["RunAtLoad"] is True
    calls.clear()
    assert background.ensure() is True and not any(c[0] in ("bootstrap", "bootout") for c in calls)   # nothing to redo
    assert background.set_enabled(False) is False and not loaded["on"] and not (tmp_path / "agent.plist").exists()
    assert background.ensure() is False                                                               # stays off
