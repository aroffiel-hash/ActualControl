#!/usr/bin/env python3
"""The 15-second "on" rule, the cache-only /state, the once-per-preset check and the monitor, on a fake TV."""
import tempfile
import urllib.request
from ui_shots import load_server

server = load_server(tempfile.mkdtemp())
results = []


def check(name, got, want):
    results.append(got == want)
    print("pass" if got == want else f"FAIL got {got!r} want {want!r}", "-", name)


def rest(answer):
    """One poll: a PowerState, or None for no reply."""
    def jget(url, timeout=1.5):
        if answer is None:
            raise OSError("no reply")
        server.TV_SEEN["at"] = server.time.time()
        return {"device": {"PowerState": answer}}
    real, server.jget = server.jget, jget
    server.power_state()
    server.jget = real


def age(seconds):
    server.TV_SEEN["at"] = server.time.time() - seconds


server.POWER.update(state=None, said=None)
server.TV_SEEN["at"] = None
check("never heard: off", server.tv_is_on(), False)
rest("on"); rest(None)
check("one missed poll: still on", server.tv_is_on(), True)
age(16)
check("silent for 16 s: off", server.tv_is_on(), False)
age(3)
check("another reply (UPnP or a key) 3 s ago: on", server.tv_is_on(), True)
rest("standby")
check("said standby: off at once", server.tv_is_on(), False)
rest(None)
check("standby then silence, even with a fresh reply: off", server.tv_is_on(), False)


def forbidden(*a, **k):
    raise AssertionError("a TV call")


rest("on")
real_open, urllib.request.urlopen = urllib.request.urlopen, forbidden
server.SEEN["state"] = (server.time.time(), True, {"volume": 12, "muted": False})
got = server.state_payload()
check("/state is built without a TV call", (got["power"], got["volume"], got["ok"]), ("on", 12, True))
server.SEEN["state"] = (server.time.time() - 60, True, {"volume": 12, "muted": False})
check("an old reading is not shown as current", server.state_payload()["ok"], False)
urllib.request.urlopen = real_open

# a preset: one check at the start, then every key is tried
sent = []


class FakeSocket:
    def send_key(self, key):
        sent.append(key)


server.tv.tv = FakeSocket()


def routine():
    server.tv.key("KEY_UP")
    server.POWER.update(state="unreachable", said="standby")
    return server.tv.key("KEY_DOWN")


check("routine keeps going after its one check", server.exclusive(routine), (True, "ok"))
check("both keys went out", sent, ["KEY_UP", "KEY_DOWN"])
check("a key outside it is refused", server.tv.key("KEY_UP"), (False, "tv not on"))
check("a routine is refused at the start when off", server.exclusive(routine), (False, "tv not on"))
check("and leaves the menu free", server.MENU_BUSY.locked(), False)

# one monitor step fills the cache; an app that did not answer is not "not on screen"
youtube = server.apps()["youtube"][1]
server.upnp = lambda action, extra="", timeout=4: "<CurrentVolume>7</CurrentVolume><CurrentMute>0</CurrentMute>"
server.movie_ctl.position = lambda: ("STOPPED", 0, 0)


def jget(url, timeout=1.5):
    server.TV_SEEN["at"] = server.time.time()
    if "applications" not in url:
        return {"device": {"PowerState": "on"}}
    if url.endswith(youtube):
        return {"visible": True, "running": True}
    raise OSError("slow")


server.jget = jget
server.tv.tv = None
server.monitor_step(server.time.time(), {})
check("monitor: volume", server.seen_state(), (True, {"volume": 7, "muted": False}))
check("monitor: app on screen", (server.NOW["app_key"], server.app_visible(youtube)), ("youtube", True))
check("monitor: player state", server.seen_transport(), "STOPPED")
try:
    server.app_visible(server.ALSO_WATCHED[0])
    silent = "answered"
except OSError:
    silent = "raised"
check("monitor: silence about an app raises", silent, "raised")
server.saw_sound(volume=30)
check("our own volume change shows at once", server.seen_state()[1]["volume"], 30)


class Slow:
    def __init__(self, **kw):
        pass

    def open(self):
        server.time.sleep(5)

    def close(self):
        pass


server.SamsungTVWS = Slow
server.POWER.update(state="on", said="on")
server.tv.tv = None
began = server.time.time()
ok, msg = server.tv.key("KEY_MUTE")
check("a connect that would take 5 s is given up after 3", (ok, 2.9 < server.time.time() - began < 3.5), (False, True))
print(f"{sum(results)}/{len(results)} passed")
