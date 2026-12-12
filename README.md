# Streamline

A calm home screen for Samsung TVs, and the Mac app that installs it.

Streamline replaces Samsung's busy home screen with one that shows your apps, the HDMI
devices that are actually plugged in, what you were last watching, and nothing else. On
The Frame it also runs a small page (http://tv.local) for putting your own art on the TV.

**Most people should just download the app:** https://streamline.castorworkshop.com

Not affiliated with Samsung.

## What it does

| | |
|---|---|
| Finds your TV | Samsung smart TVs from 2019 on (Tizen). Mac only. |
| Walks you through Developer Mode | With your Mac's address shown large, and live checks. |
| Signs and installs the home screen | Using a free Samsung account, in your own browser. |
| Points the Home button at it | Works on most 2022 to 2024 models. Saved first, checked after, undone if refused. |
| Turns on "Start with Smart Hub Home" | So the TV opens on it. Guided by hand where the TV will not allow it. |
| Websites as apps | Any address gets its own app and tile on the TV. Best with sites that work by remote. |
| Quiet-settings checklist | Privacy, Samsung TV Plus, ad-blocking DNS. |
| Removes unused apps | Where Samsung allows it, with remote steps where it does not. |
| Frame art | Upload, crop, slideshow, plus a starter collection of public-domain paintings. |
| Put everything back | One button. |

Every failure the app knows about has plain instructions: see `tvkit/problems.py`.

## Run from source

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m tvkit                          # the app
TVKIT_DEMO=frame .venv/bin/python -m tvkit --browser   # with a pretend TV (also: plain, old, flaky)
.venv/bin/pytest
```

## Build the Mac app

```bash
packaging/build.sh
```

This makes `dist/Streamline.app` and a `.dmg`. Without an Apple Developer ID the app is
ad-hoc signed: it runs on the Mac that built it, and other Macs will need right-click, Open.
See the comments in `packaging/build.sh` for signing and notarising.

## Layout

| Path | What |
|---|---|
| `tvkit/` | The Mac app: engine, error catalogue, local server, setup screens (`ui/`) |
| `tvkit/brand.json` | The one place the name, addresses and IDs are set |
| `tvkit/vendor/aerotizen/` | AeroTizen's TV connection, signer and certificate code (MIT) |
| `launcher/` | The home screen that runs on the TV, including the watcher service |
| `siteapp/` | The tiny TV app that opens a website, one copy per site (`tvkit/sites.py`) |
| `helper-src/` | Source of the small .NET helper that changes the Home button on the TV |
| `arttool/` | The Frame art page |
| `collections/classics/` | The starter art collection |
| `packaging/` | PyInstaller recipe and build script |

## Thanks

Streamline stands on [AeroTizen](https://github.com/helalaou/AeroTizen). See `NOTICE.md`.

MIT licence.
