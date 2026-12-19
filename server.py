"""Persistent Samsung TV remote: one long-lived WebSocket + an HTML remote.

Run:  ./.venv/bin/python server.py
Open: http://<this-mac-ip>:8765  (phone on the same Wi-Fi works)
Hotkey-friendly:  curl -X POST http://127.0.0.1:8765/key/KEY_VOLDOWN
"""
import concurrent.futures
import html
import base64
import struct
import subprocess
import zlib
import collections
import hashlib
import ipaddress
import json
import shutil
import os
import re
import select
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jellyfin
import movie_ctl
import websocket
from samsungtvws import SamsungTVWS

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, "token.txt")
TV_IP = "192.168.1.84"
TV_MAC = "8C:EA:48:6E:EC:4A"
BROADCAST = "192.168.1.255"
PORT = 8765
BIND = "0.0.0.0"  # LAN reachable. Use "127.0.0.1" to restrict to this Mac.
# Each host that runs this server needs its own client name, or the TV stalls
# when two connections claim the same one.
CLIENT_NAME = os.environ.get("TV_CLIENT_NAME", "MacVolumeCtl")

ALLOWED_KEYS = {
    "KEY_VOLUP", "KEY_VOLDOWN", "KEY_MUTE", "KEY_POWER",
    "KEY_UP", "KEY_DOWN", "KEY_LEFT", "KEY_RIGHT", "KEY_ENTER",
    "KEY_RETURN", "KEY_HOME", "KEY_MENU", "KEY_SOURCE", "KEY_INFO",
    "KEY_CHUP", "KEY_CHDOWN", "KEY_PLAY", "KEY_PAUSE", "KEY_STOP",
    "KEY_REWIND", "KEY_FF", "KEY_GUIDE", "KEY_PMODE", "KEY_SLEEP",
} | {f"KEY_{n}" for n in range(10)}

# Edit freely. Volume is 0-100; "app" must be the key of an app in config.json.
DEFAULT_WAKE_APP = "youtube"  # opened after Wake; "none" skips it

# Picture/sound modes are set by driving the TV's own menus with key presses (no API exists).
# Positions are the order shown on this TV (Spanish UI). They need the TV on the Smart Hub, so a
# preset presses Home first, which leaves whatever app is open; the app is opened last.
PICTURE = {"dynamic": 0, "standard": 1, "natural": 2, "movie": 3, "filmmaker": 4}
SOUND = {"standard": 0, "adaptive": 1, "amplify": 2}

PRESETS = {
    "movie": {"picture": "movie", "sound": "adaptive", "volume": 25, "mute": False, "app": "netflix"},
    "night": {"picture": "natural", "sound": "standard", "volume": 10, "mute": False},
    "sports": {"picture": "dynamic", "sound": "amplify", "volume": 30, "mute": False},
    "reset": {"picture": "standard", "sound": "standard"},
    "goodnight": {"volume": 5, "mute": False, "off": True},
}


# ---------- TV helpers (REST + UPnP; no pairing needed) ----------

STARTED = time.time()
TV_SEEN = {"at": None}     # when the TV last answered us (REST or UPnP); read by /health


