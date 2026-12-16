#!/usr/bin/env python3
"""BUILD-TIME ONLY: 10 runs of POST /sound/<mode> with YouTube in front; photos of the screen after
the routine (must be clean) and of the Sound panel (must show the mode). Ends on amplify."""
import json, os, time, urllib.request
import eyes
from prove_pictures import BASE, key

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "sound_server_runs")


def post(path, wait=0):
    r = urllib.request.urlopen(urllib.request.Request(BASE + path, method="POST"), timeout=90).read()
    time.sleep(wait)
    return json.loads(r)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    post("/app/youtube", 8)
    runs = ["standard", "adaptive", "amplify", "standard", "amplify", "adaptive", "standard", "adaptive", "standard", "amplify"]
    for i, mode in enumerate(runs, 1):
        reply = post(f"/sound/{mode}", 3)
        eyes.grab(os.path.join(OUT, f"{i:02d}_{mode}_after.jpg"))
        key("KEY_MENU", 2.5); key("KEY_DOWN", 1.2); key("KEY_RIGHT", 1.5)
        eyes.grab(os.path.join(OUT, f"{i:02d}_{mode}_panel.jpg"))
        post("/app/netflix", 8); post("/app/youtube", 8)     # close Settings the same way
        print(i, mode, reply, flush=True)
