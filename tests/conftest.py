import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["TVKIT_DEMO"] = "frame"      # the server and local site use the pretend TV in tests


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Every test gets its own empty app folder; nothing touches the real one."""
    monkeypatch.setenv("TVKIT_HOME", str(tmp_path / "home"))
    return tmp_path / "home"
