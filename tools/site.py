"""Write the website (landing page + help page) into a folder, ready to deploy as static files.

  python tools/site.py /path/to/castorworkshop.com/streamline

The help page is generated from tvkit/problems.py, so every "Open the help page" link in the
app lands on the matching entry, with the same words the app shows.
"""
import html
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tvkit import brand  # noqa: E402
from tvkit.problems import CATALOG, RESTART_HELP, TV_IP_HELP  # noqa: E402

N = brand.NAME
DOWNLOAD = f"{brand.REPO}/releases/latest/download/{N}.dmg"

CSS = """
:root{--bg:#f5f5f6;--paper:#fff;--ink:#14171f;--soft:#5b6270;--line:#e1e3e8;--blue:#17309f;--tint:#e9ecf8}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.6 Commissioner,-apple-system,BlinkMacSystemFont,"Helvetica Neue",sans-serif;-webkit-font-smoothing:antialiased}
.wrap{max-width:60rem;margin:0 auto;padding:0 1.5rem}
header.top{display:flex;justify-content:space-between;align-items:center;padding:1.6rem 0}
header.top img{height:20px;display:block}
header.top nav a{margin-left:1.4rem;color:var(--soft);text-decoration:none;font-weight:500}
header.top nav a:hover{color:var(--blue)}
h1{font-size:clamp(2.1rem,5vw,3.3rem);line-height:1.08;letter-spacing:-.02em;font-weight:800;margin:2.5rem 0 1rem;max-width:16em}
h2{font-size:1.6rem;line-height:1.2;letter-spacing:-.01em;font-weight:700;margin:3.5rem 0 1rem}
h3{font-size:1.1rem;font-weight:700;margin:0 0 .3rem}
p{margin:0 0 1rem}.lede{font-size:1.25rem;color:var(--soft);max-width:34em}
a{color:var(--blue)}
.btn{display:inline-block;background:var(--blue);color:#fff;font-weight:700;padding:.95rem 1.7rem;border-radius:12px;text-decoration:none;font-size:1.05rem}
.btn:hover{background:#10237c}.cta{margin:1.8rem 0 .6rem}.small{font-size:.92rem;color:var(--soft)}
.shot{width:100%;height:auto;border-radius:14px;display:block;box-shadow:0 20px 60px rgba(20,23,31,.18);margin:2.5rem 0 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:1rem}
.card{background:var(--paper);border:1px solid var(--line);border-radius:14px;padding:1.3rem 1.4rem}
.card p:last-child{margin-bottom:0}
ol.steps{counter-reset:n;list-style:none;padding:0;margin:0}
ol.steps li{counter-increment:n;position:relative;padding:0 0 1.1rem 3rem}
ol.steps li::before{content:counter(n);position:absolute;left:0;top:0;width:2rem;height:2rem;border-radius:50%;background:var(--blue);color:#fff;font-weight:700;display:grid;place-items:center}
table{border-collapse:collapse;width:100%;background:var(--paper);border-radius:14px;overflow:hidden;border:1px solid var(--line)}
td,th{text-align:left;padding:.8rem 1.1rem;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border-bottom:0}
.note{background:var(--tint);border-radius:12px;padding:1rem 1.2rem;margin:1rem 0}
details{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:.9rem 1.2rem;margin:0 0 .6rem}
details[open]{border-color:var(--blue)}summary{font-weight:700;cursor:pointer}
details ol{padding-left:1.3rem}details :target{outline:none}
footer{margin:5rem 0 3rem;padding-top:1.5rem;border-top:1px solid var(--line);color:var(--soft);font-size:.92rem}
footer a{color:var(--soft)}
"""

HEAD = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{description}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:image" content="{site}/images/home-screen.jpg">
<meta property="og:url" content="{site}{path}">
<meta property="og:type" content="website">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="/images/icon.png" type="image/png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Commissioner:wght@400;500;700;800&display=swap">
<link rel="stylesheet" href="/style.css">
</head>
<body>
<div class="wrap">
<header class="top">
  <a href="/"><img src="/images/wordmark.svg" alt="{name}"></a>
  <nav><a href="/#how">How it works</a><a href="/help/">Help</a><a href="{repo}">Source</a></nav>
</header>
"""

FOOT = """
<footer>
  <p>{name} is made by <a href="https://castorworkshop.com">Castor Workshop</a>. Free and open source (MIT).
  Built on <a href="https://github.com/helalaou/AeroTizen">AeroTizen</a>.</p>
  <p>Not affiliated with Samsung. Samsung and The Frame are trademarks of Samsung Electronics, used here only to say which TVs this works with.</p>
</footer>
</div>
</body>
</html>
"""


def page(title, description, path, body):
    values = dict(title=title, description=description, path=path, site=brand.SITE, name=N, repo=brand.REPO)
    return HEAD.format(**values) + body + FOOT.format(**values)


def landing():
    return page(f"{N}: a calm home screen for your Samsung TV",
                f"{N} replaces the Samsung TV home screen with one that shows only your apps and inputs. No ads. A free Mac app sets it up in about 15 minutes.",
                "/", f"""
