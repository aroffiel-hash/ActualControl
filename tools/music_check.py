#!/usr/bin/env python3
"""BUILD-TIME ONLY (round 6): Music mode transport check on the real TV, through the phone server.
Plays a fresh YouTube track (uncached), then pause/play, seek, a phone file, a Mac file, next/prev and the
automatic advance at the end of a track. Prints one JSON line per step with pass/fail and the TV's own report
(state, t, underruns at segment joins). Usage: music_check.py YOUTUBE_URL"""
import json, sys, time, urllib.request

B = "http://192.168.1.81:8765"


def call(path, body=None):
    for k in range(6):            # the phone's Wi-Fi drops out for a few seconds now and then
        try:
            if body is None:
                return json.loads(urllib.request.urlopen(B + path, timeout=15).read())
            req = urllib.request.Request(B + path, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(req, timeout=60).read())
        except OSError:
            if k == 5:
                raise
            time.sleep(5)


def tv():
    return call("/music/state")["tv"]


def step(name, ok, **kw):
    print(json.dumps({"step": name, "pass": bool(ok), **kw}), flush=True)


def wait_for(pred, secs):
    end = time.time() + secs
    while time.time() < end:
        t = tv()
        if pred(t):
            return t
        time.sleep(0.5)
    return tv()


if __name__ == "__main__":
    url = sys.argv[1]
    call("/music/cmd", {"op": "clear"})
    t0 = time.time()
    call("/music/cmd", {"op": "add", "play": True, "url": url})
    s = wait_for(lambda t: t.get("state") == "playing" and (t.get("t") or 0) > 0.3, 90)
    lat = call("/music/state").get("latency") or {}
    step("fresh track plays", s.get("state") == "playing", wall_s=round(time.time() - t0, 2), latency=lat)

    time.sleep(25)                                   # crosses at least two segment joins
    s = tv()
    step("joins without underruns", s.get("under", 0) == 0, t=s.get("t"), under=s.get("under"))

    call("/music/cmd", {"op": "pause"}); time.sleep(3); a = tv(); time.sleep(3); b = tv()
    step("pause holds", a.get("state") == "paused" and abs((b.get("t") or 0) - (a.get("t") or 0)) < 0.3, t1=a.get("t"), t2=b.get("t"), state=b.get("state"))
    call("/music/cmd", {"op": "play"}); time.sleep(4); c = tv()
    step("play resumes", c.get("state") == "playing" and (c.get("t") or 0) > (b.get("t") or 0) + 2, t=c.get("t"))

    call("/music/cmd", {"op": "seek", "t": 40}); time.sleep(4); d = tv()
    step("seek to 40 s", d.get("state") == "playing" and 40 <= (d.get("t") or 0) <= 46, t=d.get("t"))

    lib = call("/music/library")
    ph = next((x for x in lib.get("phone", []) if x["name"] != "test"), (lib.get("phone") or [None])[0])
    mc = (lib.get("mac") or [None])[0]
    if ph:
        call("/music/cmd", {"op": "add", "phone": ph["key"]})
    if mc:
        call("/music/cmd", {"op": "add", "mac": mc["id"], "title": mc["name"]})
    st = call("/music/state")
    step("queue", len(st.get("queue", [])) >= 3, queue=[q.get("key") for q in st.get("queue", [])], index=st.get("index"))

    call("/music/cmd", {"op": "next"})
    e = wait_for(lambda t: t.get("state") == "playing" and t.get("key", "").startswith("ph-") and (t.get("t") or 0) > 1, 40)
    step("next: phone file plays", e.get("key", "").startswith("ph-") and e.get("state") == "playing", key=e.get("key"), t=e.get("t"))

    call("/music/cmd", {"op": "next"})
    f = wait_for(lambda t: t.get("state") == "playing" and t.get("key", "").startswith("mac-") and (t.get("t") or 0) > 1, 60)
    step("next: Mac file plays", f.get("key", "").startswith("mac-") and f.get("state") == "playing", key=f.get("key"), t=f.get("t"))

    call("/music/cmd", {"op": "prev"})
    g = wait_for(lambda t: t.get("state") == "playing" and t.get("key", "").startswith("ph-"), 40)
    step("prev: back to the phone file", g.get("key", "").startswith("ph-"), key=g.get("key"))

    call("/music/cmd", {"op": "jump", "n": 0})
    h = wait_for(lambda t: t.get("state") == "playing" and t.get("key", "").startswith("yt-") and (t.get("t") or 0) > 1, 40)
    dur = h.get("dur") or 0
    call("/music/cmd", {"op": "seek", "t": max(0, dur - 6)})
    i = wait_for(lambda t: t.get("state") == "playing" and t.get("key", "").startswith("ph-") and (t.get("t") or 0) > 0.5, 40)
    step("end of track advances to the next", i.get("key", "").startswith("ph-"), dur=dur, key=i.get("key"), t=i.get("t"))
