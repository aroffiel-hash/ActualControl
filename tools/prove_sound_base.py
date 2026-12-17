#!/usr/bin/env python3
"""BUILD-TIME ONLY: 5 runs of POST /sound/<mode> with YouTube in front, the menu now closed by switching to our own
app (tv-app/). Every ENTER the server sends goes through the photo gate. After each run: REST says our app is installed
and was launched (running), YouTube is back in front, and a photo of the Sound panel shows the mode. Ends on standard."""
import json, os, subprocess, time, urllib.request
import eyes
from prove_pictures import BASE, key

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "sound_base_runs")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SSH = ["ssh", "-p", "8022", "-i", os.path.join(ROOT, "phone_key"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
       "-o", "HostKeyAlias=[127.0.0.1]:18022", "u0_a209@192.168.1.81"]


def post(path, wait=0):
    r = urllib.request.urlopen(urllib.request.Request(BASE + path, method="POST"), timeout=120).read()
    time.sleep(wait)
    return json.loads(r)


def phone(cmd):
    return subprocess.run(SSH + [cmd], capture_output=True, text=True, timeout=30).stdout.strip()


def tv_app(app_id):
    return json.loads(urllib.request.urlopen(f"http://192.168.1.84:8001/api/v2/applications/{app_id}", timeout=5).read())


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    phone("touch tv/gate.on")
    try:
        with eyes.Approver(os.path.join(OUT, "gate")):
            post("/app/youtube", 8)
            for i, mode in enumerate(["adaptive", "standard", "amplify", "standard", "adaptive"], 1):
                t0 = time.time()
                reply = post(f"/sound/{mode}", 3)
                state = json.load(urllib.request.urlopen(BASE + "/state", timeout=5))
                eyes.grab(os.path.join(OUT, f"{i:02d}_{mode}_after.jpg"))
                key("KEY_MENU", 2.5); key("KEY_DOWN", 1.2); key("KEY_RIGHT", 1.5)
                eyes.grab(os.path.join(OUT, f"{i:02d}_{mode}_panel.jpg"))
                phone("curl -s -m8 -X POST http://192.168.1.84:8001/api/v2/applications/TvRmtBase1.Base >/dev/null")   # close Settings the same way
                time.sleep(4)
                post("/app/youtube", 8)
                print(i, mode, "took %.0f s" % (time.time() - t0), reply, "front:", state.get("app_key"),
                      "base app:", tv_app("TvRmtBase1.Base").get("running"), flush=True)
    finally:
        phone("rm -f tv/gate.on")
