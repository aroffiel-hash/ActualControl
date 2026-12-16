#!/usr/bin/env python3
"""BUILD-TIME ONLY: show that KEY_MENU from Gallery opens the same Settings window, and KEY_SLEEP the same
timer list, by photo. Sends no OK and changes no setting. It changes nothing on the phone.
The route stays off even on a pass: see the note on OVER_GALLERY in server.py. Takes over the TV for about a minute and then reopens the app that was in front."""
import os, subprocess, sys, time, urllib.request, json
import eyes

GALLERY = "3201710015037"
OUT = os.path.join(eyes.ROOT, "tools", "golden", "gallery")


def post(path, wait):
    r = json.load(urllib.request.urlopen(urllib.request.Request(eyes.SERVER + path, method="POST"), timeout=60))
    time.sleep(wait)
    return r


def state():
    return json.load(urllib.request.urlopen(eyes.SERVER + "/state", timeout=10))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    before = state()["app_key"] or "youtube"
    subprocess.run(["adb", "shell", "input", "keyevent", "KEYCODE_HOME"], check=True)
    gallery = lambda: urllib.request.urlopen(urllib.request.Request(
        f"http://192.168.1.84:8001/api/v2/applications/{GALLERY}", method="POST"), timeout=5).read()
    gallery(); time.sleep(6)
    post("/key/KEY_MENU", 2.5); post("/key/KEY_DOWN", 1.2); post("/key/KEY_RIGHT", 1.2)
    for _ in range(4):
        post("/key/KEY_UP", 0.5)
    time.sleep(1.5)
    eyes.grab(os.path.join(OUT, "menu.jpg"))
    menu = eyes.verdict("sound_value", eyes.load(os.path.join(OUT, "menu.jpg")))
    post(f"/app/{before}", 8)
    gallery(); time.sleep(6)
    post("/key/KEY_SLEEP", 2.5)
    eyes.grab(os.path.join(OUT, "sleep.jpg"))
    post(f"/app/{before}", 8)
    eyes.grab(os.path.join(OUT, "after.jpg"))
    print("Settings from Gallery:", menu, "| look at sleep.jpg and after.jpg in", OUT)
    sys.exit(0 if menu == "pass" else 1)
