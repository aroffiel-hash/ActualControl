#!/usr/bin/env python3
"""BUILD-TIME ONLY (round 6): paste-to-sound for Music mode. For each run: set the decoder, clear the queue, add a
YouTube link with play, then wait for the TV's first-sound report and print what the phone measured.
Usage: music_latency.py native|js URL [URL...]"""
import json, sys, time, urllib.request

B = "http://192.168.1.81:8765"


def cmd(o):
    req = urllib.request.Request(B + "/music/cmd", data=json.dumps(o).encode(), method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=90).read())


def state():
    return json.loads(urllib.request.urlopen(B + "/music/state", timeout=10).read())


if __name__ == "__main__":
    decoder, urls = sys.argv[1], sys.argv[2:]
    cmd({"op": "opts", "decoder": decoder})
    for url in urls:
        cmd({"op": "clear"})
        before = len(state()["latency"])
        t0 = time.time()
        r = cmd({"op": "add", "play": True, "url": url})
        row = None
        while time.time() - t0 < 90:
            s = state()
            if len(s["latency"]) > before or (s["latency"] and s["latency"][-1]["key"] in url and len(s["latency"]) >= 5 and s["latency"][-1] != (row or {})):
                row = s["latency"][-1]
                break
            time.sleep(0.5)
        time.sleep(12)
        tv = state()["tv"]
        print(json.dumps({"decoder": decoder, "url": url, "reply": r["msg"], "latency": row, "after_12s": {k: tv.get(k) for k in ("state", "t", "ahead", "dbg")}}), flush=True)
