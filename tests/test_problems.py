import re
from pathlib import Path

from tvkit.problems import CATALOG, Problem

ROOT = Path(__file__).resolve().parent.parent


def test_every_problem_reads_as_instructions():
    for code, entry in CATALOG.items():
        shown = Problem(code).to_dict()
        assert shown["title"] and shown["steps"], code
        assert "{" not in shown["title"] + shown["body"] + " ".join(shown["steps"]), f"{code} leaves a blank unfilled"
        assert not re.search(r"\b(sdb|vconf|wgt|errno|traceback|stderr)\b", shown["title"] + shown["body"], re.I), \
            f"{code} uses jargon a person cannot act on"


def test_every_code_raised_in_the_app_exists():
    used = set()
    for path in (ROOT / "tvkit").glob("*.py"):
        used |= set(re.findall(r'Problem\("([a-z_]+)"', path.read_text()))
    used |= set(re.findall(r'CertError\("([a-z_]+)"', (ROOT / "tvkit/vendor/aerotizen/certs.py").read_text())) & set(CATALOG)
    used.discard("code")     # the word in the module's own docstring
    assert used and used <= set(CATALOG), used - set(CATALOG)


def test_context_is_filled_in():
    shown = Problem("tv_unreachable", host="192.168.1.9").to_dict()
    assert "192.168.1.9" in shown["title"] + shown["body"] + " ".join(shown["steps"])
    assert Problem("tv_unreachable").to_dict()["title"]      # a missing value never crashes the message


def test_help_page_covers_every_problem(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("site_tool", ROOT / "tools/site.py")
    site = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(site)
    page = site.help_page()
    for code in CATALOG:
        assert f'id="{code}"' in page, code
    assert "Not affiliated with Samsung" in page and "Not affiliated with Samsung" in site.landing()
