from datetime import datetime, timedelta

from arttool.scheduler import Scheduler, current_slot, describe, last_start, next_start

WEEKDAYS = {"days": [0, 1, 2, 3, 4], "start": "06:00"}
WEEKEND = {"days": [5, 6], "start": "08:00"}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def test_last_and_next_start():
    wed_7 = datetime(2026, 12, 2, 7, 0)  # Wednesday
    assert wed_7.weekday() == 2
    assert last_start(WEEKDAYS, wed_7) == datetime(2026, 12, 2, 6, 0)
    assert last_start(WEEKDAYS, datetime(2026, 12, 2, 5, 0)) == datetime(2026, 12, 1, 6, 0)
    assert last_start(WEEKEND, wed_7) == datetime(2026, 11, 29, 8, 0)  # last Sunday
    assert next_start(WEEKEND, wed_7) == datetime(2026, 12, 5, 8, 0)
    assert last_start(None, wed_7) is None
    assert describe(WEEKDAYS) == "Weekdays at 06:00" and describe(WEEKEND) == "Weekends at 08:00"


def test_current_slot_picks_latest_start():
    colls = [{"slug": "paintings", "schedule": WEEKDAYS}, {"slug": "photos", "schedule": WEEKEND}]
    assert current_slot(colls, datetime(2026, 12, 2, 7))[0] == "paintings"   # Wed
    assert current_slot(colls, datetime(2026, 12, 5, 9))[0] == "photos"      # Sat 9am
    assert current_slot(colls, datetime(2026, 12, 5, 7))[0] == "paintings"   # Sat 7am: Fri's paintings still on
    assert current_slot(colls, datetime(2026, 12, 7, 5, 59))[0] == "photos"  # Mon 5:59 -> Sun photos
    assert current_slot([{"slug": "x", "schedule": None}], datetime(2026, 12, 2)) is None


def setup(lib, jpeg):
    p = lib.create("Paintings", "painting")
    lib.add_image(p, "a.jpg", jpeg())
    lib.update(p, schedule=WEEKDAYS)
    ph = lib.create("Photos", "photo")
    lib.add_image(ph, "b.jpg", jpeg())
    lib.update(ph, schedule=WEEKEND)
    return p, ph


def live(state, tv):
    return state.load()["tvs"].get(tv, {}).get("live_collection")


def test_schedule_switches_and_catches_up(lib, pusher, state, tvs, jpeg):
    p, ph = setup(lib, jpeg)
    clock = Clock(datetime(2026, 12, 4, 10, 0))  # Friday 10:00
    sch = Scheduler(lib, pusher, state, clock=clock)
    # startup catch-up: paintings should be live
    acts = sch.tick()
    assert acts == {"living": "push paintings: done", "bedroom": "push paintings: done"}
    assert live(state, "living") == "paintings"
    # nothing to do on the next tick
    clock.t += timedelta(minutes=1)
    assert sch.tick() == {}
    # Saturday 08:00 -> photos
    clock.t = datetime(2026, 12, 5, 8, 0)
    sch.tick()
    assert live(state, "living") == "photos" and live(state, "bedroom") == "photos"
    # Mac asleep all of Sunday night -> wakes Monday 09:30 -> catch up to paintings
    clock.t = datetime(2026, 12, 7, 9, 30)
    sch.tick()
    assert live(state, "living") == "paintings"


def test_manual_push_not_reverted_until_next_slot(lib, pusher, state, tvs, jpeg):
    p, ph = setup(lib, jpeg)
    clock = Clock(datetime(2026, 12, 4, 10, 0))
    sch = Scheduler(lib, pusher, state, clock=clock)
    sch.tick()
    pusher.push(ph)  # user makes photos live by hand on Friday
    clock.t += timedelta(hours=3)
    sch.tick()
    assert live(state, "living") == "photos"
    clock.t = datetime(2026, 12, 7, 6, 0)  # Monday 06:00 -> paintings again
    sch.tick()
    assert live(state, "living") == "paintings"


def test_offline_tv_retried_with_backoff(lib, pusher, state, tvs, jpeg):
    p, ph = setup(lib, jpeg)
    tvs["bedroom"].online = False
    clock = Clock(datetime(2026, 12, 4, 10, 0))
    sch = Scheduler(lib, pusher, state, clock=clock)
    acts = sch.tick()
    assert acts["bedroom"] == "push paintings: queued"
    clock.t += timedelta(seconds=30)
    assert sch.tick().get("bedroom") == "waiting (backoff)"
    tvs["bedroom"].online = True
    clock.t += timedelta(minutes=2)
    acts = sch.tick()
    assert acts["bedroom"] == "push paintings: done"
    assert live(state, "bedroom") == "paintings"


def test_writes_disabled_only_records_decision(cfg, lib, tvs, state, jpeg):
    from arttool.push import Pusher
    cfg["allow_tv_writes"] = False
    pusher = Pusher(cfg, lib, tvs, state)
    setup(lib, jpeg)
    sch = Scheduler(lib, pusher, state, clock=Clock(datetime(2026, 12, 4, 10, 0)))
    acts = sch.tick()
    assert acts["living"] == "push paintings: dry-run"
    assert all(tv.writes() == [] for tv in tvs.values())
    assert state.load()["sched"]["living"]["would_push"] == "paintings"


def test_status(lib, pusher, state, jpeg):
    setup(lib, jpeg)
    sch = Scheduler(lib, pusher, state, clock=Clock(datetime(2026, 12, 4, 10, 0)))
    st = sch.status()
    assert st["current"]["collection"] == "paintings"
    assert st["next"] == {"collection": "photos", "at": "2026-12-05T08:00"}
