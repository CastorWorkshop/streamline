"""The product's name and addresses live in brand.json, and nowhere else.

To rename the product, edit brand.json (and run tools/rename.py to refresh the
few generated files, such as the Mac app's name and the website copy).
"""
import json
from pathlib import Path

_BRAND = json.loads((Path(__file__).parent / "brand.json").read_text())

NAME = _BRAND["name"]
SLUG = _BRAND["slug"]
TAGLINE = _BRAND["tagline"]
BUNDLE_ID = _BRAND["bundle_id"]
MAKER = _BRAND["maker"]
SITE = _BRAND["site"]
HELP = _BRAND["help"]
REPO = _BRAND["repo"]
LOCAL_HOST = _BRAND["local_host"]
TV_APP_ID = _BRAND["tv_app_id"]
TV_PACKAGE_ID = _BRAND["tv_package_id"]
VERSION = _BRAND["version"]


def as_dict():
    return dict(_BRAND)
