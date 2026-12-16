#!/usr/bin/env python3
"""Smoke test for the idle-off rule with a fake TV; never touches the real one."""
import tempfile
from ui_shots import load_server

server = load_server(tempfile.mkdtemp())
tv = {"power": "on", "volume": 10, "transport": "STOPPED", "visible": None, "off": 0}
server.power_state = lambda: tv["power"]
server.get_state = lambda: (True, {"volume": tv["volume"], "muted": False})
server.movie_ctl.position = lambda: (tv["transport"], 0, 0)
server.app_visible = lambda i: i == tv["visible"]
server.power_off = lambda: (tv.__setitem__("off", tv["off"] + 1) or True, "TV is off")
server.CONFIG["idle_off_minutes"] = 90


def run(minutes, **change):
    """Start fresh, apply a change halfway, and report whether the TV was turned off."""
    tv.update(power="on", volume=10, transport="STOPPED", visible=None, off=0)
    server.IDLE.update(since=0, sound=None)
    for m in range(minutes + 1):
        if m == minutes // 2:
            tv.update(change)
        server.idle_step(m * 60)
    return tv["off"] > 0


youtube = server.apps()["youtube"][1]
cases = [("idle 89 min", run(89), False), ("idle 91 min", run(91), True),
         ("movie playing", run(120, transport="PLAYING"), False), ("movie paused", run(120, transport="PAUSED_PLAYBACK"), False),
         ("YouTube on screen", run(120, visible=youtube), False), ("Xbox on screen", run(120, visible="3202203026799"), False),
         ("volume changed halfway", run(120, volume=14), False), ("TV already off", run(120, power="standby"), False)]
server.CONFIG["idle_off_minutes"] = 0
cases.append(("set to never", run(600), False))


def silent(_):
    raise OSError("no answer")


server.CONFIG["idle_off_minutes"] = 90
server.app_visible = silent
try:
    run(120)
except OSError:
    pass
cases.append(("apps not answering", tv["off"] > 0, False))
bad = [name for name, got, want in cases if got != want]
print(f"{len(cases) - len(bad)}/{len(cases)} passed", bad or "")
raise SystemExit(bool(bad))