def jget(url, timeout=1.5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        data = json.load(r)
    TV_SEEN["at"] = time.time()
    return data


POWER = {"state": None,      # the last poll of power_state
         "said": None}       # the last thing the TV itself said, kept through polls that got no answer
ON_KEEP = 15                # a TV that said "on" stays on this long after its last reply of any kind
STALE_KEY = 1.0             # a key that has waited longer than this is dropped, not sent late
CONNECT_TIMEOUT = 3
ROUTINE = threading.local()     # checked = True while a preset or menu routine runs, after its one check


def power_state():
    """Asks the TV now. The monitor does this on a schedule; wake and power-off do it to confirm."""
    try:
        POWER["state"] = POWER["said"] = jget(f"http://{TV_IP}:8001/api/v2/")["device"].get("PowerState", "?")
    except Exception:
        POWER["state"] = "unreachable"
    return POWER["state"]


def tv_is_on():
    """No TV call: on at the last poll, or it said "on" and has replied to anything in the last 15 s.
    An explicit "standby" counts at once; only silence is forgiven."""
    if POWER["state"] == "on":
        return True
    return POWER["said"] == "on" and TV_SEEN["at"] is not None and time.time() - TV_SEEN["at"] <= ON_KEEP


def seen_power():
    return "on" if tv_is_on() else POWER["state"] or "unreachable"


def upnp(action, extra="", timeout=4):
    """Exact volume/mute via the TV's DLNA RenderingControl (port 9197)."""
    ns = "urn:schemas-upnp-org:service:RenderingControl:1"
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{ns}"><InstanceID>0</InstanceID><Channel>Master</Channel>{extra}'
            f'</u:{action}></s:Body></s:Envelope>')
    req = urllib.request.Request(
        f"http://{TV_IP}:9197/upnp/control/RenderingControl1", data=body.encode(),
        headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{ns}#{action}"'})
    reply = urllib.request.urlopen(req, timeout=timeout).read().decode()
    TV_SEEN["at"] = time.time()
    return reply


LAST_VOL = {"at": 0.0, "volume": 0}


def get_state(timeout=4):
    try:
        volume = int(re.search(r"CurrentVolume>(\d+)", upnp("GetVolume", timeout=timeout)).group(1))
        LAST_VOL.update(at=time.time(), volume=volume)
        return True, {"volume": volume, "muted": re.search(r"CurrentMute>(\d)", upnp("GetMute", timeout=timeout)).group(1) == "1"}
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def at_volume_limit():
    if not tv_is_on():
        return False    # the key itself is refused with "tv not on"
    if time.time() - LAST_VOL["at"] > 3:
        get_state(timeout=1)     # TV not answering: the old value stands and the key reports the real error
    return LAST_VOL["volume"] >= cap_now()


HOLDABLE = ("KEY_VOLUP", "KEY_VOLDOWN", "KEY_UP", "KEY_DOWN", "KEY_LEFT", "KEY_RIGHT")
HOLDS = {}              # hold id -> time it expires unless the page refreshes it; 0 once released
HOLD_LOCK = threading.Lock()
HOLDLOG = collections.deque(maxlen=500)     # what the page's fingers did and what was sent, to explain a short hold


def note(event, **more):
    HOLDLOG.append({"t": round(time.time(), 3), "event": event, **more})


def press_once(key):
    if key == "KEY_VOLUP" and cap_now() < 100 and at_volume_limit():
        return False, f"volume limit is {cap_now()}"
    ok, msg = tv.key(key)
    if ok and key.startswith("KEY_VOL"):
        LAST_VOL["volume"] += 1 if key == "KEY_VOLUP" else -1
    return ok, msg


def repeat_key(key, hid):
    start = time.time()

    def logged():
        t0 = time.time()
        ok, msg = press_once(key)
        note("sent", id=hid, ok=ok, ms=int((time.time() - t0) * 1000), **({} if ok else {"why": msg}))
        return ok
    ok = logged()
    time.sleep(0.4)
    while ok and time.time() < min(HOLDS.get(hid, 0), start + 10):    # 10 s hard stop whatever the page does
        ok = logged()
        time.sleep(0.18)
    note("ended", id=hid, why="failed" if not ok else "released" if HOLDS.get(hid) == 0 else "10 s" if time.time() >= start + 10 else "not refreshed")


def hold(key, hid):
    if key == "KEY_VOLUP" and cap_now() < 100 and at_volume_limit():
        return False, f"volume limit is {cap_now()}"
    with HOLD_LOCK:
        first = hid not in HOLDS
        if first or HOLDS[hid]:          # a release that overtook its hold stays released
            HOLDS[hid] = time.time() + 1.5
        note("hold", id=hid, key=key, first=first)
        while len(HOLDS) > 50:
            HOLDS.pop(next(iter(HOLDS)))
    if first:
        threading.Thread(target=repeat_key, args=(key, hid), daemon=True).start()
    return True, "ok"


def release(hid):
    with HOLD_LOCK:
        HOLDS[hid] = 0
    note("release", id=hid)
    return True, "ok"


def set_mute(on):
    upnp("SetMute", f"<DesiredMute>{1 if on else 0}</DesiredMute>")
    saw_sound(muted=bool(on))


def set_volume(n):
    upnp("SetVolume", f"<DesiredVolume>{min(int(n), cap_now())}</DesiredVolume>")
    saw_sound(volume=min(int(n), cap_now()), muted=False)


# ---------- Saved settings: volume limits, per-app volume, schedules ----------

CONFIG_FILE = os.path.join(HERE, "config.json")
CONFIG = {"cap": 100, "night_cap": 100, "night_from": "22:00", "night_to": "07:00",
          "app_volume": {}, "schedules": [], "apps": [], "next_episode": True, "power_guard": False, "idle_off_minutes": 90, "app_idle_hours": 4, "paused_off_minutes": 60, "ambient_off_minutes": 120,
          "apps_complete": False, "idle_warn": True, "idle_warn_seconds": 180}
try:
    with open(CONFIG_FILE) as f:
        CONFIG.update(json.load(f))
except (OSError, ValueError):
    pass
try:
    with open(os.path.join(HERE, "apps.default.json")) as f:
        DEFAULT_APPS = json.load(f)
except (OSError, ValueError):
    DEFAULT_APPS = []
if not CONFIG["apps"]:      # first start: the app grid lives in config.json from here on
    try:
        with open(os.path.join(HERE, "apps.default.json")) as f:
            CONFIG["apps"] = json.load(f)
        with open(CONFIG_FILE, "w") as f:
            json.dump(CONFIG, f)
    except (OSError, ValueError) as e:
        print(f"no app list: {e}", flush=True)
movie_ctl.OPT["next"] = CONFIG["next_episode"]


def save_config():
    with open(CONFIG_FILE, "w") as f:
        json.dump(CONFIG, f)


jellyfin.setup(CONFIG.setdefault("jellyfin", {}), save_config)


def jf_snapshot(front):
    """Jellyfin is about to lose the screen (its TV app restarts when it comes back): remember what it plays."""
    if front == "jellyfin" and jellyfin.configured():
        jellyfin.snapshot()


def jf_restore():
    """Jellyfin was launched again after a switch: replay what it played, once its app is back (in a thread)."""
    if LAUNCHED["key"] == "jellyfin" and jellyfin.configured():
        jellyfin.restore_async(LAUNCHED["t"])


def apps():
    """key -> (label, app id), in the order the page shows them."""
    have = {a["key"]: (a["label"], a["id"]) for a in CONFIG["apps"]}
    hidden = set(CONFIG.get("apps_hidden") or [])
    for a in DEFAULT_APPS:          # a tile shipped later (apps.default.json) shows without editing config.json
        if a.get("key") and a["key"] not in have and a["key"] not in hidden:
            have[a["key"]] = (a["label"], a["id"])
    return have


def app_color(key):
    """The brand dot of an app tile: config.json next to the id, else the shipped default."""
    for a in CONFIG["apps"] + DEFAULT_APPS:
        if a.get("key") == key and re.fullmatch(r"#[0-9a-fA-F]{6}", str(a.get("color", ""))):
            return a["color"]
    return "#9aa4b8"


ICONS = {"power": "<path d=\"M12 3v8\"/><path d=\"M6.4 6.6a8 8 0 1 0 11.2 0\"/>", "minus": "<path d=\"M5 12h14\"/>", "plus": "<path d=\"M12 5v14M5 12h14\"/>", "volume-off": "<path d=\"M11 5 6 9H3v6h3l5 4V5z\"/><path d=\"m16 9 5 6M21 9l-5 6\"/>", "movie": "<rect x=\"3\" y=\"5\" width=\"18\" height=\"14\" rx=\"2\"/><path d=\"M7 5v14M17 5v14M3 9.5h4M3 14.5h4M17 9.5h4M17 14.5h4\"/>", "moon": "<path d=\"M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z\"/>", "ball": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"m12 8 3.5 2.5-1.3 4.1H9.8L8.5 10.5z\"/><path d=\"M12 3v5M15.5 10.5 20 9M14.2 14.6l2.6 3.7M9.8 14.6l-2.6 3.7M8.5 10.5 4 9\"/>", "bed": "<path d=\"M3 18V7M3 14h18v4M21 14v-2a3 3 0 0 0-3-3h-7v5\"/><circle cx=\"7\" cy=\"11\" r=\"1.6\"/>", "refresh": "<path d=\"M20 11a8 8 0 0 0-14.5-4.5L4 8\"/><path d=\"M4 4v4h4\"/><path d=\"M4 13a8 8 0 0 0 14.5 4.5L20 16\"/><path d=\"M20 20v-4h-4\"/>", "spinner": "<path d=\"M12 3a9 9 0 1 0 9 9\"/>", "wave": "<path d=\"M3 9c3-3 6 3 9 0s6-3 9 0\"/><path d=\"M3 15c3-3 6 3 9 0s6-3 9 0\"/>", "flow": "<path d=\"M4 18c4 0 4-12 8-12s4 12 8 12\"/><path d=\"M4 12h3M17 12h3\"/>", "stop": "<rect x=\"6\" y=\"6\" width=\"12\" height=\"12\" rx=\"2\"/>", "star": "<path d=\"m12 3 2.6 5.6 6 .7-4.5 4.1 1.2 6L12 16.4 6.7 19.4l1.2-6L3.4 9.3l6-.7z\"/>"}


POOL = concurrent.futures.ThreadPoolExecutor(6)


def app_status(app_id):
    try:
        return jget(f"http://{TV_IP}:8001/api/v2/applications/{app_id}")
    except Exception:
        return {}


def app_statuses():
    listed = apps()
    return dict(zip(listed, POOL.map(app_status, [i for _, i in listed.values()])))


def update_config(new):
    """Validate everything first, so a bad request changes nothing."""
    hhmm = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")

    def vol(v):
        if type(v) is not int or not 0 <= v <= 100:
            raise ValueError("volume must be a whole number 0-100")
        return v

    def clock(v):
        if not isinstance(v, str) or not hhmm.fullmatch(v):
            raise ValueError("time must be HH:MM")
        return v

    out = {}
    for k in ("cap", "night_cap"):
        if k in new:
            out[k] = vol(new[k])
    for k in ("night_from", "night_to"):
        if k in new:
            out[k] = clock(new[k])
    if "app_volume" in new:
        out["app_volume"] = {a: vol(v) for a, v in new["app_volume"].items() if a in apps()}
    if "schedules" in new:
        rows = []
        for r in new["schedules"][:10]:
            if r["action"] not in ("wake", "off") or r["days"] not in ("all", "weekdays", "weekends"):
                raise ValueError("bad schedule")
            rows.append({"time": clock(r["time"]), "action": r["action"], "days": r["days"]})
        out["schedules"] = rows
    for k, low, high, what in (("idle_off_minutes", 0, 600, "idle minutes"), ("paused_off_minutes", 0, 600, "paused minutes"),
                               ("ambient_off_minutes", 0, 600, "ambient minutes"), ("ambient_rotate_minutes", 0, 240, "scene minutes"),
                               ("idle_warn_seconds", 10, 600, "warning seconds")):
        if k in new:
            if type(new[k]) is not int or not low <= new[k] <= high:
                raise ValueError(f"{what} must be a whole number {low}-{high}")
            out[k] = new[k]
    if "app_idle_hours" in new:
        if type(new["app_idle_hours"]) not in (int, float) or not 0 <= new["app_idle_hours"] <= 24:
            raise ValueError("hours must be 0-24, 0 = never")
        out["app_idle_hours"] = new["app_idle_hours"]
    for k in ("apps_complete", "idle_warn"):
        if k in new:
            out[k] = bool(new[k])
    if "power_guard" in new:
        out["power_guard"] = bool(new["power_guard"])
        GUARD["on"] = out["power_guard"]
    if "next_episode" in new:
        out["next_episode"] = bool(new["next_episode"])
    CONFIG.update(out)
    movie_ctl.OPT["next"] = CONFIG["next_episode"]
    with open(CONFIG_FILE, "w") as f:
        json.dump(CONFIG, f)


def cap_now():
    now, a, b = time.strftime("%H:%M"), CONFIG["night_from"], CONFIG["night_to"]
    night = (a <= now < b) if a <= b else (now >= a or now < b)
    return min(CONFIG["cap"], CONFIG["night_cap"]) if night else CONFIG["cap"]


def cap_guard():
    """Also catches volume raised with the physical remote."""
    while True:
        try:
            cap = cap_now()
            if cap < 100 and tv_is_on():
                ok, st = seen_state()
                if ok and st["volume"] > cap:
                    set_volume(cap)
        except Exception:
            pass
        time.sleep(2)


def scheduler():
    done = None
    while True:
        try:
            stamp, hm = time.strftime("%Y-%m-%d %H:%M"), time.strftime("%H:%M")
            if stamp != done:
                done = stamp
                weekend = time.localtime().tm_wday >= 5
                for r in list(CONFIG["schedules"]):
                    if r["time"] != hm or (r["days"] == "weekdays" and weekend) or (r["days"] == "weekends" and not weekend):
                        continue
                    print(f"[{stamp}] schedule: {r['action']}", flush=True)
                    if r["action"] == "wake":
                        threading.Thread(target=wake, kwargs={"app": DEFAULT_WAKE_APP}, daemon=True).start()
                    else:
                        power_off()
        except Exception as e:
            print(f"scheduler: {e}", flush=True)
        time.sleep(5)


# ---------- Send to TV: YouTube links and typed text ----------

def _yt_post(url, data, token=None):
    headers = {"Origin": "https://www.youtube.com", "Content-Type": "application/x-www-form-urlencoded"}
    if token:
        headers["X-YouTube-LoungeId-Token"] = token
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read().decode("utf-8", "replace")


def _screen_id():
    """The running YouTube app publishes its screen id on the LAN (DIAL)."""
    req = urllib.request.Request(f"http://{TV_IP}:8080/ws/apps/YouTube", headers={"Origin": "https://www.youtube.com"})
    with urllib.request.urlopen(req, timeout=5) as r:
        m = re.search(r"<screenId>([^<]+)</screenId>", r.read().decode())
    return m.group(1) if m else None


def cast_youtube(link):
    """Play a video the way the YouTube phone app does: the TV's screen id comes from the LAN,
    the play request goes through YouTube's servers. (This TV ignores the LAN-only request.)"""
    m = re.search(r"(?:youtu[.]be/|[?&]v=|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})", link)
    if not m:
        return False, "that does not look like a YouTube video link"
    if not tv_is_on():
        return False, "tv not on"
    if NOW.get("app_key") != "youtube":
        ok, msg = tv.app(apps()["youtube"][1])
        if not ok:
            return False, msg
        time.sleep(6)
    screen = None
    for _ in range(10):
        try:
            screen = _screen_id()
        except Exception:
            pass
        if screen:
            break
        time.sleep(1.5)
    if not screen:
        return False, "YouTube on the TV did not give a screen id"
    base = "https://www.youtube.com/api/lounge/"
    token = json.loads(_yt_post(base + "pairing/get_lounge_token_batch",
                                {"screen_ids": screen}))["screens"][0]["loungeToken"]
    hello = _yt_post(base + "bc/bind?RID=0&VER=8&CVER=1", {
        "device": "REMOTE_CONTROL", "id": "tvremote-server", "name": "TV Remote", "mdx-version": 3,
        "pairing_type": "cast", "app": "android-phone-13.14.55"}, token)
    sid = re.search(r'"c","([^"]+)"', hello)
    session = re.search(r'"S","([^"]+)"', hello)
    if not (sid and session):
        return False, "YouTube did not open a session with the TV"
    query = urllib.parse.urlencode({"SID": sid.group(1), "gsessionid": session.group(1),
                                    "RID": 1, "VER": 8, "CVER": 1})
    _yt_post(base + "bc/bind?" + query, {
        "count": 1, "req0__sc": "setPlaylist", "req0_videoId": m.group(1), "req0_currentTime": 0,
        "req0_currentIndex": -1, "req0_audioOnly": "false", "req0_listId": ""}, token)
    apply_app_volume("youtube")
    return True, "playing on the TV"


def send_text(text):
    """Only works while a TV text box with the Samsung keyboard is open."""
    if not 0 < len(text) <= 500:
        return False, "type 1-500 characters"
    payload = {"method": "ms.remote.control", "params": {
        "Cmd": base64.b64encode(text.encode()).decode(), "DataOfCmd": "base64",
        "TypeOfRemote": "SendInputString"}}
    ok, msg = tv.call(lambda t: t.send_command(payload))
    return ok, "sent, check the TV" if ok else msg


def apply_app_volume(key):
    v = CONFIG["app_volume"].get(key)
    if v is not None:
        set_volume(v)


MENU_BUSY = threading.Lock()


def exclusive(fn, *args, background=False):
    """One menu routine at a time. background=True answers at once (for Siri)."""
    if not MENU_BUSY.acquire(blocking=False):
        return False, "still working on the last one"

    if not tv_is_on():
        MENU_BUSY.release()
        return False, "tv not on"

    def run():
        ROUTINE.checked = True
        jf_snapshot(front_app())
        try:
            return fn(*args)
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        finally:
            ROUTINE.checked = False
            MENU_BUSY.release()
            jf_restore()

    if background:
        def logged():
            ok, msg = run()
            print(f"[{time.strftime('%H:%M:%S')}] background {fn.__name__}{args}: {ok} {msg}", flush=True)
        threading.Thread(target=logged, daemon=True).start()
        return True, "started"
    return run()


# ---------- "Now on": foreground app, polled in the background ----------

NOW = {"app": None, "app_key": None, "running": [], "running_keys": []}


SEEN = {"state": (0, False, "not read yet"),      # (when, ok, {volume, muted} or the error)
        "apps": {},                               # app id -> (when, visible or None if it did not say, running)
        "transport": (0, None)}                   # (when, the DLNA player's state)


def seen_state():
    at, ok, state = SEEN["state"]
    return (ok, state) if time.time() - at <= 15 else (False, "no recent reading")


def seen_transport():
    at, state = SEEN["transport"]
    if time.time() - at > 30:
        raise OSError("the player state was not read")
    return state


def saw_sound(**change):
    """What we just told the TV, so that the page does not show the old value until the next reading."""
    at, ok, state = SEEN["state"]
    if ok:
        SEEN["state"] = (at, ok, {**state, **change})


def read_app(app_id):
    try:
        st = jget(f"http://{TV_IP}:8001/api/v2/applications/{app_id}")
        return bool(st.get("visible")), bool(st.get("running"))
    except urllib.error.HTTPError:
        return False, False         # not installed
    except Exception:
        return None, False          # no answer: never to be taken for "not on screen"


# Sideloaded apps (ids like "AprZAARz4r.Jellyfin", installed with our certificate) are never "visible" or "running"
# in the TV's REST status. When we launch one, it counts as the app in front until another known app shows up,
# our TV app says hello, or the TV goes off. Unverified by nature: nothing on the TV confirms it.
LAUNCHED = {"key": None, "id": None, "t": 0}


def sideloaded(app_id):
    return not str(app_id).isdigit()


def mark_launched(key, asked=None):
    """asked: when the launch was sent (the TV answers only once the app is up, ~14 s later for Jellyfin)."""
    app_id = apps().get(key, ("", ""))[1]
    if sideloaded(app_id):
        LAUNCHED.update(key=key, id=app_id, t=asked or time.time())
        if key == "jellyfin":
            jellyfin.note_launch(LAUNCHED["t"])


def forget_launched():
    LAUNCHED.update(key=None, id=None, t=0)


def read_apps():
    listed = apps()
    ids = [i for _, i in listed.values()] + list(ALSO_WATCHED)
    got = dict(zip(ids, POOL.map(read_app, ids)))
    at = time.time()
    SEEN["apps"] = {i: (at, visible, running) for i, (visible, running) in got.items()}
    running = [k for k, (_, i) in listed.items() if got[i][1]]
    front = next((k for k, (_, i) in listed.items() if got[i][0]), None)
    if front:
        forget_launched()
    elif LAUNCHED["key"] in listed:
        front = LAUNCHED["key"]
        running = running + [front]
    NOW.update(app=listed[front][0] if front else None, app_key=front,
               running=[listed[k][0] for k in running], running_keys=running)


def monitor_step(now, due):
    """The only thing that asks the TV anything on a schedule (except movie_ctl while a film plays)."""
    if now >= due.get("power", 0):
        due["power"] = now + 2
        power_state()
    on = tv_is_on()
    if on != due.get("on"):
        if "on" in due:
            tv.drop()
        due["on"] = on
    if not on:
        NOW.update(app=None, app_key=None, running=[], running_keys=[])
        forget_launched()
        return
    if now >= due.get("sound", 0):      # faster while a page is watching or the volume limit is active
        due["sound"] = now + (1 if EVENTS.listeners else 2 if cap_now() < 100 else 5)
        ok, state = get_state()
        SEEN["state"] = (time.time(), ok, state)
    if now >= due.get("apps", 0):
        due["apps"] = now + 3
        read_apps()
    if now >= due.get("transport", 0):
        due["transport"] = now + 10
        try:
            SEEN["transport"] = (time.time(), movie_ctl.position()[0])
        except Exception:
            pass
    if now >= due.get("ping", 0):
        due["ping"] = now + 10
        tv.ping()


def monitor():
    due = {}
    while True:
        try:
            monitor_step(time.time(), due)
        except Exception as e:
            print(f"monitor: {e}", flush=True)
        time.sleep(0.5)


# ---------- Power-on guard: whenever the TV turns on (remote, SmartThings, anything),
# open DEFAULT_WAKE_APP if no known app is in front (it would otherwise land on Samsung TV Plus).
# A fallback, off by default: the TV's own autorun settings are set so that it no longer lands there
# (docs/settings-to-change.md). Turn it on again if a firmware update brings TV Plus back.

GUARD = {"on": CONFIG["power_guard"]}


def power_guard():
    last = None  # None at start, so restarting this server never launches anything
    while True:
        try:
            st = seen_power()
            if st == "on" and last not in (None, "on") and GUARD["on"] and not WAKE["active"]:
                time.sleep(8)  # let the TV finish booting
                for _ in range(5):
                    if not tv_is_on() or not GUARD["on"] or WAKE["active"] or NOW["app_key"] or movie_ctl.CUR["busy"] or movie_ctl.CUR["id"]:
                        break
                    launch_app(DEFAULT_WAKE_APP)
                    time.sleep(6)
            last = st
        except Exception:
            pass
        time.sleep(2)


# ---------- Idle off: the TV's own auto power off is disabled, so the server turns it off itself.
#   movie playing over DLNA: never.  movie paused: after paused_off_minutes, saving the resume point.
#   otherwise: after app_idle_hours with no phone key or page action and no volume or mute change. Once every
#   installed app has an id (apps_complete), a screen showing none of them uses idle_off_minutes instead.
# It cannot see the physical remote's other keys.

IDLE = {"since": time.time(), "sound": None, "why": "not looked yet", "paused": None, "warned": None,
        "gone": None, "loading": None, "request": None, "last_off": None}
# installed apps that are not in the grid but still mean someone is using the TV: HBO Max (old tile), Xbox, Browser
ALSO_WATCHED = ("3201601007230", "3202203026799", "3202010022079")


def touch(what):
    IDLE.update(since=time.time(), request=what)


def log_idle(text):
    note("idle", what=text)
    print(f"[{time.strftime('%d %b %H:%M:%S')}] idle off: {text}", flush=True)


def app_visible(app_id):
    """True or False from the monitor; raises when the TV did not say, so silence never counts as idle."""
    if app_id == LAUNCHED["id"]:
        return True
    at, visible, _ = SEEN["apps"].get(app_id, (0, None, False))
    if visible is None or time.time() - at > 30:
        raise OSError("the TV did not say which app is on screen")
    return visible


def warn_dip(state):
    """The warning: volume down 5 for two seconds. SetVolume unmutes, so never touch a muted TV."""
    volume = state["volume"]
    if state["muted"] or volume < 8:
        return "muted or quiet, so no volume dip"
    set_volume(volume - 5)
    time.sleep(2)
    ok, after = get_state()
    if ok and after["volume"] == volume - 5:    # unless someone changed it meanwhile
        set_volume(volume)
    return "volume dipped"


def idle_step(now):
    """One look at the TV. Turns it off and returns True once it has been idle long enough."""
    power = seen_power()
    if power != "on":
        IDLE["gone"] = now if IDLE["gone"] is None else IDLE["gone"]
        if power == "standby" or now - IDLE["gone"] > 60:     # a short network hiccup does not restart the count
            IDLE.update(since=now, sound=None, paused=None, warned=None, why="TV not on")
        return False
    IDLE["gone"] = None
    ok, state = seen_state()
    if not ok:
        IDLE["why"] = f"volume not read: {state}"
        return False
    sound = (state["volume"], state["muted"])
    if IDLE["sound"] not in (None, sound):
        IDLE["since"] = now
    IDLE["sound"] = sound
    transport = seen_transport()
    # loading or seeking counts as playing, but the TV can hang there for good
    IDLE["loading"] = (now if IDLE["loading"] is None else IDLE["loading"]) if transport == "TRANSITIONING" else None
    if movie_ctl.CUR["busy"] or transport == "PLAYING" or (IDLE["loading"] is not None and now - IDLE["loading"] < 300):
        IDLE.update(since=now, paused=None, warned=None, why="movie playing")
        return False
    ids = [i for _, i in apps().values()] + list(ALSO_WATCHED)
    shown = [i for i in ids if app_visible(i)]
    # a paused film left behind another app is not what is being watched
    paused = transport == "PAUSED_PLAYBACK" and not shown
    IDLE["paused"] = (now if IDLE["paused"] is None else IDLE["paused"]) if paused else None
    if not shown and music_playing():
        IDLE.update(since=now, paused=None, warned=None, why="music playing")
        return False
    if paused:
        case, limit, start = "movie paused", CONFIG["paused_off_minutes"] * 60, max(IDLE["paused"], IDLE["since"])
    elif not shown and TVAPP["clients"] and TVAPP["scene"].split("?")[0] == "music":
        case, limit, start = "music paused", CONFIG["app_idle_hours"] * 3600, IDLE["since"]     # the normal app rule
    elif not shown and ambient_running():
        # an ambient scene is "nothing playing": it may run for its own limit, then the TV goes off as usual
        case, limit, start = "ambient scene", CONFIG.get("ambient_off_minutes", 120) * 60, max(IDLE["since"], TVAPP["scene_since"] or 0)
    elif shown or not CONFIG["apps_complete"]:
        case = f"app on screen {shown}" if shown else "no known app on screen"
        limit, start = CONFIG["app_idle_hours"] * 3600, IDLE["since"]
    else:
        case, limit, start = "no app on screen", CONFIG["idle_off_minutes"] * 60, IDLE["since"]
    if IDLE["warned"] and IDLE["warned"][0] != start:
        log_idle("warning cancelled by activity")
        IDLE["warned"] = None
    IDLE["why"] = f"{case}: {int(now - start)} of {int(limit)} s"
    if not limit:
        return False
    lead = CONFIG["idle_warn_seconds"] if CONFIG["idle_warn"] else 0
    if now - start < limit - lead:
        return False
    if lead and not IDLE["warned"]:
        IDLE["warned"] = (start, now)
        log_idle(f"{case}: off in {lead} s; {warn_dip(state)}")
        return False
    if now - start < limit or (lead and now - IDLE["warned"][1] < lead):
        return False
    reason = f"{case} for {int(now - start)} s with no activity"
    if paused:
        movie_ctl.control("stop")       # saves the resume point
    ok, msg = power_off()
    IDLE.update(since=now, paused=None, warned=None, last_off={"at": time.strftime("%d %b %H:%M:%S"), "reason": reason, "result": msg})
    log_idle(f"{reason}: {msg}")
    return ok


# Since when the phone has answered the Mac helper without a break, for the health strip.
# It only knows what the helper saw: nothing is noticed while the Mac is off or asleep.
REACH = {"since": time.time(), "gap": 0}


MAC_IP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac.ip")     # read by run.sh's heartbeat


def mac_hello(body, ip):
    """"port", or "port seconds" after the helper failed to get through for that long. Returns the port."""
    port, *lost = body.split()
    if REACH.get("mac") != ip:
        with open(MAC_IP_FILE, "w") as f:
            f.write(ip + "\n")
        REACH["mac"] = ip
    if lost:
        REACH.update(since=time.time(), gap=int(lost[0]))
        print(f"[{time.strftime('%d %b %H:%M:%S')}] the Mac could not reach this phone for {REACH['gap']} s", flush=True)
    return port


def idle_watch():
    while True:
        try:
            idle_step(time.time())
        except Exception as e:     # the TV did not answer: look again next time
            IDLE["why"] = f"{type(e).__name__}: {e}"
        time.sleep(10)


# ---------- Wake: magic packets + power key while in standby ----------

WAKE = {"active": False}


def press_power_raw():
    """KEY_POWER on the paired channel without waiting for the accept message,
    which a standby set never sends."""
    with open(TOKEN_FILE) as f:
        token = f.read().strip()
    name = base64.b64encode(CLIENT_NAME.encode()).decode()
    ws = websocket.create_connection(
        f"wss://{TV_IP}:8002/api/v2/channels/samsung.remote.control?name={name}&token={token}",
        timeout=3, sslopt={"cert_reqs": ssl.CERT_NONE})
    ws.send(json.dumps({"method": "ms.remote.control", "params": {
        "Cmd": "Click", "DataOfCmd": "KEY_POWER", "Option": "false", "TypeOfRemote": "SendRemoteKey"}}))
    time.sleep(0.3)
    ws.close()


def wake(mute_after=False, timeout=60, app=None):
    if WAKE["active"]:
        return False
    WAKE["active"] = True
    try:
        mac = bytes.fromhex(TV_MAC.replace(":", ""))
        pkt = b"\xff" * 6 + mac * 16
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        targets = [(BROADCAST, 9), (BROADCAST, 7), ("255.255.255.255", 9), (TV_IP, 9), (TV_IP, 7)]
        t0, power_presses, last_press = time.time(), 0, 0
        while time.time() - t0 < timeout:
            for t in targets:
                try:
                    s.sendto(pkt, t)
                except Exception:
                    pass
            st = power_state()
            if st == "on":
                if mute_after:
                    for _ in range(10):  # UPnP can lag a few seconds behind boot
                        try:
                            set_mute(True)
                            break
                        except Exception:
                            time.sleep(1)
                if app in apps():  # land on an app instead of the TV input (Samsung TV Plus)
                    for _ in range(8):  # the TV needs a few seconds after boot to accept app launches
                        time.sleep(2)
                        ok, _msg = launch_app(app)
                        if ok:
                            break
                return True
            # Standby answers the network: the power key can wake it when magic packets can't.
            if st == "standby" and power_presses < 3 and time.time() - last_press > 4:
                if power_state() == "standby":  # re-check: a power key on an awake TV turns it off
                    try:
                        press_power_raw()
                    except Exception:
                        pass
                    power_presses += 1
                    last_press = time.time()
            time.sleep(0.5)
        return False
    finally:
        WAKE["active"] = False


# ---------- OK gate for unattended build runs ----------
# While the file gate.on exists, no KEY_ENTER leaves this server until a build-time checker on
# another machine approves it (GET /gate, POST /gate/<id>/ok). No checker polling = refused.
# Without the file, which is normal use, this does nothing.
GATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gate.on")
GATE = {"id": 0, "pending": None, "answer": None, "polled": 0.0}
GATE_CV = threading.Condition()


def gate_allows(expect):
    if not os.path.exists(GATE_FILE):
        return True
    with GATE_CV:
        if time.time() - GATE["polled"] > 10:
            return False
        GATE["id"] += 1
        GATE.update(pending={"id": GATE["id"], "expect": expect or "manual"}, answer=None)
        GATE_CV.wait_for(lambda: GATE["answer"] is not None, 20)
        ok, GATE["pending"] = GATE["answer"] is True, None
        return ok


def gate_answer(ident, answer):
    with GATE_CV:
        if not GATE["pending"] or GATE["pending"]["id"] != ident:
            return False, "nothing waiting with that id"
        GATE["answer"] = answer
        GATE_CV.notify_all()
        return True, "noted"


# ---------- Persistent remote-channel connection ----------

KEYLOG = collections.deque(maxlen=300)    # [sent, returned, key, ok]; read by the test tools


class TV:
    """Holds one persistent connection; reconnects once on failure."""

    def __init__(self):
        self.lock = threading.Lock()
        self.tv = None

    def _open(self):
        """Connect within CONNECT_TIMEOUT in all. The library's timeout applies to each step, so a TV that is
        still booting can take two or three times that: give up on it here and close it when it finishes."""
        conn = SamsungTVWS(host=TV_IP, port=8002, token_file=TOKEN_FILE,
                           timeout=CONNECT_TIMEOUT, key_press_delay=0, name=CLIENT_NAME)
        done, gave_up, error = threading.Event(), threading.Event(), []

        def attempt():
            try:
                conn.open()
            except Exception as e:
                error.append(e)
            done.set()
            if gave_up.is_set():
                try:
                    conn.close()
                except Exception:
                    pass

        threading.Thread(target=attempt, daemon=True).start()
        if not done.wait(CONNECT_TIMEOUT):
            gave_up.set()
            raise TimeoutError("the TV did not accept the connection within 3 s")
        if error:
            raise error[0]
        self.tv = conn

    def _close(self):
        try:
            if self.tv:
                self.tv.close()
        except Exception:
            pass
        self.tv = None

    def call(self, fn):
        """One try on the open socket, or one new connection; never a queue behind a TV that is not there."""
        checked = getattr(ROUTINE, "checked", False)
        if not checked and not tv_is_on():
            return False, "tv not on"
        asked = time.time()
        if not self.lock.acquire(timeout=STALE_KEY):
            return False, "dropped: waited over 1 s for the TV"
        try:
            reused = self.tv is not None
            try:
                if not reused:
                    self._open()
                fn(self.tv)
                TV_SEEN["at"] = time.time()
                return True, "ok"
            except Exception as e:  # stale socket, TV off, etc.
                self._close()
                err = f"{type(e).__name__}: {e}"
            if reused and time.time() - asked <= STALE_KEY:    # reconnect once, while the key is still fresh
                try:
                    self._open()
                    fn(self.tv)
                    TV_SEEN["at"] = time.time()
                    return True, "ok"
                except Exception as e:
                    self._close()
                    err = f"{type(e).__name__}: {e}"
            return False, err
        finally:
            self.lock.release()

    def drop(self):
        """On every change between on and off, so keys are never written into a dead connection."""
        if self.lock.acquire(timeout=5):
            try:
                self._close()
            finally:
                self.lock.release()

    def ping(self):
        """One persistent socket: ping it so it never sits idle (the TV silently loses the first key sent
        on an idle one), read whatever came back, and drop it if it is dead."""
        if not self.lock.acquire(blocking=False):
            return          # in use, so not idle
        try:
            if self.tv is None or self.tv.connection is None:
                return
            conn = self.tv.connection
            conn.ping()
            while conn.sock.pending() or select.select([conn.sock], [], [], 0.3)[0]:
                if conn.recv_data_frame(True)[0] == websocket.ABNF.OPCODE_CLOSE:
                    raise OSError("closed by the TV")
        except Exception:
            self._close()
        finally:
            self.lock.release()

    def key(self, k, expect=None):
        if k == "KEY_ENTER" and not gate_allows(expect):
            return False, "OK refused: the photo check did not pass"
        start = time.time()
        ok, msg = self.call(lambda tv: tv.send_key(k))
        KEYLOG.append([start, time.time(), k, ok])
        return ok, msg

    def app(self, app_id):
        # The REST launch works on this Tizen 6 set; the websocket launch is accepted but ignored.
        try:
            req = urllib.request.Request(f"http://{TV_IP}:8001/api/v2/applications/{app_id}", method="POST")
            urllib.request.urlopen(req, timeout=20).read()
            return True, "ok"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"


tv = TV()


def power_off():
    """KEY_POWER toggles, so press only while the TV is on, then confirm it really went off."""
    forget_launched()
    for _ in range(3):
        if power_state() == "standby" or not tv_is_on():
            return True, "TV is off"
        with tv.lock:
            tv._close()
        ok, msg = tv.key("KEY_POWER")
        for _ in range(10):
            time.sleep(1)
            if power_state() != "on":
                return True, "TV is off"
        print(f"[{time.strftime('%H:%M:%S')}] power off not confirmed ({msg}), retrying", flush=True)
    return False, "the TV did not turn off"


def press(seq):
    """seq: list of (key, repeat, pause[, expected screen for an OK]) sent in order."""
    for k, n, pause, *expect in seq:
        for _ in range(n):
            ok, msg = tv.key(k, *expect)
            if not ok:
                return False, f"{k}: {msg}"
            time.sleep(pause)
    return True, "ok"


def front_app():
    """Ask the TV right now (NOW is polled and can be several seconds old)."""
    shown = next((k for k, st in app_statuses().items() if st.get("visible")), None)
    if shown:
        forget_launched()
    return shown or LAUNCHED["key"]


# Gallery. The blind menu routines press their keys over it, so a lost key or a stray OK lands on
# nothing that plays, buys or signs in.
MENU_APP = "3201710015037"


def open_and_wait(app_id):
    asked = time.time()
    ok, _ = tv.app(app_id)
    if sideloaded(app_id):         # never "visible" over REST: the launch's answer is all there is
        key = next((k for k, (_, i) in apps().items() if i == app_id), None)
        if ok and key:
            mark_launched(key, asked)
        time.sleep(2)
        return ok
    for _ in range(10):
        time.sleep(1)
        if app_status(app_id).get("visible"):
            time.sleep(2)       # it has to settle before it takes keys
            return True
    return False


def settle(key):
    """Launch `key` again and check over REST that it is in front. Coming from another app this also
    closes Settings and the Smart Hub bar; on the app already in front it does not. With no app in
    front (a movie) there is nothing to launch."""
    if not key:
        return True, "ok"
    for _ in range(2):
        asked = time.time()
        if tv.app(apps()[key][1])[0]:
            mark_launched(key, asked)
        time.sleep(3)
        if front_app() == key:
            return True, "ok"
    return False, f"{apps()[key][0]} is not back in front"


# Off: the menus do open the same way from Gallery, but Gallery can raise its own "set a PIN" prompt, and a
# routine's OK would then press Continuar. Do not create gallery.on. Keys go to the app in front.
OVER_GALLERY = os.path.exists(os.path.join(HERE, "gallery.on"))


def menu_open():
    return open_and_wait(MENU_APP) if OVER_GALLERY else True


def switch_target(front):
    """An app other than the front one, preferably already running in the background."""
    first = "netflix" if front == "youtube" else "youtube"
    for k in (first, "prime", "disney"):
        if k != front and k in apps() and app_status(apps()[k][1]).get("running"):
            return k
    return first


BASE_APP = "TvRmtBase1.Base"      # our own black-screen app (tv-app/): swallows keys, leaves MENU to the TV


def close_menu_by_switching():
    """Settings closes when another app comes to the front. Our own app is the quiet way to do it: black screen,
    no sound, no profile picker, nothing that reacts to keys. The TV's REST status never calls it "visible", so its
    own WebSocket hello (a fresh page load on every launch) is the proof that it is up. Falls back to another
    streaming app if it does not say hello (not installed: Developer mode off, TV reset)."""
    since = time.time()
    tv.app(BASE_APP)
    for _ in range(16):
        time.sleep(0.5)
        if TVAPP["last"] and TVAPP["last"]["t"] >= since - 0.5:
            time.sleep(1.5)         # it has to settle before it takes keys
            return True
    note("base_app_missing")
    return False


def menu_close(key):
    """Close the menu and bring `key` back. From Gallery, launching it is already a switch; otherwise
    another app has to be launched first, the only Home-free way found to close Settings."""
    if key and not OVER_GALLERY:
        if not close_menu_by_switching():
            open_and_wait(apps()[switch_target(key)][1])
    return settle(key)


def set_picture(name):
    """Fixed route proven by photo (tools/prove_pictures.py): KEY_PMODE opens the list without
    wrapping, so four UPs reach the top; ENTER selects and closes it. Never sends KEY_HOME."""
    key = front_app()
    ok, msg = press([("KEY_PMODE", 1, 1.2), ("KEY_UP", 4, 0.5), ("KEY_DOWN", PICTURE[name], 0.5),
                     ("KEY_ENTER", 1, 1.5, f"picture_list:{PICTURE[name]}")])
    if not ok:
        tv.key("KEY_RETURN")    # closes the picture list without selecting
        time.sleep(1)
    settled, why = settle(key)
    return (ok and settled), (why if ok else msg)


def menu_context():
    """(front app, DLNA movie being played or None). A menu routine needs one of the two."""
    key = front_app()
    if key or not movie_ctl.CUR["id"]:
        return key, None
    state, pos, _dur = movie_ctl.position()
    if state not in ("PLAYING", "PAUSED_PLAYBACK"):
        return None, None
    return None, {"id": movie_ctl.CUR["id"], "sub": movie_ctl.CUR["sub"], "pos": pos, "state": state}


SOUND_ENABLED = os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sound.on"))


def set_sound(name, restart_movie=True):
    """Sound mode has no key, so this drives the Settings menu (tools/record_sound.py proves it)
    and closes it by switching apps. Over a DLNA movie it saves the position and restarts there."""
    if not SOUND_ENABLED:
        return False, "sound mode is switched off until it passes its test"
    key, movie = menu_context()
    if not key and not movie:
        return False, "open YouTube or another app, or play a movie, first"
    if movie:
        movie_ctl.save_resume(movie["id"], movie["pos"], 0 if movie["pos"] <= 30 else 10 ** 9)
        movie_ctl.CUR["busy"] = True
    try:
        if not menu_open():
            settle(key)
            return False, "Gallery did not open, so no keys were sent"
        ok, msg = press([("KEY_MENU", 1, 2.5), ("KEY_DOWN", 1, 1.2), ("KEY_RIGHT", 1, 1.2),
                         ("KEY_UP", 4, 0.5), ("KEY_DOWN", 1, 1.2), ("KEY_ENTER", 1, 1.5, "sound_row"),
                         ("KEY_UP", 3, 0.5), ("KEY_DOWN", SOUND[name], 0.5),
                         ("KEY_ENTER", 1, 1.5, f"sound_list:{SOUND[name]}")])
        if key:
            closed, why = menu_close(key)
        else:       # a movie: any other app closes Settings, then the movie starts again where it was
            closed = close_menu_by_switching() or open_and_wait(apps()["netflix"][1])
            why = "the other app did not open"
            if closed and restart_movie:
                closed, why = movie_ctl.play(movie["id"], movie["sub"], movie["pos"])
                if closed and movie["state"] == "PAUSED_PLAYBACK":
                    movie_ctl.control("pause")
    finally:
        if movie:
            movie_ctl.CUR["busy"] = False
    if ok and closed:
        return True, "sent, unverified"   # nothing can read the sound mode back
    return False, why if ok else msg


# ---------- Sleep: the TV's own timer when an app is in front, else this server's ----------
TV_SLEEP = {0: 0, 30: 1, 60: 2, 120: 3, 180: 4}   # minutes -> position in the Temporizador list


def tv_sleep(minutes):
    key = front_app()
    i = TV_SLEEP[minutes]
    if not menu_open():
        settle(key)
        return False, "Gallery did not open, so no keys were sent"
    ok, msg = press([("KEY_SLEEP", 1, 2.0), ("KEY_ENTER", 1, 1.5, "sleep_row"), ("KEY_UP", 4, 0.5),
                     ("KEY_DOWN", i, 0.5), ("KEY_ENTER", 1, 1.5, f"sleep_list:{i}")])
    closed, why = menu_close(key)
    if not (ok and closed):
        return False, why if ok else msg
    what = f"off after {minutes} min" if minutes else "off"
    return True, f"TV's own timer {what}: sent, unverified"


def sleep_request(minutes):
    if minutes == 0 and _left("sleep"):
        ok, msg = set_sleep(0)     # the two timers never run together, so there is no TV timer to clear
        return ok, f"Server timer: {msg}"
    if minutes in TV_SLEEP and tv_is_on() and not movie_ctl.CUR["id"] and front_app():
        set_sleep(0)   # never leave both timers running
        return exclusive(tv_sleep, minutes)
    ok, msg = set_sleep(minutes)
    return ok, f"Server timer: {msg}"


def launch_app(key):
    """Launch from a button or wake. YouTube sometimes (not always) opens on its profile picker
    after being closed; LEFT x3, ENTER picks the first profile and is harmless on its home screen."""
    fresh = False
    if key == "youtube":
        try:
            fresh = not jget(f"http://{TV_IP}:8001/api/v2/applications/{apps()[key][1]}").get("running")
        except Exception:
            pass
    asked = time.time()
    ok, msg = tv.app(apps()[key][1])
    if ok:
        mark_launched(key, asked)
    if ok and fresh:
        def pick_profile():
            time.sleep(12)
            if front_app() == "youtube" and MENU_BUSY.acquire(blocking=False):
                try:
                    press([("KEY_LEFT", 3, 0.8), ("KEY_ENTER", 1, 0.5, "profile")])
                finally:
                    MENU_BUSY.release()
        threading.Thread(target=pick_profile, daemon=True).start()
    return ok, msg


def run_preset(name, dry=False):
    p = PRESETS[name]
    steps = []
    if "sound" in p:
        steps.append(f"sound {p['sound']}" + ("" if SOUND_ENABLED else " (skipped: switched off)"))
    if "picture" in p:
        steps.append(f"picture {p['picture']}")
    if "volume" in p:
        steps.append(f"volume {p['volume']}")
    if "mute" in p:
        steps.append("mute on" if p["mute"] else "mute off")
    if "app" in p:
        steps.append(f"open {apps()[p['app']][0]}")
    if p.get("off"):
        steps.append("power off")
    if dry:
        return True, steps
    if not tv_is_on():
        return False, "tv not on"
    try:
        if "sound" in p and SOUND_ENABLED and any(menu_context()):
            ok, msg = set_sound(p["sound"], restart_movie="app" not in p and not p.get("off"))
            if not ok:
                return False, msg
            steps.append("sound sent, unverified")
        if "picture" in p:
            ok, msg = set_picture(p["picture"])
            if not ok:
                return False, msg
        if "volume" in p:
            set_volume(p["volume"])
        if "mute" in p:
            set_mute(p["mute"])
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    if "app" in p:
        ok, msg = tv.app(apps()[p["app"]][1])
        if not ok:
            return False, msg
    if p.get("off"):
        time.sleep(1.5)
        ok, msg = power_off()
        if not ok:
            return False, msg
    return True, steps


# ---------- Sleep timer and ad-break mute ----------

TIMERS = {"sleep": {"gen": 0, "end": 0.0}, "ad": {"gen": 0, "end": 0.0, "restore_muted": False}}


def _left(name):
    return max(0, int(TIMERS[name]["end"] - time.time())) if TIMERS[name]["end"] else 0


def set_sleep(minutes):
    t = TIMERS["sleep"]
    t["gen"] += 1
    gen = t["gen"]
    if minutes <= 0:
        t["end"] = 0.0
        LAST["sleep_until"] = 0.0
        return True, "sleep timer cancelled"
    t["end"] = time.time() + minutes * 60

    def run():
        while time.time() < t["end"]:
            if t["gen"] != gen:
                return
            time.sleep(1)
        if t["gen"] != gen:
            return
        t["end"] = 0.0
        power_off()
    threading.Thread(target=run, daemon=True).start()
    return True, f"TV turns off in {minutes} min"


def set_adbreak(seconds):
    t = TIMERS["ad"]
    t["gen"] += 1
    gen = t["gen"]
    if seconds <= 0:
        if t["end"]:
            t["end"] = 0.0
            if not t["restore_muted"]:
                set_mute(False)
        return True, "ad break ended"
    if not t["end"]:  # starting fresh: remember whether it was already muted
        ok, st = get_state()
        t["restore_muted"] = bool(ok and st["muted"])
    set_mute(True)
    t["end"] = time.time() + seconds

    def run():
        while time.time() < t["end"]:
            if t["gen"] != gen:
                return
            time.sleep(0.5)
        if t["gen"] != gen:
            return
        t["end"] = 0.0
        try:
            if not t["restore_muted"]:
                set_mute(False)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()
    return True, f"muted for {seconds}s"


# ---------- What the page shows as selected: the last preset and the timers this server set ----------
LAST = {"preset": None, "sleep": 0, "sleep_until": 0.0, "ad": 0}


def touch_icon(size=180):
    """The home-screen icon, drawn here so there is no binary file to ship: a screen on a stand."""
    def pixel(x, y):
        if 30 <= x < 150 and 48 <= y < 118:
            return (11, 13, 18) if 37 <= x < 143 and 55 <= y < 111 else (238, 241, 247)
        if (84 <= x < 96 and 118 <= y < 132) or (62 <= x < 118 and 132 <= y < 140):
            return (238, 241, 247)
        return (52, 97, 214)
    raw = b"".join(b"\x00" + bytes(c for x in range(size) for c in pixel(x, y)) for y in range(size))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


ICON = touch_icon()


# ---------- The page ----------

QR_SVG = ('<svg viewBox="-3 -3 37 37" width=180 height=180 shape-rendering=crispEdges aria-label="QR code of the queue page">'
          '<path fill="#fff" d="M-3 -3h37v37h-37z"/><path fill="#000" d="M1 1h1v1h-1zM2 1h1v1h-1zM3 1h1v1h-1zM4 1h1v1h-1zM5 1h1v1h-1zM6 1h1v1h-1zM7 1h1v1h-1zM9 1h1v1h-1zM10 1h1v1h-1zM11 1h1v1h-1zM16 1h1v1h-1zM17 1h1v1h-1zM18 1h1v1h-1zM19 1h1v1h-1zM23 1h1v1h-1zM24 1h1v1h-1zM25 1h1v1h-1zM26 1h1v1h-1zM27 1h1v1h-1zM28 1h1v1h-1zM29 1h1v1h-1zM1 2h1v1h-1zM7 2h1v1h-1zM9 2h1v1h-1zM11 2h1v1h-1zM13 2h1v1h-1zM15 2h1v1h-1zM16 2h1v1h-1zM20 2h1v1h-1zM23 2h1v1h-1zM29 2h1v1h-1zM1 3h1v1h-1zM3 3h1v1h-1zM4 3h1v1h-1zM5 3h1v1h-1zM7 3h1v1h-1zM10 3h1v1h-1zM11 3h1v1h-1zM14 3h1v1h-1zM15 3h1v1h-1zM16 3h1v1h-1zM18 3h1v1h-1zM19 3h1v1h-1zM23 3h1v1h-1zM25 3h1v1h-1zM26 3h1v1h-1zM27 3h1v1h-1zM29 3h1v1h-1zM1 4h1v1h-1zM3 4h1v1h-1zM4 4h1v1h-1zM5 4h1v1h-1zM7 4h1v1h-1zM9 4h1v1h-1zM10 4h1v1h-1zM13 4h1v1h-1zM17 4h1v1h-1zM18 4h1v1h-1zM19 4h1v1h-1zM20 4h1v1h-1zM23 4h1v1h-1zM25 4h1v1h-1zM26 4h1v1h-1zM27 4h1v1h-1zM29 4h1v1h-1zM1 5h1v1h-1zM3 5h1v1h-1zM4 5h1v1h-1zM5 5h1v1h-1zM7 5h1v1h-1zM10 5h1v1h-1zM14 5h1v1h-1zM20 5h1v1h-1zM21 5h1v1h-1zM23 5h1v1h-1zM25 5h1v1h-1zM26 5h1v1h-1zM27 5h1v1h-1zM29 5h1v1h-1zM1 6h1v1h-1zM7 6h1v1h-1zM11 6h1v1h-1zM12 6h1v1h-1zM15 6h1v1h-1zM18 6h1v1h-1zM20 6h1v1h-1zM23 6h1v1h-1zM29 6h1v1h-1zM1 7h1v1h-1zM2 7h1v1h-1zM3 7h1v1h-1zM4 7h1v1h-1zM5 7h1v1h-1zM6 7h1v1h-1zM7 7h1v1h-1zM9 7h1v1h-1zM11 7h1v1h-1zM13 7h1v1h-1zM15 7h1v1h-1zM17 7h1v1h-1zM19 7h1v1h-1zM21 7h1v1h-1zM23 7h1v1h-1zM24 7h1v1h-1zM25 7h1v1h-1zM26 7h1v1h-1zM27 7h1v1h-1zM28 7h1v1h-1zM29 7h1v1h-1zM9 8h1v1h-1zM10 8h1v1h-1zM12 8h1v1h-1zM13 8h1v1h-1zM14 8h1v1h-1zM15 8h1v1h-1zM18 8h1v1h-1zM19 8h1v1h-1zM21 8h1v1h-1zM1 9h1v1h-1zM3 9h1v1h-1zM4 9h1v1h-1zM6 9h1v1h-1zM7 9h1v1h-1zM8 9h1v1h-1zM11 9h1v1h-1zM12 9h1v1h-1zM13 9h1v1h-1zM14 9h1v1h-1zM15 9h1v1h-1zM17 9h1v1h-1zM18 9h1v1h-1zM20 9h1v1h-1zM23 9h1v1h-1zM26 9h1v1h-1zM28 9h1v1h-1zM29 9h1v1h-1zM2 10h1v1h-1zM3 10h1v1h-1zM4 10h1v1h-1zM5 10h1v1h-1zM6 10h1v1h-1zM11 10h1v1h-1zM16 10h1v1h-1zM17 10h1v1h-1zM18 10h1v1h-1zM19 10h1v1h-1zM20 10h1v1h-1zM22 10h1v1h-1zM23 10h1v1h-1zM24 10h1v1h-1zM25 10h1v1h-1zM29 10h1v1h-1zM3 11h1v1h-1zM7 11h1v1h-1zM10 11h1v1h-1zM11 11h1v1h-1zM15 11h1v1h-1zM16 11h1v1h-1zM20 11h1v1h-1zM22 11h1v1h-1zM23 11h1v1h-1zM27 11h1v1h-1zM28 11h1v1h-1zM3 12h1v1h-1zM4 12h1v1h-1zM6 12h1v1h-1zM8 12h1v1h-1zM9 12h1v1h-1zM11 12h1v1h-1zM12 12h1v1h-1zM14 12h1v1h-1zM15 12h1v1h-1zM16 12h1v1h-1zM18 12h1v1h-1zM19 12h1v1h-1zM20 12h1v1h-1zM21 12h1v1h-1zM26 12h1v1h-1zM29 12h1v1h-1zM1 13h1v1h-1zM2 13h1v1h-1zM7 13h1v1h-1zM9 13h1v1h-1zM12 13h1v1h-1zM13 13h1v1h-1zM17 13h1v1h-1zM18 13h1v1h-1zM19 13h1v1h-1zM21 13h1v1h-1zM23 13h1v1h-1zM24 13h1v1h-1zM25 13h1v1h-1zM27 13h1v1h-1zM1 14h1v1h-1zM5 14h1v1h-1zM6 14h1v1h-1zM9 14h1v1h-1zM10 14h1v1h-1zM12 14h1v1h-1zM14 14h1v1h-1zM20 14h1v1h-1zM24 14h1v1h-1zM25 14h1v1h-1zM27 14h1v1h-1zM28 14h1v1h-1zM29 14h1v1h-1zM1 15h1v1h-1zM3 15h1v1h-1zM4 15h1v1h-1zM7 15h1v1h-1zM8 15h1v1h-1zM13 15h1v1h-1zM15 15h1v1h-1zM18 15h1v1h-1zM20 15h1v1h-1zM22 15h1v1h-1zM23 15h1v1h-1zM24 15h1v1h-1zM26 15h1v1h-1zM28 15h1v1h-1zM29 15h1v1h-1zM5 16h1v1h-1zM6 16h1v1h-1zM8 16h1v1h-1zM9 16h1v1h-1zM10 16h1v1h-1zM12 16h1v1h-1zM13 16h1v1h-1zM14 16h1v1h-1zM16 16h1v1h-1zM20 16h1v1h-1zM23 16h1v1h-1zM25 16h1v1h-1zM27 16h1v1h-1zM28 16h1v1h-1zM1 17h1v1h-1zM2 17h1v1h-1zM3 17h1v1h-1zM5 17h1v1h-1zM6 17h1v1h-1zM7 17h1v1h-1zM8 17h1v1h-1zM10 17h1v1h-1zM11 17h1v1h-1zM21 17h1v1h-1zM22 17h1v1h-1zM23 17h1v1h-1zM25 17h1v1h-1zM28 17h1v1h-1zM2 18h1v1h-1zM4 18h1v1h-1zM5 18h1v1h-1zM6 18h1v1h-1zM11 18h1v1h-1zM13 18h1v1h-1zM14 18h1v1h-1zM18 18h1v1h-1zM22 18h1v1h-1zM23 18h1v1h-1zM25 18h1v1h-1zM27 18h1v1h-1zM28 18h1v1h-1zM1 19h1v1h-1zM3 19h1v1h-1zM5 19h1v1h-1zM6 19h1v1h-1zM7 19h1v1h-1zM8 19h1v1h-1zM9 19h1v1h-1zM12 19h1v1h-1zM19 19h1v1h-1zM21 19h1v1h-1zM22 19h1v1h-1zM23 19h1v1h-1zM24 19h1v1h-1zM26 19h1v1h-1zM27 19h1v1h-1zM3 20h1v1h-1zM5 20h1v1h-1zM6 20h1v1h-1zM8 20h1v1h-1zM9 20h1v1h-1zM10 20h1v1h-1zM16 20h1v1h-1zM17 20h1v1h-1zM18 20h1v1h-1zM20 20h1v1h-1zM23 20h1v1h-1zM25 20h1v1h-1zM26 20h1v1h-1zM2 21h1v1h-1zM3 21h1v1h-1zM4 21h1v1h-1zM7 21h1v1h-1zM9 21h1v1h-1zM12 21h1v1h-1zM14 21h1v1h-1zM16 21h1v1h-1zM21 21h1v1h-1zM22 21h1v1h-1zM23 21h1v1h-1zM24 21h1v1h-1zM25 21h1v1h-1zM26 21h1v1h-1zM27 21h1v1h-1zM9 22h1v1h-1zM11 22h1v1h-1zM13 22h1v1h-1zM14 22h1v1h-1zM15 22h1v1h-1zM16 22h1v1h-1zM18 22h1v1h-1zM19 22h1v1h-1zM21 22h1v1h-1zM25 22h1v1h-1zM26 22h1v1h-1zM28 22h1v1h-1zM29 22h1v1h-1zM1 23h1v1h-1zM2 23h1v1h-1zM3 23h1v1h-1zM4 23h1v1h-1zM5 23h1v1h-1zM6 23h1v1h-1zM7 23h1v1h-1zM9 23h1v1h-1zM10 23h1v1h-1zM12 23h1v1h-1zM14 23h1v1h-1zM17 23h1v1h-1zM19 23h1v1h-1zM20 23h1v1h-1zM21 23h1v1h-1zM23 23h1v1h-1zM25 23h1v1h-1zM26 23h1v1h-1zM28 23h1v1h-1zM1 24h1v1h-1zM7 24h1v1h-1zM9 24h1v1h-1zM10 24h1v1h-1zM13 24h1v1h-1zM17 24h1v1h-1zM18 24h1v1h-1zM21 24h1v1h-1zM25 24h1v1h-1zM27 24h1v1h-1zM29 24h1v1h-1zM1 25h1v1h-1zM3 25h1v1h-1zM4 25h1v1h-1zM5 25h1v1h-1zM7 25h1v1h-1zM12 25h1v1h-1zM13 25h1v1h-1zM15 25h1v1h-1zM16 25h1v1h-1zM21 25h1v1h-1zM22 25h1v1h-1zM23 25h1v1h-1zM24 25h1v1h-1zM25 25h1v1h-1zM26 25h1v1h-1zM27 25h1v1h-1zM1 26h1v1h-1zM3 26h1v1h-1zM4 26h1v1h-1zM5 26h1v1h-1zM7 26h1v1h-1zM9 26h1v1h-1zM10 26h1v1h-1zM13 26h1v1h-1zM14 26h1v1h-1zM15 26h1v1h-1zM17 26h1v1h-1zM18 26h1v1h-1zM20 26h1v1h-1zM21 26h1v1h-1zM23 26h1v1h-1zM27 26h1v1h-1zM1 27h1v1h-1zM3 27h1v1h-1zM4 27h1v1h-1zM5 27h1v1h-1zM7 27h1v1h-1zM9 27h1v1h-1zM11 27h1v1h-1zM14 27h1v1h-1zM16 27h1v1h-1zM17 27h1v1h-1zM20 27h1v1h-1zM21 27h1v1h-1zM23 27h1v1h-1zM24 27h1v1h-1zM26 27h1v1h-1zM27 27h1v1h-1zM29 27h1v1h-1zM1 28h1v1h-1zM7 28h1v1h-1zM10 28h1v1h-1zM11 28h1v1h-1zM13 28h1v1h-1zM15 28h1v1h-1zM17 28h1v1h-1zM22 28h1v1h-1zM28 28h1v1h-1zM1 29h1v1h-1zM2 29h1v1h-1zM3 29h1v1h-1zM4 29h1v1h-1zM5 29h1v1h-1zM6 29h1v1h-1zM7 29h1v1h-1zM9 29h1v1h-1zM10 29h1v1h-1zM11 29h1v1h-1zM14 29h1v1h-1zM16 29h1v1h-1zM17 29h1v1h-1zM18 29h1v1h-1zM20 29h1v1h-1zM23 29h1v1h-1zM27 29h1v1h-1zM28 29h1v1h-1z"/></svg>')   # tools/make_qr.swift, for QUEUE_URL
QUEUE_URL = "http://192.168.1.81:8765/queue"

PAGE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=apple-mobile-web-app-capable content=yes>
<meta name=apple-mobile-web-app-status-bar-style content=black-translucent>
<meta name=theme-color content="#0b0d12">
<link rel=apple-touch-icon sizes=180x180 href=/apple-touch-icon.png>
<link rel=manifest href=/manifest.json>
<title>ActualControl</title>
<style>
:root{--bg:#0b0d12;--card:#151922;--card2:#1c2230;--txt:#eef1f7;--dim:#9aa4b8;--blue:#3461d6;--acc:#2b3f70;--red:#ff8a8f;--redbg:#3a1a1e;--ok:#3ecf8e}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
html{font:-apple-system-body;background:#0b0d12;overscroll-behavior:none}
body{overscroll-behavior:none}
body{margin:0 auto;background:radial-gradient(1200px 600px at 50% -10%,#1a2340 0,var(--bg) 60%) fixed;color:var(--txt);
 font-family:-apple-system,system-ui,sans-serif;font-size:max(16px,1rem);line-height:1.3;
 padding:max(12px,env(safe-area-inset-top)) 12px calc(var(--bar,190px) + 14px);max-width:440px;user-select:none;-webkit-user-select:none}
.card{background:var(--card);border:1px solid #ffffff14;border-radius:20px;padding:12px;margin:10px 0;box-shadow:0 8px 24px #0006}
.pill{display:flex;align-items:center;gap:10px;font-weight:600}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--dim);box-shadow:0 0 0 4px #ffffff0d;flex:none}
.dot.on{background:var(--ok);box-shadow:0 0 0 4px #3ecf8e22}.dot.standby{background:#f5a524}.dot.bad{background:#e5484d}
.sub{color:var(--dim);font-size:13px;margin-top:4px}
button{font:inherit;color:var(--txt);border:0;border-radius:14px;background:var(--card2);padding:14px 0;touch-action:manipulation;transition:transform .06s,background .15s}
button:active{transform:scale(.95);background:var(--blue)}button:disabled{opacity:.35}
.blue{background:var(--blue);font-weight:600}
.off{background:var(--redbg);color:var(--red);font-weight:600}
.row{display:grid;gap:8px;margin-top:8px}.c2{grid-template-columns:repeat(2,1fr)}.c3{grid-template-columns:repeat(3,1fr)}
.c4{grid-template-columns:repeat(4,1fr)}.c5{grid-template-columns:repeat(5,1fr)}.c5 button{font-size:12px;padding:12px 2px}
select{width:100%;font:inherit;color:var(--txt);background:var(--card2);border:0;border-radius:14px;padding:12px;min-width:0}
input[type=range]{width:100%;height:34px;accent-color:var(--blue)}
.top{display:flex;align-items:center;justify-content:space-between;gap:10px}
.top>div:first-child{min-width:0;flex:1}
.top button{padding:10px 16px;flex:none}
.hero{display:flex;flex-direction:column;align-items:center;gap:2px}
#volnum{font-size:54px;line-height:1;font-weight:700;letter-spacing:-1px;touch-action:none;cursor:ns-resize;padding:0 12px}
svg.ic{width:16px;height:16px;vertical-align:-3px;margin-right:4px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.ib{width:46px;height:46px;border-radius:50%;padding:0;display:inline-flex;align-items:center;justify-content:center;flex:none;gap:8px}
.ib svg{display:block;flex:none;width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.ib.pw{background:var(--redbg);color:var(--red)}
.ib.pw.go{background:var(--blue);color:#fff;width:auto;padding:0 18px;border-radius:23px;font-weight:600}
.ib.pw:disabled{opacity:.7}
.pw .t,.pw .sp{display:none}.pw.go .t{display:inline}.pw.wk .sp{display:block;animation:spin 1s linear infinite}.pw.wk .pi{display:none}
@keyframes spin{to{transform:rotate(360deg)}}
.vrow{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:10px}
.srow{display:flex;align-items:center;gap:12px;margin-top:6px}.srow input{flex:1;min-width:0}
.ib.mt.on{background:var(--blue);color:#fff}
.mvline{display:flex;align-items:center;gap:10px}.mvtxt{flex:1;min-width:0;font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mvline button{padding:11px 18px;flex:none}
.link{display:block;margin:8px auto 0;padding:6px 10px;background:none;color:var(--dim);font-size:13px}
.hero small{color:var(--dim);font-size:13px}
.num,#volnum,#mvtime,#sl,#ad{font-variant-numeric:tabular-nums}
.sw{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 14px;background:var(--card2);border-radius:14px;margin-top:10px}
.sw input{appearance:none;-webkit-appearance:none;width:52px;height:30px;border-radius:15px;background:#3a4256;position:relative;flex:none;transition:.15s}
.sw input:after{content:'';position:absolute;top:3px;left:3px;width:24px;height:24px;border-radius:50%;background:#fff;transition:.15s}
.sw input:checked{background:var(--blue)}.sw input:checked:after{left:25px}
.sec{font-size:13px;color:#b4bdcf;letter-spacing:.2px;text-transform:uppercase;margin:10px 4px 0}
.apps button{position:relative;padding:18px 0;font-weight:700;font-size:14px;border:2px solid transparent}
.app:before{content:'';position:absolute;top:8px;left:8px;width:8px;height:8px;border-radius:50%;background:var(--dot,#9aa4b8)}
.app .open{display:none;position:absolute;top:6px;right:6px;font-size:10px;line-height:1;font-weight:600;color:var(--ok);background:#3ecf8e1f;border-radius:8px;padding:3px 6px}
.app.run .open{display:block}
.app.now{border-color:var(--ok);box-shadow:0 0 16px #3ecf8e44}
.pre button{padding:11px 2px;font-weight:600;border:2px solid transparent;min-width:0}
.pre button small{display:block;font-weight:400;font-size:11px;color:var(--dim);margin-top:4px;line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.msrc button.on{background:#ffffff1f;border-color:var(--ok)}
#msjf .res img{width:56px;aspect-ratio:1}
.pre button.on,.timers button.on{border-color:var(--ok);box-shadow:0 0 12px #3ecf8e44}
.pre button.off small{color:#c9787d}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px}
.tile{display:flex;flex-direction:column;gap:5px;padding:5px 5px 8px;font-size:13px;font-weight:600;border:2px solid transparent;min-width:0}
.tile img,.vchip img{width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:10px;background:#000;display:block}
.vchips{display:flex;gap:8px;overflow-x:auto;padding:4px 2px 6px;scrollbar-width:none}.vchips::-webkit-scrollbar{display:none}
.vchip{flex:none;width:92px;display:flex;flex-direction:column;gap:4px;padding:4px 4px 6px;font-size:12px;border:2px solid transparent}
.vchip img{border-radius:7px}.pchip{flex:none;padding:7px 12px;font-size:13px;border:2px solid transparent}
.tile.now,.vchip.now,.pchip.now{border-color:var(--ok);box-shadow:0 0 16px #3ecf8e44}
#scrline{font-weight:600;margin-bottom:2px}#scrline.on{color:var(--ok)}
#mucard{border-top:1px solid #ffffff14;margin-top:12px;padding-top:6px}
.plist{max-height:320px;overflow-y:auto;margin-top:4px;padding-right:2px}
.prow{display:flex;align-items:center;gap:10px;width:100%;padding:6px;margin-top:6px;text-align:left;border:2px solid transparent;font-size:14px;font-weight:600}
.prow img{width:96px;flex:none;aspect-ratio:16/9;object-fit:cover;border-radius:8px;background:#000}
.prow .nm{flex:1;min-width:0}.prow label{display:flex;flex-direction:column;align-items:center;font-size:10px;font-weight:400;color:var(--dim);gap:3px}
.prow input{width:22px;height:22px;accent-color:var(--ok)}.prow.now{border-color:var(--ok);box-shadow:0 0 16px #3ecf8e44}
.chip{display:none;font-size:11px;color:var(--ok);font-weight:600}.pre button.on .chip{display:block}
.seg{display:grid;grid-template-columns:repeat(4,1fr);gap:4px;background:#0f121a;border-radius:14px;padding:4px}
.seg button{border-radius:11px;border:2px solid transparent;padding:10px 0}
.seg button small{display:block;font-size:11px;color:var(--dim)}
.tl{display:flex;justify-content:space-between;font-size:13px;color:var(--dim);margin:2px 2px 6px}.tl+.seg{margin-bottom:8px}
.line{display:flex;gap:8px;align-items:center;margin-top:10px}.line:first-child{margin-top:0}.line span{flex:1}
.line input,.line select{font:inherit;color:var(--txt);background:var(--card2);border:0;border-radius:12px;padding:10px;min-width:0;user-select:text;-webkit-user-select:text}
.line input[type=url],.line input[type=text]{flex:1}.line input[type=number]{width:80px}.line button{padding:10px 14px;flex:none}
.title{font-size:16px;font-weight:600}
.line input[type=search]{flex:1}
.res{display:flex;gap:10px;align-items:center;margin-top:8px;padding:6px;background:var(--card2);border-radius:14px;-webkit-touch-callout:none;cursor:pointer}
.res img{width:96px;aspect-ratio:16/9;object-fit:cover;border-radius:8px;flex:none;background:#000;pointer-events:none}
.res div{flex:1;min-width:0;font-size:13px}.res div span{display:block;color:var(--dim);font-size:11px;margin-top:3px}
.res button{flex:none;padding:8px 12px;background:#ffffff14}
.cont{display:block;width:100%;margin-top:6px;padding:11px 12px;text-align:left;font-size:14px}
.card details{margin:0}.card summary{list-style:none;display:flex;justify-content:space-between;align-items:center;font-weight:600;padding:2px}
.card summary::-webkit-details-marker{display:none}
.card summary:after{content:"\\25BE";color:var(--dim)}.card details[open] summary:after{content:"\\25B4"}
.card details>*:not(summary){margin-top:10px}
#pad{height:170px;border-radius:16px;background:var(--card2);border:1px dashed #ffffff22;touch-action:none;display:flex;align-items:center;justify-content:center;
 color:var(--dim);font-size:12px;text-align:center;padding:10px}
.dpad{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;width:250px;margin:6px auto}
.dpad button{aspect-ratio:1;border-radius:50%;font-size:22px;padding:0}.dpad span{display:block}
#bar{position:fixed;left:0;right:0;bottom:0;background:#0b0d12;border-top:1px solid #ffffff14;padding:8px 12px max(8px,env(safe-area-inset-bottom))}
@supports ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))){#bar{background:#0b0d12ed;-webkit-backdrop-filter:blur(14px);backdrop-filter:blur(14px)}}
#bar>*{max-width:416px;margin-left:auto;margin-right:auto}
#bar .row{margin-top:0;margin-bottom:6px}#bar button{padding:13px 0;font-weight:600}
#keys.one{display:grid;grid-template-columns:repeat(6,1fr);gap:6px;margin-bottom:6px}#keys.one .row{display:contents}
#keys.one button{font-size:13px;white-space:nowrap}
#health{display:flex;align-items:center;flex-wrap:nowrap;gap:10px;font-size:11px;color:var(--dim);white-space:nowrap}
#health>span{flex:none}#health #reach,#health #last{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis}
#arrbtn{flex:none;margin-left:auto;width:30px;height:30px;padding:0;border:0;border-radius:50%;display:grid;place-items:center;background:none;color:var(--dim)}
#arrbtn svg{display:block;width:22px;height:22px}#arrbtn.on{color:#3ddc84}
#health .dot{width:7px;height:7px;box-shadow:none;margin-right:4px}
#last{margin-left:auto;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* sections (UI pass 3): fold to a one-line header, arrange by dragging the grip */
.bh{display:flex;align-items:center;gap:8px;margin:14px 4px 0;min-height:22px;cursor:pointer;font-size:13px;color:#b4bdcf;letter-spacing:.2px}
.bt{text-transform:uppercase;flex:none}
.bs{display:none;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--dim);text-align:right;letter-spacing:0}
.chev{margin-left:auto;color:var(--dim)}.chev:after{content:"\\25B4"}.blk.fold .chev{margin-left:0}.blk.fold .chev:after{content:"\\25BE"}
.blk.fold .bs{display:block}.blk.fold>.bb{display:none}
.blk.fold>.bh{background:var(--card);border:1px solid #ffffff14;border-radius:14px;padding:11px 12px;margin:10px 0 0}
.blk.fold .bt{color:var(--txt);font-weight:600}
.grip{display:none;touch-action:none;cursor:grab;font-size:17px;line-height:1;color:var(--txt);padding:6px 8px;margin:-6px 0;border-radius:9px;background:var(--card2)}
body.arr .grip{display:inline-block}body.arr .bb{opacity:.4;pointer-events:none}
body.arr .blk{border:1px dashed #ffffff26;border-radius:18px;padding:0 6px 4px;margin-top:8px}
body.arr .blk.fold>.bh{margin-top:6px}
.blk.drag{position:fixed;z-index:40;margin:0;pointer-events:none;background:#0b0d12e6;box-shadow:0 18px 40px #000a;border-color:var(--ok)}
.ph{border:2px dashed var(--ok);border-radius:18px;margin-top:8px;background:#3ecf8e12}
#secs.cols{display:grid;grid-template-columns:repeat(var(--n),minmax(0,440px));column-gap:16px;justify-content:center;align-items:start}
.col{min-width:0;min-height:80px}
body.wide{max-width:none}body.wide #stat{max-width:calc(var(--n)*440px + (var(--n) - 1)*16px);margin-left:auto;margin-right:auto}
#arrbar{display:flex;gap:8px;align-items:center;margin-bottom:6px}#arrbar .seg{flex:1;grid-template-columns:repeat(3,1fr)}
#arrbar>button{padding:10px 18px;flex:none}#arrbar .lbl{font-size:12px;color:var(--dim);flex:1}
#laym button.on{background:#ffffff1f;border-color:var(--ok)}
.mini{padding:3px 10px;font-size:11px;border-radius:8px;flex:none}
#kbd{display:none;font-size:11px;color:var(--dim);text-align:center;margin-bottom:6px}
@media (min-width:700px){#kbd{display:block}}
#toast{position:fixed;left:50%;bottom:calc(var(--bar,178px) + 8px);transform:translate(-50%,40px);opacity:0;width:max-content;max-width:90vw;
 background:#000e;border:1px solid #ffffff22;padding:10px 16px;border-radius:12px;transition:.2s;pointer-events:none}
#toast.show{opacity:1;transform:translate(-50%,0)}#toast.err{border-color:#e5484d;color:#ffb3b6;pointer-events:auto}
#toast.err:after{content:' Tap to dismiss.';color:var(--dim);font-size:12px}
</style>

<div class=card id=stat>
 <div class=top>
  <div><div class=pill><span id=dot class=dot></span><span id=pwr>connecting...</span></div></div>
  <button class="ib pw" id=poff aria-label="Turn off"><svg class=pi viewBox="0 -0.35 24 24"><!--ic:power--></svg><svg class=sp viewBox="0 0 24 24"><!--ic:spinner--></svg><span class=t>Turn on</span></button>
 </div>
 <div id=onbox>
  <div class=vrow>
   <button class=ib data-k=KEY_VOLDOWN data-r=1 aria-label="Volume down"><svg viewBox="0 0 24 24"><!--ic:minus--></svg></button>
   <div class=hero><span id=volnum>--</span><small id=volcap>volume</small></div>
   <button class=ib data-k=KEY_VOLUP data-r=1 aria-label="Volume up"><svg viewBox="0 0 24 24"><!--ic:plus--></svg></button>
  </div>
  <div class=srow>
   <input type=range id=vol min=0 max=100 value=0 aria-label=Volume>
   <button class="ib mt" id=mu aria-label=Mute aria-pressed=false><svg viewBox="0 0 24 24"><!--ic:volume-off--></svg></button>
  </div>
 </div>
</div>

<div id=secs>
<section class=blk data-sec=remote><div class=bh role=button tabindex=0 aria-expanded=true><span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>Remote</span><span class=bs></span><span class=chev></span></div>
<div class=bb>
<div class=card>
 <div id=pad>Swipe: arrows (hold to repeat) &middot; Tap: OK<br>Two fingers: Back &middot; Long press: Home</div>
 <div class=dpad>
  <span></span><button data-k=KEY_UP data-r=1>&#9650;</button><span></span>
  <button data-k=KEY_LEFT data-r=1>&#9664;</button><button class=blue data-k=KEY_ENTER>OK</button>
  <button data-k=KEY_RIGHT data-r=1>&#9654;</button>
  <span></span><button data-k=KEY_DOWN data-r=1>&#9660;</button><span></span>
 </div>
 <div class="row c3">
  <button data-k=KEY_RETURN>Back</button><button data-k=KEY_HOME>Home</button><button data-k=KEY_MENU>Menu</button>
  <button data-k=KEY_SOURCE>Source</button><button data-k=KEY_INFO>Info</button><button data-k=KEY_MUTE>Mute</button>
 </div>
 <div class="row c4">
  <button data-k=KEY_REWIND>&#9194;</button><button data-k=KEY_PLAY>&#9654;</button>
  <button data-k=KEY_PAUSE>&#9208;</button><button data-k=KEY_FF>&#9193;</button>
 </div>
</div>
</div></section>

<section class=blk data-sec=apps><div class=bh role=button tabindex=0 aria-expanded=true><span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>Apps</span><span class=bs></span><span class=chev></span></div>
<div class=bb>
<div class="row c3 apps"><!--APPS-GRID--></div>
<div id=jfsubrow class=row hidden><select id=jfsub aria-label="Jellyfin subtitles"></select>
<div class="row c2" style="margin-top:0"><button id=jfadd>Add subtitle file…</button><button id=jftv disabled>▶ TV player + file</button></div>
<small id=jffileinfo style="color:var(--dim)"></small><input id=jffile type=file accept=".srt,.vtt" hidden></div>
</div></section>

<section class=blk data-sec=presets><div class=bh role=button tabindex=0 aria-expanded=true><span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>Presets</span><span class=bs></span><span class=chev></span></div>
<div class=bb>
<div class="card pre">
 <div class="row c3" style="margin-top:0">
  <button data-p="/preset/movie" data-n=movie><svg class=ic viewBox="0 0 24 24"><!--ic:movie--></svg>Movie<small></small><span class=chip>Active</span></button>
  <button data-p="/preset/night" data-n=night><svg class=ic viewBox="0 0 24 24"><!--ic:moon--></svg>Night<small></small><span class=chip>Active</span></button>
  <button data-p="/preset/sports" data-n=sports><svg class=ic viewBox="0 0 24 24"><!--ic:ball--></svg>Sports<small></small><span class=chip>Active</span></button>
 </div>
 <div class="row c2">
  <button class=off data-p="/preset/goodnight" data-n=goodnight><svg class=ic viewBox="0 0 24 24"><!--ic:bed--></svg>Goodnight<small></small></button>
  <button data-p="/preset/reset" data-n=reset><svg class=ic viewBox="0 0 24 24"><!--ic:refresh--></svg>Reset modes<small></small><span class=chip>Active</span></button>
 </div>
 <div class="row c3" aria-label="Sound mode">
  <button data-p="/sound/standard">Standard<small>sound · Estándar</small></button>
  <button data-p="/sound/adaptive">Adaptive<small>sound · Adaptable</small></button>
  <button data-p="/sound/amplify">Amplify<small>sound · Amplificar</small></button>
 </div>
</div>
</div></section>

<section class=blk data-sec=movies><div class=bh role=button tabindex=0 aria-expanded=true><span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>Movies on the Mac</span><span class=bs></span><span class=chev></span></div>
<div class=bb>
<div class=card id=mv>
 <div id=mvnow hidden>
  <div class=title id=mvt style="margin-top:10px"></div>
  <div class=sub id=mvtime></div>
  <div class=line id=mvnext hidden><span id=mvnexttext></span><button id=mvnextno>Cancel</button></div>
  <input type=range id=mvpos min=0 max=100 value=0 aria-label="Position in the movie">
 </div>
 <div id=mvcont></div>
 <button class=link id=mvmore hidden>Choose another movie</button>
 <div id=mvpick hidden>
  <div id=mvhead><select id=mvf aria-label=Movie></select>
  <div class=title id=mvtitle style="margin-top:8px"></div>
  <div class=sub id=mvinfo></div></div>
  <div class=line><select id=mvs aria-label=Subtitles></select></div>
  <div class=line id=mvsubline hidden><span id=mvsubtext></span><button id=mvsubgo hidden>Subtitles ready</button></div>
  <div class="row c2" id=mvstart><button id=mvplay class=blue>&#9654; Play</button><button id=mvzero>From start</button></div>
 </div>
 <div class=sub id=mvmsg></div>
</div>
</div></section>

<!--SCREEN-->
<section class=blk data-sec=timers><div class=bh role=button tabindex=0 aria-expanded=true><span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>Timers</span><span class=bs></span><span class=chev></span></div>
<div class=bb>
<div class="card timers">
 <div class=tl><span>Sleep</span><span id=sl></span></div>
 <div class=seg>
  <button data-p="/sleep/30" data-s=30>30m<small></small></button><button data-p="/sleep/60" data-s=60>60m<small></small></button>
  <button data-p="/sleep/90" data-s=90>90m<small></small></button><button data-p="/sleep/0">Off<small>&nbsp;</small></button>
 </div>
 <div class=tl><span>Mute for ads</span><span id=ad></span></div>
 <div class=seg>
  <button data-p="/adbreak/30" data-d=30>30s</button><button data-p="/adbreak/60" data-d=60>60s</button>
  <button data-p="/adbreak/120" data-d=120>2m</button><button data-p="/adbreak/0">End</button>
 </div>
</div>
</div></section>

<section class=blk data-sec=send><div class=bh role=button tabindex=0 aria-expanded=true><span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>Send to TV</span><span class=bs></span><span class=chev></span></div>
<div class=bb>
<div class=card>
 <div class=line><input type=url id=yt placeholder="Paste a link"><button id=ytgo>Play</button></div>
 <div class=line><input type=text id=tx placeholder="Type into a TV search box"><button id=txgo>Send</button></div>
</div>
<div class=card>
<!--SEARCH-->
 <details id=d_qr style="margin-top:10px"><summary>Add from another phone</summary>
  <div style="text-align:center"><!--QR--><div class=sub><!--QUEUE-URL--></div></div></details>
</div>
</div></section>

<section class=blk data-sec=more><div class=bh role=button tabindex=0 aria-expanded=true><span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>More</span><span class=bs></span><span class=chev></span></div>
<div class=bb>
<div class=card><details id=d_modes><summary>Picture mode</summary>
 <div class="row c5">
  <button data-p="/picture/dynamic">Dynamic</button><button data-p="/picture/standard">Standard</button>
  <button data-p="/picture/natural">Natural</button><button data-p="/picture/movie">Movie</button>
  <button data-p="/picture/filmmaker">Filmmaker</button>
 </div>
</details></div>
<div class=card><details id=d_lim><summary>Volume limits &amp; schedule</summary>
 <div class=line><span>Max volume</span><input type=number id=c_cap min=0 max=100></div>
 <div class=line><span>Night max</span><input type=number id=c_night min=0 max=100></div>
 <div class=line><span>Night from</span><input type=time id=c_from><input type=time id=c_to></div>
 <div class=sub>Volume when opening an app (empty = leave as is)</div>
 <!--APPS-VOLUME-->
 <div class=row><button id=c_save class=blue>Save limits</button></div>
 <div class=sub>Schedule</div>
 <div id=sch></div>
 <div class=line><input type=time id=s_time><select id=s_act><option value=wake>Turn on</option><option value=off>Turn off</option></select>
  <select id=s_days><option value=all>Daily</option><option value=weekdays>Weekdays</option><option value=weekends>Weekends</option></select><button id=s_add>Add</button></div>
</details></div>
<div class=card><details id=d_set><summary>Settings</summary>
 <label class=sw><span>Open YouTube when TV turns on</span><input type=checkbox id=gd></label>
 <label class=sw><span>Play the next episode automatically</span><input type=checkbox id=nx></label>
 <div class=sec>Turn the TV off by itself (0 = never)</div>
 <div class=line><span>App open, nothing pressed (hours)</span><input type=number id=i_app min=0 max=24 step=0.5></div>
 <div class=line><span>Movie paused (minutes)</span><input type=number id=i_paused min=0 max=600></div>
 <div class=line><span>No app open (minutes)</span><input type=number id=idle min=0 max=600></div>
 <div class=line><span>Ambient scene on (minutes)</span><input type=number id=i_amb min=0 max=600></div>
 <label class=sw><span>Every installed app is in the list (needed for the line above)</span><input type=checkbox id=i_all></label>
 <label class=sw><span>Warn first: volume dips 3 minutes before</span><input type=checkbox id=i_warn></label>
 <div class=sub>Never while a movie is playing. Keys on the TV's own remote are not seen.</div>
 <label class=sw><span>Lock-screen controls (this phone; plays silence so iOS shows them)</span><input type=checkbox id=lsw></label>
 <div class=sub>Shows what the TV plays on the lock screen and in Control Center, with play/pause, next and ±15 s. It
  takes over the phone's audio (other music stops) while on.</div>
 <div class=sec>Page layout (this browser only)</div>
 <div class="row c2"><button id=arrset>Arrange sections</button><button id=layreset>Reset layout</button></div>
</details></div>
</div></section>

</div>

<div id=toast></div>
<div id=bar>
 <div id=arrbar hidden><span class=lbl id=arrlbl>Drag the ⠿ handles</span><div class=seg id=laym><button data-m=column>Column</button><button data-m=spread>Spread</button><button data-m=grid>Grid</button></div><button id=arrdone class=blue>Done</button></div>
 <div id=kbd>Keyboard: ← ↑ ↓ → move · Enter OK · Esc Back · − / + volume · M mute</div>
 <div id=keys class=one>
  <div class="row c3"><button data-k=KEY_VOLDOWN data-r=1>VOL &minus;</button><button data-k=KEY_MUTE>Mute</button><button data-k=KEY_VOLUP data-r=1>VOL +</button></div>
  <div class="row c3" id=navrow><button data-k=KEY_RETURN>Back</button><button data-k=KEY_ENTER>OK</button><button data-k=KEY_HOME>Home</button></div>
  <div class="row c4" id=movrow hidden><button id=mvb>&#8722;30s</button><button id=mvpp>Pause</button><button id=mvfw>+30s</button><button id=mvx class=off>Stop</button></div>
 </div>
 <div id=health><span><span class=dot id=h_srv></span>Server</span><span><span class=dot id=h_tv></span>TV</span><span><span class=dot id=h_mac></span>Mac</span><span id=reach></span><span id=last></span><button id=arrbtn aria-label="Arrange sections" title="Arrange sections"><svg viewBox="0 0 24 24" width=16 height=16 fill=none stroke=currentColor stroke-width=1.8 stroke-linecap=round stroke-linejoin=round aria-hidden=true><circle cx=12 cy=12 r=10 /><path d="m9.5 7.5 2.5-2.5 2.5 2.5M9.5 16.5l2.5 2.5 2.5-2.5M7.5 9.5 5 12l2.5 2.5M16.5 9.5 19 12l-2.5 2.5"/></svg></button></div>
</div>

<script>
const $=id=>document.getElementById(id), toast=$('toast');
const all=(q,f)=>document.querySelectorAll(q).forEach(f);
let tt=null;
// errors stay on screen until tapped; everything else fades
function say(msg,err,ms){if(!err&&toast.classList.contains('err'))return;
  toast.textContent=msg;toast.className='show'+(err?' err':'');clearTimeout(tt);if(!err)tt=setTimeout(()=>toast.className='',ms||1800)}
toast.onclick=()=>toast.className='';
const clearWork=()=>{if(!toast.classList.contains('err'))toast.className=''};
let recent=[];const took=ms=>ms<1000?ms+' ms':(ms/1000).toFixed(1)+' s';
function did(url,ms,ok){const name=url.slice(1).split('?')[0],now=Date.now();
  recent=recent.filter(a=>now-a.at<600000).concat({name,ms,at:now});
  const top=recent.reduce((a,b)=>b.ms>a.ms?b:a);
  $('last').textContent=(ok?'':'failed: ')+name+' '+took(ms)+(top.ms>ms?' · slowest '+top.name+' '+took(top.ms):'')}
new ResizeObserver(()=>document.documentElement.style.setProperty('--bar',$('bar').offsetHeight+'px')).observe($('bar'));
let busy=false;
const SLOW=/^[/](preset|picture|sound|sleep)[/]/;
async function send(url,quiet){
  const slow=SLOW.test(url), housekeeping=/^[/](hold|release)[/]/.test(url), t0=Date.now();
  if(slow){if(busy){say('Still working on the last one');return}busy=true;say('Working... (up to ~30s, TV leaves the app)',false,40000)}
  try{const r=await fetch(url,{method:'POST'});const j=await r.json();
      if(!housekeeping)did(url,Date.now()-t0,j.ok);
      if(!j.ok)say(j.msg||'error',true);else if(slow)say(typeof j.msg==='string'&&j.msg!=='ok'?j.msg:'Done',false,4000);else if(!quiet){clearWork();say(typeof j.msg==='string'?j.msg:'done')}
      return j;}catch(e){say('Server offline',true);offline()}
  finally{if(slow)busy=false}
}
const changesSound=b=>(b.dataset.p||'').startsWith('/sound/')||b.dataset.snd==='1';   // app tiles have no data-p   // set from each preset's dry run
all('button[data-p],button[data-k],button[data-a]',b=>{
  const url=b.dataset.p||(b.dataset.k?'/key/'+b.dataset.k:'/app/'+b.dataset.a);
  if(!b.dataset.k){  // presets, apps, power...: act on tap release, never on the start of a scroll
    b.addEventListener('click',e=>{e.preventDefault();
      if(url==='/preset/goodnight'&&!confirm('Lower volume and turn the TV off?'))return;
      const tvTimer=/^[/]sleep[/](30|60|0)$/.test(url)&&!playing;      // the TV's own timer is set through its menu too
      if(tvPower==='on'&&((changesSound(b)&&(playing||lastApp))||(tvTimer&&lastApp)))say("Pauses what\u2019s playing for ~10 s",false,10000);
      navigator.vibrate&&navigator.vibrate(12);send(url,false)});
    return;
  }
  let iv=null,hid='';
  const stop=e=>{if(!iv)return;clearInterval(iv);iv=null;touched(e,hid);send('/release/'+hid,true);sendTouches()};
  b.addEventListener('pointerdown',e=>{
    e.preventDefault();navigator.vibrate&&navigator.vibrate(12);
    if(!b.dataset.r){send(url,true);return}
    stop();hid=rid();   // the server repeats until released or unrefreshed
    const beat=()=>send('/hold/'+b.dataset.k+'/'+hid,true);
    touched(e,hid);beat();iv=setInterval(beat,800);
  });
  ['pointerup','pointerleave','pointercancel'].forEach(ev=>b.addEventListener(ev,stop));
});
const rid=()=>Math.random().toString(36).slice(2,10);
// what the finger did during a hold, sent after release; read back with GET /holdlog
let touches=[];
function touched(e,id){touches.push({type:e.type,id,pointer:e.pointerType,at:Date.now()%1000000})}
function sendTouches(){if(!touches.length)return;const body=JSON.stringify(touches.splice(0,30));touches=[];
  fetch('/touchlog',{method:'POST',body,keepalive:true}).catch(()=>{})}

// trackpad: swipe = arrow (repeats while the finger stays), tap = OK, two fingers = Back, long press = Home
(()=>{
  const pad=$('pad'),pts=new Map();let x=0,y=0,fingers=0,done=false,lt=null,iv=null,hid='';
  const end=e=>{clearTimeout(lt);if(iv){clearInterval(iv);iv=null;touched(e,hid);send('/release/'+hid,true);sendTouches()}};
  pad.addEventListener('pointerdown',e=>{e.preventDefault();pad.setPointerCapture&&pad.setPointerCapture(e.pointerId);
    pts.set(e.pointerId,1);fingers=Math.max(fingers,pts.size);
    if(pts.size===1){x=e.clientX;y=e.clientY;done=false;fingers=1;
      lt=setTimeout(()=>{if(!done&&fingers===1){done=true;navigator.vibrate&&navigator.vibrate(30);send('/key/KEY_HOME',true)}},600)}
    else clearTimeout(lt)});
  pad.addEventListener('pointermove',e=>{if(done||fingers>1||!pts.has(e.pointerId))return;
    const dx=e.clientX-x,dy=e.clientY-y;if(Math.hypot(dx,dy)<30)return;
    done=true;clearTimeout(lt);
    const k=Math.abs(dx)>Math.abs(dy)?(dx>0?'KEY_RIGHT':'KEY_LEFT'):(dy>0?'KEY_DOWN':'KEY_UP');
    hid=rid();const beat=()=>send('/hold/'+k+'/'+hid,true);touched(e,hid);beat();iv=setInterval(beat,800)});
  const up=e=>{if(!pts.delete(e.pointerId)||pts.size)return;
    end(e);if(!done&&e.type==='pointerup'){done=true;send('/key/'+(fingers>1?'KEY_RETURN':'KEY_ENTER'),true)}};
  pad.addEventListener('pointerup',up);pad.addEventListener('pointercancel',up);
})();

const mu=$('mu'),gd=$('gd'),vol=$('vol');let dragging=false,tvPower='',playing=false,lastApp='';
const clockOf=s=>Math.floor(s/60)+':'+String(s%60).padStart(2,'0');
async function poll(){
  try{show(await (await fetch('/state')).json())}catch(e){offline()}
}
const offline=()=>{$('pwr').textContent='Server offline';$('dot').className='dot';$('h_srv').className='dot bad';$('h_tv').className='dot';$('h_mac').className='dot'};
function show(j){
  tvPower=j.power;lastApp=j.app_key||'';const on=j.power==='on';
  $('dot').className='dot '+(j.power||'');
  $('h_srv').className='dot on';$('h_tv').className='dot '+(on?'on':j.power==='standby'?'standby':'bad');$('h_mac').className='dot '+(j.mac?'on':'bad');
  $('reach').textContent=j.reach?'phone reachable since '+j.reach+(j.reach_gap?' (lost '+j.reach_gap+' s)':''):'';
  const wk=!!j.waking&&!on;
  $('pwr').textContent=wk?'Waking…':on?'TV on · '+(j.app||(playing?'Movie from the Mac':'Home screen')):'TV '+(j.power==='standby'?'off':j.power);
  const pb=$('poff');pb.className='ib pw'+(on?'':wk?' go wk':' go');pb.disabled=wk;
  pb.setAttribute('aria-label',on?'Turn off':wk?'Waking':'Turn on');pb.querySelector('.t').textContent=wk?'Waking':'Turn on';
  $('onbox').hidden=!on;$('keys').hidden=!on;
  all('#amb button[data-amb]',b=>b.classList.toggle('on',on&&b.dataset.amb===j.ambient));if(j.ambient&&$('ambb')&&document.activeElement!==$('ambb'))$('ambb').value=j.ambient_bright;
  all('.app',a=>{const n=a.dataset.a===j.app_key;a.classList.toggle('now',on&&n);
    a.classList.toggle('run',on&&(n||(j.running_keys||[]).includes(a.dataset.a)))});
  if(j.ok){if(!dragging){vol.value=j.volume;$('volnum').textContent=j.volume}mu.classList.toggle('on',!!j.muted);mu.setAttribute('aria-pressed',!!j.muted)}
  $('volcap').textContent=j.cap_now<100?'volume · max '+j.cap_now+(j.night?' tonight':''):'volume';
  if(typeof j.guard==='boolean')gd.checked=j.guard;
  all('.pre button[data-n]',b=>b.classList.toggle('on',on&&b.dataset.n===j.preset));
  $('sl').textContent=j.sleep_left?clockOf(j.sleep_left)+' left':j.sleep_set?'TV timer, '+j.sleep_set+' min':'';
  $('ad').textContent=j.ad_left?clockOf(j.ad_left)+' left':'';
  all('[data-s]',b=>{b.classList.toggle('on',Number(b.dataset.s)===j.sleep_set);
    b.querySelector('small').textContent=j.sleep_tv&&b.dataset.s!=='90'?'TV timer':'server'});
  all('[data-d]',b=>b.classList.toggle('on',!!j.ad_left&&Number(b.dataset.d)===j.ad_set));
  setSum('apps',on?(j.app?'Now on: '+j.app:'Home screen'):wk?'Waking…':'TV '+(j.power==='standby'?'off':j.power||'…'));
  setSum('presets',j.preset?'Last: '+j.preset[0].toUpperCase()+j.preset.slice(1)+(j.preset_sound?' · sound '+(SNDW[j.preset_sound]||j.preset_sound):''):'—');
  const tm=[];if(j.sleep_left)tm.push('Sleep '+clockOf(j.sleep_left));else if(j.sleep_set)tm.push('Sleep '+j.sleep_set+' min (TV timer)');
  if(j.ad_left)tm.push('Ad mute '+clockOf(j.ad_left));setSum('timers',tm.join(' · '));
  if(j.page_v&&j.page_v!==PAGE_V)newVersion();
  if(j.np&&lsOn())lsUpdate(j.np);
  jfSubCheck(j);
}
// Jellyfin subtitles: shown under the app grid while the TV's Jellyfin plays something
let jfItem=null,jfAsked=0;
function jfSubCheck(j){   // the TV doesn't always report Jellyfin as the app in front, so ask Jellyfin itself (every 30 s at most)
  const maybe=j.power==='on'&&(!j.app_key||j.app_key==='jellyfin')&&!(j.np&&j.np.kind==='movie');
  if(!maybe){$('jfsubrow').hidden=true;jfItem=null;return}
  if(Date.now()-jfAsked<30000)return;jfAsked=Date.now();jfSubLoad();
}
function jfSubLoad(){
  fetch('/jf/subs').then(r=>r.json()).then(j=>{const sel=$('jfsub');sel.textContent='';
    if(!j.ok){$('jfsubrow').hidden=true;jfItem=null;return}
    sel.add(new Option('Subtitles: off','-1'));
    j.tracks.forEach(t=>sel.add(new Option('Subtitles: '+t.label,String(t.index))));
    sel.value=String(j.current);$('jfsubrow').hidden=false;jfItem=j.item;
    $('jftv').disabled=!j.file;
    $('jffileinfo').textContent=j.file?'Your file: '+j.file.name+' · '+j.file.cues+' lines. “TV player + file” moves the film to the TV’s own player with it, same spot.'
      :'Jellyfin shows only subtitles stored on its server. Add a file here to watch with it in the TV’s own player.'}).catch(()=>{});
}
$('jfadd').onclick=()=>$('jffile').click();
$('jffile').onchange=async e=>{const f=e.target.files[0];e.target.value='';if(!f||!jfItem)return;
  if(f.size>3e6)return say('That file is too big for a subtitle file',true,2500);
  say('Uploading '+f.name+'…');await post('/jf/srt/'+jfItem+'?name='+encodeURIComponent(f.name),f);jfSubLoad()};
$('jftv').onclick=async()=>{if(!jfItem)return;const b=$('jftv');b.disabled=true;say('Moving the film to the TV player…');
  await post('/jf/tvplay/'+jfItem);b.disabled=false};
$('jfsub').onchange=e=>{const v=e.target.value;e.target.disabled=true;
  post('/jf/subs/'+v).finally(()=>{e.target.disabled=false;jfSubLoad()})};
all('details[id]',d=>{d.open=localStorage.getItem(d.id)==='1';d.addEventListener('toggle',()=>localStorage.setItem(d.id,d.open?'1':'0'))});
// ---------------- sections: fold, summaries, arrange (UI pass 3) ----------------
const PAGE_V='/*PAGE-V*/';
const SNDW={standard:'Estándar',adaptive:'Adaptable',amplify:'Amplificar'};
const SECS={};all('#secs .blk',b=>SECS[b.dataset.sec]=b);
const DEFAULT_ORDER=Object.keys(SECS);
function setFold(k,f,keep){const b=SECS[k];if(!b)return;b.classList.toggle('fold',f);b.querySelector('.bh').setAttribute('aria-expanded',String(!f));
  if(keep)localStorage.setItem('fold_'+k,f?'1':'0')}
function setSum(k,t){const b=SECS[k];if(b)b.querySelector('.bs').textContent=t||'—'}
Object.keys(SECS).forEach(k=>{setFold(k,localStorage.getItem('fold_'+k)==='1');const h=SECS[k].querySelector('.bh');
  h.addEventListener('click',e=>{if(e.target.closest('.grip'))return;setFold(k,!SECS[k].classList.contains('fold'),true)});
  h.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();h.click()}})});
setSum('remote','Remote');setSum('more','Picture mode · Limits · Settings');
// a newer server than this page (deploy): reload once nobody is touching it (an iPhone home-screen page never reloads by itself)
let touchedAt=Date.now(),reloadWanted=false;addEventListener('pointerdown',()=>touchedAt=Date.now(),true);
function newVersion(){if(reloadWanted)return;reloadWanted=true;
  const tryIt=()=>{if(document.hidden||(Date.now()-touchedAt>20000&&!document.body.classList.contains('arr')&&!document.activeElement.matches('input,select,textarea')))location.reload();else setTimeout(tryIt,5000)};tryIt()}
// layout: order, columns and snap mode per screen class, in this browser only
const lc=()=>innerWidth>=700?'wide':'narrow';
const ldLay=()=>{try{return JSON.parse(localStorage.getItem('lay_'+lc()))||{}}catch(e){return {}}};
let L=ldLay(),LC=lc(),NC=0;
const saveLay=()=>localStorage.setItem('lay_'+LC,JSON.stringify(L));
const lmode=()=>LC==='narrow'?'column':(L.mode||'spread');
const ncols=()=>lmode()==='column'?1:Math.max(1,Math.min(3,Math.floor((innerWidth-24+16)/(440+16))));
const ordered=()=>{const o=(L.order||[]).filter(k=>SECS[k]);return o.concat(DEFAULT_ORDER.filter(k=>!o.includes(k)))};
function spreadSplit(keys,n){       // contiguous runs, columns of about equal height: the order reads down then across
  const h=keys.map(k=>SECS[k].offsetHeight||120),tot=h.reduce((a,b)=>a+b,0),out=[];let c=0,acc=0;
  keys.forEach((k,i)=>{if(c<n-1&&acc>0&&acc+h[i]/2>tot*(c+1)/n)c++;out.push(c);acc+=h[i]});return out}
function layout(){
  LC=lc();const n=ncols(),m=lmode(),keys=ordered(),box=$('secs');NC=n;
  let at=n===1?keys.map(()=>0):m==='grid'&&L.cols?keys.map(k=>Math.min(n-1,L.cols[k]??0)):spreadSplit(keys,n);
  if(m==='grid'&&n>1&&!L.cols){L.cols={};keys.forEach((k,i)=>L.cols[k]=at[i]);saveLay()}
  document.body.classList.toggle('wide',n>1);document.body.style.setProperty('--n',n);box.classList.toggle('cols',n>1);
  box.textContent='';const cols=[];for(let i=0;i<n;i++){const c=document.createElement('div');c.className='col';box.append(c);cols.push(c)}
  keys.forEach((k,i)=>cols[at[i]].append(SECS[k]));
  all('#laym button',b=>b.classList.toggle('on',b.dataset.m===m));$('laym').hidden=LC==='narrow';
  $('arrlbl').hidden=LC!=='narrow'}
let rsz=null;addEventListener('resize',()=>{clearTimeout(rsz);rsz=setTimeout(()=>{if(lc()!==LC){L=ldLay();layout()}else if(ncols()!==NC)layout()},150)});
function arrange(on){document.body.classList.toggle('arr',on);$('arrbar').hidden=!on;$('arrbtn').classList.toggle('on',on);$('arrbtn').title=on?'Done arranging':'Arrange sections';layout()}
window.arrange=arrange;window.layout=layout;
$('arrbtn').onclick=()=>arrange(!document.body.classList.contains('arr'));$('arrdone').onclick=()=>arrange(false);
$('arrset').onclick=()=>{arrange(true);scrollTo(0,0)};
$('layreset').onclick=()=>{['lay_narrow','lay_wide'].forEach(k=>localStorage.removeItem(k));Object.keys(SECS).forEach(k=>localStorage.removeItem('fold_'+k));
  L={};Object.keys(SECS).forEach(k=>setFold(k,false));layout();say('Layout reset',false)};
all('#laym button',b=>b.onclick=()=>{const was=lmode(),next=b.dataset.m;
  if(next==='grid'&&was!=='grid'){L.cols=null;if(NC>1){L.cols={};document.querySelectorAll('#secs .col').forEach((c,ci)=>c.querySelectorAll(':scope>.blk').forEach(x=>L.cols[x.dataset.sec]=ci))}}
  L.mode=next;saveLay();layout()});
// drag a section by its grip: it snaps to the nearest column and under the section above the finger
let DR=null;
all('#secs .grip',g=>g.addEventListener('pointerdown',e=>{if(!document.body.classList.contains('arr'))return;
  e.preventDefault();e.stopPropagation();const b=g.closest('.blk'),r=b.getBoundingClientRect();
  const ph=document.createElement('div');ph.className='ph';ph.style.height=r.height+'px';b.after(ph);
  b.classList.add('drag');Object.assign(b.style,{width:r.width+'px',left:r.left+'px',top:r.top+'px'});
  DR={b,ph,dx:e.clientX-r.left,dy:e.clientY-r.top};try{g.setPointerCapture(e.pointerId)}catch(x){}
  navigator.vibrate&&navigator.vibrate(10)}));
addEventListener('pointermove',e=>{if(!DR)return;e.preventDefault();
  DR.b.style.left=(e.clientX-DR.dx)+'px';DR.b.style.top=(e.clientY-DR.dy)+'px';
  let col=null,best=1e9;document.querySelectorAll('#secs .col').forEach(c=>{const r=c.getBoundingClientRect(),d=Math.abs(e.clientX-(r.left+r.width/2));if(d<best){best=d;col=c}});
  if(!col)return;let before=null;
  for(const x of col.querySelectorAll(':scope>.blk')){if(x===DR.b)continue;const r=x.getBoundingClientRect();if(e.clientY<r.top+r.height/2){before=x;break}}
  if(before){if(DR.ph.nextSibling!==before)before.before(DR.ph)}else if(col.lastChild!==DR.ph)col.append(DR.ph);
  const lim=innerHeight-$('bar').offsetHeight-50;if(e.clientY<70)scrollBy(0,-14);else if(e.clientY>lim)scrollBy(0,14)},{passive:false});
const drop=()=>{if(!DR)return;const {b,ph}=DR;DR=null;ph.replaceWith(b);b.classList.remove('drag');b.style.width=b.style.left=b.style.top='';
  const order=[],cols={};document.querySelectorAll('#secs .col').forEach((c,ci)=>c.querySelectorAll(':scope>.blk').forEach(x=>{order.push(x.dataset.sec);cols[x.dataset.sec]=ci}));
  L.order=order;if(lmode()==='grid')L.cols=cols;saveLay();layout()};
addEventListener('pointerup',drop);addEventListener('pointercancel',drop);
layout();
// ---------------- lock-screen controls (round 11) ----------------
// iOS shows Now Playing only for a page that plays audio: a silent 10 s loop keeps it there. Metadata, position and
// play state come from the state stream (np); every button goes to the phone, which sends it to whatever plays.
const lsOn=()=>localStorage.getItem('lockscreen')==='1';
let lsAudio=null,lsMeta='',lsHiddenAt=0,lsTracks=null;
const lslog=o=>{if(lsOn())fetch('/np/log',{method:'POST',body:JSON.stringify(Object.assign({standalone:!!navigator.standalone,vis:document.visibilityState,
  since_hidden_s:lsHiddenAt?Math.round((Date.now()-lsHiddenAt)/1000):0},o)),keepalive:true}).catch(()=>{})};
const npAct=a=>fetch('/np/'+a,{method:'POST'}).then(r=>r.json()).then(j=>{if(!j.ok)say(j.msg,true)}).catch(()=>{});
function lsHandlers(){if(!('mediaSession' in navigator))return;const h=(n,f)=>{try{navigator.mediaSession.setActionHandler(n,f)}catch(e){}};
  h('play',()=>npAct('play'));h('pause',()=>npAct('pause'));h('stop',()=>npAct('stop'));
  h('nexttrack',()=>npAct('next'));h('previoustrack',()=>npAct('prev'));
  h('seekforward',()=>npAct('fwd'));h('seekbackward',()=>npAct('back'));h('seekto',null)}
function lsStart(){if(!lsAudio){lsAudio=new Audio('/silence.m4a');lsAudio.loop=true;lsAudio.preload='auto'}
  return lsAudio.play().then(()=>{lsHandlers();lsMeta='';lsTracks=null;lslog({what:'enabled'});poll();return true})
    .catch(()=>{say('Tap the page once to start the lock-screen controls',false,4000);return false})}
function lsStop(){if(lsAudio)lsAudio.pause();if('mediaSession' in navigator){navigator.mediaSession.metadata=null;navigator.mediaSession.playbackState='none'}}
function lsUpdate(np){if(!('mediaSession' in navigator)||!lsAudio||lsAudio.paused)return;const ms=navigator.mediaSession;
  const art=new URL(np.art||'/apple-touch-icon.png',location.href).href,key=[np.title,np.artist,np.album,art].join('|');
  if(key!==lsMeta){lsMeta=key;try{ms.metadata=new MediaMetadata({title:np.title||'TV',artist:np.artist||'',album:np.album||'',
    artwork:[{src:art,sizes:'512x512',type:/[.]png/.test(art)?'image/png':/[.]svg/.test(art)?'image/svg+xml':'image/jpeg'}]})}catch(e){}}
  // iOS shows next/previous or ±15 s, never both: track buttons for music and Jellyfin, ±15 s for a movie or an app
  const tracks=np.kind==='music'||np.kind==='jellyfin';if(tracks!==lsTracks){lsTracks=tracks;try{
    ms.setActionHandler('nexttrack',tracks?()=>npAct('next'):null);ms.setActionHandler('previoustrack',tracks?()=>npAct('prev'):null)}catch(e){}}
  ms.playbackState=np.playing?'playing':'paused';
  try{if(np.dur>0)ms.setPositionState({duration:np.dur,position:Math.max(0,Math.min(np.pos||0,np.dur)),playbackRate:np.playing?1:0.0001});else ms.setPositionState()}catch(e){}}
$('lsw').checked=lsOn();
$('lsw').onchange=()=>{localStorage.setItem('lockscreen',$('lsw').checked?'1':'0');if($('lsw').checked)lsStart();else{lslog({what:'disabled'});lsStop()}};
if(lsOn()){lsStart();addEventListener('pointerdown',()=>{if(lsOn()&&(!lsAudio||lsAudio.paused))lsStart()},{once:true,capture:true})}
document.addEventListener('visibilitychange',()=>{if(document.hidden)lsHiddenAt=Date.now();
  lslog({what:document.hidden?'hidden':'visible'});if(!document.hidden)lsHiddenAt=0});
let lsN=0;setInterval(()=>lslog({what:'beat',n:++lsN}),30000);
if(window.EventSource)addEventListener('online',()=>lslog({what:'online'}));
let live=false;
if(window.EventSource){const es=new EventSource('/events');
  es.onmessage=e=>{live=true;show(JSON.parse(e.data))};es.onerror=()=>{live=false;offline()}}
setInterval(()=>{if(!live)poll()},2500);poll();
gd.onchange=async()=>{await send('/guard/'+(gd.checked?'on':'off'),true);poll()};
mu.onclick=async()=>{await send('/mute/'+(mu.classList.contains('on')?'off':'on'),true);poll()};
$('poff').onclick=()=>{navigator.vibrate&&navigator.vibrate(12);
  send(tvPower==='on'?'/power/off':'/power/on',false)};
vol.oninput=()=>{dragging=true;$('volnum').textContent=vol.value};
vol.onchange=async()=>{await send('/volume/'+vol.value,true);dragging=false;poll()};
// drag the big number up or down
(()=>{const n=$('volnum');let y0=null,v0=0;
  n.addEventListener('pointerdown',e=>{e.preventDefault();y0=e.clientY;v0=Number(vol.value);n.setPointerCapture&&n.setPointerCapture(e.pointerId)});
  n.addEventListener('pointermove',e=>{if(y0===null)return;const v=Math.max(0,Math.min(100,v0+Math.round((y0-e.clientY)/8)));
    if(v!==Number(vol.value)){vol.value=v;vol.oninput()}});
  const up=()=>{if(y0===null)return;y0=null;if(dragging)vol.onchange()};
  n.addEventListener('pointerup',up);n.addEventListener('pointercancel',up);
})();
const km={ArrowUp:'KEY_UP',ArrowDown:'KEY_DOWN',ArrowLeft:'KEY_LEFT',ArrowRight:'KEY_RIGHT',
 Enter:'KEY_ENTER',Escape:'KEY_RETURN','-':'KEY_VOLDOWN','=':'KEY_VOLUP','+':'KEY_VOLUP',m:'KEY_MUTE'};
addEventListener('keydown',e=>{if(e.target.matches('input,select,textarea')||e.target.closest('.bh'))return;const k=km[e.key];if(k){e.preventDefault();send('/key/'+k,true)}});
async function post(url,body){
  const t0=Date.now();
  try{const j=await (await fetch(url,{method:'POST',body})).json();did(url,Date.now()-t0,j.ok);
    if(j.ok)clearWork();say(j.msg,!j.ok,2500);return j.ok}catch(e){say('Server offline',true)}
}
const APPK=/*APP-KEYS*/[];let rows=[];
const playLink=async()=>{if($('yt').value)say('Opening the link\\u2026',false,120000);if($('yt').value&&await post('/cast',$('yt').value))$('yt').value=''};
$('ytgo').onclick=playLink;
$('txgo').onclick=()=>{if($('tx').value)post('/text',$('tx').value)};
const save=o=>post('/config',JSON.stringify(o)).then(loadCfg);
function drawSch(){
  const box=$('sch');box.textContent='';
  rows.forEach((r,i)=>{const d=document.createElement('div');d.className='line';
    const t=document.createElement('span');t.textContent=r.time+' '+(r.action==='wake'?'turn on':'turn off')+', '+(r.days==='all'?'daily':r.days);
    const x=document.createElement('button');x.textContent='Remove';x.onclick=()=>save({schedules:rows.filter((_,n)=>n!==i)});
    d.append(t,x);box.append(d)});
}
async function loadCfg(){
  try{const c=await (await fetch('/config')).json();
    $('c_cap').value=c.cap;$('c_night').value=c.night_cap;$('c_from').value=c.night_from;$('c_to').value=c.night_to;
    APPK.forEach(a=>$('av_'+a).value=c.app_volume[a]??'');$('nx').checked=c.next_episode!==false;$('idle').value=c.idle_off_minutes;$('i_app').value=c.app_idle_hours;$('i_paused').value=c.paused_off_minutes;$('i_amb').value=c.ambient_off_minutes??120;$('i_all').checked=c.apps_complete;$('i_warn').checked=c.idle_warn;rows=c.schedules;drawSch()}catch(e){}
}
$('c_save').onclick=()=>{const av={};APPK.forEach(a=>{const v=$('av_'+a).value;if(v!=='')av[a]=Number(v)});
  save({cap:Number($('c_cap').value||100),night_cap:Number($('c_night').value||100),night_from:$('c_from').value,night_to:$('c_to').value,app_volume:av})};
$('nx').onchange=()=>save({next_episode:$('nx').checked});
$('idle').onchange=()=>save({idle_off_minutes:Math.round(Number($('idle').value||0))});
$('i_app').onchange=()=>save({app_idle_hours:Number($('i_app').value||0)});
$('i_paused').onchange=()=>save({paused_off_minutes:Math.round(Number($('i_paused').value||0))});
$('i_amb').onchange=()=>save({ambient_off_minutes:Math.round(Number($('i_amb').value||0))});
// Screen: a tile starts its scene in our TV app (launched if needed); tapping the active one brings the previous app back.
// The card opens by itself when the TV app comes to the front and folds to its status line when it leaves.
if($('scr')){
  let sfront=null;
  window.spoll=async()=>{if(document.hidden)return;try{const j=await (await fetch('/screen/state')).json();
    $('scrline').textContent=j.line;$('scrline').classList.toggle('on',!!j.front);setSum('screen',j.line.replace(/^Screen:\\s*/,''));
    if(j.front!==sfront){sfront=j.front;setFold('screen',!j.front)}
    all('#amb .tile',b=>b.classList.toggle('now',j.front&&b.dataset.amb===j.scene));
    if(document.activeElement!==$('ambb'))$('ambb').value=j.bright;
    if(document.activeElement!==$('ambrot'))$('ambrot').value=String(j.rotate)}catch(e){}};
  setInterval(spoll,3000);spoll();
  all('#amb .tile',b=>b.onclick=async()=>{const on=b.classList.contains('now'),a=on?'off':b.dataset.amb;
    say(on?'Going back…':'Starting '+b.textContent.trim()+'…',false,8000);
    try{const j=await (await fetch('/ambient/'+a,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({bright:Number($('ambb').value)})})).json();
      say(j.msg,!j.ok);spoll()}catch(e){say('No answer from the phone',true)}});
  $('ambb').onchange=async()=>{try{const j=await (await fetch('/ambient/bright/'+$('ambb').value,{method:'POST'})).json();if(!j.ok)say(j.msg,true)}catch(e){}};
  $('ambrot').onchange=()=>save({ambient_rotate_minutes:Number($('ambrot').value)});
}
$('i_all').onchange=()=>save({apps_complete:$('i_all').checked});
$('i_warn').onchange=()=>save({idle_warn:$('i_warn').checked});
$('s_add').onclick=()=>{if(!$('s_time').value){say('Pick a time',true);return}
  save({schedules:rows.concat({time:$('s_time').value,action:$('s_act').value,days:$('s_days').value})})};
loadCfg();

// preset subtitles come from the server's own dry run, so they cannot drift from what a tap does
const WORD={'sound adaptive':'Adaptable','sound standard':'Estándar','sound amplify':'Amplificar','picture movie':'Película','picture standard':'Estándar',
 'picture natural':'Natural','picture dynamic':'Dinámico','mute on':'muted','mute off':'','power off':'TV off'};
all('.pre button[data-n]',async b=>{
  try{const j=await (await fetch(b.dataset.p+'?dry=1',{method:'POST'})).json();
    if(j.msg.some(x=>x.startsWith('sound ')&&!x.includes('(skipped')))b.dataset.snd='1';
    const pick=['picture ','volume ','power off','sound '],words=[];   // the two things that matter most
    for(const p of pick){const s=j.msg.find(x=>x.startsWith(p)&&!x.includes('(skipped'));if(!s)continue;
      const w=s.startsWith('volume ')?s.slice(7):WORD[s]||s;if(!words.includes(w))words.push(w)}
    b.querySelector('small').textContent=words.slice(0,2).join(' · ')}catch(e){}
});

let mvList=[],mvSt={},mvDrag=false;
const hms=s=>Math.floor(s/3600)+':'+String(Math.floor(s%3600/60)).padStart(2,'0')+':'+String(s%60).padStart(2,'0');
// "Paper.Tiger.2026.1080p.WEB-DL.DDP5.1..." -> title, year, resolution, audio
function scene(name){
  const spaced=name.replace(/[._]+/g,' ');
  const year=(spaced.match(/\\b(19|20)\\d\\d\\b(?!.*\\b(19|20)\\d\\d\\b)/)||[''])[0];
  const res=(spaced.match(/\\b(2160p|1080p|720p|480p)\\b/i)||[''])[0];
  const audio=(name.match(/(DDP?\\+?[ .]?\\d\\.\\d|DTS(-HD)?|Atmos|TrueHD|AAC[ .]?\\d\\.\\d|E?AC3|AAC)/i)||[''])[0];
  let cut=spaced.length;[year,res].forEach(t=>{const i=t?spaced.indexOf(t):-1;if(i>0&&i<cut)cut=i});
  const title=spaced.slice(0,cut).replace(/[\\s([-]+$/,'').trim()||spaced;
  return {title:title+(year&&title!==spaced?' ('+year+')':''),res,audio};
}
function mvSubs(){
  const v=mvList.find(x=>x.id===$('mvf').value),sel=$('mvs');sel.textContent='';
  if(!v)return;
  [['auto','Subtitles: automatic'],['off','Subtitles: off'],...v.subs.map(x=>[x.id,'Subtitles: '+x.label])]
    .forEach(([val,text])=>sel.add(new Option(text,val)));
  const s=v.show?{...scene(v.name),title:v.show+' '+v.label}:scene(v.name),en=v.subs.find(x=>/^eng?\\b/i.test(x.label));
  $('mvtitle').textContent=s.title;
  $('mvinfo').textContent=[s.res,s.audio,en&&('English'+(/SDH/i.test(en.label)?' SDH':''))].filter(Boolean).join(' · ');
  $('mvplay').textContent=v.resume>30?'▶ Resume '+hms(v.resume):'▶ Play';
  $('mvplay').disabled=$('mvzero').disabled=!!v.incomplete;
  if(v.incomplete){$('mvtitle').textContent=s.title+' · incomplete file ('+v.incomplete+'% blank)';$('mvtitle').hidden=false}
  else $('mvtitle').hidden=mvList.length>1;
}
let mvOpen=false,mvOk=true;
const applyPick=()=>{$('mvpick').hidden=!mvOk||!(playing||mvOpen);$('mvmore').hidden=!mvOk||!mvList.length;
  $('mvmore').textContent=mvOpen?'Hide the list':playing?'Change movie':'Choose another movie';
  if(playing&&mvOpen){const same=$('mvf').value===mvSt.id;$('mvplay').disabled=same;$('mvzero').hidden=same;
    $('mvplay').textContent=same?'Playing now':'\u25B6 Play instead'}
  else{$('mvzero').hidden=false;if(/Playing now|instead/.test($('mvplay').textContent))mvSubs()}};
$('mvmore').onclick=()=>{mvOpen=!mvOpen;if(mvOpen&&playing)mvSubs();applyPick();$('mvhead').hidden=$('mvstart').hidden=playing&&!mvOpen};
function mvShare(ok,msg){
  mvOk=ok;applyPick();
  $('mvmsg').textContent=ok?msg:'Mac not sharing. Is it awake? Run Restart Movie Sharing on it.';
  if(!playing)setSum('movies',ok?'Nothing playing':'Mac not sharing');
}
const leftText=s=>s>=3600?Math.floor(s/3600)+'h '+String(Math.floor(s%3600/60)).padStart(2,'0')+'m left':Math.max(1,Math.round(s/60))+'m left';
function drawContinue(){   // one line: title · quality · subtitles · time left, and a button
  const box=$('mvcont');box.textContent='';
  const v=mvList.filter(x=>x.resume>30&&!x.incomplete).sort((a,b)=>b.seen-a.seen)[0]||mvList.find(x=>!x.incomplete);
  if(!v)return;
  const s=v.show?{...scene(v.name),title:v.show+' '+v.label}:scene(v.name),en=v.subs.find(x=>/^eng?\\b/i.test(x.label));
  const left=v.dur?Math.max(0,v.dur-(v.resume>30?v.resume:0)):0;
  const row=document.createElement('div');row.className='mvline';
  const t=document.createElement('div');t.className='mvtxt';
  t.textContent=[s.title.replace(/ \\(\\d{4}\\)$/,''),s.res,en?'EN':v.subs.length?'subs':'no subs',left?leftText(left):''].filter(Boolean).join(' · ');
  const b=document.createElement('button');b.className='blue';b.textContent=v.resume>30?'Resume':'Play';
  b.onclick=()=>{say('starting\u2026',false,8000);post('/movie/play',JSON.stringify({id:v.id,sub:'auto'})).then(mvPoll)};
  row.append(t,b);box.append(row);
}
async function mvLoad(){
  try{const j=await (await fetch('/movies')).json();
    mvShare(j.ok,j.ok&&!j.videos.length?'No videos in Downloads or Movies':'');
    $('mvcont').hidden=!j.ok||playing;
    if(!j.ok){mvList=[];return}
    const keep=$('mvf').value;
    if(JSON.stringify(j.videos)===JSON.stringify(mvList))return;
    mvList=j.videos;$('mvf').textContent='';
    const groups={};
    [...mvList].sort((a,b)=>a.show&&b.show?a.show.localeCompare(b.show)||a.season-b.season||a.episode-b.episode:0).forEach(v=>{
      if(!v.show){$('mvf').add(new Option(scene(v.name).title,v.id));return}
      let g=groups[v.show.toLowerCase()];
      if(!g){g=groups[v.show.toLowerCase()]=document.createElement('optgroup');g.label=v.show;$('mvf').append(g)}
      g.append(new Option(v.show+' '+v.label,v.id))});
    drawContinue();
    if(mvList.some(v=>v.id===keep))$('mvf').value=keep;
    $('mvf').hidden=mvList.length<2;$('mvtitle').hidden=mvList.length>1;
    mvSubs();
  }catch(e){}
}
async function mvPoll(){
  try{const j=await (await fetch('/movie/status')).json();mvSt=j;playing=!!j.playing;
    $('mvnow').hidden=!playing;$('mvcont').hidden=playing||!mvOk;applyPick();$('mvnext').hidden=!(playing&&j.next);$('mvsubline').hidden=!(playing&&j.sub_pending);$('mvsubgo').hidden=!j.sub_ready;$('mvsubtext').textContent=j.sub_ready?'':'Subtitles after conversion'+(j.convert_pct?' ('+j.convert_pct+'%)':'');$('mvhead').hidden=$('mvstart').hidden=playing&&!mvOpen;$('movrow').hidden=!playing;$('navrow').hidden=playing;$('keys').classList.toggle('one',!playing);
    if(!playing){$('mvs').parentNode.hidden=false;setSum('movies',mvOk?'Nothing playing':'Mac not sharing');return}
    if(j.next)$('mvnexttext').textContent='Next: '+j.next.label+' in '+j.next.in+' s';
    const left=Math.max(0,j.dur-j.pos),end=new Date(Date.now()+left*1000);
    $('mvt').textContent=j.cast?j.name:scene(j.name).title;setSum('movies',$('mvt').textContent+(j.dur?' · '+leftText(left):''));
    $('mvtime').textContent=!j.dur?hms(j.pos):hms(j.pos)+' / '+hms(j.dur)+' · '+hms(left)+' left · ends at '+String(end.getHours()).padStart(2,'0')+':'+String(end.getMinutes()).padStart(2,'0');
    $('mvs').parentNode.hidden=!!j.cast;$('mvpos').hidden=!j.dur;
    $('mvb').disabled=$('mvfw').disabled=!j.dur;   // a cast still being prepared cannot seek
    if(!mvDrag){$('mvpos').max=j.dur||100;$('mvpos').value=j.pos}
    $('mvpp').textContent=j.state==='PAUSED_PLAYBACK'?'Play':'Pause';
  }catch(e){}
}
const mvGo=restart=>{const id=$('mvf').value;if(!id)return;say(playing?'switching…':'starting…',false,8000);mvOpen=false;
  post('/movie/play',JSON.stringify({id,sub:$('mvs').value,restart})).then(()=>{mvPoll();mvLoad()})};
$('mvplay').onclick=()=>mvGo(false);$('mvzero').onclick=()=>mvGo(true);
$('mvsubgo').onclick=()=>{say('adding subtitles…',false,8000);post('/movie/sub/'+mvSt.sub_ready).then(mvPoll)};
$('mvf').onchange=()=>{mvSubs();applyPick()};$('mvnextno').onclick=()=>post('/movie/nextcancel').then(mvPoll);
$('mvs').onchange=()=>{const v=$('mvs').value;
  if(mvSt.playing&&mvSt.id===$('mvf').value&&v!=='auto'){say('changing subtitles…',false,8000);post('/movie/sub/'+v).then(mvPoll)}};
$('mvb').onclick=()=>post('/movie/skip/-30').then(mvPoll);$('mvfw').onclick=()=>post('/movie/skip/30').then(mvPoll);
$('mvpp').onclick=()=>post('/movie/'+(mvSt.state==='PAUSED_PLAYBACK'?'resume':'pause')).then(mvPoll);
$('mvx').onclick=()=>post('/movie/stop').then(()=>{mvPoll();mvLoad()});
$('mvpos').oninput=()=>{mvDrag=true};
$('mvpos').onchange=()=>post('/movie/seek/'+$('mvpos').value).then(()=>{mvDrag=false;mvPoll()});
setInterval(mvPoll,2500);setInterval(mvLoad,15000);mvLoad();mvPoll();
/*SEARCH-JS*/</script>
<script>/* safety net: if the main script above failed to run (e.g. a syntax error), reload, at most once a minute */
setTimeout(function(){if(typeof applyPick==='function')return;var t=+(sessionStorage.getItem('rescue')||0);if(Date.now()-t>60000){sessionStorage.setItem('rescue',Date.now());location.reload()}},6000)</script></html>"""


SEARCH_HTML = """ <div class=line><input type=search id=ys placeholder="Search YouTube" enterkeyhint=search><button id=ysgo>Search</button></div>
 <div id=yres></div>
 <div id=yq></div>
"""
SEARCH_JS = r"""const dur=s=>!s?'':(s>=3600?Math.floor(s/3600)+':'+String(Math.floor(s%3600/60)).padStart(2,'0'):Math.floor(s/60))+':'+String(Math.floor(s%60)).padStart(2,'0');
const sendJson=(u,o)=>post(u,o===undefined?undefined:JSON.stringify(o));
const thumbSrc=t=>/[\/:]/.test(t)?t:'https://i.ytimg.com/vi/'+t+'/mqdefault.jpg';
function row(title,under,thumb,buttons){
  const d=document.createElement('div');d.className='res';
  if(thumb){const i=document.createElement('img');i.src=thumbSrc(thumb);i.alt='';i.loading='lazy';d.append(i)}
  const t=document.createElement('div');t.textContent=title;const s=document.createElement('span');s.textContent=under;t.append(s);d.append(t);
  buttons.forEach(([label,fn])=>{const b=document.createElement('button');b.textContent=label;b.onclick=e=>{e.stopPropagation();fn()};d.append(b)});
  return d;
}
const queueIt=async v=>{await sendJson('/queue/add',{id:v.id,title:v.title,duration:v.duration});loadQueue()};
const playIt=v=>{say('Opening the video…',false,120000);post('/cast','https://www.youtube.com/watch?v='+v.id)};
function resultRow(v){
  const d=row(v.title,[v.channel,dur(v.duration)].filter(Boolean).join(' · '),v.id,[['+ Queue',()=>queueIt(v)]]);
  let t=null,held=false,x=0,y=0;const stop=()=>clearTimeout(t);
  d.addEventListener('pointerdown',e=>{if(e.target.tagName==='BUTTON')return;held=false;x=e.clientX;y=e.clientY;
    t=setTimeout(()=>{held=true;navigator.vibrate&&navigator.vibrate(30);queueIt(v)},500)});
  d.addEventListener('pointermove',e=>{if(Math.hypot(e.clientX-x,e.clientY-y)>10)stop()});
  ['pointerup','pointercancel','pointerleave'].forEach(ev=>d.addEventListener(ev,stop));
  d.addEventListener('contextmenu',e=>e.preventDefault());
  d.onclick=()=>{if(!held)playIt(v)};
  return d;
}
async function search(){
  const words=$('ys').value.trim();if(!words)return;$('ys').blur();say('Searching…',false,45000);
  try{const j=await (await fetch('/ytsearch?q='+encodeURIComponent(words))).json();
    if(!j.ok){say(j.msg||'search failed',true);return}
    clearWork();const box=$('yres');box.textContent='';
    if(!j.results.length)box.textContent='Nothing found';
    j.results.forEach(v=>box.append(resultRow(v)))}
  catch(e){say('Server offline',true)}
}
$('ysgo').onclick=search;$('ys').onkeydown=e=>{if(e.key==='Enter')search()};
let queueSeen='';
async function loadQueue(){
  try{const j=await (await fetch('/queue/list')).json(),now=JSON.stringify(j.queue);
    if(window.setSum)setSum('send',j.queue.length?'Queue: '+j.queue.length:'—');
    if(now===queueSeen)return;queueSeen=now;const box=$('yq');box.textContent='';
    if(!j.queue.length)return;
    const head=document.createElement('div');head.className='line';const s=document.createElement('span');s.textContent='Queue ('+j.queue.length+')';
    const b=document.createElement('button');b.textContent='Play next';b.onclick=()=>sendJson('/queue/next').then(loadQueue);head.append(s,b);box.append(head);
    j.queue.forEach(q=>box.append(row(q.title,dur(q.duration),q.id,[['Remove',()=>sendJson('/queue/remove/'+q.n).then(loadQueue)]])))}
  catch(e){}
}
setInterval(loadQueue,5000);loadQueue();
"""


# Ambient tiles on the remote: only the scenes the owner picked from the Phase 6b photos (round 6: Ink, Lava lamp, Stars;
# Interference and Trails join if their re-tests pass, Fluid only if the owner likes its photo).
MUSIC_HTML = """<div id=mucard>
 <div class=sub>Music</div>
 <div class="seg msrc" id=msrc style="grid-template-columns:repeat(3,1fr);margin-top:8px"><button data-src=yt class=on>YouTube</button><button data-src=local>Local</button><button data-src=jf>Jellyfin</button></div>
 <div id=msyt><div class=line><input type=search id=mus placeholder="YouTube link or search" enterkeyhint=go aria-label="YouTube link or search"><button id=musgo>Go</button></div>
 <div id=mures></div></div>
 <div id=mslocal hidden><div id=mulib></div></div>
 <div id=msjf hidden>
  <div class=line><input type=search id=jfq placeholder="Search Jellyfin" enterkeyhint=go aria-label="Search Jellyfin"><button id=jfgo>Go</button></div>
  <div class="row c3"><button data-b=artists>Artists</button><button data-b=albums>Albums</button><button data-b=playlists>Playlists</button></div>
  <div id=jfnav class=line hidden><button id=jfback style="flex:none">‹ Back</button><b id=jftitle style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"></b><button id=jfrefresh style="flex:none" hidden aria-label="Refresh this list">↻</button></div>
  <div id=jfage class=sub hidden></div>
  <div id=jfres></div>
  <div id=jfhome><div class=sub>Recently added</div><div id=jfrecent></div><div class=sub style="margin-top:10px">Favorites</div><div id=jffav></div></div>
 </div>
 <div id=munow class=res hidden><img id=muimg alt=""><div><b id=mutitle></b><span id=mustate></span></div></div>
 <div class="row c4" style="margin-top:10px"><button id=muprev aria-label=Previous>Prev</button><button id=muplay>Play</button><button id=munext aria-label=Next>Next</button><button id=muleave>Leave</button></div>
 <div class=line><span id=mut style="flex:none">0:00</span><input type=range id=museek min=0 max=100 step=1 value=0 style="flex:1" aria-label=Position><span id=mud style="flex:none">0:00</span></div>
 <div class=line><span>Volume</span><input type=range id=muvol min=0 max=100 step=5 value=80 aria-label="Music volume"></div>
 <div class=sub style="margin-top:10px">Visualizer</div>
 <div class=vchips id=muchips><!--VCHIPS--></div>
 <div class=plist id=mupre hidden></div>
 <div class=line><span>Change every</span><select id=murot aria-label="Change visualizer every"><option value=0>never</option><option value=1>1 min</option><option value=2>2 min</option><option value=5>5 min</option><option value=10>10 min</option></select></div>
 <div class=line><span>Change on big beats</span><input type=checkbox id=mubeat checked></div>
 <div class=line><span>Title on screen</span><input type=checkbox id=muov checked></div>
 <details id=muqd><summary>Queue <span id=muqn class=sub></span></summary><div id=muq></div></details>
</div>

"""

MUSIC_JS = r"""
if($('mucard')){
const mclock=s=>{s=Math.max(0,Math.floor(s||0));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
const mcmd=async o=>{try{const j=await (await fetch('/music/cmd',{method:'POST',body:JSON.stringify(o)})).json();if(!j.ok||o.op==='add'||o.op==='jump')say(j.msg,!j.ok,2500);if(j.music)mshow(j.music);return j}catch(e){say('Server offline',true)}};
let mst=null,mseeking=false,mpre='';
function mshow(j){
  mst=j;const now=j.now,tv=j.tv||{};
  $('munow').hidden=!now;
  if(now){$('mutitle').textContent=(now.title||'');const im=$('muimg');im.hidden=!now.thumb;if(now.thumb)im.src=thumbSrc(now.thumb);
    const st=!j.on_tv?'not on the TV':tv.state==='buffering'?'loading…':tv.state||'';
    $('mustate').textContent=[st,now.state==='starting'?'getting the audio…':now.state==='error'?(now.msg||'error'):''].filter(Boolean).join(' · ')}
  $('muplay').textContent=tv.state==='playing'?'Pause':'Play';
  const dur=tv.dur||(now&&now.duration)||0;$('mud').textContent=mclock(dur);$('mut').textContent=mclock(tv.t);
  if(!mseeking){$('museek').max=Math.max(1,Math.round(dur));$('museek').value=Math.round(tv.t||0)}
  if(document.activeElement!==$('muvol'))$('muvol').value=j.volume;
  const onTv=j.on_tv&&j.tv&&j.tv.state;
  all('#muchips .vchip',b=>b.classList.toggle('now',!!onTv&&b.dataset.vis===j.vis));
  // the open chip's presets: picture, name, "in rotation" (auto-rotate and the beat change pick from every ticked preset)
  const pv=mpre,ps=(pv&&j.visualizers[pv])||[],pb=$('mupre'),th=(j.thumbs||{})[pv]||[];
  if(pb.dataset.v!==pv+'|'+ps.join()){pb.dataset.v=pv+'|'+ps.join();pb.textContent='';
    ps.forEach((p,i)=>{const r=document.createElement('div');r.className='prow';r.dataset.i=i;r.setAttribute('role','button');
      const im=document.createElement('img');im.alt='';im.loading='lazy';if(th[i])im.src=th[i];
      const nm=document.createElement('span');nm.className='nm';nm.textContent=p;
      const lb=document.createElement('label');const cb=document.createElement('input');cb.type='checkbox';cb.setAttribute('aria-label','Include '+p+' in rotation');
      lb.append(cb,'in rotation');lb.onclick=e=>e.stopPropagation();
      cb.onchange=()=>mcmd({op:'opts',include:[pv+':'+i,cb.checked]});
      r.append(im,nm,lb);r.onclick=()=>mcmd({op:'vis',name:pv,preset:i});pb.append(r)})}
  const off=j.rotation_off||[];
  all('#mupre .prow',r=>{const i=Number(r.dataset.i);r.classList.toggle('now',!!onTv&&pv===j.vis&&i===j.preset);
    const cb=r.querySelector('input');if(document.activeElement!==cb)cb.checked=!off.includes(pv+':'+i)});
  pb.hidden=!pv;
  $('murot').value=String(j.rotate);$('muov').checked=j.overlay;$('mubeat').checked=j.beat;
  $('muqn').textContent=j.queue.length?'('+j.queue.length+')':'';
  const box=$('muq');box.textContent='';
  j.queue.forEach(q=>{const d=row(q.title,(q.n===j.index?'▶ now · ':'')+(q.duration?dur(q.duration):'')+(q.job&&q.job!=='done'?' '+q.job:''),q.thumb,[['Remove',()=>mcmd({op:'remove',n:q.n})]]);
    d.onclick=()=>mcmd({op:'jump',n:q.n});box.append(d)});
  if(j.queue.length){const c=document.createElement('button');c.textContent='Clear the queue';c.onclick=()=>mcmd({op:'clear'});box.append(c)}
}
async function mpoll(){if(document.hidden)return;try{mshow(await (await fetch('/music/state')).json())}catch(e){}}
setInterval(mpoll,2000);mpoll();
const playing=()=>mst&&mst.now&&mst.tv&&['playing','buffering'].includes(mst.tv.state);
const madd=(o,label)=>mcmd(Object.assign({op:'add',play:!playing()},o)).then(()=>{if(label)say(label,false)});
async function mgo(){
  const v=$('mus').value.trim();if(!v)return;$('mus').blur();
  if(/youtu\.?be/.test(v)){say(playing()?'Adding…':'Getting the audio…',false,20000);await madd({url:v});$('mus').value='';return}
  say('Searching…',false,45000);
  try{const j=await (await fetch('/ytsearch?q='+encodeURIComponent(v))).json();
    if(!j.ok){say(j.msg||'search failed (is the Mac awake?)',true);return}
    clearWork();const box=$('mures');box.textContent='';
    j.results.forEach(r=>box.append(row(r.title,[r.channel,dur(r.duration)].filter(Boolean).join(' · '),r.id,
      [['Play',()=>mcmd({op:'add',play:true,url:'https://youtu.be/'+r.id,title:r.title,duration:r.duration})],
       ['+',()=>mcmd({op:'add',url:'https://youtu.be/'+r.id,title:r.title,duration:r.duration})]])))}
  catch(e){say('Server offline',true)}
}
$('musgo').onclick=mgo;$('mus').onkeydown=e=>{if(e.key==='Enter')mgo()};
$('muplay').onclick=()=>mcmd({op:'toggle'});$('munext').onclick=()=>mcmd({op:'next'});$('muprev').onclick=()=>mcmd({op:'prev'});
$('muleave').onclick=()=>mcmd({op:'leave'});
$('museek').oninput=()=>{mseeking=true;$('mut').textContent=mclock($('museek').value)};
$('museek').onchange=()=>{mcmd({op:'seek',t:Number($('museek').value)});setTimeout(()=>mseeking=false,2500)};
$('muvol').onchange=()=>mcmd({op:'opts',volume:Number($('muvol').value)});
// a chip opens the list of its presets (a second tap folds it) and, if another visualizer is on, switches to this one
all('#muchips .vchip',b=>b.onclick=()=>{const v=b.dataset.vis;
  if(mpre===v){mpre='';if(mst)mshow(mst);return}
  mpre=v;if(mst)mshow(mst);if(mst&&mst.vis!==v)mcmd({op:'vis',name:v,preset:0})});
$('murot').onchange=()=>mcmd({op:'opts',rotate:Number($('murot').value)});
$('muov').onchange=()=>mcmd({op:'opts',overlay:$('muov').checked});
$('mubeat').onchange=()=>mcmd({op:'opts',beat:$('mubeat').checked});
async function mlocal(){const box=$('mulib');box.textContent='Loading…';
  try{const j=await (await fetch('/music/library')).json();box.textContent='';
    const add=(name,sub,o)=>box.append(row(name,sub,null,[['Play',()=>mcmd(Object.assign({op:'add',play:true,title:name},o))],['+',()=>mcmd(Object.assign({op:'add',title:name},o))]]));
    j.phone.forEach(f=>add(f.name,'phone',{phone:f.key}));j.mac.forEach(f=>add(f.name,'Mac',{mac:f.id}));
    if(!j.phone.length&&!j.mac.length)box.textContent=j.mac_on?'No music files found':'No files on the phone, and the Mac is not sharing'}
  catch(e){box.textContent='Server offline'}}
// source tabs: YouTube, Local (phone and Mac files), Jellyfin
let msrc='yt',jfloaded=false;
all('#msrc button',b=>b.onclick=()=>{msrc=b.dataset.src;all('#msrc button',x=>x.classList.toggle('on',x===b));
  $('msyt').hidden=msrc!=='yt';$('mslocal').hidden=msrc!=='local';$('msjf').hidden=msrc!=='jf';
  if(msrc==='local')mlocal();if(msrc==='jf'&&!jfloaded){jfloaded=true;jfhome()}});
// Jellyfin: lists come from the phone (/jf/...), pictures too (/jf/image/<id>), so the server's login never reaches this page
let jffetched=0;
const jfget=async u=>{try{const j=await (await fetch(u)).json();if(!j.ok){say(j.msg||'Jellyfin did not answer',true);return null}jffetched=j.fetched||0;return j.items}catch(e){say('Server offline',true);return null}};
const jfago=t=>{const m=Math.round((Date.now()/1000-t)/60);return m<2?'just now':m<120?m+' min ago':Math.round(m/60)+' h ago'};
const jfsub=x=>[x.type==='MusicAlbum'?(x.artist||'album'):x.type==='Playlist'?'playlist':x.type==='MusicArtist'?'artist':x.artist,
  x.type==='MusicAlbum'?x.year:x.type==='Audio'?x.album:null,x.count?x.count+' tracks':null,x.duration?dur(x.duration):null].filter(Boolean).join(' · ');
function jfrow(x){
  const add=(o,play)=>mcmd(Object.assign({op:'add'},o,play?{play:true,next:true}:{}));
  const o=x.type==='MusicAlbum'?{jf_album:x.id}:x.type==='Playlist'?{jf_playlist:x.id}:x.type==='Audio'?{jf:x.id}:null;
  const r=row(x.name||'',jfsub(x),x.image,o?[['Play',()=>add(o,true)],['+',()=>add(o,false)]]:[]);
  r.onclick=x.type==='MusicArtist'?()=>jfopen(x.name,'/jf/albums?artist='+x.id):x.type==='MusicAlbum'?()=>jfopen(x.name,'/jf/tracks?album='+x.id)
    :x.type==='Playlist'?()=>jfopen(x.name,'/jf/tracks?playlist='+x.id):()=>add(o,false);
  return r}
const jfstack=[];
async function jfopen(title,url,back){
  if(!back)jfstack.push([title,url]);$('jfnav').hidden=false;$('jftitle').textContent=title;$('jfhome').hidden=true;
  const long=/^\/jf\/(artists|albums)(\?refresh=1)?$/.test(url);$('jfrefresh').hidden=!long;$('jfrefresh').dataset.u=url.split('?')[0];
  const box=$('jfres');box.textContent='Loading…';jffetched=0;const items=await jfget(url);box.textContent='';
  $('jfage').hidden=!(long&&jffetched);if(jffetched)$('jfage').textContent=items.length+' · updated '+jfago(jffetched);
  if(!items)return;if(!items.length){box.textContent='Nothing here';return}
  // long lists go in in slices so the first rows show at once
  let i=0;const step=()=>{items.slice(i,i+150).forEach(x=>box.append(jfrow(x)));i+=150;if(i<items.length)requestAnimationFrame(step)};step()}
$('jfrefresh').onclick=()=>{const u=$('jfrefresh').dataset.u;say('Asking Jellyfin for a fresh list…',false,15000);jfopen($('jftitle').textContent,u+'?refresh=1',true).then(()=>say('List updated',false,1500))};
async function jfhome(){
  for(const [id,url] of [['jfrecent','/jf/recent'],['jffav','/jf/favorites']]){const box=$(id);box.textContent='Loading…';
    const items=await jfget(url);box.textContent='';if(!items)continue;if(!items.length)box.textContent='Nothing yet';
    items.slice(0,12).forEach(x=>box.append(jfrow(x)))}}
$('jfback').onclick=()=>{jfstack.pop();if(jfstack.length){const [t,u]=jfstack[jfstack.length-1];jfopen(t,u,true)}
  else{$('jfnav').hidden=true;$('jfres').textContent='';$('jfhome').hidden=false}};
all('#msjf [data-b]',b=>b.onclick=()=>{jfstack.length=0;jfopen(b.textContent,'/jf/'+b.dataset.b)});
const jfsearch=()=>{const q=$('jfq').value.trim();if(!q)return;$('jfq').blur();jfstack.length=0;jfopen('“'+q+'”','/jf/search?q='+encodeURIComponent(q))};
$('jfgo').onclick=jfsearch;$('jfq').onkeydown=e=>{if(e.key==='Enter')jfsearch()};
}
"""


def thumb_url(name):
    """A tile picture from thumbs/ (deploy.sh copies assets/thumbs there), versioned so the phone's cache stays right."""
    try:
        v = int(os.path.getmtime(os.path.join(HERE, "thumbs", name + ".jpg")))
    except OSError:
        v = 0
    return f"/thumb/{name}.jpg?v={v}"


def preset_thumbs():
    """A picture per preset (thumbs/<vis>_<n>.jpg), else the visualizer's own chip picture."""
    chip = {x["vis"]: x.get("thumb", x["vis"]) for x in screen_tiles()["visualizers"]}
    return {v: [thumb_url(f"{v}_{i}") if os.path.exists(os.path.join(HERE, "thumbs", f"{v}_{i}.jpg")) else thumb_url(chip.get(v, v))
                for i in range(len(ps))] for v, ps in MUSIC_VIS.items()}


def screen_section():
    """Everything our TV app draws, in one card: ambient tiles, brightness, rotation, then the music player.
    The tiles come from config.json "screen" (seeded from screen.default.json); scene ids from scenes/manifest.json."""
    t = screen_tiles()
    img = lambda k: f'<img src="{thumb_url(k)}" alt="" loading=lazy>'
    amb = "".join(f'<button class=tile data-amb="{html.escape(x["scene"])}">{img(x.get("thumb", x["scene"]))}<span>{html.escape(x["name"])}</span></button>'
                  for x in t["ambient"])
    chips = "".join(f'<button class=vchip data-vis="{html.escape(x["vis"])}">{img(x.get("thumb", x["vis"]))}<span>{html.escape(x["name"])}</span></button>'
                    for x in t["visualizers"])
    rot = "".join(f"<option value={m}>{'never' if not m else f'{m} min'}</option>" for m in (0, 10, 20, 30, 60))
    return ('<section class=blk data-sec=screen><div class=bh role=button tabindex=0 aria-expanded=true>'
            '<span class=grip aria-label="Drag to move" title="Drag to move">⠿</span><span class=bt>Screen</span>'
            '<span class=bs></span><span class=chev></span></div>\n<div class=bb>\n'
            '<div class=card id=scr><div id=scrline>Screen</div>\n'
            f' <div class=tiles id=amb>{amb}</div>\n'
            ' <div class=line><span>Brightness</span><input type=range id=ambb min=10 max=100 step=5 value=100 aria-label="Screen brightness"></div>\n'
            f' <div class=line><span>Rotate scenes</span><select id=ambrot aria-label="Rotate scenes every">{rot}</select></div>\n'
            + MUSIC_HTML.replace("<!--VCHIPS-->", chips) + '</div></div></section>\n')


def render_page():
    """The remote, with the app grid from config.json filled in."""
    listed = apps()
    grid = "".join(f'<button class=app data-a="{html.escape(k)}" style="--dot:{app_color(k)}"><span class=open>open</span>{html.escape(label)}</button>'
                   for k, (label, _) in listed.items())
    volume = "".join(f'<div class=line><span>{html.escape(label)}</span><input type=number id="av_{html.escape(k)}" min=0 max=100></div>'
                     for k, (label, _) in listed.items())
    page = PAGE
    for mark, text in (("<!--APPS-GRID-->", grid), ("<!--APPS-VOLUME-->", volume), ("/*APP-KEYS*/[]", json.dumps(list(listed))),
                       ("<!--SEARCH-->", SEARCH_HTML), ("<!--QR-->", QR_SVG), ("<!--QUEUE-URL-->", QUEUE_URL), ("/*SEARCH-JS*/", SEARCH_JS + MUSIC_JS),
                       ("<!--SCREEN-->", screen_section())):
        page = page.replace(mark, text)
    page = page.replace("/*PAGE-V*/", VERSION["server"])
    return re.sub(r"<!--ic:([a-z-]+)-->", lambda m: ICONS[m[1]], page)


def render_queue_page():
    """For other phones: search and the queue, nothing else."""
    style = PAGE[PAGE.index("<style>"):PAGE.index("</style>") + 8]
    return ('<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">'
            '<title>TV queue</title>' + style + '<body style="padding-bottom:40px"><div class=sec>Add to the TV queue</div>'
            '<div class=card>' + SEARCH_HTML + '<div class=sub>Tap a result to play it now, long press or + Queue to add it.</div></div>'
            '<div id=toast></div><script>' + """
const $=id=>document.getElementById(id), toast=$('toast');let tt=null;
function say(msg,err,ms){toast.textContent=msg;toast.className='show'+(err?' err':'');clearTimeout(tt);if(!err)tt=setTimeout(()=>toast.className='',ms||1800)}
toast.onclick=()=>toast.className='';
const clearWork=()=>{if(!toast.classList.contains('err'))toast.className=''};
async function post(url,body){try{const j=await (await fetch(url,{method:'POST',body})).json();clearWork();say(j.msg,!j.ok,2500);return j.ok}catch(e){say('Server offline',true)}}
""" + SEARCH_JS + "</script></html>")


def play_movie(req):
    if not tv_is_on():
        movie_ctl.CUR["busy"] = True  # keeps the power-on guard from opening YouTube over the movie
        try:
            if not wake(app=None) and not tv_is_on():
                return False, "the TV did not turn on"
        finally:
            movie_ctl.CUR["busy"] = False
    return movie_ctl.play(req.get("id"), req.get("sub") or "auto", 0 if req.get("restart") else None)


def cast_link(link):
    """DLNA through the Mac first; YouTube links can still go to the YouTube app if that fails."""
    if not tv_is_on():
        movie_ctl.CUR["busy"] = True
        try:
            if not wake(app=None) and not tv_is_on():
                return False, "the TV did not turn on"
        finally:
            movie_ctl.CUR["busy"] = False
    found = re.search(r"https?://[^\s\"'<>]+", link)   # a share sheet may send a title with the link
    link = found[0] if found else link
    try:
        ok, msg = movie_ctl.cast(link)
    except Exception as e:
        ok, msg = False, str(e)
    if not ok and re.search(r"(youtube\.com|youtu\.be)/", link):
        why = msg
        ok, msg = cast_youtube(link)
        if ok:
            msg = f"opened in the YouTube app instead ({str(why)[:60]})"
    return ok, msg


def cast_later(link):
    """Answer at once and cast in the background (share sheet and queue: reading a link can take minutes)."""
    def run():
        ok, msg = cast_link(link)
        print(f"[{time.strftime('%H:%M:%S')}] cast: {ok} {msg}", flush=True)
    threading.Thread(target=run, daemon=True).start()
    return True, "sent to the TV"


def state_payload():
    power = seen_power()      # no TV call anywhere here: /state and SSE are served from the monitor
    base = {"power": power, "waking": WAKE["active"], "guard": GUARD["on"], "sleep_left": _left("sleep"), "ad_left": _left("ad")}
    base["np"] = dict(NP)
    base.update(cap_now=cap_now(), night=cap_now() < CONFIG["cap"], mac=time.time() - movie_ctl.HOST["seen"] <= 70,
                reach=time.strftime("%d/%m %H:%M", time.localtime(REACH["since"])), reach_gap=REACH["gap"],
                preset=LAST["preset"], preset_sound=PRESETS.get(LAST["preset"] or "", {}).get("sound"), page_v=VERSION["server"], sleep_set=LAST["sleep"] if time.time() < LAST["sleep_until"] else 0, ad_set=LAST["ad"])
    if power != "on":  # skip UPnP while the TV is off/standby
        return {"ok": False, "msg": "tv not on", **base}
    ok, st = seen_state()
    return {"ok": ok, **base, "app": NOW["app"], "app_key": NOW["app_key"], "running": NOW["running"], "running_keys": NOW["running_keys"],
            "ambient": TVAPP["scene"].split("?")[0] if ambient_running() else "", "ambient_bright": round(TVAPP["bright"] * 100),
            "sleep_tv": bool(NOW["app_key"]) and not movie_ctl.CUR["id"], **(st if ok else {"msg": st})}


def health():
    """Is this process answering at all? Must stay free of TV calls and locks, so that a slow TV can
    never make it slow: the probe uses it to tell a stuck request from an unreachable phone."""
    seen = TV_SEEN["at"]
    return {"ok": True, "pid": os.getpid(), "uptime": int(time.time() - STARTED),
            "threads": threading.active_count(),
            "tv_reply_age": None if seen is None else round(time.time() - seen, 1)}


class Events(threading.Condition):
    listeners = 0
    data = None


EVENTS = Events()


# ---------------- lock screen (round 11): what plays, for the phone's Media Session, and its buttons ----------------
NP = {"kind": "none", "title": "", "artist": "", "album": "", "art": "", "pos": 0, "dur": 0, "playing": False}
LS = {"seen": 0.0, "log": collections.deque(maxlen=400), "app_paused": False}
LS_FILE = os.path.join(HERE, "lockscreen.log")


def ls_log(**kv):
    """Lock-screen test log: page events and event-stream connects, kept in memory and in ~/tv/lockscreen.log."""
    kv = {"at": time.strftime("%H:%M:%S"), "t": round(time.time(), 1), **kv}
    LS["log"].append(kv)
    try:
        with open(LS_FILE, "a") as f:
            f.write(json.dumps(kv) + "\n")
    except OSError:
        pass


def np_read():
    """What the TV plays right now: our music, a movie from the Mac, Jellyfin (asked only while a lock screen
    listens), else the app in front."""
    item, tvm = music_now(), MUSIC["tv"]
    if item and TVAPP["scene"].split("?")[0] == "music" and TVAPP["clients"] and tvm.get("state") in ("playing", "paused", "buffering"):
        art = item.get("image") or (f"https://i.ytimg.com/vi/{item['ref']}/hqdefault.jpg" if item["kind"] == "yt" else "")
        return {"kind": "music", "title": item.get("title") or "", "artist": item.get("artist") or "", "album": item.get("album") or "",
                "art": art, "pos": tvm.get("t") or 0, "dur": tvm.get("dur") or item.get("duration") or 0, "playing": tvm.get("state") != "paused"}
    if movie_ctl.CUR["id"]:
        st = movie_ctl.status()
        if st.get("playing"):
            name = st.get("name") or "Movie"
            return {"kind": "movie", "title": name if st.get("cast") else re.sub(r"[._]+", " ", name).strip(), "artist": "Movie from the Mac",
                    "album": "", "art": "", "pos": st.get("pos") or 0, "dur": st.get("dur") or 0, "playing": st.get("state") != "PAUSED_PLAYBACK"}
    # Jellyfin opened by hand (or by the physical remote) shows up as "no known app", so ask it then too
    if (LAUNCHED["key"] == "jellyfin" or NOW["app_key"] in (None, "jellyfin")) and jellyfin.configured() and time.time() - LS["seen"] < 600:
        try:
            info = jellyfin.lockscreen_info()
            if info:
                return info
        except Exception:
            pass
    on = seen_power() == "on"
    # the TV never says whether an app is paused: say so on the card, the buttons alternate KEY_PAUSE / KEY_PLAY
    return {"kind": "app" if on else "none", "title": (NOW["app"] or "Home screen") if on else "TV off",
            "artist": "Samsung TV · pause not reported" if on and NOW["app_key"] else "Samsung TV",
            "album": "", "art": "", "pos": 0, "dur": 0, "playing": on and bool(NOW["app_key"]) and not LS["app_paused"]}


def np_loop():
    while True:
        try:
            if EVENTS.listeners or time.time() - LS["seen"] < 600:
                NP.clear(); NP.update(np_read())
        except Exception:
            pass
        time.sleep(2 if NP.get("kind") in ("music", "movie") else 4)


def movie_stop_to_clock():
    """Stop the Mac movie (its place is saved) and bring our TV app to the front on its clock (no scene)."""
    ok, msg = movie_ctl.control("stop")
    if not ok:
        return ok, msg

    def clock():
        try:
            time.sleep(1.5)                 # let the TV's player close first
            TVAPP.update(scene="", scene_since=None, prev_app=None)
            if TVAPP["clients"]:
                tvapp_send({"scene": None})
            tv.app(BASE_APP)
        except Exception as e:
            note(f"clock after stop: {type(e).__name__}: {e}")
    threading.Thread(target=clock, daemon=True).start()
    return True, "stopped; showing the clock"


# ---------- Jellyfin films in the TV's own player, with a subtitle file added from the page ----------
JF_SUB_DIR = os.path.expanduser("~/tv/jfsubs")
JF_MIME = {"mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "mkv": "video/x-matroska"}
JF_PLAY = {"item": None, "src": None, "ext": None, "reported": 0.0, "pos": 0}
PHONE_BASE = QUEUE_URL.rsplit("/", 1)[0]


def jf_srt_path(item_id):
    return os.path.join(JF_SUB_DIR, item_id + ".srt")


def jf_srt_meta(item_id):
    try:
        with open(os.path.join(JF_SUB_DIR, item_id + ".json")) as f:
            return json.load(f)
    except Exception:
        return None


def srt_from_upload(raw):
    """Text of an uploaded .srt or .vtt as SRT, or None if it has no cues. Old files are often Latin-1."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.lstrip().startswith("WEBVTT"):          # VTT -> SRT: number the cues, commas in the times
        out, n = [], 0
        for block in re.split(r"\n\s*\n", text):
            lines = [l for l in block.strip().split("\n") if l.strip()]
            i = next((k for k, l in enumerate(lines) if "-->" in l), None)
            if i is None:
                continue
            m = re.match(r"\s*((?:\d+:)?\d\d:\d\d[.,]\d{3})\s*-->\s*((?:\d+:)?\d\d:\d\d[.,]\d{3})", lines[i])
            if not m:
                continue
            fix = lambda t: (t if t.count(":") == 2 else "00:" + t).replace(".", ",")
            n += 1
            out.append(f"{n}\n{fix(m[1])} --> {fix(m[2])}\n" + "\n".join(lines[i + 1:]))
        text = "\n\n".join(out) + "\n"
    cues = len(re.findall(r"\d\d:\d\d:\d\d,\d{3}\s*-->", text))
    return (text, cues) if cues else (None, 0)


def jf_srt_save(item_id, raw, name):
    text, cues = srt_from_upload(raw)
    if not text:
        return False, "that file has no subtitle lines (it must be .srt or .vtt)"
    os.makedirs(JF_SUB_DIR, exist_ok=True)
    with open(jf_srt_path(item_id), "w", encoding="utf-8-sig") as f:
        f.write(text)
    with open(os.path.join(JF_SUB_DIR, item_id + ".json"), "w") as f:
        json.dump({"name": name[:80], "cues": cues, "at": int(time.time())}, f)
    return True, f"subtitle file added ({cues} lines)"


def jf_film_check(src):
    """(extension, None) if the TV's own player can take the file as it is, else (ext, reason)."""
    ext = (src.get("Path") or "").rsplit(".", 1)[-1].lower()
    if ext not in JF_MIME:
        return ext, f"its .{ext or '?'} file type"
    streams = src.get("MediaStreams") or []
    v = next((x for x in streams if x.get("Type") == "Video"), None)
    auds = [x for x in streams if x.get("Type") == "Audio"]
    a = next((x for x in auds if x.get("IsDefault")), auds[0] if auds else None)
    if v and v.get("Codec") == "h264" and (v.get("BitDepth") or 8) > 8:
        return ext, "10-bit H.264 video"
    if v and v.get("Codec") not in ("h264", "hevc", "av1", "vp9", "mpeg4"):
        return ext, f"{v.get('Codec')} video"
    if a and (a.get("Codec") in ("dts", "truehd") or a.get("Codec") == "flac" and ext != "mkv"):
        return ext, f"{a.get('Codec').upper()} sound"
    return ext, None


def jf_tvplay(item_id):
    """Move a Jellyfin film into the TV's own player (the phone passes the video through) with the added subtitle file."""
    if not tv_is_on():
        return False, "the TV is off"
    sess = jellyfin.tv_session()
    np = jellyfin.now_playing(sess)
    it = jellyfin.api(f"/Users/{jellyfin.uid()}/Items/{item_id}", timeout=15)
    srcs = it.get("MediaSources") or []
    if not srcs:
        return False, "Jellyfin has no file for that"
    src = srcs[0]
    ext, why = jf_film_check(src)
    if why:
        return False, f"the TV's player can't take this film ({why})"
    if np and np["item"] == item_id:
        start = np["pos"]
        jellyfin.remote(sess["Id"], "Stop")      # Jellyfin keeps its place; the TV leaves its player
        time.sleep(2)
    else:
        start = ((it.get("UserData") or {}).get("PlaybackPositionTicks") or 0) / jellyfin.TICKS
    srt = f"{PHONE_BASE}/jf/srt/{item_id}.srt" if os.path.exists(jf_srt_path(item_id)) else None
    JF_PLAY.update(item=item_id, src=src.get("Id") or item_id, ext=ext, reported=0.0, pos=start)
    ok, msg = movie_ctl.play_url("jf-" + item_id, it.get("Name") or "Jellyfin", f"{PHONE_BASE}/jf/v/{item_id}.{ext}",
                                 JF_MIME[ext], srt, start)
    if ok:
        jellyfin.report("start", item_id, start)
    else:
        JF_PLAY["item"] = None
    return ok, msg


def jf_tvplay_loop():
    """Keep Jellyfin's resume point right while one of its films plays in the TV's player."""
    while True:
        time.sleep(10)
        item = JF_PLAY["item"]
        if not item:
            continue
        try:
            if movie_ctl.CUR.get("id") == "jf-" + item:
                JF_PLAY["pos"] = movie_ctl.CUR.get("at") or JF_PLAY["pos"]
                if time.time() - JF_PLAY["reported"] > 30:
                    jellyfin.report("progress", item, JF_PLAY["pos"])
                    JF_PLAY["reported"] = time.time()
            else:
                jellyfin.report("stop", item, JF_PLAY["pos"])
                JF_PLAY["item"] = None
        except Exception as e:
            note(f"jellyfin progress: {type(e).__name__}")


def jf_subs():
    """GET /jf/subs: the subtitle tracks of the film the TV's Jellyfin plays."""
    if not jellyfin.configured():
        return {"ok": False, "msg": "Jellyfin is not set up"}
    try:
        info = jellyfin.subtitles()
    except Exception as e:
        return {"ok": False, "msg": f"Jellyfin: {type(e).__name__}: {e}"[:160]}
    if not info:
        return {"ok": False, "msg": "nothing is playing in Jellyfin"}
    return {"ok": True, **{k: info[k] for k in ("item", "title", "tracks", "current")}, "file": jf_srt_meta(info["item"])}


def jf_subs_set(index):
    """POST /jf/subs/<index>: switch subtitles on the TV's Jellyfin (-1 = off), then read back what the TV reports."""
    try:
        info = jellyfin.subtitles()
        if not info:
            return False, "nothing is playing in Jellyfin"
        if index != -1 and index not in [t["index"] for t in info["tracks"]]:
            return False, "that film has no such subtitle track"
        jellyfin.set_subtitle(info["session"], index)
        for _ in range(6):
            time.sleep(0.5)
            now = jellyfin.subtitles()
            if now and now["current"] == index:
                return True, "subtitles off" if index == -1 else "subtitles on"
        return True, "sent, unverified"
    except Exception as e:
        return False, f"Jellyfin: {type(e).__name__}: {e}"[:160]


def np_action(action):
    """The lock-screen buttons and the Shortcuts: play/pause, next, previous, +-15 s, stop, on whatever plays."""
    np = np_read()
    kind = np["kind"]
    if kind == "music":
        op = {"playpause": "toggle", "play": "play", "pause": "pause", "next": "next", "prev": "prev", "stop": "leave"}.get(action)
        if action in ("fwd", "back"):
            return music_cmd({"op": "seek", "t": max(0, (np["pos"] or 0) + (15 if action == "fwd" else -15))})
        return music_cmd({"op": op}) if op else (False, "not for music")
    if kind == "movie":
        if action in ("playpause", "play", "pause"):
            act = action if action != "playpause" else ("pause" if np["playing"] else "resume")
            return movie_ctl.control("resume" if act == "play" else act)
        if action in ("fwd", "back"):
            return movie_ctl.control("skip", "15" if action == "fwd" else "-15")
        if action == "stop":
            return movie_stop_to_clock()
        return False, "a movie has no next or previous"
    if kind == "jellyfin":
        cmd = {"playpause": "PlayPause", "play": "Unpause", "pause": "Pause", "next": "NextTrack", "prev": "PreviousTrack", "stop": "Stop"}.get(action)
        try:
            if action in ("fwd", "back"):
                jellyfin.remote(np["session"], "Seek", (np["pos"] or 0) + (15 if action == "fwd" else -15))
            elif cmd:
                jellyfin.remote(np["session"], cmd)
            else:
                return False, "unknown action"
            return True, f"Jellyfin {action}, sent"
        except Exception as e:
            return False, f"Jellyfin: {type(e).__name__}"
    if kind == "app":        # an app's own player: media keys; play/pause alternates (the TV never says which it is)
        if action in ("playpause", "play", "pause"):
            pause = action == "pause" or (action == "playpause" and not LS["app_paused"])
            ok, msg = tv.key("KEY_PAUSE" if pause else "KEY_PLAY")
            if ok:
                LS["app_paused"] = pause
            return ok, ("paused" if pause else "play") + ", sent, unverified"
        key = {"fwd": "KEY_FF", "back": "KEY_REWIND", "stop": "KEY_STOP"}.get(action)
        if key:
            return tv.key(key)
        return False, "no next or previous for an app"
    return False, "the TV is off"


def publisher():
    """Reads the state once for everyone, and only while a page is listening."""
    while True:
        with EVENTS:
            while not EVENTS.listeners:
                EVENTS.data = None
                EVENTS.wait()
        try:
            data = json.dumps(state_payload())
            with EVENTS:
                EVENTS.data = data
                EVENTS.notify_all()
        except Exception:
            pass
        time.sleep(1)


def own_address(host):
    """Accept only a literal private/loopback address, localhost or *.local as Host: a web page that
    rebinds its own domain to the phone's address still sends its domain name here."""
    name = host.rsplit(":", 1)[0].strip("[]").lower()
    if name == "localhost" or name.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def remember(parts):
    """After a request succeeded, note which preset or timer the page should show as selected."""
    if parts[0] == "preset":
        LAST["preset"] = None if parts[1] == "goodnight" else parts[1]
    elif parts[0] in ("picture", "sound") or parts == ["power", "off"]:
        LAST["preset"] = None
    if parts[0] == "sleep":
        LAST["sleep"] = int(parts[1])
        LAST["sleep_until"] = time.time() + int(parts[1]) * 60
    elif parts[0] == "adbreak":
        LAST["ad"] = int(parts[1])


# ---------- Our own TV app (Phase 6 probe): it connects to ws://<phone>:8765/tvapp and says hello ----------
TVAPP = {"clients": 0, "last": None, "log": collections.deque(maxlen=50), "socks": [], "stats": collections.deque(maxlen=500),
         "scene": "", "scene_since": None, "bright": 1.0, "prev_app": None, "errors": collections.deque(maxlen=20),
         "bench": collections.deque(maxlen=200)}
TVAPP_LOCK = threading.Lock()
AMBIENT_SCENES = ("fluid", "field", "ink", "plasma", "lava", "trails", "stars", "bench", "music")


# ---------- Music (round 6): YouTube, phone or Mac audio cut into 10 s FLAC segments for the TV app ----------
# The TV app cannot analyse an <audio> element (round 5), so it decodes segments itself and plays them back to back.
# WAV (16-bit PCM), not AAC: each AAC segment decodes with its own encoder delay, which leaves a gap or click at every
# join; PCM joins are sample-exact. Not FLAC either: this TV took 11.5 s to decode one 10 s FLAC segment and failed on
# the rest ("Unable to decode audio data"). PCM is 1.7 MB per segment, nothing on the LAN. ffmpeg's segment muxer writes a list of finished
# segments as it goes; the TV may fetch any listed one while the rest are still being cut.
MUSIC_DIR = os.path.expanduser("~/tv/music")
SEG_DIR = os.path.join(MUSIC_DIR, "segw")
PHONE_MUSIC = [MUSIC_DIR, os.path.expanduser("~/storage/shared/Music")]     # the second exists once termux-setup-storage is allowed
AUDIO_EXT = (".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".webm")
YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)|youtu\.be/|music\.youtube\.com/watch\?v=)([A-Za-z0-9_-]{11})")
MUSIC = {"queue": [], "index": -1, "jobs": {}, "tv": {}, "tv_at": 0, "vis": "milk", "preset": 0, "rotate": 0, "overlay": True,
         "volume": 80, "beat": True, "asked": None, "rate": 44100, "decoder": "js", "latency": collections.deque(maxlen=20), "items": {}}
MUSIC_LOCK = threading.Lock()


def phone_songs():
    found = {}
    for root in PHONE_MUSIC:
        if not os.path.isdir(root):
            continue
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and os.path.join(base, d) != SEG_DIR and base[len(root):].count(os.sep) < 2]
            for f in files:
                if f.lower().endswith(AUDIO_EXT) and not f.startswith("."):
                    p = os.path.join(base, f)
                    found["ph-" + hashlib.sha1(p.encode()).hexdigest()[:12]] = p
    return found


def music_item(body):
    """A queue entry from what the page sent: {url} (YouTube), {phone: key} or {mac: id}, with optional title/duration."""
    if body.get("url"):
        m = YT_ID.search(str(body["url"]))
        if not m:
            return None, "not a YouTube link"
        return {"key": "yt-" + m[1], "kind": "yt", "ref": m[1], "title": str(body.get("title") or "")[:200] or "YouTube " + m[1],
                "duration": body.get("duration"), "thumb": m[1]}, "ok"
    if body.get("phone"):
        p = phone_songs().get(str(body["phone"]))
        if not p:
            return None, "no such file on the phone"
        return {"key": body["phone"], "kind": "phone", "ref": p, "title": os.path.splitext(os.path.basename(p))[0][:200]}, "ok"
    if body.get("jf") and re.fullmatch(r"[0-9a-f]{32}", str(body["jf"])):
        t = body.get("track") if isinstance(body.get("track"), dict) else None
        t = t or jellyfin.info(body["jf"])
        return jf_queue_item(t), "ok"
    if body.get("mac") and re.fullmatch(r"[0-9a-f]{12}", str(body["mac"])):
        return {"key": "mac-" + body["mac"], "kind": "mac", "ref": body["mac"], "title": str(body.get("title") or "Mac file")[:200]}, "ok"
    return None, "nothing to play"


def jf_queue_item(t):
    """A Jellyfin track (jellyfin._item) as a queue entry. The key keeps 12 hex digits of the id (the segment routes'
    shape); ref keeps the whole id."""
    return {"key": "jf-" + t["id"][:12], "kind": "jf", "ref": t["id"], "title": (t.get("name") or "Jellyfin track")[:200], "thumb": t.get("image"),
            "duration": t.get("duration"), "artist": t.get("artist"), "album": t.get("album"), "image": t.get("image"), "codec": t.get("codec")}


def music_items(body):
    """One entry, or every track of a Jellyfin album or playlist ({jf_album: id} / {jf_playlist: id})."""
    for k, arg in (("jf_album", "album"), ("jf_playlist", "playlist")):
        if body.get(k):
            if not re.fullmatch(r"[0-9a-f]{32}", str(body[k])):
                return [], "not a Jellyfin id"
            tr = jellyfin.tracks(**{arg: body[k]})
            return [jf_queue_item(t) for t in tr], (f"{len(tr)} tracks" if tr else "no tracks there")
    item, msg = music_item(body)
    return ([item] if item else []), msg


def seg_list(key):
    """Finished segments from ffmpeg's list: [(file, start, end)]."""
    rows = []
    try:
        with open(os.path.join(SEG_DIR, key, "list.csv")) as f:
            for line in f:
                parts = line.strip().split(",")
                if len(parts) >= 3:
                    rows.append((parts[0], float(parts[1]), float(parts[2])))
    except (OSError, ValueError):
        pass
    return rows


def music_info(key):
    job = MUSIC["jobs"].get(key, {})
    rows = seg_list(key)
    done = os.path.exists(os.path.join(SEG_DIR, key, "done"))
    return {"ok": True, "key": key, "count": len(rows), "starts": [r[1] for r in rows], "done": done, "state": job.get("state", "done" if done else "none"),
            "duration": job.get("duration") or (rows[-1][2] if done and rows else None), "msg": job.get("msg"), "title": job.get("title")}


def music_source(item, job):
    """(input for ffmpeg, extra ffmpeg args): a direct URL from the Mac (fast) or from yt-dlp here (slow), or a file."""
    if item["kind"] == "phone":
        return item["ref"], []
    if item["kind"] == "jf":
        job.update(via="jellyfin", title=item.get("title"), duration=item.get("duration"))
        return jellyfin.audio_url(item["ref"]), ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
    if item["kind"] == "mac":
        if not movie_ctl.HOST["base"]:
            raise RuntimeError("the Mac is not sharing")
        return movie_ctl.HOST["base"] + "/a/" + item["ref"], []
    try:
        r = movie_ctl.mac("/api/audiourl?id=" + item["ref"], timeout=40)
        if r.get("ok"):
            job.update(via="mac", title=r.get("title"), duration=r.get("duration"))
            return r["url"], []
        job["mac_msg"] = r.get("msg")
    except Exception as e:           # Mac asleep or not sharing: the phone does it itself
        job["mac_msg"] = str(e)[:120]
    import yt_dlp           # imported here: 2 s and 40 MB that only Music needs
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "format": "bestaudio[ext=m4a]/bestaudio", "js_runtimes": {"node": {}}}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info("https://www.youtube.com/watch?v=" + item["ref"], download=False)
    job.update(via="phone", title=info.get("title"), duration=info.get("duration"))
    hdr = "".join(f"{k}: {v}\r\n" for k, v in (info.get("http_headers") or {}).items())
    return info["url"], ["-headers", hdr] if hdr else []


def music_prepare(item):
    """Start cutting an item into segments (once). Returns the job."""
    key = item["key"]
    with MUSIC_LOCK:
        job = MUSIC["jobs"].get(key)
        if job and (job["state"] in ("starting", "cutting") or (job["state"] == "done" and music_rate_of(key) == MUSIC["rate"])):
            return job
        if os.path.exists(os.path.join(SEG_DIR, key, "done")) and music_rate_of(key) == MUSIC["rate"]:
            job = MUSIC["jobs"][key] = dict(MUSIC["jobs"].get(key) or {}, state="done", t0=time.time(), cached=True)
            return job
        job = MUSIC["jobs"][key] = {"state": "starting", "t0": time.time(), "title": item.get("title"), "duration": item.get("duration")}

    def run():
        d = os.path.join(SEG_DIR, key)
        try:
            try:
                music_prune()
            except Exception as e:
                note("music", prune_failed=f"{type(e).__name__}: {e}"[:120])
            if os.path.isdir(d):
                for f in os.listdir(d):
                    os.remove(os.path.join(d, f))
            os.makedirs(d, exist_ok=True)
            src, extra = music_source(item, job)
            rate = MUSIC["rate"]          # the TV's own rate: decodeAudioData then has nothing to resample
            job.update(state="cutting", source_s=round(time.time() - job["t0"], 2))
            p = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", *extra, "-i", src, "-vn", "-ac", "2", "-ar", str(rate),
                                  "-c:a", "pcm_s16le", "-f", "segment", "-segment_format", "wav", "-segment_time", "10", "-segment_list", os.path.join(d, "list.csv"),
                                  "-segment_list_type", "csv", os.path.join(d, "s%04d.wav")], stderr=subprocess.PIPE, text=True)
            while p.poll() is None:
                if "first_s" not in job and seg_list(key):
                    job["first_s"] = round(time.time() - job["t0"], 2)
                time.sleep(0.1)
            err = p.stderr.read().strip()
            if p.returncode or not seg_list(key):
                raise RuntimeError("ffmpeg: " + (err.splitlines() or ["no output"])[-1][:160])
            open(os.path.join(d, "done"), "w").close()
            job.setdefault("first_s", round(time.time() - job["t0"], 2))
            rows = seg_list(key)
            job.update(state="done", all_s=round(time.time() - job["t0"], 2), duration=job.get("duration") or rows[-1][2])
            with open(os.path.join(d, "meta.json"), "w") as f:
                json.dump({"title": job.get("title"), "duration": job.get("duration"), "rate": rate}, f)
        except Exception as e:
            job.update(state="error", msg=f"{type(e).__name__}: {e}"[:200])
        note("music", key=key, **{k: v for k, v in job.items() if k in ("state", "via", "source_s", "first_s", "all_s", "msg")})
    threading.Thread(target=run, daemon=True).start()
    return job


def music_rate_of(key):
    try:
        with open(os.path.join(SEG_DIR, key, "meta.json")) as f:
            return json.load(f).get("rate")
    except (OSError, ValueError):
        return None


def music_prune():
    """Keep the segment cache small: folders not used for 3 days go, then the oldest beyond 1.5 GB. A folder ffmpeg is
    still writing is left alone (round 10: deleting one under a running job failed the next track), and a folder that
    cannot be removed is skipped, never the reason a track fails."""
    if not os.path.isdir(SEG_DIR):
        return
    busy = {k for k, j in MUSIC["jobs"].items() if j.get("state") in ("starting", "cutting")}
    dirs = []
    for k in os.listdir(SEG_DIR):
        d = os.path.join(SEG_DIR, k)
        try:
            size = sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d))
            dirs.append((os.path.getmtime(d), size, d, k))
        except OSError:
            continue
    dirs.sort()
    total = sum(x[1] for x in dirs)
    playing = {q["key"] for q in MUSIC["queue"]}
    for mtime, size, d, k in dirs:
        if k in playing or k in busy:
            continue
        if time.time() - mtime > 3 * 86400 or total > 1.5e9:
            try:
                shutil.rmtree(d)
            except OSError:
                continue
            total -= size
            MUSIC["jobs"].pop(k, None)


SILENCE = os.path.join(HERE, "silence.m4a")


def make_silence():
    if not os.path.exists(SILENCE):
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                        "-t", "10", "-c:a", "aac", "-b:a", "32k", "-y", SILENCE], timeout=60)


def music_now():
    q, i = MUSIC["queue"], MUSIC["index"]
    return q[i] if 0 <= i < len(q) else None


def music_start(index, at=0.0):
    """Play queue entry `index` on the TV: our app comes forward with the music scene, then the track loads."""
    with MUSIC_LOCK:
        if not 0 <= index < len(MUSIC["queue"]):
            return False, "nothing at that place in the queue"
        MUSIC["index"] = index
        item = MUSIC["queue"][index]
    job = music_prepare(item)
    if TVAPP["scene"].split("?")[0] != "music" or not TVAPP["clients"]:
        ok, msg = ambient("music", "vis=" + MUSIC["vis"] + "&preset=" + str(MUSIC["preset"]))
        if not ok:
            return False, msg
    MUSIC["asked"] = {"key": item["key"], "t": time.time()}
    base = QUEUE_URL.rsplit("/queue", 1)[0]
    tvapp_send({"music": {"op": "opts", "volume": MUSIC["volume"], "rotate": MUSIC["rotate"], "overlay": MUSIC["overlay"], "beat": MUSIC["beat"], "decoder": MUSIC["decoder"],
                                     "skip": CONFIG.get("music_rotation_off", [])}})
    art = (base + item["image"]) if item.get("image") else (f"https://i.ytimg.com/vi/{item['ref']}/hqdefault.jpg" if item["kind"] == "yt" else "")
    n = tvapp_send({"music": {"op": "load", "key": item["key"], "base": f"{base}/music/seg/{item['key']}/", "info": f"{base}/music/info/{item['key']}",
                              "title": job.get("title") or item.get("title"), "duration": job.get("duration") or item.get("duration"), "start": at,
                              "artist": item.get("artist") or "", "album": item.get("album") or "", "art": art}})
    # get the next one ready while this one plays
    if index + 1 < len(MUSIC["queue"]):
        threading.Timer(15, lambda: music_prepare(MUSIC["queue"][index + 1]) if index + 1 < len(MUSIC["queue"]) else None).start()
    return (True, f"playing {item['title'][:60]}") if n else (False, "the TV app is not connected")


def music_cmd(body):
    op = body.get("op")
    tv_on_music = TVAPP["scene"].split("?")[0] == "music" and TVAPP["clients"]
    if op == "add":
        try:
            items, msg = music_items(body)
        except Exception as e:          # Jellyfin unreachable or refused
            return False, f"Jellyfin: {type(e).__name__}: {e}"[:160]
        if not items:
            return False, msg
        with MUSIC_LOCK:
            if body.get("play") and body.get("next"):       # play now: right after the current one
                at = MUSIC["index"] + 1 if MUSIC["index"] >= 0 else len(MUSIC["queue"])
                MUSIC["queue"][at:at] = items
            else:
                at = len(MUSIC["queue"])
                MUSIC["queue"].extend(items)
        if body.get("play"):
            return music_start(at)
        music_prepare(items[0])
        return True, f"added {len(items)} to the music queue" if len(items) > 1 else "added to the music queue"
    if op == "jump":
        return music_start(int(body.get("n", 0)))
    if op in ("next", "prev"):
        i = MUSIC["index"] + (1 if op == "next" else -1)
        if op == "prev" and (MUSIC["tv"].get("t") or 0) > 5:
            i = MUSIC["index"]                       # like a CD player: back to the start first
        if not 0 <= i < len(MUSIC["queue"]):
            return False, "end of the queue"
        return music_start(i)
    if op == "remove":
        n = int(body.get("n", -1))
        with MUSIC_LOCK:
            if not 0 <= n < len(MUSIC["queue"]):
                return False, "not in the queue"
            MUSIC["queue"].pop(n)
            if n < MUSIC["index"]:
                MUSIC["index"] -= 1
            elif n == MUSIC["index"]:
                MUSIC["index"] = -1
        return True, "removed"
    if op == "clear":
        with MUSIC_LOCK:
            MUSIC["queue"], MUSIC["index"] = [], -1
        return True, "queue cleared"
    if op == "leave":
        tvapp_send({"music": {"op": "stop"}}) if tv_on_music else None
        return ambient("off")
    if op in ("play", "pause", "toggle", "seek"):
        if not tv_on_music:
            return music_start(MUSIC["index"], at=MUSIC["tv"].get("t") or 0) if MUSIC["index"] >= 0 and op != "pause" else (False, "music is not on the TV")
        if op == "toggle":
            op = "pause" if MUSIC["tv"].get("state") in ("playing", "buffering") else "play"
        msg = {"op": op}
        if op == "seek":
            msg["t"] = max(0.0, float(body.get("t", 0)))
        tvapp_send({"music": msg})
        IDLE["since"] = time.time()
        return True, op + ", unverified"
    if op == "vis":
        name, preset = str(body.get("name", "")), int(body.get("preset", 0))
        if name not in MUSIC_VIS:
            return False, "no such visualizer"
        MUSIC.update(vis=name, preset=preset)
        if tv_on_music:
            tvapp_send({"music": {"op": "vis", "name": name, "preset": preset}})
        return True, f"{name} {preset}"
    if op == "opts":
        for k, lim in (("volume", (0, 100)), ("rotate", (0, 60))):
            if k in body:
                MUSIC[k] = max(lim[0], min(lim[1], int(body[k])))
        for k in ("overlay", "beat"):
            if k in body:
                MUSIC[k] = bool(body[k])
        if body.get("decoder") in ("native", "js"):
            MUSIC["decoder"] = body["decoder"]
        if "include" in body:          # {"include": ["milk:3", true|false]}: one preset in or out of auto-rotate; kept in config.json
            key, on = str(body["include"][0]), bool(body["include"][1])
            v, _, i = key.partition(":")
            if v not in MUSIC_VIS or not i.isdigit() or int(i) >= len(MUSIC_VIS[v]):
                return False, "no such preset"
            off = [k for k in CONFIG.get("music_rotation_off", []) if k != key] + ([] if on else [key])
            CONFIG["music_rotation_off"] = off
            with open(CONFIG_FILE, "w") as f:
                json.dump(CONFIG, f)
        if tv_on_music:
            tvapp_send({"music": {"op": "opts", "volume": MUSIC["volume"], "rotate": MUSIC["rotate"], "overlay": MUSIC["overlay"], "beat": MUSIC["beat"], "decoder": MUSIC["decoder"],
                                     "skip": CONFIG.get("music_rotation_off", [])}})
        return True, "ok"
    return False, "unknown music command"


MUSIC_VIS = {"milk": ["Liquid", "Ember", "Tunnel", "Vortex", "Rain", "Kaleido", "Breath", "Radial"], "alchemy": ["Ring", "Line"],
             "dotplane": ["Clockwise", "CounterClockwise", "Static", "Dots", "Fuzz", "The Shakes"],
             "bars": ["Bars and Waves"], "battery": ["Battery"], "ambience": ["Ambience"]}

# What the TV app can draw comes from its scenes/manifest.json (deploy.sh copies it here); the lists above are the
# fallback if it is missing. Which of them get tiles is config.json "screen", first filled from screen.default.json.
try:
    with open(os.path.join(HERE, "scenes_manifest.json")) as f:
        MANIFEST = json.load(f)
    AMBIENT_SCENES = tuple(MANIFEST["ambient"]) + ("bench", "music")
    MUSIC_VIS = {k: list(v["presets"]) for k, v in MANIFEST["music"]["visualizers"].items()}
except (OSError, ValueError, KeyError):
    MANIFEST = None
if not CONFIG.get("screen"):
    try:
        with open(os.path.join(HERE, "screen.default.json")) as f:
            CONFIG["screen"] = json.load(f)
        with open(CONFIG_FILE, "w") as f:
            json.dump(CONFIG, f)
    except (OSError, ValueError):
        CONFIG["screen"] = {"ambient": [], "visualizers": []}


def merge_new_default_tiles():
    """A tile added to screen.default.json after config.json was first filled is appended once. Its id is remembered
    in "screen_defaults_seen", so a tile the owner removes later is not put back."""
    try:
        with open(os.path.join(HERE, "screen.default.json")) as f:
            dflt = json.load(f)
    except (OSError, ValueError):
        return
    sc = CONFIG.setdefault("screen", {"ambient": [], "visualizers": []})
    seen = CONFIG.get("screen_defaults_seen")
    if seen is None:                                     # first run with this rule: everything there now counts as seen
        seen = [x.get("scene") for x in sc.get("ambient", [])] + [x.get("vis") for x in sc.get("visualizers", [])]
    changed = False
    for kind, key in (("ambient", "scene"), ("visualizers", "vis")):
        for x in dflt.get(kind, []):
            if x.get(key) not in seen:
                sc.setdefault(kind, []).append(x); seen.append(x.get(key)); changed = True
    if changed or "screen_defaults_seen" not in CONFIG:
        CONFIG["screen_defaults_seen"] = seen
        with open(CONFIG_FILE, "w") as f:
            json.dump(CONFIG, f)


merge_new_default_tiles()


def screen_tiles():
    sc = CONFIG.get("screen") or {}
    return {"ambient": [x for x in sc.get("ambient", []) if x.get("scene") in AMBIENT_SCENES and x.get("name")],
            "visualizers": [x for x in sc.get("visualizers", []) if x.get("vis") in MUSIC_VIS and x.get("name")]}


def scene_name(scene):
    for x in screen_tiles()["ambient"]:
        if x["scene"] == scene:
            return x["name"]
    return ((MANIFEST or {}).get("ambient", {}).get(scene) or {}).get("name", scene)


def vis_name(vis):
    for x in screen_tiles()["visualizers"]:
        if x["vis"] == vis:
            return x["name"]
    return (((MANIFEST or {}).get("music") or {}).get("visualizers", {}).get(vis) or {}).get("name", vis)


def screen_state():
    """The one-line status and the active tile, from what the TV app reports over /tvapp."""
    front = ambient_running()
    scene = TVAPP["scene"].split("?")[0] if front else ""
    st = TVAPP["stats"][-1] if TVAPP["stats"] else {}
    clock = lambda x: f"{int(x or 0) // 60}:{int(x or 0) % 60:02d}"
    if scene == "music":
        tv = MUSIC["tv"]
        line = f"Screen: Music · {vis_name(MUSIC['vis'])}" + (f" · {clock(tv.get('t'))} / {clock(tv.get('dur'))}" if tv.get("dur") else "")
    elif scene:
        line = f"Screen: {scene_name(scene)}" + (f" · {round(st['fps'])} fps" if st.get("fps") else "")
    else:
        line = "Screen: not showing"
    return {"ok": True, "front": bool(front), "scene": scene, "line": line, "fps": st.get("fps"),
            "bright": round(TVAPP["bright"] * 100), "rotate": CONFIG.get("ambient_rotate_minutes", 0),
            "next_scene_in": round(CONFIG.get("ambient_rotate_minutes", 0) * 60 - (time.time() - TVAPP["rot_at"])) if TVAPP.get("rot_at") and CONFIG.get("ambient_rotate_minutes") else None}


def ambient_rotator():
    """"Change scene every N min": the next ambient tile after N minutes. Not a user action, so the idle-off
    clock (IDLE since, scene start) is put back after the switch and the TV still turns itself off as before."""
    while True:
        time.sleep(15)
        try:
            n = CONFIG.get("ambient_rotate_minutes", 0)
            ids = [x["scene"] for x in screen_tiles()["ambient"]]
            scene = TVAPP["scene"].split("?")[0]
            if not (n and scene in ids and len(ids) > 1 and ambient_running()):
                TVAPP["rot_at"] = time.time()
                continue
            TVAPP.setdefault("rot_at", time.time())          # rotation already on at the first look: count from now
            if time.time() - TVAPP["rot_at"] >= n * 60:
                since, started = IDLE["since"], TVAPP["scene_since"]
                ok, msg = ambient(ids[(ids.index(scene) + 1) % len(ids)])
                IDLE["since"], TVAPP["scene_since"], TVAPP["rot_at"] = since, started, time.time()
                note("ambient", rotate=msg)
        except Exception as e:
            note("ambient", rotate_error=str(e))


JF_REP = {"key": None, "id": None, "pos": 0.0, "paused": False, "last": 0.0, "dur": 0}


def jf_track_report(rep):
    """Tell Jellyfin what the TV plays (start, progress every 10 s or on pause, stop), so play counts and resume
    points stay right on the server. Network calls go to a thread; the TV reports every second."""
    key, state = rep.get("key"), rep.get("state")
    item = next((q for q in MUSIC["queue"] if q["key"] == key and q["kind"] == "jf"), None)
    calls = []
    if JF_REP["key"] and (JF_REP["key"] != key or state in ("idle", "ended")):
        end = JF_REP["dur"] if state == "ended" and JF_REP["key"] == key else JF_REP["pos"]
        calls.append(("stop", JF_REP["id"], end, False))
        JF_REP.update(key=None, id=None)
    if item and state in ("playing", "paused"):
        pos, paused = float(rep.get("t") or 0), state == "paused"
        if JF_REP["key"] != key:
            calls.append(("start", item["ref"], pos, paused))
            JF_REP.update(key=key, id=item["ref"], last=time.time(), dur=item.get("duration") or rep.get("dur") or 0)
        elif time.time() - JF_REP["last"] >= 10 or paused != JF_REP["paused"]:
            calls.append(("progress", item["ref"], pos, paused))
            JF_REP["last"] = time.time()
        JF_REP.update(pos=pos, paused=paused)
    if calls:
        def send():
            for kind, item_id, pos, paused in calls:
                ok = jellyfin.report(kind, item_id, pos, paused)
                if kind != "progress":
                    note("jellyfin", report=kind, pos=round(pos, 1), ok=ok)
        threading.Thread(target=send, daemon=True).start()


def music_report(rep):
    """What the TV app's music page says every second (and at once on a change)."""
    prev = MUSIC["tv"].get("state")
    if rep.get("state") != "ready" and jellyfin.configured():
        jf_track_report(rep)
    if rep.get("state") == "ready":
        if isinstance(rep.get("sr"), (int, float)) and 8000 <= rep["sr"] <= 192000:
            MUSIC["rate"] = int(rep["sr"])
        return
    MUSIC["tv"], MUSIC["tv_at"] = rep, time.time()
    if rep.get("vis") in MUSIC_VIS:
        MUSIC["vis"] = rep["vis"]
        MUSIC["preset"] = max(0, MUSIC_VIS[rep["vis"]].index(rep["preset"])) if rep.get("preset") in MUSIC_VIS[rep["vis"]] else 0
    asked = MUSIC["asked"]
    if "first_sound_ms" in rep and asked and asked["key"] == rep.get("key"):
        job = MUSIC["jobs"].get(asked["key"], {})
        MUSIC["latency"].append({"key": asked["key"], "paste_to_sound_s": round(time.time() - asked["t"], 2), "tv_load_to_sound_ms": rep["first_sound_ms"],
                                 "via": job.get("via"), "source_s": job.get("source_s"), "first_seg_s": job.get("first_s"), "cached": bool(job.get("cached"))})
        note("music", latency=MUSIC["latency"][-1])
        MUSIC["asked"] = None
    if rep.get("state") == "ended" and prev != "ended" and rep.get("key") == (music_now() or {}).get("key"):
        if MUSIC["index"] + 1 < len(MUSIC["queue"]):
            threading.Thread(target=music_start, args=(MUSIC["index"] + 1,), daemon=True).start()


def music_playing():
    """Audio is running in our TV app (reported in the last 30 s): counts as something playing for idle-off."""
    return (TVAPP["clients"] and TVAPP["scene"].split("?")[0] == "music" and time.time() - MUSIC["tv_at"] < 30
            and MUSIC["tv"].get("state") in ("playing", "buffering") and MUSIC["tv"].get("ctx") == "running")


def music_state():
    now = music_now()
    return {"ok": True, "queue": [{"n": i, **{k: q.get(k) for k in ("key", "kind", "title", "duration", "thumb")},
                                   "job": MUSIC["jobs"].get(q["key"], {}).get("state")} for i, q in enumerate(MUSIC["queue"])],
            "index": MUSIC["index"], "now": now and dict(now, **{k: v for k, v in music_info(now["key"]).items() if k in ("count", "done", "state", "duration", "msg", "title") and v}),
            "tv": MUSIC["tv"] if time.time() - MUSIC["tv_at"] < 15 else {}, "on_tv": TVAPP["scene"].split("?")[0] == "music" and bool(TVAPP["clients"]),
            "vis": MUSIC["vis"], "preset": MUSIC["preset"], "visualizers": MUSIC_VIS, "rotate": MUSIC["rotate"], "overlay": MUSIC["overlay"],
            "rotation_off": CONFIG.get("music_rotation_off", []), "thumbs": preset_thumbs(), "volume": MUSIC["volume"], "beat": MUSIC["beat"], "latency": list(MUSIC["latency"])[-5:]}


def music_library():
    mac = []
    try:
        mac = movie_ctl.mac("/api/music", timeout=10).get("songs", [])
    except Exception:
        pass
    phone = [{"key": k, "name": os.path.splitext(os.path.basename(p))[0][-90:]} for k, p in sorted(phone_songs().items(), key=lambda kv: kv[1])]
    return {"ok": True, "phone": phone[:300], "mac": mac[:300], "mac_on": bool(movie_ctl.HOST["base"]) and time.time() - movie_ctl.HOST["seen"] < 70}


def ambient_running():
    """A scene is showing: our app is connected, it says a scene is on, and it reported in the last 30 s."""
    last = TVAPP["stats"][-1]["t"] if TVAPP["stats"] else 0
    return bool(TVAPP["clients"] and TVAPP["scene"] and time.time() - last < 30)


def tvapp_send(obj):
    """Send one JSON command to every connected copy of our TV app. Returns how many got it."""
    frame, sent = ws_frame(1, json.dumps(obj).encode()), 0
    with TVAPP_LOCK:
        socks = list(TVAPP["socks"])
    for w, lock in socks:
        try:
            with lock:
                w.write(frame); w.flush()
            sent += 1
        except OSError:
            pass
    return sent


def tvapp_wait_hello(since, seconds=8):
    for _ in range(int(seconds * 2)):
        time.sleep(0.5)
        if TVAPP["last"] and TVAPP["last"]["t"] >= since - 0.5 and TVAPP["clients"]:
            return True
    return False


def ambient(scene, q="", bright=None):
    """Show an ambient scene in our TV app (launched over REST if it is not in front), or leave with scene "off":
    the scene stops and the app that was in front before comes back (an app switch). Only the TV app draws."""
    if not tv_is_on():
        return False, "TV is off"
    if bright is not None:
        TVAPP["bright"] = max(0.05, min(1.0, bright))
    if scene == "off":
        prev = TVAPP["prev_app"]
        tvapp_send({"scene": None})
        TVAPP.update(scene="", scene_since=None, prev_app=None)
        if prev and prev in apps():
            if not open_and_wait(apps()[prev][1]):
                return False, "the previous app did not open"
            jf_restore()
            return True, f"back to {apps()[prev][0]}"
        return True, "scene stopped (no previous app to go back to)"
    front = front_app()
    if not (TVAPP["clients"] and TVAPP["scene"]):          # not already showing a scene: our app has to come to the front
        if front:
            TVAPP["prev_app"] = front
        jf_snapshot(front)
        since = time.time()
        tv.app(BASE_APP)
        if not tvapp_wait_hello(since):
            return False, "the TV app did not start (Developer mode off or not installed?)"
    n = tvapp_send({"scene": scene, "q": q, "bright": TVAPP["bright"]})
    if not n:
        return False, "the TV app is not connected"
    TVAPP.update(scene=scene + (f"?{q}" if q else ""), scene_since=time.time())
    IDLE["since"] = time.time()
    return True, f"{scene} on the TV, unverified"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def tvapp_status():
    return {"ok": True, "connected": TVAPP["clients"], "last": TVAPP["last"], "log": list(TVAPP["log"])[-10:],
            "scene": TVAPP["scene"], "bright": TVAPP["bright"], "running": ambient_running(),
            "stats": list(TVAPP["stats"])[-int(TVAPP.get("_want", 12)):], "errors": list(TVAPP["errors"]),
            "bench": list(TVAPP["bench"]) if TVAPP.get("_bench") else len(TVAPP["bench"])}


def ws_read_frame(rfile):
    """One client frame: (opcode, payload bytes). Client frames are always masked."""
    head = rfile.read(2)
    if len(head) < 2:
        return None, b""
    opcode, n = head[0] & 15, head[1] & 127
    if n == 126:
        n = struct.unpack(">H", rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", rfile.read(8))[0]
    if n > 65536:
        return None, b""
    mask = rfile.read(4) if head[1] & 128 else b"\0\0\0\0"
    data = bytearray(rfile.read(n))
    for i in range(len(data)):
        data[i] ^= mask[i % 4]
    return opcode, bytes(data)


def ws_frame(opcode, payload=b""):
    n = len(payload)
    if n < 126:
        return bytes([0x80 | opcode, n]) + payload
    if n < 65536:
        return bytes([0x80 | opcode, 126]) + struct.pack(">H", n) + payload
    return bytes([0x80 | opcode, 127]) + struct.pack(">Q", n) + payload


JF_ROUTES = {"/jf/artists": lambda a: jellyfin.artists(), "/jf/albums": lambda a: jellyfin.albums(a.get("artist")),
             "/jf/playlists": lambda a: jellyfin.playlists(),
             "/jf/tracks": lambda a: jellyfin.tracks(album=a.get("album"), playlist=a.get("playlist")) if (a.get("album") or a.get("playlist")) else [],
             "/jf/search": lambda a: jellyfin.search(a["q"][:80]) if a.get("q", "").strip() else [],
             "/jf/recent": lambda a: jellyfin.recent(), "/jf/favorites": lambda a: jellyfin.favorites()}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"      # keep-alive; every response carries Content-Length
    timeout = 60                       # an idle kept-alive connection gives its thread back

    def refused(self):
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        if own_address(host) and origin in (None, f"http://{host}"):
            return False
        if self.path.split("?")[0].startswith(("/music/file/", "/music/seg/", "/music/info/", "/jf/image/", "/jf/ph/")) and own_address(host) and self.client_address[0] == TV_IP:
            return False        # the TV app's <audio> element fetching a track (Phase 6c)
        if self.path.split("?")[0] == "/tvapp" and own_address(host) and self.client_address[0] == TV_IP:
            return False        # our own TV app (it sends the origin of a local widget); only the TV itself, only this path
        self.close_connection = True
        self._json(403, {"ok": False, "msg": "refused: not this remote's own page"})
        return True

    def _json(self, code, obj, cors=False):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if cors:            # the TV app's pages fetch these from file:// (no origin), so Web Audio may read them
            self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def events(self):
        """Server-sent events: the state whenever it changes, a comment line as heartbeat otherwise."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        sent, quiet = None, time.time()
        ua = self.headers.get("User-Agent", "")
        iphone = "iPhone" in ua
        if iphone:
            ls_log(what="stream open", ip=self.client_address[0], app="standalone" if "Safari" not in ua else "safari")
        t_open = time.time()
        with EVENTS:
            EVENTS.listeners += 1
            EVENTS.notify_all()
        try:
            while True:
                if EVENTS.data != sent and EVENTS.data is not None:
                    sent = EVENTS.data
                    self.wfile.write(f"data: {sent}\n\n".encode())
                    quiet = time.time()
                elif time.time() - quiet > 15:
                    self.wfile.write(b": alive\n\n")
                    quiet = time.time()
                with EVENTS:
                    EVENTS.wait(1.5)
        except OSError:
            pass        # the page went away
        finally:
            if iphone:
                ls_log(what="stream closed", ip=self.client_address[0], lasted_s=round(time.time() - t_open))
            with EVENTS:
                EVENTS.listeners -= 1

    def do_GET(self):
        if self.refused():
            return
        path = self.path.split("?")[0]
        if path in ("/", "/queue"):
            body = (render_page() if path == "/" else render_queue_page()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")      # the page carries the server version; always the current one
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/apple-touch-icon.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(ICON)))
            self.end_headers()
            self.wfile.write(ICON)
        elif path == "/manifest.json":
            self._json(200, {"name": "ActualControl", "short_name": "ActualControl", "start_url": "/",
                             "display": "standalone", "background_color": "#0b0d12",
                             "theme_color": "#0b0d12"})
        elif path in ("/ytsearch", "/queue/list"):
            try:
                if path == "/queue/list":
                    self._json(200, {"ok": True, "queue": movie_ctl.QUEUE})
                else:
                    q = urllib.parse.parse_qs(self.path.partition("?")[2]).get("q", [""])[0]
                    self._json(200, movie_ctl.mac("/api/search?" + urllib.parse.urlencode({"q": q[:100]})))
            except Exception as e:
                self._json(200, {"ok": False, "msg": str(e)})
        elif path == "/holdlog":
            self._json(200, {"ok": True, "log": list(HOLDLOG)})
        elif path == "/health":
            self._json(200, health())
        elif path == "/version":
            self._json(200, VERSION)
        elif path == "/keylog":
            self._json(200, {"ok": True, "keys": list(KEYLOG)})
            KEYLOG.clear()
        elif path == "/idle":
            self._json(200, {"ok": True, "idle_for": int(time.time() - IDLE["since"]), "why": IDLE["why"],
                             "last_request": IDLE["request"],
                             "last_off": IDLE["last_off"]})
        elif path == "/gate":
            GATE["polled"] = time.time()
            self._json(200, {"ok": True, "armed": os.path.exists(GATE_FILE), "pending": GATE["pending"]})
        elif path in ("/movies", "/movie/status"):
            try:
                self._json(200, movie_ctl.listing() if path == "/movies" else movie_ctl.status())
            except Exception as e:
                self._json(200, {"ok": False, "msg": str(e)})
        elif path == "/config":
            self._json(200, {"ok": True, **CONFIG, "cap_now": cap_now()})
        elif path == "/tvapp/status":
            m = re.search(r"stats=(\d+)", self.path)
            TVAPP["_want"] = min(500, int(m.group(1))) if m else 12
            TVAPP["_bench"] = "bench=1" in self.path
            self._json(200, tvapp_status())
        elif path == "/tvapp":
            self.tvapp_socket()
        elif path.startswith("/music/file/"):
            self.music_file(path[len("/music/file/"):])
        elif path == "/music/state":
            self._json(200, music_state())
        elif path == "/screen/state":
            self._json(200, screen_state())
        elif path == "/jf/resume":
            self._json(200, {"ok": True, "snap": jellyfin.RESUME["snap"], "log": jellyfin.RESUME["log"]})
        elif re.fullmatch(r"/thumb/[a-z0-9_-]{1,40}\.jpg", path):
            self.thumb(path[len("/thumb/"):])
        elif path == "/music/library":
            self._json(200, music_library())
        elif path == "/silence.m4a":
            self.music_file("silence.m4a", SILENCE)
        elif path == "/np/log":
            self._json(200, {"ok": True, "log": list(LS["log"])})
        elif path == "/np":
            LS["seen"] = time.time()
            self._json(200, {"ok": True, "np": np_read()})
        elif re.fullmatch(r"/jf/v/[0-9a-f]{32}\.(mp4|m4v|mov|mkv)", path):
            self.jf_video(path[6:38], path.rsplit(".", 1)[1])
        elif re.fullmatch(r"/jf/srt/[0-9a-f]{32}\.srt", path):
            self.jf_srt(path[8:40])
        elif path == "/jf/subs":
            self._json(200, jf_subs())
        elif path.startswith("/jf/image/"):
            self.jf_image(path[len("/jf/image/"):])
        elif re.fullmatch(r"/jf/ph/\d{1,3}/[^/]{1,40}\.svg", path):
            _, _, _, hue, text = path.split("/")
            self.jf_send(jellyfin.placeholder_svg(int(hue) % 360, urllib.parse.unquote(text[:-4])[:3]), "image/svg+xml")
        elif path in JF_ROUTES:
            self.jf_list(path)
        elif re.fullmatch(r"/music/info/[a-z]{2,3}-[A-Za-z0-9_-]{11,12}", path):
            self._json(200, music_info(path.split("/")[3]), cors=True)
        elif re.fullmatch(r"/music/seg/[a-z]{2,3}-[A-Za-z0-9_-]{11,12}/\d{1,4}", path):
            _, _, _, key, n = path.split("/")
            rows = seg_list(key)
            if int(n) >= len(rows):
                return self._json(404, {"ok": False, "msg": "not cut yet"}, cors=True)
            self.music_file(os.path.join("segw", key, rows[int(n)][0]))
        elif path == "/state":
            self._json(200, state_payload())
        elif path == "/events":
            self.events()
        else:
            self._json(404, {"ok": False, "msg": "not found"})

    def jf_srt(self, item_id):
        try:
            with open(jf_srt_path(item_id), "rb") as f:
                body = f.read()
        except OSError:
            return self._json(404, {"ok": False, "msg": "no subtitle file"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-subrip; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def jf_video(self, item_id, ext):
        """Pass a Jellyfin film through to the TV's player as it asks for it (ranges included); nothing is stored.
        The Jellyfin login stays on the phone. The subtitle file rides along in Samsung's CaptionInfo.sec header."""
        src = JF_PLAY["src"] if JF_PLAY["item"] == item_id else item_id
        url = f"{jellyfin.CFG['url'].rstrip('/')}/Videos/{item_id}/stream.{ext}?static=true&MediaSourceId={src}"
        r = None
        for attempt in range(2):
            hdr = {"X-Emby-Authorization": jellyfin._auth(jellyfin.CFG.get("token"))}
            if self.headers.get("Range"):
                hdr["Range"] = self.headers["Range"]
            try:
                r = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=20)
                break
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    jellyfin.login()
                    continue
                self.close_connection = True
                return self._json(e.code, {"ok": False, "msg": f"Jellyfin answered {e.code}"})
            except Exception as e:
                self.close_connection = True
                return self._json(502, {"ok": False, "msg": f"Jellyfin: {type(e).__name__}"})
        with r:
            self.send_response(r.status)
            self.send_header("Content-Type", JF_MIME[ext])
            for h in ("Content-Length", "Content-Range", "Last-Modified"):
                if r.headers.get(h):
                    self.send_header(h, r.headers[h])
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("transferMode.dlna.org", "Streaming")
            self.send_header("contentFeatures.dlna.org", "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000")
            if os.path.exists(jf_srt_path(item_id)):
                self.send_header("CaptionInfo.sec", f"{PHONE_BASE}/jf/srt/{item_id}.srt")
            if not r.headers.get("Content-Length"):
                self.close_connection = True
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                while True:
                    chunk = r.read(262144)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (ConnectionError, TimeoutError, OSError):
                self.close_connection = True      # the TV jumped elsewhere and dropped this request

    def do_HEAD(self):
        if self.refused():
            return
        path = self.path.split("?")[0]
        if re.fullmatch(r"/jf/v/[0-9a-f]{32}\.(mp4|m4v|mov|mkv)", path):
            return self.jf_video(path[6:38], path.rsplit(".", 1)[1])
        if re.fullmatch(r"/jf/srt/[0-9a-f]{32}\.srt", path):
            return self.jf_srt(path[8:40])
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def jf_list(self, path):
        q = urllib.parse.parse_qs(self.path.partition("?")[2])
        arg = {k: v[0] for k, v in q.items() if v and k in ("artist", "album", "playlist", "q")}
        for k in ("artist", "album", "playlist"):
            if k in arg and not re.fullmatch(r"[0-9a-f]{32}", arg[k]):
                return self._json(400, {"ok": False, "msg": "not a Jellyfin id"})
        if not jellyfin.configured():
            return self._json(200, {"ok": False, "msg": "Jellyfin is not set up"})
        try:
            if path in ("/jf/artists", "/jf/albums") and not arg.get("artist"):      # the long lists: saved copy
                items, t = jellyfin.cached_list(path[4:], refresh="refresh=1" in self.path)
                return self._json(200, {"ok": True, "items": items, "fetched": int(t)})
            items = JF_ROUTES[path](arg)
        except Exception as e:
            return self._json(200, {"ok": False, "msg": f"Jellyfin: {type(e).__name__}: {e}"[:160]})
        self._json(200, {"ok": True, "items": items})

    def jf_image(self, item_id):
        data, ctype = (jellyfin.image(item_id) if re.fullmatch(r"[0-9a-f]{32}", item_id) and jellyfin.configured() else (None, None))
        if not data:
            return self._json(404, {"ok": False, "msg": "no picture"})
        self.jf_send(data, ctype)

    def jf_send(self, data, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=2592000")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def thumb(self, name):
        try:
            with open(os.path.join(HERE, "thumbs", name), "rb") as f:
                data = f.read()
        except OSError:
            return self._json(404, {"ok": False, "msg": "no such picture"})
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=2592000, immutable")    # the URL carries the file's version
        self.end_headers()
        self.wfile.write(data)

    def music_file(self, name, fpath=None):
        """A track for the TV app's <audio>: byte ranges (seeking), CORS so Web Audio may read it. fpath: a fixed file
        of our own (the lock screen's silent loop)."""
        if fpath is None:
            if not re.fullmatch(r"(segw/[a-z]{2,3}-[A-Za-z0-9_-]{11,12}/s\d{4}\.wav|[A-Za-z0-9_.-]{1,80})", name) or name.startswith("."):
                return self._json(404, {"ok": False, "msg": "not found"})
            fpath = os.path.join(MUSIC_DIR, name)
        if not os.path.isfile(fpath):
            return self._json(404, {"ok": False, "msg": "not found"})
        size = os.path.getsize(fpath)
        start, end = 0, size - 1
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2]), size - 1) if m[2] else size - 1
            else:
                start = max(0, size - int(m[2]))
            if start > end:
                self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.send_header("Content-Length", "0"); self.end_headers()
                return
        self.send_response(206 if m and (m[1] or m[2]) else 200)
        ctype = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".webm": "audio/webm", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac", ".wav": "audio/wav"}.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(end - start + 1))
        if m and (m[1] or m[2]):
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(fpath, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(65536, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except OSError:
            self.close_connection = True

    def tvapp_socket(self):
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            return self._json(400, {"ok": False, "msg": "websocket only"})
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        self.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        self.wfile.flush()
        self.close_connection = True
        self.connection.settimeout(120)
        TVAPP["clients"] += 1
        peer = self.client_address[0]
        me = (self.wfile, threading.Lock())
        with TVAPP_LOCK:
            TVAPP["socks"].append(me)
        try:
            while True:
                opcode, data = ws_read_frame(self.rfile)
                if opcode is None or opcode == 8:
                    break
                if opcode == 9:
                    with me[1]:
                        self.wfile.write(ws_frame(10, data[:100]))
                elif opcode == 1 and data.startswith(b"bench:"):
                    try:
                        b = json.loads(data[6:].decode())
                        b["t"] = round(time.time(), 1)
                        TVAPP["bench"].append(b)
                    except ValueError:
                        pass
                elif opcode == 1 and data.startswith(b"music:"):
                    try:
                        music_report(json.loads(data[6:].decode()))
                    except (ValueError, AttributeError):
                        pass
                elif opcode == 1 and data.startswith(b"stat:"):
                    try:
                        st = json.loads(data[5:].decode())
                        st["t"] = round(time.time(), 1)
                        TVAPP["stats"].append(st)
                    except ValueError:
                        pass
                elif opcode == 1:
                    text = data.decode("utf-8", "replace")[:300]
                    if text.startswith("err:"):
                        TVAPP["errors"].append({"t": round(time.time(), 1), "text": text})
                    if text.startswith("scene:"):
                        TVAPP["scene"] = text[6:]
                    TVAPP["last"] = {"t": round(time.time(), 1), "from": peer, "text": text}
                    forget_launched()       # our app is in front now
                    TVAPP["log"].append(TVAPP["last"])
                    note("tvapp", text=text)
        except (OSError, ValueError):
            pass
        finally:
            TVAPP["clients"] -= 1
            with TVAPP_LOCK:
                if me in TVAPP["socks"]:
                    TVAPP["socks"].remove(me)

    def do_POST(self):
        if self.refused():
            return
        path, _, query = self.path.partition("?")
        # read the body now, whatever the route: an unread one would corrupt the next request on this connection
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 <= size <= (3_000_000 if path.startswith("/jf/srt/") else 4000):
            self.close_connection = True
            return self._json(400, {"ok": False, "msg": "too large"})
        raw = self.rfile.read(size)
        parts = path.strip("/").split("/")
        # anything a person asked for restarts the idle countdown. Not a person: the build checker, the Mac
        # helper's regular hello, and the preset dry runs the page fetches just by loading
        if parts[0] not in ("gate", "media") and "dry=1" not in query and parts[:2] != ["np", "log"]:
            touch(f"POST {path} from {self.client_address[0]}")
        try:
            if parts == ["np", "log"]:           # the lock-screen test: page events while the phone is locked
                LS["seen"] = time.time()
                try:
                    ev = json.loads(raw.decode() or "{}")
                except ValueError:
                    ev = {}
                ls_log(**{k: str(v)[:80] for k, v in ev.items() if k in ("what", "vis", "since_hidden_s", "standalone", "n", "why")})
                ok, msg = True, "logged"
            elif len(parts) == 2 and parts[0] == "np" and parts[1] in ("playpause", "play", "pause", "next", "prev", "fwd", "back", "stop"):
                LS["seen"] = time.time()
                ok, msg = np_action(parts[1])
                ls_log(what="action " + parts[1], ok=ok, msg=str(msg)[:60], kind=NP.get("kind"))
            elif len(parts) == 3 and parts[:2] == ["jf", "srt"] and re.fullmatch(r"[0-9a-f]{32}", parts[2]):
                name = urllib.parse.parse_qs(query).get("name", ["subtitles"])[0]
                ok, msg = jf_srt_save(parts[2], raw, name)
            elif len(parts) == 3 and parts[:2] == ["jf", "tvplay"] and re.fullmatch(r"[0-9a-f]{32}", parts[2]):
                ok, msg = jf_tvplay(parts[2])
            elif len(parts) == 3 and parts[:2] == ["jf", "subs"] and re.fullmatch(r"-1|\d{1,3}", parts[2]):
                ok, msg = jf_subs_set(int(parts[2]))
            elif len(parts) == 2 and parts[0] == "sleep" and parts[1].isdigit() and int(parts[1]) <= 600:
                ok, msg = sleep_request(int(parts[1]))
            elif len(parts) == 2 and parts[0] == "adbreak" and parts[1].isdigit() and int(parts[1]) <= 900:
                ok, msg = set_adbreak(int(parts[1]))
            elif len(parts) == 3 and parts[0] == "gate" and parts[1].isdigit() and parts[2] in ("ok", "no"):
                ok, msg = gate_answer(int(parts[1]), parts[2] == "ok")
            elif len(parts) == 2 and parts[0] == "guard" and parts[1] in ("on", "off"):
                update_config({"power_guard": parts[1] == "on"})
                ok, msg = True, "guard " + parts[1]
            elif len(parts) == 2 and parts[0] == "mute" and parts[1] in ("on", "off"):
                set_mute(parts[1] == "on")
                ok, msg = True, "ok"
            elif len(parts) == 2 and parts[0] == "volume" and parts[1].isdigit() and int(parts[1]) <= 100:
                set_volume(parts[1])
                ok, msg = True, "ok"
            elif parts == ["power", "off"]:  # KEY_POWER toggles, so only press it when on
                ok, msg = power_off()
            elif parts == ["power", "on"]:
                if WAKE["active"]:
                    ok, msg = True, "already waking"
                else:  # runs in the background; /state reports "waking" then "on"
                    wake_app = DEFAULT_WAKE_APP
                    for kv in query.split("&"):
                        if kv.startswith("app="):
                            wake_app = kv[4:]
                    threading.Thread(target=wake, kwargs={"mute_after": "mute=1" in query, "app": wake_app}, daemon=True).start()
                    ok, msg = True, "waking"
            elif len(parts) == 2 and parts[0] == "preset" and parts[1] in PRESETS:
                if "dry=1" in query:
                    ok, msg = run_preset(parts[1], dry=True)
                else:
                    ok, msg = exclusive(run_preset, parts[1], background="bg=1" in query)
            elif len(parts) == 2 and parts[0] == "picture" and parts[1] in PICTURE:
                ok, msg = exclusive(set_picture, parts[1], background="bg=1" in query)
            elif parts == ["music", "cmd"]:
                try:
                    body = json.loads(raw.decode() or "{}")
                    assert isinstance(body, dict)
                except (ValueError, AssertionError):
                    return self._json(400, {"ok": False, "msg": "bad body"})
                try:
                    ok, msg = music_cmd(body)
                except (ValueError, TypeError) as e:
                    ok, msg = False, f"bad music command: {e}"
                return self._json(200 if ok else 400, {"ok": ok, "msg": msg, "music": music_state()})
            elif len(parts) == 2 and parts[0] == "ambient" and (parts[1] in AMBIENT_SCENES or parts[1] == "off"):
                try:
                    body = json.loads(raw.decode() or "{}") if size else {}
                    q = str(body.get("q", ""))
                    bright = body.get("bright")
                    if not re.fullmatch(r"[A-Za-z0-9=&._,-]{0,200}", q) or (bright is not None and not 0 <= float(bright) <= 100):
                        raise ValueError
                except (ValueError, TypeError, AttributeError):
                    return self._json(400, {"ok": False, "msg": "bad scene settings"})
                ok, msg = exclusive(ambient, parts[1], q, None if bright is None else float(bright) / 100)
            elif parts == ["ambient", "bright"] or (len(parts) == 3 and parts[:2] == ["ambient", "bright"] and parts[2].isdigit()):
                level = int(parts[2]) if len(parts) == 3 else 100
                TVAPP["bright"] = max(0.05, min(1.0, level / 100))
                n = tvapp_send({"bright": TVAPP["bright"]})
                ok, msg = (True, f"brightness {level}%") if n else (False, "no scene showing")
            elif len(parts) == 2 and parts[0] == "sound" and parts[1] in SOUND:
                ok, msg = exclusive(set_sound, parts[1], background="bg=1" in query)
            elif parts in (["media", "hello"], ["movie", "play"]):
                if not 0 < size <= 1000:
                    return self._json(400, {"ok": False, "msg": "nothing sent"})
                body = raw.decode()
                if parts == ["media", "hello"]:
                    movie_ctl.hello(self.client_address[0], mac_hello(body, self.client_address[0]))
                    ok, msg = True, "ok"
                else:
                    ok, msg = play_movie(json.loads(body))
            elif parts == ["movie", "stop"]:
                ok, msg = movie_stop_to_clock()
            elif parts[0] == "movie" and len(parts) == 2 and parts[1] in ("pause", "resume", "nextcancel"):
                ok, msg = movie_ctl.control(parts[1])
            elif parts[0] == "movie" and len(parts) == 3 and (
                    (parts[1] in ("seek", "skip") and re.fullmatch(r"-?\d{1,6}", parts[2]))
                    or (parts[1] == "sub" and re.fullmatch(r"off|[ex]\d+", parts[2]))):
                ok, msg = movie_ctl.control(parts[1], parts[2])
            elif parts == ["toggle", "mute"]:
                st_ok, st = get_state()
                if st_ok:
                    set_mute(not st["muted"])
                    ok, msg = True, "unmuted" if st["muted"] else "muted"
                else:
                    ok, msg = False, "tv not reachable"
            elif parts == ["queue", "add"]:
                ok, msg = movie_ctl.queue_add(json.loads(raw or b"{}"))
            elif len(parts) == 3 and parts[:2] == ["queue", "remove"] and parts[2].isdigit():
                ok, msg = movie_ctl.queue_remove(int(parts[2]))
            elif parts == ["queue", "next"]:
                link = movie_ctl.queue_pop()
                ok, msg = cast_later(link) if link else (False, "the queue is empty")
            elif parts == ["touchlog"]:
                for e in json.loads(raw or b"[]")[:40]:
                    note("page", **{k: str(e.get(k))[:20] for k in ("type", "id", "pointer", "at")})
                ok, msg = True, "noted"
            elif parts in (["youtube"], ["text"], ["config"], ["cast"]):
                if not size:
                    return self._json(400, {"ok": False, "msg": "nothing sent"})
                body = raw.decode("utf-8", "replace")
                if parts == ["youtube"]:
                    ok, msg = cast_youtube(body.strip())
                elif parts == ["cast"]:
                    ok, msg = (cast_later if "bg=1" in query else cast_link)(body.strip())
                elif parts == ["text"]:
                    ok, msg = send_text(body)
                else:
                    update_config(json.loads(body))
                    ok, msg = True, "saved"
            elif len(parts) == 3 and parts[0] == "hold" and parts[1] in HOLDABLE and re.fullmatch(r"[a-z0-9]{1,16}", parts[2]):
                ok, msg = hold(parts[1], parts[2])
            elif len(parts) == 2 and parts[0] == "release" and re.fullmatch(r"[a-z0-9]{1,16}", parts[1]):
                ok, msg = release(parts[1])
            elif parts == ["reboot"]:      # a 2.5 s hold of KEY_POWER on the persistent socket: the TV restarts instead of standby
                ok, msg = tv.call(lambda t: t.hold_key("KEY_POWER", 2.5))
                note("reboot", ok=ok)
            elif parts == ["key", "KEY_VOLUP"] and cap_now() < 100 and at_volume_limit():
                ok, msg = False, f"volume limit is {cap_now()}"
            elif len(parts) == 2 and parts[0] == "key" and parts[1] in ALLOWED_KEYS:
                ok, msg = tv.key(parts[1], query[7:] if query.startswith("expect=") else None)
            elif len(parts) == 2 and parts[0] == "app" and parts[1] in apps():
                ok, msg = launch_app(parts[1])
                if ok:
                    apply_app_volume(parts[1])
            else:
                return self._json(400, {"ok": False, "msg": "bad request"})
        except Exception as e:
            ok, msg = False, f"{type(e).__name__}: {e}"
        if ok and "dry=1" not in query:
            remember(parts)
        self._json(200, {"ok": ok, "msg": msg})

    def log_message(self, *a):
        pass


def file_hash(name):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), name), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


# what is actually running, read once at start: the deploy script compares it with what it pushed
VERSION = {"server": file_hash("server.py"), "movie_ctl": file_hash("movie_ctl.py"), "jellyfin": file_hash("jellyfin.py"),
           "started": time.time(), "pid": os.getpid()}


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # a browser that closes the page mid-answer is not an error worth a traceback
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


if __name__ == "__main__":
    print(f"Remote on http://{BIND}:{PORT}  (TV {TV_IP})", flush=True)
    threading.Thread(target=monitor, daemon=True).start()
    threading.Thread(target=np_loop, daemon=True).start()
    threading.Thread(target=jf_tvplay_loop, daemon=True).start()
    threading.Thread(target=make_silence, daemon=True).start()
    threading.Thread(target=publisher, daemon=True).start()
    threading.Thread(target=power_guard, daemon=True).start()
    threading.Thread(target=cap_guard, daemon=True).start()
    threading.Thread(target=idle_watch, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=ambient_rotator, daemon=True).start()
    threading.Thread(target=movie_ctl.tracker, daemon=True).start()
    QuietServer((BIND, PORT), Handler).serve_forever()
