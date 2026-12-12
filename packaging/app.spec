# PyInstaller recipe for the Mac app.  Build with:  packaging/build.sh
import json
from pathlib import Path

root = Path(SPECPATH).parent
brand = json.loads((root / "tvkit" / "brand.json").read_text())


def tree(src, dest):
    return [(str(p), str(Path(dest) / p.relative_to(root / src).parent))
            for p in (root / src).rglob("*") if p.is_file() and p.name != ".DS_Store"]


datas = ([(str(root / "tvkit" / "brand.json"), "tvkit")]
         + tree("tvkit/ui", "tvkit/ui") + tree("tvkit/helper", "tvkit/helper")
         + tree("tvkit/vendor/aerotizen/ca", "tvkit/vendor/aerotizen/ca")
         + tree("launcher", "tvkit/launcher") + tree("siteapp", "tvkit/siteapp") + tree("collections", "tvkit/collections")
         + [(str(root / "tvkit/vendor/aerotizen/LICENSE"), "tvkit/vendor/aerotizen")]
         + tree("arttool/templates", "arttool/templates") + tree("arttool/static", "arttool/static")
         + [(str(root / name), ".") for name in ("LICENSE", "NOTICE.md")])

a = Analysis([str(root / "packaging" / "run.py")], pathex=[str(root)], datas=datas,
             hiddenimports=["tvkit.demo", "arttool.app", "waitress", "webview.platforms.cocoa"],
             excludes=["tkinter", "pytest", "numpy"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=brand["name"], console=False, target_arch=None)
coll = COLLECT(exe, a.binaries, a.datas, name=brand["name"])
app = BUNDLE(coll, name=brand["name"] + ".app", icon=str(root / "packaging" / "icon.icns"),
             bundle_identifier=brand["bundle_id"], version=brand["version"],
             info_plist={
                 "CFBundleDisplayName": brand["name"],
                 "CFBundleShortVersionString": brand["version"],
                 "LSMinimumSystemVersion": "12.0",
                 "NSHighResolutionCapable": True,
                 "NSLocalNetworkUsageDescription":
                     f"{brand['name']} needs to find your Samsung TV on your Wi-Fi and send your home screen to it.",
                 "NSBonjourServices": ["_http._tcp"],
                 "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
             })