<main>
<h1>Your Samsung TV, without the clutter.</h1>
<p class="lede">{N} replaces the busy home screen with one that shows your apps, the devices you have plugged in, and what you were last watching. No ads, no rows of suggestions. A free Mac app sets it up for you.</p>
<p class="cta"><a class="btn" id="download" href="{DOWNLOAD}">Download for Mac</a></p>
<p class="small">Free. macOS 12 or later. Works with Samsung smart TVs from 2019 on. <a href="#fit">Will it work on mine?</a></p>
<img class="shot" src="/images/home-screen.jpg" width="1920" height="1080" alt="The {N} home screen on a TV: a clock, a row of app tiles, HDMI devices and scenes, over a photograph from the Webb telescope.">

<h2>What you get</h2>
<div class="grid">
  <div class="card"><h3>Only your apps</h3><p>You choose the tiles and their order. Nothing else appears.</p></div>
  <div class="card"><h3>The Home button opens it</h3><p>On most 2022 to 2024 TVs, the remote's Home button and switching the TV on both go straight to it.</p></div>
  <div class="card"><h3>Continue watching</h3><p>Pick up where you left off, in apps that share it. One press goes straight to the episode.</p></div>
  <div class="card"><h3>Inputs that exist</h3><p>HDMI tiles appear for the devices you have, even while they are off. Empty ports stay hidden.</p></div>
  <div class="card"><h3>Scenes</h3><p>A fireplace, a rainy window or a snowy one. Each tile opens a long, calm video in the TV&rsquo;s own YouTube app.</p></div>
  <div class="card"><h3>Art for The Frame</h3><p>Put your own pictures on a Frame from any phone at home, at <b>tv.local</b>. Comes with a starter set of classic paintings.</p></div>
</div>

<h2 id="how">How it works</h2>
<ol class="steps">
  <li><b>Download {N} and open it.</b> It finds your TV on your Wi-Fi.</li>
  <li><b>Switch on Developer Mode on the TV.</b> A setting Samsung builds in. The app shows each button to press and watches until it is done. One step is unplugging the TV for a minute.</li>
  <li><b>Sign in to a free Samsung account</b> in your own browser, so Samsung can issue a certificate for your TV. {N} never sees your password.</li>
  <li><b>Choose your tiles</b> and watch a live preview.</li>
  <li><b>Install.</b> The app sends the home screen to the TV, points the Home button at it, and checks that it worked.</li>
  <li><b>Quieten the rest.</b> A short checklist for Samsung's tracking and ad settings, with where to find each one.</li>
</ol>
<div class="note"><b>Everything can be undone.</b> The app saves your TV's original setting before changing anything, and “Put everything back” restores it and removes the home screen.</div>

<h2 id="fit">Will it work on my TV?</h2>
<table>
<tr><th>TV</th><th>Home screen</th><th>Home button opens it</th></tr>
<tr><td>2022, 2023, 2024 models</td><td>Yes</td><td>Yes, on most</td></tr>
<tr><td>2025 and newer</td><td>Yes</td><td>On some. The app tries, checks, and undoes it if the TV refuses.</td></tr>
<tr><td>2019, 2020, 2021 models</td><td>Yes, as an app you open</td><td>Usually not. An experimental mode brings the home screen back when you leave an app.</td></tr>
<tr><td>2018 and older, or not a Samsung</td><td>No</td><td>No</td></tr>
</table>
<p class="small" style="margin-top:1rem">The app tells you which of these applies before you spend any time. Art upload needs a Frame. You need a Mac to set it up; after that the TV works without it, and the Mac is only needed to change your tiles or update.</p>

