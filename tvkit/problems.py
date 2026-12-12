"""Every way setup can go wrong, written for someone who has never opened a terminal.

Each problem says what happened, then what to do next, in order. Code elsewhere raises
Problem("code", key=value) and the app shows the matching entry. Nothing here should
need a search engine or a chatbot to act on.
"""
from __future__ import annotations

from . import brand

TV_IP_HELP = ("On the TV, open Settings, then General (or Connection), then Network, then "
              "Network Status, then IP Settings. The IP address is four numbers separated by dots, "
              "like 192.168.1.23.")
RESTART_HELP = ("Restart the TV fully: unplug it (or its One Connect box) from the wall, wait 60 seconds, "
                "and plug it back in. Turning it off with the remote is not enough, because the TV only "
                "sleeps. On some models, holding the remote's power button until the Samsung logo appears "
                "also works.")

CATALOG: dict[str, dict] = {
    # ---------- finding the TV
    "no_network": {
        "title": "This Mac is not connected to a network",
        "body": "{name} talks to your TV over your home Wi-Fi, and this Mac does not seem to be on any network.",
        "steps": ["Connect this Mac to the same Wi-Fi network as your TV.", "Then press Try again."],
    },
    "no_tv_found": {
        "title": "No Samsung TV was found",
        "body": "{name} looked on your network and did not hear back from a Samsung TV.",
        "steps": [
            "Make sure the TV is switched on (showing a picture, not Art Mode or standby).",
            "Make sure the TV and this Mac are on the same Wi-Fi network. A guest network will not work.",
            "If you use a VPN on this Mac, turn it off for now.",
            "Press Search again. If it still finds nothing, choose Enter the TV's address yourself. " + TV_IP_HELP,
        ],
    },
    "bad_ip": {
        "title": "That does not look like a TV address",
        "body": "An address is four numbers separated by dots, like 192.168.1.23. You typed: {value}",
        "steps": [TV_IP_HELP, "Type the four numbers exactly as the TV shows them."],
    },
    "tv_unreachable": {
        "title": "The TV at {host} did not answer",
        "body": "{name} tried to reach the TV and got no reply.",
        "steps": [
            "Make sure the TV is switched on and showing a picture.",
            "Make sure the TV and this Mac are on the same Wi-Fi network.",
            "The TV's address can change after a router restart. " + TV_IP_HELP + " If it is different from {host}, go back and enter the new one.",
            "If the TV was just turned on, wait a minute for it to finish starting, then try again.",
        ],
    },
    "local_network_blocked": {
        "title": "macOS is not letting {name} reach your network",
        "body": "{name} tried to reach {host} and macOS refused straight away. That happens when {name} has not been allowed to find devices on your local network.",
        "steps": [
            "Open System Settings on this Mac, then Privacy & Security, then Local Network.",
            "Turn on the switch next to {name}. If {name} is not in the list, quit it (Command-Q), open it again, and choose Allow when macOS asks.",
            "Come back here and press Try again.",
            "If the switch was already on, the TV is probably off or on a different Wi-Fi network. Turn it on and check it is on the same network as this Mac.",
        ],
    },
    "not_samsung": {
        "title": "The device at {host} is not a Samsung smart TV",
        "body": "Something answered at that address, but it did not identify itself as a Samsung TV.",
        "steps": ["Check the address on the TV itself. " + TV_IP_HELP],
    },
    "tv_too_old": {
        "title": "This TV is too old for {name}",
        "body": "{model} runs software from before 2019. {name} needs a Samsung TV from 2019 or newer.",
        "steps": ["There is nothing to fix here. Nothing was changed on your TV."],
    },
    # ---------- developer mode
    "dev_off": {
        "title": "Developer mode is not on yet",
        "body": "The TV says developer mode is off. It only reports the change after it has fully restarted.",
        "steps": [
            "On the TV, open Apps. Type 1 2 3 4 5 with the remote. If your remote has no number buttons, press the 123 button (or hold the volume button) to bring up the on-screen number pad. On some TVs you type it on the Apps settings screen (the gear icon at the top right of Apps).",
            "Switch Developer mode to On, and type {my_ip} as the Host PC IP. Check all four numbers, then choose OK.",
            RESTART_HELP,
        ],
    },
    "dev_wrong_ip": {
        "title": "The TV has the wrong computer address",
        "body": "Developer mode is on, but the TV is set to trust the computer at {tv_has}. This Mac is {my_ip}.",
        "steps": [
            "On the TV, open Apps and type 1 2 3 4 5 again to reopen the Developer mode box.",
            "Change Host PC IP to {my_ip}. Check all four numbers, then choose OK.",
            RESTART_HELP,
        ],
    },
    "dev_needs_restart": {
        "title": "The TV needs a full restart",
        "body": "Developer mode is set correctly, but the TV is not accepting the connection yet. That happens until it has fully restarted. Turning it off and on with a quick press of the power button is not enough.",
        "steps": [RESTART_HELP, "Wait for the TV to show a picture again. {name} will notice by itself and move on."],
    },
    "sdb_refused": {
        "title": "The TV closed the connection",
        "body": "The TV answered, then hung up. This usually means the Host PC IP on the TV does not match this Mac ({my_ip}), or the TV has not restarted since you set it.",
        "steps": [
            "On the TV, open Apps, type 1 2 3 4 5, and check that Host PC IP is exactly {my_ip}.",
            RESTART_HELP,
            "If this Mac is on both Wi-Fi and a cable, unplug the cable so the TV sees one address.",
        ],
    },
    "sdb_busy": {
        "title": "Another program is already talking to the TV",
        "body": "The TV only allows one developer connection at a time.",
        "steps": ["Quit other TV tools on this Mac (Tizen Studio, AeroTizen, or a second copy of {name}).", "Then press Try again."],
    },
    "ip_changed": {
        "title": "This Mac's address has changed",
        "body": "When you set up the TV, this Mac was {was}. It is now {my_ip}, so the TV no longer trusts it. Your home screen keeps working. Only changes from this Mac are blocked.",
        "steps": [
            "On the TV, open Apps and type 1 2 3 4 5 to reopen the Developer mode box.",
            "Change Host PC IP to {my_ip}, then choose OK.",
            RESTART_HELP,
            "To stop this happening again, give this Mac a fixed address in your router's settings (often called a DHCP reservation).",
        ],
    },
    # ---------- Samsung sign-in and certificates
    "signin_timeout": {
        "title": "The Samsung sign-in was not finished",
        "body": "{name} waited five minutes for the sign-in page in your browser and did not hear back.",
        "steps": [
            "Press Sign in again. A Samsung page opens in your browser.",
            "Sign in (or choose Create account, which is free), and keep going until the page says \"Signed in. You can close this tab.\"",
            "If the page never opens, check that your browser is not blocking pop-ups or new tabs.",
        ],
    },
    "signin_cancelled": {
        "title": "Sign-in was cancelled",
        "body": "Nothing was changed.",
        "steps": ["Press Sign in when you are ready."],
    },
    "signin_port_busy": {
        "title": "Another sign-in is still waiting",
        "body": "An earlier Samsung sign-in is still open on this Mac, so a new one cannot start.",
        "steps": ["Quit {name} completely (Command-Q), open it again, and press Sign in.", "If you have AeroTizen or Tizen Studio open, quit those too."],
    },
    "no_browser": {
        "title": "Your browser did not open",
        "body": "{name} asked macOS to open the Samsung sign-in page and nothing opened.",
        "steps": ["Open Safari or Chrome yourself.", "Come back here and press Sign in again."],
    },
    "samsung_refused": {
        "title": "Samsung did not issue the certificate",
        "body": "You signed in, but Samsung's certificate service said no. Samsung's reply was: {detail}",
        "steps": [
            "Open account.samsung.com in your browser, sign in, and accept any new terms it asks about. Then try again here.",
            "If your Samsung account is brand new, wait ten minutes and try again.",
            "If it keeps failing, press Copy details and send them to us at {help}.",
        ],
    },
    "samsung_unreachable": {
        "title": "Samsung's certificate service could not be reached",
        "body": "This Mac could not connect to Samsung. Your TV is fine and nothing was changed.",
        "steps": ["Check that this Mac has internet (open any website).", "If you use a VPN or an ad blocker for the whole network, turn it off for a minute.", "Press Try again."],
    },
    "no_certs": {
        "title": "This TV has not been signed in yet",
        "body": "Samsung TVs only accept apps signed for that one TV, and this TV has no signing certificate saved on this Mac.",
        "steps": ["Go to the Sign in step and sign in with your Samsung account."],
    },
    # ---------- install
    "install_cert_mismatch": {
        "title": "The TV rejected the app's signature",
        "body": "The TV already has a copy of {name} that was installed with a different certificate (for example from another computer, or after signing in with a different Samsung account).",
        "steps": [
            "Press Remove the old copy and install again. Your TV's apps and settings are not affected.",
            "If you still have the other computer, you can keep using it for this TV instead.",
        ],
    },
    "install_no_space": {
        "title": "The TV is out of storage",
        "body": "{name} is tiny (about 4 MB), but the TV has no room left.",
        "steps": ["On the TV, open Apps, then the gear icon, and delete an app you do not use.", "Press Try again."],
    },
    "install_failed": {
        "title": "The TV did not install the app",
        "body": "The TV replied: {detail}",
        "steps": [
            RESTART_HELP,
            "Press Try again.",
            "If it fails the same way twice, press Copy details and send them to us at {help}.",
        ],
    },
    "install_unconfirmed": {
        "title": "The install may not have finished",
        "body": "The TV took the app but did not confirm it is installed.",
        "steps": ["On the TV, open Apps and look for {name}. If it is there, you are done: press I can see it.", "If it is not there, press Try again."],
    },
    "connection_lost": {
        "title": "The connection to the TV dropped",
        "body": "The TV stopped answering part-way through. This usually means it went to sleep or the Wi-Fi hiccuped.",
        "steps": ["Wake the TV with the remote and wait for a picture.", "Press Try again. It is safe to repeat this step."],
    },
    # ---------- home button
    "home_unsupported": {
        "title": "This TV cannot change its Home button",
        "body": "{model} does not have the part of the system that {name} uses to move the Home button. This is a limit of the TV's software, usually on models older than 2022. Nothing was changed.",
        "steps": [
            "You can still use {name}: it is in Apps on your TV.",
            "To reach it quickly, on Samsung's home screen move to {name}, hold the Select button, choose Move, and put it first in the row.",
        ],
    },
    "home_not_installed": {
        "title": "{name} is not installed on this TV yet",
        "body": "The Home button can only be pointed at an app that is on the TV.",
        "steps": ["Go back one step and install the home screen first."],
    },
    "home_changed_elsewhere": {
        "title": "The Home button was already changed by something else",
        "body": "The TV's Home button currently opens \"{current}\", which is neither Samsung's home screen nor {name}. To be safe, nothing was changed.",
        "steps": [
            "If you used another tool (such as AeroTizen) to change the Home button, use that tool to restore the original first.",
            "Then come back and press Try again.",
        ],
    },
    "home_no_backup": {
        "title": "The original Home setting is not saved on this Mac",
        "body": "{name} keeps a note of what your Home button opened before it changed anything, and that note is missing for this TV (for example because setup was done on another computer).",
        "steps": [
            "Press Restore Samsung's default. This points the Home button back at Samsung's standard home screen.",
            "If the Home button does nothing afterwards, reset it on the TV: Settings, General, Reset Smart Hub.",
        ],
    },
    "home_helper_failed": {
        "title": "The TV would not change its Home button",
        "body": "The TV replied: {detail}. Nothing was left half-changed.",
        "steps": [RESTART_HELP, "Press Try again.", "If it fails again, your TV model may not support this. {name} still works from Apps."],
    },
    "home_remap_blocked": {
        "title": "This TV will not let {name} change the Home button right now",
        "body": "{name} reached the TV, but the TV did not run the small helper that moves the Home button. This is almost always a Samsung software update that has closed the developer feature {name} relies on — not a problem with your Mac or your network. Nothing was changed.",
        "steps": [
            "Your home screen still works: open {name} from Apps, or keep using it wherever the Home button points now.",
            "Turn off automatic software updates on the TV (Settings, Support, Software Update) so the feature is not closed further.",
            "If you just installed {name} and macOS asked to allow incoming connections, choose Allow, then re-test.",
            "You can re-test this later. If a future change reopens it, {name} can set the Home button then.",
        ],
    },
    "home_still_assigned": {
        "title": "Put the Home button back first",
        "body": "The Home button still opens {name}. If the app were removed now, the Home button would open nothing.",
        "steps": ["Press Restore the Home button, wait for it to finish, then remove the app."],
    },
    # ---------- art
    "not_a_frame": {
        "title": "Art is only for Frame TVs",
        "body": "{model} does not have Art Mode, so there is nowhere to send art.",
        "steps": ["Everything else in {name} works on this TV."],
    },
    "art_port_busy": {
        "title": "The art page could not start",
        "body": "Another program on this Mac is already using the network port the art page needs.",
        "steps": ["Quit any second copy of {name}.", "Press Try again."],
    },
    # ---------- catch-all
    "unexpected": {
        "title": "Something went wrong that {name} did not expect",
        "body": "{detail}",
        "steps": [
            "Press Try again. Most steps are safe to repeat.",
            "If it happens again, press Copy details and send them to us at {help}. The details contain no passwords.",
        ],
    },
}


class Problem(Exception):
    """A failure with plain-language instructions attached."""

    def __init__(self, code: str, **ctx):
        if code not in CATALOG:
            ctx = {"detail": f"{code}: {ctx}"}
            code = "unexpected"
        self.code, self.ctx = code, ctx
        super().__init__(f"{code} {ctx}")

    def to_dict(self) -> dict:
        entry = CATALOG[self.code]
        values = _Safe(name=brand.NAME, help=brand.HELP, **{k: _clean(v) for k, v in self.ctx.items()})
        return {
            "code": self.code,
            "title": entry["title"].format_map(values),
            "body": entry["body"].format_map(values),
            "steps": [s.format_map(values) for s in entry["steps"]],
            "details": {k: _clean(v) for k, v in self.ctx.items()},
        }


class _Safe(dict):
    def __missing__(self, key):
        return "(unknown)"


def _clean(value) -> str:
    text = str(value).strip()
    return text[:400] if text else "(nothing)"
