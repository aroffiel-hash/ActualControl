#!/usr/bin/env python3
"""Smoke test for the idle-off rules with a fake TV; never touches the real one."""
import tempfile
from ui_shots import load_server

server = load_server(tempfile.mkdtemp())
tv = {}
server.seen_power = lambda: tv["power"]
server.get_state = server.seen_state = lambda: (True, {"volume": tv["volume"], "muted": tv["muted"]})
server.seen_transport = lambda: tv["transport"]
server.movie_ctl.control = lambda a: tv["log"].append(a) or (True, "ok")
server.app_visible = lambda i: i == tv["visible"]
server.power_off = lambda: (tv["log"].append("off") or True, "TV is off")
server.set_volume = lambda n: (tv.__setitem__("volume", n), tv["log"].append(n))
server.log_idle = lambda text: None
server.time.sleep = lambda s: None
youtube = server.apps()["youtube"][1]


def run(seconds, change=None, at=None, config=None, **start):
    """Run the clock in 10 s steps from a fresh state. `change` applies at time `at`; "key" is a phone key."""
    tv.update(power="on", volume=20, muted=False, transport="STOPPED", visible=youtube, log=[], off_at=None)
    tv.update(start)
    server.CONFIG.update(app_idle_hours=4, idle_off_minutes=90, paused_off_minutes=60, apps_complete=False,
                         idle_warn=True, idle_warn_seconds=180)
    server.CONFIG.update(config or {})
    server.IDLE.update(since=0, sound=None, paused=None, warned=None, gone=None, loading=None)
    for now in range(0, seconds + 1, 10):
        if change is not None and now == at:
            if change == "key":
                server.IDLE["since"] = now
            else:
                tv.update(change)
        server.idle_step(now)
        if "off" in tv["log"] and tv["off_at"] is None:
            tv["off_at"] = now
    return tv["off_at"]


H = 3600
cases = []


def check(name, got, want):
    cases.append((name, got == want, got, want))


check("app, 4 h", run(5 * H), 4 * H)
check("app, warning dips and restores", tv["log"][:3], [15, 20, "off"])
check("nothing on screen, apps not complete: 4 h", run(5 * H, visible=None), 4 * H)
check("nothing on screen, apps complete: 90 min", run(3 * H, visible=None, config={"apps_complete": True}), 90 * 60)
check("app, apps complete: still 4 h", run(5 * H, config={"apps_complete": True}), 4 * H)
check("movie playing", run(9 * H, transport="PLAYING", visible=None), None)
check("movie paused: 60 min", run(2 * H, transport="PAUSED_PLAYBACK", visible=None), 60 * 60)
check("movie paused: stopped before off", tv["log"][tv["log"].index("off") - 1], "stop")
check("paused film behind an app", run(2 * H, transport="PAUSED_PLAYBACK"), None)
check("key in the warning window", run(5 * H, "key", at=4 * H - 100), None)
check("volume change in the window", run(5 * H, {"volume": 24}, at=4 * H - 100), None)
check("key, then 4 h again", run(9 * H, "key", at=4 * H - 100), 8 * H - 100)
check("muted: off, no dip", (run(5 * H, muted=True), tv["log"]), (4 * H, ["off"]))
check("volume 7: no dip", (run(5 * H, volume=7), tv["log"]), (4 * H, ["off"]))
check("warning off", (run(5 * H, config={"idle_warn": False}), tv["log"]), (4 * H, ["off"]))
check("player hung loading: off after all", run(6 * H, transport="TRANSITIONING", visible=None), 4 * H + 290)
check("never", run(9 * H, config={"app_idle_hours": 0}), None)
check("TV in standby", run(9 * H, power="standby"), None)
bad = [(n, "got", g, "want", w) for n, ok, g, w in cases if not ok]
print(f"{len(cases) - len(bad)}/{len(cases)} passed", bad or "")
raise SystemExit(bool(bad))