<h2>Questions</h2>
<details><summary>Is this safe for my TV?</summary><p>It uses Developer Mode, which Samsung provides for installing your own apps. It does not modify the TV's software. The one setting it changes (what the Home button opens) is saved first and can be put back from the app.</p></details>
<details><summary>Does it block ads?</summary><p>It replaces the screen where Samsung shows them, so you stop seeing them day to day. The setup checklist also shows how to switch off Samsung's viewing tracking and, if you want, point the TV at an ad-blocking DNS service.</p></details>
<details><summary>What does it send, and to whom?</summary><p>Nothing about you goes to Castor Workshop. The Mac app talks to your TV on your home network, to Samsung when you sign in, and to this website to check for a newer version. The TV fetches the weather from Open-Meteo if you turn weather on.</p></details>
<details><summary>Why does macOS warn me when I open it?</summary><p>See <a href="/help/#open-on-mac">opening the app the first time</a>.</p></details>
<details><summary>Can I still get to Samsung's screen and settings?</summary><p>Yes. A tile called “TV menu” opens it, and the Settings button on the remote works as before.</p></details>
<p>Stuck on a step? The <a href="/help/">help page</a> has every message the app can show, and what to do about each.</p>
</main>
""")


SECTIONS = [
    ("Finding the TV", ["no_network", "no_tv_found", "bad_ip", "tv_unreachable", "local_network_blocked", "not_samsung", "tv_too_old", "ip_changed"]),
    ("Developer Mode", ["dev_off", "dev_wrong_ip", "dev_needs_restart", "sdb_refused", "sdb_busy"]),
    ("Samsung sign-in", ["signin_timeout", "signin_cancelled", "signin_port_busy", "no_browser", "samsung_refused", "samsung_unreachable", "no_certs"]),
    ("Installing the home screen", ["install_cert_mismatch", "install_no_space", "install_failed", "install_unconfirmed", "connection_lost"]),
    ("The Home button", ["home_unsupported", "home_not_installed", "home_changed_elsewhere", "home_no_backup", "home_helper_failed", "home_still_assigned"]),
    ("Art", ["not_a_frame", "art_port_busy"]),
    ("Anything else", ["unexpected"]),
]
EXAMPLE = {"name": N, "help": brand.HELP, "host": "192.168.1.23", "my_ip": "192.168.1.40", "tv_has": "192.168.1.4",
           "model": "your TV", "current": "another app", "detail": "", "port": "8042", "local_host": brand.LOCAL_HOST}


class _Fill(dict):
    def __missing__(self, key):
        return "…"


def help_page():
    listed = {code for _, codes in SECTIONS for code in codes}
    missing = set(CATALOG) - listed
    sections = SECTIONS + ([("More", sorted(missing))] if missing else [])
    fill = _Fill(EXAMPLE)
    out = [f"""
<main>
<h1>Help</h1>
<p class="lede">Every message {N} can show, and what to do about it. The app links straight to the right one.</p>

<h2 id="open-on-mac">Opening the app the first time</h2>
<ol class="steps">
  <li>Open the downloaded file and drag <b>{N}</b> onto the Applications folder.</li>
  <li>Open {N} from Applications.</li>
  <li>If macOS says it “cannot be opened because Apple cannot check it”, open <b>System Settings</b>, then <b>Privacy &amp; Security</b>, scroll down, and choose <b>Open Anyway</b> next to {N}.</li>
  <li>When macOS asks whether {N} may <b>find devices on your local network</b>, choose <b>Allow</b>. Without it the app cannot see your TV. To change it later: System Settings, Privacy &amp; Security, Local Network.</li>
  <li>If macOS asks whether to <b>accept incoming network connections</b>, choose <b>Allow</b>. The TV uses this to answer the app.</li>
</ol>

<h2 id="basics">Two things that come up often</h2>
<div class="card" id="tv-ip"><h3>Finding the TV's IP address</h3><p>{html.escape(TV_IP_HELP)}</p></div>
<div class="card" id="restart" style="margin-top:1rem"><h3>Restarting the TV fully</h3><p>{html.escape(RESTART_HELP)}</p></div>
"""]
    for title, codes in sections:
        out.append(f"<h2>{html.escape(title)}</h2>")
        for code in codes:
            entry = CATALOG[code]
            steps = "".join(f"<li>{html.escape(s.format_map(fill))}</li>" for s in entry["steps"])
            out.append(f'<details id="{code}"><summary>{html.escape(entry["title"].format_map(fill))}</summary>'
                       f'<p>{html.escape(entry["body"].format_map(fill))}</p><ol>{steps}</ol></details>')
    out.append(f"""
<h2 id="undo">Putting everything back</h2>
<p>Open {N}, choose your TV, then <b>Put everything back</b>. It gives the Home button back to Samsung and removes the home screen. Afterwards you can switch Developer Mode off on the TV: open Apps, press 1 2 3 4 5, switch it Off, and restart the TV.</p>
<h2 id="more-help">Still stuck</h2>
<p>In the app, choose <b>Save a problem report</b>. It saves a small file in Downloads with what a helper needs and nothing private. Then <a href="{brand.REPO}/issues">open an issue</a> and attach it.</p>
</main>
<script>
// Open the entry the app linked to.
(function () {{ var el = location.hash && document.getElementById(location.hash.slice(1)); if (el && el.tagName === "DETAILS") {{ el.open = true; el.scrollIntoView(); }} }})();
</script>
""")
    return page(f"Help · {N}", f"What to do about every message {N} can show while setting up your Samsung TV.", "/help/", "".join(out))


def main(target: str) -> None:
    out = Path(target)
    (out / "help").mkdir(parents=True, exist_ok=True)
    (out / "images").mkdir(exist_ok=True)
    (out / "index.html").write_text(landing())
    (out / "help" / "index.html").write_text(help_page())
    (out / "style.css").write_text(CSS.strip() + "\n")
    (out / "version.json").write_text(json.dumps({"version": brand.VERSION}) + "\n")
    shutil.copy2(ROOT / "brand" / "wordmark.svg", out / "images" / "wordmark.svg")
    shutil.copy2(ROOT / "brand" / "icon.png", out / "images" / "icon.png")
    shot = ROOT / "brand" / "home-screen.jpg"
    if shot.is_file():
        shutil.copy2(shot, out / "images" / "home-screen.jpg")
    print("wrote", out)


if __name__ == "__main__":
    main(sys.argv[1])
