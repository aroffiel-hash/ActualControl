"""Persistent Samsung TV remote: one long-lived WebSocket + an HTML remote.

Run:  ./.venv/bin/python server.py
Open: http://<this-mac-ip>:8765  (phone on the same Wi-Fi works)
Hotkey-friendly:  curl -X POST http://127.0.0.1:8765/key/KEY_VOLDOWN
"""
import base64
import collections
import hashlib
import ipaddress
import json
import os
import re
import select
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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

# key -> (label, app id). IDs verified installed on this TV via the app-status endpoint.
APPS = {
    "netflix": ("Netflix", "3201907018807"),
    "youtube": ("YouTube", "111299001912"),
    "prime": ("Prime Video", "3201910019365"),
    "disney": ("Disney+", "3201901017640"),
}

# Edit freely. Volume is 0-100; "app" must be a key of APPS.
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

def jget(url, timeout=1.5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def power_state():
    try:
        return jget(f"http://{TV_IP}:8001/api/v2/")["device"].get("PowerState", "?")
    except Exception:
        return "unreachable"


def upnp(action, extra=""):
    """Exact volume/mute via the TV's DLNA RenderingControl (port 9197)."""
    ns = "urn:schemas-upnp-org:service:RenderingControl:1"
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{ns}"><InstanceID>0</InstanceID><Channel>Master</Channel>{extra}'
            f'</u:{action}></s:Body></s:Envelope>')
    req = urllib.request.Request(
        f"http://{TV_IP}:9197/upnp/control/RenderingControl1", data=body.encode(),
        headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{ns}#{action}"'})
    return urllib.request.urlopen(req, timeout=4).read().decode()


LAST_VOL = {"at": 0.0, "volume": 0}


def get_state():
    try:
        volume = int(re.search(r"CurrentVolume>(\d+)", upnp("GetVolume")).group(1))
        LAST_VOL.update(at=time.time(), volume=volume)
        return True, {"volume": volume, "muted": re.search(r"CurrentMute>(\d)", upnp("GetMute")).group(1) == "1"}
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def at_volume_limit():
    if time.time() - LAST_VOL["at"] > 3:
        get_state()     # TV not answering: the old value stands and the key reports the real error
    return LAST_VOL["volume"] >= cap_now()


HOLDABLE = ("KEY_VOLUP", "KEY_VOLDOWN", "KEY_UP", "KEY_DOWN", "KEY_LEFT", "KEY_RIGHT")
HOLDS = {}              # hold id -> time it expires unless the page refreshes it; 0 once released
HOLD_LOCK = threading.Lock()


def press_once(key):
    if key == "KEY_VOLUP" and cap_now() < 100 and at_volume_limit():
        return False, f"volume limit is {cap_now()}"
    ok, msg = tv.key(key)
    if ok and key.startswith("KEY_VOL"):
        LAST_VOL["volume"] += 1 if key == "KEY_VOLUP" else -1
    return ok, msg


def repeat_key(key, hid):
    start = time.time()
    ok, _ = press_once(key)
    time.sleep(0.4)
    while ok and time.time() < min(HOLDS.get(hid, 0), start + 10):    # 10 s hard stop whatever the page does
        ok, _ = press_once(key)
        time.sleep(0.18)


def hold(key, hid):
    if key == "KEY_VOLUP" and cap_now() < 100 and at_volume_limit():
        return False, f"volume limit is {cap_now()}"
    with HOLD_LOCK:
        first = hid not in HOLDS
        if first or HOLDS[hid]:          # a release that overtook its hold stays released
            HOLDS[hid] = time.time() + 1.5
        while len(HOLDS) > 50:
            HOLDS.pop(next(iter(HOLDS)))
    if first:
        threading.Thread(target=repeat_key, args=(key, hid), daemon=True).start()
    return True, "ok"


def release(hid):
    with HOLD_LOCK:
        HOLDS[hid] = 0
    return True, "ok"


def set_mute(on):
    upnp("SetMute", f"<DesiredMute>{1 if on else 0}</DesiredMute>")


def set_volume(n):
    upnp("SetVolume", f"<DesiredVolume>{min(int(n), cap_now())}</DesiredVolume>")


# ---------- Saved settings: volume limits, per-app volume, schedules ----------

CONFIG_FILE = os.path.join(HERE, "config.json")
CONFIG = {"cap": 100, "night_cap": 100, "night_from": "22:00", "night_to": "07:00",
          "app_volume": {}, "schedules": []}
try:
    with open(CONFIG_FILE) as f:
        CONFIG.update(json.load(f))
except (OSError, ValueError):
    pass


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
        out["app_volume"] = {a: vol(v) for a, v in new["app_volume"].items() if a in APPS}
    if "schedules" in new:
        rows = []
        for r in new["schedules"][:10]:
            if r["action"] not in ("wake", "off") or r["days"] not in ("all", "weekdays", "weekends"):
                raise ValueError("bad schedule")
            rows.append({"time": clock(r["time"]), "action": r["action"], "days": r["days"]})
        out["schedules"] = rows
    CONFIG.update(out)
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
            if cap < 100 and power_state() == "on":
                ok, st = get_state()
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
    if power_state() != "on":
        return False, "tv not on"
    if NOW.get("app_key") != "youtube":
        ok, msg = tv.app(APPS["youtube"][1])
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

    def run():
        try:
            return fn(*args)
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        finally:
            MENU_BUSY.release()

    if background:
        def logged():
            ok, msg = run()
            print(f"[{time.strftime('%H:%M:%S')}] background {fn.__name__}{args}: {ok} {msg}", flush=True)
        threading.Thread(target=logged, daemon=True).start()
        return True, "started"
    return run()


# ---------- "Now on": foreground app, polled in the background ----------

NOW = {"app": None, "app_key": None, "running": []}


def now_poller():
    while True:
        try:
            if power_state() == "on":
                fg, run = None, []
                for key, (label, app_id) in APPS.items():
                    try:
                        st = jget(f"http://{TV_IP}:8001/api/v2/applications/{app_id}")
                    except Exception:
                        continue
                    if st.get("running"):
                        run.append(label)
                    if st.get("visible"):
                        fg = (key, label)
                NOW.update(app=fg[1] if fg else None, app_key=fg[0] if fg else None, running=run)
            else:
                NOW.update(app=None, app_key=None, running=[])
        except Exception:
            pass
        time.sleep(3)


# ---------- Power-on guard: whenever the TV turns on (remote, SmartThings, anything),
# open DEFAULT_WAKE_APP if no known app is in front (it would otherwise land on Samsung TV Plus).

GUARD = {"on": True}


def power_guard():
    last = None  # None at start, so restarting this server never launches anything
    while True:
        try:
            st = power_state()
            if st == "on" and last not in (None, "on") and GUARD["on"] and not WAKE["active"]:
                time.sleep(8)  # let the TV finish booting
                for _ in range(5):
                    if power_state() != "on" or not GUARD["on"] or WAKE["active"] or NOW["app_key"] or movie_ctl.CUR["busy"] or movie_ctl.CUR["id"]:
                        break
                    launch_app(DEFAULT_WAKE_APP)
                    time.sleep(6)
            last = st
        except Exception:
            pass
        time.sleep(2)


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
                if app in APPS:  # land on an app instead of the TV input (Samsung TV Plus)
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
        self.tv = SamsungTVWS(host=TV_IP, port=8002, token_file=TOKEN_FILE,
                              timeout=5, key_press_delay=0, name=CLIENT_NAME)
        self.tv.open()

    def _close(self):
        try:
            if self.tv:
                self.tv.close()
        except Exception:
            pass
        self.tv = None

    def call(self, fn):
        with self.lock:
            err = "unknown"
            for _ in (1, 2):
                try:
                    if self.tv is None:
                        self._open()
                    fn(self.tv)
                    return True, "ok"
                except Exception as e:  # stale socket, TV off, etc.
                    self._close()
                    err = f"{type(e).__name__}: {e}"
            return False, err

    def watchdog(self):
        """Drop the socket whenever the TV leaves the 'on' state so a power
        cycle never leaves us writing keys into a dead connection."""
        last = None
        while True:
            st = power_state()
            if (st != "on" and last == "on") or (st == "on" and last not in (None, "on")):
                with self.lock:
                    self._close()
            last = st
            time.sleep(2)

    def keepalive(self):
        """One persistent socket: ping it so it never sits idle (the TV silently loses the first key sent
        on an idle one), read whatever came back, and drop it if it is dead."""
        while True:
            time.sleep(10)
            with self.lock:
                if self.tv is None or self.tv.connection is None:
                    continue
                try:
                    conn = self.tv.connection
                    conn.ping()
                    while conn.sock.pending() or select.select([conn.sock], [], [], 0.3)[0]:
                        if conn.recv_data_frame(True)[0] == websocket.ABNF.OPCODE_CLOSE:
                            raise OSError("closed by the TV")
                except Exception:
                    self._close()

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
            urllib.request.urlopen(req, timeout=5).read()
            return True, "ok"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"


tv = TV()


def power_off():
    """KEY_POWER toggles, so press only while the TV is on, then confirm it really went off."""
    for _ in range(3):
        if power_state() != "on":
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
    for key, (_label, app_id) in APPS.items():
        try:
            if jget(f"http://{TV_IP}:8001/api/v2/applications/{app_id}").get("visible"):
                return key
        except Exception:
            continue
    return None


def settle(key):
    """After a menu routine: POST the app that was in front again and check over REST that it is
    still there. This does NOT close Settings or the Smart Hub bar (probed by photo); only
    close_by_switching() does that. With no app in front (a movie) there is nothing to launch."""
    if not key:
        return True, "ok"
    for _ in range(2):
        tv.app(APPS[key][1])
        time.sleep(3)
        if front_app() == key:
            return True, "ok"
    return False, f"{APPS[key][0]} is not back in front"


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


def switch_target(front):
    """An app other than the front one, preferably already running in the background."""
    first = "netflix" if front == "youtube" else "youtube"
    for k in (first, "prime", "disney"):
        try:
            if k != front and jget(f"http://{TV_IP}:8001/api/v2/applications/{APPS[k][1]}").get("running"):
                return k
        except Exception:
            continue
    return first


def open_and_wait(key):
    tv.app(APPS[key][1])
    for _ in range(10):
        time.sleep(1)
        if front_app() == key:
            return True
    return False


def close_by_switching(key):
    """The only Home-free way found to close Settings: launch a different app, then the one that
    was in front. Launching the app already in front, RETURN and EXIT all leave something open."""
    open_and_wait(switch_target(key))
    time.sleep(2)
    return settle(key)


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
        ok, msg = press([("KEY_MENU", 1, 2.5), ("KEY_DOWN", 1, 1.2), ("KEY_RIGHT", 1, 1.2),
                         ("KEY_UP", 4, 0.5), ("KEY_DOWN", 1, 1.2), ("KEY_ENTER", 1, 1.5, "sound_row"),
                         ("KEY_UP", 3, 0.5), ("KEY_DOWN", SOUND[name], 0.5),
                         ("KEY_ENTER", 1, 1.5, f"sound_list:{SOUND[name]}")])
        if key:
            closed, why = close_by_switching(key)
        else:
            closed, why = open_and_wait(switch_target(None)), "the other app did not open"
            time.sleep(2)
            if restart_movie:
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
    ok, msg = press([("KEY_SLEEP", 1, 2.0), ("KEY_ENTER", 1, 1.5, "sleep_row"), ("KEY_UP", 4, 0.5),
                     ("KEY_DOWN", i, 0.5), ("KEY_ENTER", 1, 1.5, f"sleep_list:{i}")])
    closed, why = close_by_switching(key)
    if not (ok and closed):
        return False, why if ok else msg
    what = f"off after {minutes} min" if minutes else "off"
    return True, f"TV's own timer {what}: sent, unverified"


def sleep_request(minutes):
    if minutes in TV_SLEEP and power_state() == "on" and not movie_ctl.CUR["id"] and front_app():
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
            fresh = not jget(f"http://{TV_IP}:8001/api/v2/applications/{APPS[key][1]}").get("running")
        except Exception:
            pass
    ok, msg = tv.app(APPS[key][1])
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
        steps.append(f"open {APPS[p['app']][0]}")
    if p.get("off"):
        steps.append("power off")
    if dry:
        return True, steps
    if power_state() != "on":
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
        ok, msg = tv.app(APPS[p["app"]][1])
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


# ---------- The page ----------

PAGE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=apple-mobile-web-app-capable content=yes>
<meta name=theme-color content="#0b0d12">
<link rel=manifest href=/manifest.json>
<title>TV Remote</title>
<style>
:root{--bg:#0b0d12;--card:#151922;--card2:#1c2230;--txt:#eef1f7;--dim:#8a93a6;--acc:#5b8cff;--red:#e5484d;--ok:#3ecf8e}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:radial-gradient(1200px 600px at 50% -10%,#1a2340 0,var(--bg) 60%) fixed;color:var(--txt);
 font:16px/1.3 system-ui,-apple-system,sans-serif;padding:max(14px,env(safe-area-inset-top)) 14px max(24px,env(safe-area-inset-bottom));
 max-width:440px;margin:auto;user-select:none;-webkit-user-select:none}
.card{background:var(--card);border:1px solid #ffffff10;border-radius:20px;padding:14px;margin:12px 0;box-shadow:0 8px 24px #0006}
.pill{display:flex;align-items:center;gap:10px;font-weight:600}
.dot{width:10px;height:10px;border-radius:50%;background:var(--dim);box-shadow:0 0 0 4px #ffffff0d}
.dot.on{background:var(--ok);box-shadow:0 0 0 4px #3ecf8e22}.dot.standby{background:#f5a524}
.sub{color:var(--dim);font-size:13px;margin-top:4px}
button{font:inherit;color:var(--txt);border:0;border-radius:14px;background:var(--card2);padding:14px 0;touch-action:manipulation;
 transition:transform .06s,background .15s}
button:active{transform:scale(.95);background:var(--acc)}
.row{display:grid;gap:8px;margin-top:10px}.c2{grid-template-columns:repeat(2,1fr)}.c3{grid-template-columns:repeat(3,1fr)}
.c4{grid-template-columns:repeat(4,1fr)}
.vol{display:grid;grid-template-columns:56px 1fr 56px;gap:10px;align-items:center;margin-top:10px}
.vol button{font-size:26px;padding:10px 0}
select{width:100%;font:inherit;color:var(--txt);background:var(--card2);border:0;border-radius:14px;padding:12px;min-width:0}
input[type=range]{width:100%;height:34px;accent-color:var(--acc)}
.big{font-size:34px;font-weight:700;text-align:center;letter-spacing:-1px}
.sw{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 14px;background:var(--card2);border-radius:14px;margin-top:10px}
.sw input{appearance:none;-webkit-appearance:none;width:52px;height:30px;border-radius:15px;background:#3a4256;position:relative;flex:none;transition:.15s}
.sw input:after{content:'';position:absolute;top:3px;left:3px;width:24px;height:24px;border-radius:50%;background:#fff;transition:.15s}
.sw input:checked{background:var(--acc)}.sw input:checked:after{left:25px}
.dpad{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;width:250px;margin:6px auto}
.dpad button{aspect-ratio:1;border-radius:50%;font-size:22px;padding:0}.dpad .ok{background:var(--acc);font-weight:700;font-size:18px}
.dpad span{display:block}
.pw{background:#3a1a1e;color:#ff8a8f}.acc{background:#1d2a4d}
.c5{grid-template-columns:repeat(5,1fr)}.c5 button{font-size:12px;padding:12px 2px}
.lbl{font-size:12px;color:var(--dim);margin:12px 2px 4px;letter-spacing:.4px;text-transform:uppercase}
.app{padding:16px 0;font-weight:600;border:2px solid transparent}
.app[data-a=netflix]{background:#3a0f12}.app[data-a=youtube]{background:#3a1414}
.app[data-a=prime]{background:#0d2b3a}.app[data-a=disney]{background:#14224a}
.app.now{border-color:var(--ok);box-shadow:0 0 16px #3ecf8e44}
details summary{cursor:pointer;color:var(--dim);padding:6px 2px}
#toast{position:fixed;left:50%;bottom:max(18px,env(safe-area-inset-bottom));transform:translate(-50%,40px);opacity:0;
 background:#000c;border:1px solid #ffffff22;padding:10px 16px;border-radius:12px;transition:.2s;pointer-events:none;max-width:90vw}
#toast.show{opacity:1;transform:translate(-50%,0)}#toast.err{border-color:var(--red);color:#ffb3b6}
.top{display:flex;align-items:center;justify-content:space-between;gap:10px}
.top>div:first-child{min-width:0;flex:1}.top .sub{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.top .pw{padding:9px 14px;border-radius:12px;font-weight:600}
.hero{display:flex;align-items:baseline;justify-content:center;gap:8px;margin-top:6px}
.hero .big{font-size:56px;line-height:1}.hero small{color:var(--dim);font-size:13px}
.apps button{padding:18px 0;font-weight:700;font-size:14px}
.sec{font-size:12px;color:var(--dim);letter-spacing:.5px;text-transform:uppercase;margin:16px 4px 6px}
.card.flat{margin:6px 0}
.pre button{padding:16px 0;font-weight:600}.pre .gn{background:#2a1f3d}.pre button{white-space:nowrap;font-size:15px}.pre .dim{background:var(--card2);color:var(--dim)}
.card details{margin:0}.card summary{list-style:none;display:flex;justify-content:space-between;align-items:center;
 font-weight:600;color:var(--txt);padding:2px}
.card summary::-webkit-details-marker{display:none}
.card summary:after{content:"\\25BE";color:var(--dim)}.card details[open] summary:after{content:"\\25B4"}
.card details>*:not(summary){margin-top:10px}
</style>
<div class=card>
 <div class=top>
  <div><div class=pill><span id=dot class=dot></span><span id=pwr>connecting...</span></div>
   <div class=sub id=now>&nbsp;</div></div>
  <button class=pw data-k=KEY_POWER>&#9211; Power</button>
 </div>
 <div class=hero><span class=big id=volnum>--</span><small>volume</small></div>
 <div class=vol>
  <button data-k=KEY_VOLDOWN data-r=1>&minus;</button>
  <input type=range id=vol min=0 max=100 value=0>
  <button data-k=KEY_VOLUP data-r=1>+</button>
 </div>
 <label class=sw><span>Muted</span><input type=checkbox id=mu></label>
 <div class="row c2"><button data-p="/power/on">&#9728; Wake</button><button data-p="/power/on?mute=1">&#9728; Wake + mute</button></div>
</div>

<div class=sec>Apps</div>
<div class="row c4 apps" style="margin:0">
 <button class=app data-a=youtube>YouTube</button><button class=app data-a=netflix>Netflix</button>
 <button class=app data-a=prime>Prime</button><button class=app data-a=disney>Disney+</button>
</div>

<div class=sec>Send to TV</div>
<div class="card flat">
 <div class=line><input type=url id=yt placeholder="Paste a YouTube link"><button id=ytgo>Play</button></div>
 <div class=line><input type=text id=tx placeholder="Type into a TV search box"><button id=txgo>Send</button></div>
</div>

<div class=sec>Movies on the Mac</div>
<div class=card id=mv>
 <div class=line><select id=mvf></select></div>
 <div class=line><select id=mvs aria-label=Subtitles></select></div>
 <div class="row c2"><button id=mvplay class=acc>&#9654; Play</button><button id=mvzero>From start</button></div>
 <div id=mvnow hidden>
  <div class=sub id=mvt></div>
  <input type=range id=mvpos min=0 max=100 value=0 aria-label="Position in the movie">
  <div class="row c4" style="margin-top:4px"><button id=mvb>&#8722;30s</button><button id=mvpp>Pause</button><button id=mvfw>+30s</button><button id=mvx>Stop</button></div>
 </div>
 <div class=sub id=mvmsg></div>
</div>

<div class=sec>Presets</div>
<div class="row c3 pre" style="margin:0">
 <button class=acc data-p="/preset/movie">&#127916; Movie</button>
 <button class=acc data-p="/preset/night">&#127769; Night</button>
 <button class=acc data-p="/preset/sports">&#9917; Sports</button>
</div>
<div class="row c2 pre" style="margin-top:8px">
 <button class=gn data-p="/preset/goodnight">&#128164; Goodnight</button>
 <button class=dim data-p="/preset/reset">&#8635; Reset modes</button>
</div>

<div class=sec>Timers</div>
<div class="card flat">
 <div class=lbl style="margin-top:0">Sleep timer <span id=sl></span></div>
 <div class="row c4" style="margin:0">
  <button data-p="/sleep/30" data-s=30>30m<br><small>server</small></button><button data-p="/sleep/60" data-s=60>60m<br><small>server</small></button>
  <button data-p="/sleep/90">90m<br><small>server</small></button><button data-p="/sleep/0">Off</button>
 </div>
 <div class=lbl>Mute for ads <span id=ad></span></div>
 <div class="row c4" style="margin:0">
  <button data-p="/adbreak/30">30s</button><button data-p="/adbreak/60">60s</button>
  <button data-p="/adbreak/120">2m</button><button data-p="/adbreak/0">End</button>
 </div>
</div>

<div class=sec>More</div>
<div class="card flat"><details id=d_modes><summary>Picture mode</summary>
 <div class=lbl style="margin-top:0">Picture</div>
 <div class="row c5" style="margin:0">
  <button data-p="/picture/dynamic">Dynamic</button><button data-p="/picture/standard">Standard</button>
  <button data-p="/picture/natural">Natural</button><button data-p="/picture/movie">Movie</button>
  <button data-p="/picture/filmmaker">Filmmaker</button>
 </div>
</details></div>
<div class="card flat"><details id=d_remote><summary>Remote</summary>
 <div class=dpad>
  <span></span><button data-k=KEY_UP data-r=1>&#9650;</button><span></span>
  <button data-k=KEY_LEFT data-r=1>&#9664;</button><button class=ok data-k=KEY_ENTER>OK</button>
  <button data-k=KEY_RIGHT data-r=1>&#9654;</button>
  <span></span><button data-k=KEY_DOWN data-r=1>&#9660;</button><span></span>
 </div>
 <div class="row c3" style="margin-top:10px">
  <button data-k=KEY_RETURN>Back</button><button data-k=KEY_HOME>Home</button><button data-k=KEY_MENU>Menu</button>
  <button data-k=KEY_SOURCE>Source</button><button data-k=KEY_INFO>Info</button><button data-k=KEY_MUTE>Mute</button>
 </div>
 <div class="row c4">
  <button data-k=KEY_REWIND>&#9194;</button><button data-k=KEY_PLAY>&#9654;</button>
  <button data-k=KEY_PAUSE>&#9208;</button><button data-k=KEY_FF>&#9193;</button>
 </div>
</details></div>
<div class="card flat"><details id=d_lim><summary>Volume limits &amp; schedule</summary>
 <div class=line><span>Max volume</span><input type=number id=c_cap min=0 max=100></div>
 <div class=line><span>Night max</span><input type=number id=c_night min=0 max=100></div>
 <div class=line><span>Night from</span><input type=time id=c_from><input type=time id=c_to></div>
 <div class=lbl>Volume when opening an app (empty = leave as is)</div>
 <div class=line><span>YouTube</span><input type=number id=av_youtube min=0 max=100></div>
 <div class=line><span>Netflix</span><input type=number id=av_netflix min=0 max=100></div>
 <div class=line><span>Prime</span><input type=number id=av_prime min=0 max=100></div>
 <div class=line><span>Disney+</span><input type=number id=av_disney min=0 max=100></div>
 <div class="row c2"><button id=c_save class=acc>Save limits</button></div>
 <div class=lbl>Schedule</div>
 <div id=sch></div>
 <div class=line><input type=time id=s_time><select id=s_act><option value=wake>Turn on</option><option value=off>Turn off</option></select>
  <select id=s_days><option value=all>Daily</option><option value=weekdays>Weekdays</option><option value=weekends>Weekends</option></select><button id=s_add>Add</button></div>
</details></div>
<div class="card flat"><details id=d_set><summary>Settings</summary>
 <label class=sw style="margin-top:0"><span>Open YouTube when TV turns on</span><input type=checkbox id=gd></label>
</details></div>
<div id=toast></div>
<style>.line{display:flex;gap:8px;align-items:center;margin-top:10px}.line span{flex:1}
.line input,.line select{font:inherit;color:var(--txt);background:var(--card2);border:0;border-radius:12px;padding:10px;min-width:0;user-select:text;-webkit-user-select:text}
.line input[type=url],.line input[type=text]{flex:1}.line input[type=number]{width:80px}.line button{padding:10px 14px;flex:none}</style>
<script>
const $=id=>document.getElementById(id), toast=$('toast');
let tt=null;
function say(msg,err,ms){toast.textContent=msg;toast.className='show'+(err?' err':'');clearTimeout(tt);tt=setTimeout(()=>toast.className='',ms||1800)}
let busy=false;
const SLOW=/^[/](preset|picture|sound|sleep)[/]/;
async function send(url,quiet){
  const slow=SLOW.test(url);
  if(slow){if(busy){say('Still working on the last one',true);return}busy=true;say('Working... (up to ~30s, TV leaves the app)',false,40000)}
  try{const r=await fetch(url,{method:'POST'});const j=await r.json();
      if(!j.ok)say(j.msg||'error',true);else if(slow)say(typeof j.msg==='string'&&j.msg!=='ok'?j.msg:'Done',false,4000);else if(!quiet)say(typeof j.msg==='string'?j.msg:'done');
      return j;}catch(e){say('server offline',true)}
  finally{if(slow)busy=false}
}
document.querySelectorAll('button[data-p],button[data-k],button[data-a]').forEach(b=>{
  let url=b.dataset.p||(b.dataset.k?'/key/'+b.dataset.k:'/app/'+b.dataset.a);
  const instant=b.dataset.r||(b.dataset.k&&b.dataset.k!=='KEY_POWER');
  if(!instant){  // presets, apps, power, wake...: act on tap release, never on the start of a scroll
    const risky=b.dataset.k==='KEY_POWER'||url==='/preset/goodnight';
    b.addEventListener('click',e=>{e.preventDefault();
      if(risky&&!confirm(url==='/preset/goodnight'?'Lower volume and turn the TV off?':'Turn the TV off/on?'))return;
      if(b.dataset.k==='KEY_POWER')url=tvPower==='on'?'/power/off':'/power/on';
      navigator.vibrate&&navigator.vibrate(12);send(url,false)});
    return;
  }
  let iv=null,hid='';
  const stop=()=>{if(!iv)return;clearInterval(iv);iv=null;send('/release/'+hid,true)};
  b.addEventListener('pointerdown',e=>{
    e.preventDefault();navigator.vibrate&&navigator.vibrate(12);
    if(!b.dataset.r){send(url,true);return}
    stop();hid=Math.random().toString(36).slice(2,10);   // the server repeats until released or unrefreshed
    const beat=()=>send('/hold/'+b.dataset.k+'/'+hid,true);
    beat();iv=setInterval(beat,800);
  });
  ['pointerup','pointerleave','pointercancel'].forEach(ev=>b.addEventListener(ev,stop));
});
const mu=$('mu'),gd=$('gd'),vol=$('vol');let dragging=false,tvPower='';
async function poll(){
  try{show(await (await fetch('/state')).json())}catch(e){offline()}
}
const offline=()=>{$('pwr').textContent='server offline';$('dot').className='dot'};
function show(j){
    $('dot').className='dot '+(j.power||'');tvPower=j.power;
    $('pwr').textContent=j.waking?'Waking...':'TV '+j.power;
    $('now').innerHTML=j.power==='on'?(j.app?'Now on: <b>'+j.app+'</b>':'No streaming app in front')+
      (j.running&&j.running.length?' &middot; open in background: '+j.running.join(', '):''):'&nbsp;';
    document.querySelectorAll('.app').forEach(a=>a.classList.toggle('now',a.dataset.a===j.app_key));
    if(j.ok){if(!dragging){vol.value=j.volume;$('volnum').textContent=j.volume}mu.checked=j.muted}
    else if(j.power!=='on'){$('volnum').textContent='--'}
    if(typeof j.guard==='boolean')gd.checked=j.guard;
    const f=n=>n>0?'('+Math.floor(n/60)+':'+String(n%60).padStart(2,'0')+' left)':'';
    $('sl').textContent=f(j.sleep_left||0);document.querySelectorAll('[data-s] small').forEach(e=>e.textContent=j.sleep_tv?'TV timer':'server');$('ad').textContent=f(j.ad_left||0);
}
document.querySelectorAll('details[id]').forEach(d=>{d.open=localStorage.getItem(d.id)==='1';d.addEventListener('toggle',()=>localStorage.setItem(d.id,d.open?'1':'0'))});
let live=false;
if(window.EventSource){const es=new EventSource('/events');
  es.onmessage=e=>{live=true;show(JSON.parse(e.data))};es.onerror=()=>{live=false}}
setInterval(()=>{if(!live)poll()},2500);poll();
gd.onchange=async()=>{await send('/guard/'+(gd.checked?'on':'off'),true);poll()};
mu.onchange=async()=>{await send('/mute/'+(mu.checked?'on':'off'),true);poll()};
vol.oninput=()=>{dragging=true;$('volnum').textContent=vol.value};
vol.onchange=async()=>{await send('/volume/'+vol.value,true);dragging=false;poll()};
const km={ArrowUp:'KEY_UP',ArrowDown:'KEY_DOWN',ArrowLeft:'KEY_LEFT',ArrowRight:'KEY_RIGHT',
 Enter:'KEY_ENTER',Escape:'KEY_RETURN','-':'KEY_VOLDOWN','=':'KEY_VOLUP','+':'KEY_VOLUP',m:'KEY_MUTE'};
addEventListener('keydown',e=>{if(e.target.matches('input,select'))return;const k=km[e.key];if(k){e.preventDefault();send('/key/'+k,true)}});
async function post(url,body){
  try{const j=await (await fetch(url,{method:'POST',body})).json();say(j.msg,!j.ok,2500);return j.ok}catch(e){say('server offline',true)}
}
const APPK=['youtube','netflix','prime','disney'];let rows=[];
$('ytgo').onclick=async()=>{if($('yt').value&&await post('/youtube',$('yt').value))$('yt').value=''};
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
    APPK.forEach(a=>$('av_'+a).value=c.app_volume[a]??'');rows=c.schedules;drawSch()}catch(e){}
}
$('c_save').onclick=()=>{const av={};APPK.forEach(a=>{const v=$('av_'+a).value;if(v!=='')av[a]=Number(v)});
  save({cap:Number($('c_cap').value||100),night_cap:Number($('c_night').value||100),night_from:$('c_from').value,night_to:$('c_to').value,app_volume:av})};
$('s_add').onclick=()=>{if(!$('s_time').value){say('Pick a time',true);return}
  save({schedules:rows.concat({time:$('s_time').value,action:$('s_act').value,days:$('s_days').value})})};
loadCfg();
let mvList=[],mvSt={},mvDrag=false;
const hms=s=>Math.floor(s/3600)+':'+String(Math.floor(s%3600/60)).padStart(2,'0')+':'+String(s%60).padStart(2,'0');
function mvSubs(){
  const v=mvList.find(x=>x.id===$('mvf').value),sel=$('mvs');sel.textContent='';
  if(!v)return;
  [['auto','Subtitles: automatic'],['off','Subtitles: off'],...v.subs.map(x=>[x.id,'Subtitles: '+x.label])]
    .forEach(([val,text])=>sel.add(new Option(text,val)));
  $('mvplay').textContent=v.resume>30?'\u25B6 Resume '+hms(v.resume):'\u25B6 Play';
}
async function mvLoad(){
  try{const j=await (await fetch('/movies')).json();
    $('mvmsg').textContent=j.ok?(j.videos.length?'':'No videos in Downloads or Movies'):j.msg;
    const keep=$('mvf').value,same=JSON.stringify(j.videos||[])===JSON.stringify(mvList);
    if(same)return;
    mvList=j.videos||[];$('mvf').textContent='';
    mvList.forEach(v=>$('mvf').add(new Option(v.name,v.id)));
    if(mvList.some(v=>v.id===keep))$('mvf').value=keep;
    mvSubs();
  }catch(e){}
}
async function mvPoll(){
  try{const j=await (await fetch('/movie/status')).json();mvSt=j;
    $('mvnow').hidden=!j.playing;
    if(!j.playing)return;
    $('mvt').textContent=j.name+'  '+hms(j.pos)+' / '+hms(j.dur);
    if(!mvDrag){$('mvpos').max=j.dur||100;$('mvpos').value=j.pos}
    $('mvpp').textContent=j.state==='PAUSED_PLAYBACK'?'Play':'Pause';
  }catch(e){}
}
const mvGo=restart=>{const id=$('mvf').value;if(!id)return;say('starting\u2026',false,8000);
  post('/movie/play',JSON.stringify({id,sub:$('mvs').value,restart})).then(mvPoll)};
$('mvplay').onclick=()=>mvGo(false);$('mvzero').onclick=()=>mvGo(true);
$('mvf').onchange=mvSubs;
$('mvs').onchange=()=>{const v=$('mvs').value;
  if(mvSt.playing&&mvSt.id===$('mvf').value&&v!=='auto'){say('changing subtitles\u2026',false,8000);post('/movie/sub/'+v).then(mvPoll)}};
$('mvb').onclick=()=>post('/movie/skip/-30').then(mvPoll);$('mvfw').onclick=()=>post('/movie/skip/30').then(mvPoll);
$('mvpp').onclick=()=>post('/movie/'+(mvSt.state==='PAUSED_PLAYBACK'?'resume':'pause')).then(mvPoll);
$('mvx').onclick=()=>post('/movie/stop').then(()=>{mvPoll();mvLoad()});
$('mvpos').oninput=()=>{mvDrag=true};
$('mvpos').onchange=()=>post('/movie/seek/'+$('mvpos').value).then(()=>{mvDrag=false;mvPoll()});
setInterval(mvPoll,2500);setInterval(mvLoad,15000);mvLoad();mvPoll();
</script></html>"""


def play_movie(req):
    if power_state() != "on":
        movie_ctl.CUR["busy"] = True  # keeps the power-on guard from opening YouTube over the movie
        try:
            if not wake(app=None) and power_state() != "on":
                return False, "the TV did not turn on"
        finally:
            movie_ctl.CUR["busy"] = False
    return movie_ctl.play(req.get("id"), req.get("sub") or "auto", 0 if req.get("restart") else None)


def state_payload():
    power = power_state()
    base = {"power": power, "waking": WAKE["active"], "guard": GUARD["on"], "sleep_left": _left("sleep"), "ad_left": _left("ad")}
    if power != "on":  # skip UPnP while the TV is off/standby
        return {"ok": False, "msg": "tv not on", **base}
    ok, st = get_state()
    return {"ok": ok, **base, "app": NOW["app"], "app_key": NOW["app_key"], "running": NOW["running"],
            "sleep_tv": bool(NOW["app_key"]) and not movie_ctl.CUR["id"], **(st if ok else {"msg": st})}


class Events(threading.Condition):
    listeners = 0
    data = None


EVENTS = Events()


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


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"      # keep-alive; every response carries Content-Length
    timeout = 60                       # an idle kept-alive connection gives its thread back

    def refused(self):
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        if own_address(host) and origin in (None, f"http://{host}"):
            return False
        self.close_connection = True
        self._json(403, {"ok": False, "msg": "refused: not this remote's own page"})
        return True

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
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
            with EVENTS:
                EVENTS.listeners -= 1

    def do_GET(self):
        if self.refused():
            return
        path = self.path.split("?")[0]
        if path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/manifest.json":
            self._json(200, {"name": "TV Remote", "short_name": "TV", "start_url": "/",
                             "display": "standalone", "background_color": "#0b0d12",
                             "theme_color": "#0b0d12"})
        elif path == "/version":
            self._json(200, VERSION)
        elif path == "/keylog":
            self._json(200, {"ok": True, "keys": list(KEYLOG)})
            KEYLOG.clear()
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
        elif path == "/state":
            self._json(200, state_payload())
        elif path == "/events":
            self.events()
        else:
            self._json(404, {"ok": False, "msg": "not found"})

    def do_POST(self):
        if self.refused():
            return
        path, _, query = self.path.partition("?")
        # read the body now, whatever the route: an unread one would corrupt the next request on this connection
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 <= size <= 4000:
            self.close_connection = True
            return self._json(400, {"ok": False, "msg": "too large"})
        raw = self.rfile.read(size)
        parts = path.strip("/").split("/")
        try:
            if len(parts) == 2 and parts[0] == "sleep" and parts[1].isdigit() and int(parts[1]) <= 600:
                ok, msg = sleep_request(int(parts[1]))
            elif len(parts) == 2 and parts[0] == "adbreak" and parts[1].isdigit() and int(parts[1]) <= 900:
                ok, msg = set_adbreak(int(parts[1]))
            elif len(parts) == 3 and parts[0] == "gate" and parts[1].isdigit() and parts[2] in ("ok", "no"):
                ok, msg = gate_answer(int(parts[1]), parts[2] == "ok")
            elif len(parts) == 2 and parts[0] == "guard" and parts[1] in ("on", "off"):
                GUARD["on"] = parts[1] == "on"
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
            elif len(parts) == 2 and parts[0] == "sound" and parts[1] in SOUND:
                ok, msg = exclusive(set_sound, parts[1], background="bg=1" in query)
            elif parts in (["media", "hello"], ["movie", "play"]):
                if not 0 < size <= 1000:
                    return self._json(400, {"ok": False, "msg": "nothing sent"})
                body = raw.decode()
                if parts == ["media", "hello"]:
                    movie_ctl.hello(self.client_address[0], body)
                    ok, msg = True, "ok"
                else:
                    ok, msg = play_movie(json.loads(body))
            elif parts[0] == "movie" and len(parts) == 2 and parts[1] in ("pause", "resume", "stop"):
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
            elif parts in (["youtube"], ["text"], ["config"]):
                if not size:
                    return self._json(400, {"ok": False, "msg": "nothing sent"})
                body = raw.decode("utf-8", "replace")
                if parts == ["youtube"]:
                    ok, msg = cast_youtube(body.strip())
                elif parts == ["text"]:
                    ok, msg = send_text(body)
                else:
                    update_config(json.loads(body))
                    ok, msg = True, "saved"
            elif len(parts) == 3 and parts[0] == "hold" and parts[1] in HOLDABLE and re.fullmatch(r"[a-z0-9]{1,16}", parts[2]):
                ok, msg = hold(parts[1], parts[2])
            elif len(parts) == 2 and parts[0] == "release" and re.fullmatch(r"[a-z0-9]{1,16}", parts[1]):
                ok, msg = release(parts[1])
            elif parts == ["key", "KEY_VOLUP"] and cap_now() < 100 and at_volume_limit():
                ok, msg = False, f"volume limit is {cap_now()}"
            elif len(parts) == 2 and parts[0] == "key" and parts[1] in ALLOWED_KEYS:
                ok, msg = tv.key(parts[1], query[7:] if query.startswith("expect=") else None)
            elif len(parts) == 2 and parts[0] == "app" and parts[1] in APPS:
                ok, msg = launch_app(parts[1])
                if ok:
                    apply_app_volume(parts[1])
            else:
                return self._json(400, {"ok": False, "msg": "bad request"})
        except Exception as e:
            ok, msg = False, f"{type(e).__name__}: {e}"
        self._json(200, {"ok": ok, "msg": msg})

    def log_message(self, *a):
        pass


def file_hash(name):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), name), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


# what is actually running, read once at start: the deploy script compares it with what it pushed
VERSION = {"server": file_hash("server.py"), "movie_ctl": file_hash("movie_ctl.py"), "started": time.time(), "pid": os.getpid()}


if __name__ == "__main__":
    print(f"Remote on http://{BIND}:{PORT}  (TV {TV_IP})", flush=True)
    threading.Thread(target=tv.watchdog, daemon=True).start()
    threading.Thread(target=tv.keepalive, daemon=True).start()
    threading.Thread(target=now_poller, daemon=True).start()
    threading.Thread(target=publisher, daemon=True).start()
    threading.Thread(target=power_guard, daemon=True).start()
    threading.Thread(target=cap_guard, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=movie_ctl.tracker, daemon=True).start()
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
