"""Collection scheduling (v1.1).

A collection may have a schedule: {"days": [0..6] (Mon=0), "start": "HH:MM"}.
At any moment the collection whose most recent scheduled start is the latest
is the one that "should be live". Each such start is a *slot*, identified as
"<slug>@<ISO start time>".

Per TV the scheduler remembers the last slot it applied successfully
(state["sched"][tv]["applied_slot"]). On every tick, if the current slot
differs from the applied one, it pushes the slot's collection to that TV.
Consequences:
  * A manual "Make live" isn't reverted until the next scheduled start.
  * Catch-up after startup or Mac wake is automatic: the current slot hasn't
    been applied yet, so it's pushed on the first tick.
  * A failed/queued push is retried with exponential backoff (1, 2, 4 ... 60 min).
  * While TV writes are disabled, the scheduler only records what it would do.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Callable

from .library import Library
from .push import REFUSED_RETRY_MIN, Pusher, StateStore

log = logging.getLogger(__name__)

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MAX_BACKOFF_MIN = 60


def parse_schedule(sched) -> tuple[list[int], int, int] | None:
    if not sched or not isinstance(sched, dict):
        return None
    days = sorted({int(d) for d in sched.get("days", []) if 0 <= int(d) <= 6})
    try:
        hh, mm = (int(x) for x in str(sched.get("start", "")).split(":"))
    except ValueError:
        return None
    if not days or not (0 <= hh < 24 and 0 <= mm < 60):
        return None
    return days, hh, mm


def last_start(sched, now: datetime) -> datetime | None:
    """Most recent scheduled start at or before `now` (looks back 7 days)."""
    p = parse_schedule(sched)
    if not p:
        return None
    days, hh, mm = p
    for back in range(0, 8):
        day = now - timedelta(days=back)
        if day.weekday() in days:
            start = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if start <= now:
                return start
    return None


def next_start(sched, now: datetime) -> datetime | None:
    p = parse_schedule(sched)
    if not p:
        return None
    days, hh, mm = p
    for fwd in range(0, 8):
        day = now + timedelta(days=fwd)
        if day.weekday() in days:
            start = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if start > now:
                return start
    return None


def describe(sched) -> str:
    p = parse_schedule(sched)
    if not p:
        return "not scheduled"
    days, hh, mm = p
    if days == [0, 1, 2, 3, 4]:
        d = "Weekdays"
    elif days == [5, 6]:
        d = "Weekends"
    elif days == list(range(7)):
        d = "Every day"
    else:
        d = ", ".join(DAY_NAMES[i] for i in days)
    return f"{d} at {hh:02d}:{mm:02d}"


def current_slot(collections: list[dict], now: datetime) -> tuple[str, datetime] | None:
    best = None
    for c in collections:
        st = last_start(c.get("schedule"), now)
        if st and (best is None or st > best[1] or (st == best[1] and c["slug"] < best[0])):
            best = (c["slug"], st)
    return best


class Scheduler:
    def __init__(self, library: Library, pusher: Pusher, state: StateStore,
                 clock: Callable[[], datetime] = datetime.now):
        self.lib = library
        self.pusher = pusher
        self.state = state
        self.clock = clock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _sched_state(self, s: dict, tv: str) -> dict:
        return s.setdefault("sched", {}).setdefault(tv, {})

    def status(self) -> dict:
        now = self.clock()
        colls = [c for c in self.lib.list() if not c.get("hidden_collection")]
        slot = current_slot(colls, now)
        upcoming = sorted(
            ((next_start(c.get("schedule"), now), c["slug"]) for c in colls
             if next_start(c.get("schedule"), now)), key=lambda x: x[0])
        s = self.state.load()
        return {
            "now": now.isoformat(timespec="minutes"),
            "current": slot and {"collection": slot[0], "since": slot[1].isoformat(timespec="minutes")},
            "next": upcoming[0] and {"collection": upcoming[0][1],
                                     "at": upcoming[0][0].isoformat(timespec="minutes")} if upcoming else None,
            "tvs": s.get("sched", {}),
        }

    def tick(self) -> dict:
        """One scheduling pass. Returns {tv: action} for logging/tests."""
        now = self.clock()
        slot = current_slot([c for c in self.lib.list() if not c.get("hidden_collection")], now)
        actions = {}
        # Retry manual pushes that were queued while a TV was offline.
        for tv, res in self.pusher.process_queue().items():
            actions[tv] = f"retried queued push: {res.get('status')}"
        if slot is None:
            return actions
        slug, start = slot
        slot_id = f"{slug}@{start.isoformat(timespec='minutes')}"
        ts = now.timestamp()
        for tv in self.pusher.tvs:
            s = self.state.load()
            st = self._sched_state(s, tv)
            if st.get("applied_slot") == slot_id:
                continue
            if st.get("slot") != slot_id:  # new slot: reset backoff
                st.update({"slot": slot_id, "fails": 0, "next_try": 0})
                self.state.save(s)
            if ts < st.get("next_try", 0):
                actions[tv] = "waiting (backoff)"
                continue
            result = self.pusher.push(slug, [tv])
            status = result["results"][tv]["status"]
            s = self.state.load()
            st = self._sched_state(s, tv)
            st["last_attempt"] = int(ts)
            st["last_status"] = status
            if status == "done":
                st.update({"applied_slot": slot_id, "fails": 0, "next_try": 0})
            elif status == "dry-run":
                # Writes disabled: remember the decision, check again in 10 min.
                st["would_push"] = slug
                st["next_try"] = ts + 600
            else:
                st["fails"] = st.get("fails", 0) + 1
                wait = min(MAX_BACKOFF_MIN, 2 ** (st["fails"] - 1))
                if result["results"][tv].get("refused"):
                    wait = max(wait, REFUSED_RETRY_MIN)
                st["next_try"] = ts + 60 * wait
            self.state.save(s)
            actions[tv] = f"push {slug}: {status}"
        return actions

    # ---------- background loop
    def start(self, interval: float = 60) -> None:
        if self._thread:
            return
        self._thread = threading.Thread(target=self._run, args=(interval,), daemon=True,
                                        name="scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self, interval: float) -> None:
        last = time.time()
        while not self._stop.is_set():
            gap = time.time() - last
            if gap > interval * 3:
                log.info("clock jumped %.0fs (Mac probably woke); catching up", gap)
            last = time.time()
            try:
                actions = self.tick()
                if actions:
                    log.info("scheduler: %s", actions)
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            self._stop.wait(interval)
