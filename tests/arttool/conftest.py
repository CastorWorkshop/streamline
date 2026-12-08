import io
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from arttool.config import load_config  # noqa: E402
from arttool.library import Library  # noqa: E402
from arttool.push import Pusher, StateStore  # noqa: E402
from fake_tv import FakeTV  # noqa: E402


def make_jpeg(w=800, h=600, color=(120, 80, 40)) -> bytes:
    im = Image.new("RGB", (w, h), color)
    # a gradient so autocontrast has something to do
    for x in range(0, w, max(1, w // 40)):
        for y in range(h):
            im.putpixel((x, y), (x * 255 // w, y * 255 // h, 128))
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def cfg(tmp_path):
    c = load_config(path=None, overrides={"data_dir": str(tmp_path / "data"),
                                          "allow_tv_writes": True,
                                          "inbox_dir": str(tmp_path / "library"),
                                          "collections_dirs": [str(tmp_path / "collections")],
                                          # Tests use the global default (favourites) unless they set a per-TV one.
                                          "tvs": {"living": {"name": "Living room", "host": "192.0.2.10",
                                                             "width": 3840, "height": 2160},
                                                  "bedroom": {"name": "Bedroom", "host": "192.0.2.11",
                                                              "width": 1920, "height": 1080}}})
    return c


@pytest.fixture
def lib(cfg):
    return Library(cfg["data_dir"])


@pytest.fixture
def state(cfg):
    return StateStore(cfg["data_dir"])


@pytest.fixture
def tvs():
    tvs = {
        "living": FakeTV("living", "Living room", 3840, 2160,
                         existing=[f"MY_F00{i:02d}" for i in range(28, 39)] + ["SAM-S1112601"]),
        "bedroom": FakeTV("bedroom", "Bedroom", 1920, 1080, existing=["SAM-S10003035"]),
    }
    tvs["living"].items["MY_F0038"]["height"] = 2805  # the one non-16:9 phone photo, as on the real TV
    return tvs


@pytest.fixture
def pusher(cfg, lib, tvs, state):
    return Pusher(cfg, lib, tvs, state)


@pytest.fixture
def jpeg():
    return make_jpeg
