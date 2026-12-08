"""In-memory stand-in for a Frame TV, used by tests."""
from __future__ import annotations

import itertools
import threading
import time

from arttool.tv import TV, TVError, TVTimeout, run_with_deadline


class FakeTV(TV):
    def __init__(self, key="living", name="Living room", width=3840, height=2160,
                 existing=None, online=True, art_service=True, hang=False, timeout=0.5):
        self.key, self.name, self.width, self.height = key, name, width, height
        self.online = online            # REST reachable
        self.art_service = art_service  # art channel answers
        self.hang = hang                # art calls block forever (like the real TV)
        self.timeout = timeout
        # content_id -> record. "existing" = the user's own photos/Art Store items.
        self.items = {cid: {"content_id": cid, "ours": False,
                            "category_id": "MY-C0008" if cid.startswith("SAM-") else "MY-C0002",
                            "matte_id": "none", "portrait_matte_id": "flexible_polar",
                            "width": width, "height": height}
                      for cid in (existing or [])}
        self._ids = itertools.count(100)
        self.calls = []  # (method, args)
        self.slideshow_state = {"value": "off", "category_id": "MY-C0002", "type": "slideshow"}
        self.brightness = 5
        self.color_temperature = 0
        self.selected = None
        self.fail_uploads_after = None
        self.fail_favourite = False
        self.fail_on = None  # name of a write method that should fail
        self.favourites = set()  # content_ids marked favourite

    # --- plumbing
    def _art(self, name, fn, *args):
        self.calls.append((name, args))
        if self.fail_on == name:
            raise TVError(f"{name} failed")
        if not self.online:
            raise TVError("unreachable")
        if self.hang:
            ev = threading.Event()
            return run_with_deadline(lambda: ev.wait(10), self.timeout, on_timeout=ev.set)
        if not self.art_service:
            raise TVTimeout("timed out")
        return fn()

    # --- reads
    def device_info(self):
        if not self.online:
            raise TVError("unreachable")
        return {"modelName": "FAKE", "PowerState": "on"}

    def reachable(self):
        return self.online

    def artmode(self):
        return self._art("artmode", lambda: "on")

    def current(self):
        return self._art("current", lambda: {"content_id": self.selected})

    def my_photos(self):
        return self._art("my_photos", lambda: [dict(v) for v in self.items.values()
                                               if v["category_id"] == "MY-C0002"])

    def slideshow(self):
        return self._art("slideshow", lambda: dict(self.slideshow_state))

    def settings(self):
        return self._art("settings", lambda: {"brightness": str(self.brightness),
                                              "color_temperature": str(self.color_temperature)})

    def thumbnails(self, content_ids):
        return self._art("thumbnails", lambda: {cid: b"\xff\xd8thumb-" + cid.encode()
                                                for cid in content_ids if cid in self.items})

    # --- writes
    def upload(self, data, matte, portrait_matte):
        def do():
            if self.fail_uploads_after is not None:
                if self.fail_uploads_after <= 0:
                    raise TVError("upload failed")
                self.fail_uploads_after -= 1
            assert data[:2] == b"\xff\xd8", "not a JPEG"
            cid = f"MY_F{next(self._ids):04d}"
            self.items[cid] = {"content_id": cid, "category_id": "MY-C0002", "ours": True,
                               "matte": matte, "size": len(data)}
            return cid
        return self._art("upload", do, matte)

    def delete(self, content_ids):
        def do():
            for cid in content_ids:
                self.items.pop(cid, None)
        return self._art("delete", do, list(content_ids))

    def select(self, content_id):
        return self._art("select", lambda: setattr(self, "selected", content_id), content_id)

    def set_favourite(self, content_id, on):
        def do():
            if self.fail_favourite:
                raise TVError("favourite failed")
            if content_id not in self.items:
                raise TVError("no such item")
            (self.favourites.add if on else self.favourites.discard)(content_id)
        return self._art("set_favourite", do, content_id, on)

    def change_matte(self, content_id, matte, portrait_matte):
        def do():
            if content_id not in self.items:
                raise TVError("no such item")
            self.items[content_id]["matte_id"] = matte
            if portrait_matte:
                self.items[content_id]["portrait_matte_id"] = portrait_matte
        return self._art("change_matte", do, content_id, matte, portrait_matte)

    def set_slideshow(self, minutes, shuffle, category_id):
        return self._art("set_slideshow", lambda: self.slideshow_state.update(
            value=str(minutes) if minutes > 0 else "off", category_id=category_id,
            type="shuffleslideshow" if shuffle else "slideshow"), minutes, shuffle, category_id)

    def set_brightness(self, value):
        return self._art("set_brightness", lambda: setattr(self, "brightness", value), value)

    def set_color_temperature(self, value):
        return self._art("set_color_temperature", lambda: setattr(self, "color_temperature", value), value)

    def writes(self):
        return [c for c in self.calls if c[0] in
                ("upload", "delete", "select", "set_favourite", "change_matte", "set_slideshow", "set_brightness", "set_color_temperature")]
