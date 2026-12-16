#!/usr/bin/env python3
"""BUILD-TIME ONLY: ten runs of POST /sound/<mode> with every OK photo-checked, then an independent
read-back: reopen the Sound menu with arrows only, take a full-resolution Termux still of the focused
row and read it with tesseract. Stills stay in tools/golden/sound_end/ for a person to check too.
Outcomes: pass, fail (another mode read), unreadable. Usage: sound_set.py NAME mode ..."""
import json, os, re, subprocess, sys, time, urllib.request
import eyes, end_state

OUT = os.path.join(eyes.ROOT, "tools", "golden", "sound_end")
GATELOG = os.path.join(eyes.ROOT, "cap", "gatelog")


def adb(*a):
    subprocess.run(["adb", "shell", *a], check=True, capture_output=True, timeout=30)


def post(path, wait=0):
    r = json.load(urllib.request.urlopen(urllib.request.Request(eyes.SERVER + path, method="POST"), timeout=150))
    time.sleep(wait)
    return r


def read_back(still):
    """Over Netflix, so nothing autoplays behind the menu: open Sound with arrows only, photograph the row."""
    post("/app/netflix", 8)
    post("/key/KEY_MENU", 2.5); post("/key/KEY_DOWN", 1.2); post("/key/KEY_RIGHT", 1.2)
    for _ in range(4):
        post("/key/KEY_UP", 0.5)
    time.sleep(1.5)                                 # highlight stays on the top row: mode row is plain text
    eyes.grab(still)
    post("/app/youtube", 8)      # close the menu by switching apps


def judge(still, want):
    """The photo must show the Sound menu with only the top row highlighted; then read the mode row."""
    frame = eyes.load(still)
    if eyes.verdict("sound_value", frame) != "pass":
        return "unreadable", []
    dx, dy = eyes.locate(frame, "sonido", eyes.SOUND_TITLE)
    png = still + ".ocr.png"
    subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", "-i", still, "-vf",
                    f"crop=505:36:{295 + dx}:{226 + dy},scale=iw*3:-1,format=gray,negate,pad=iw+40:ih+40:20:20:white",
                    "-update", "1", png], check=True)
    text = subprocess.run(["/opt/homebrew/bin/tesseract", png, "-", "--psm", "7"],
                          capture_output=True, text=True, timeout=60).stdout.lower()
    os.remove(png)
    seen = {m for m, pat in end_state.MODES.items() if re.search(pat, text)}
    if not seen:
        return "unreadable", []
    return ("pass" if seen == {want} else "fail"), sorted(seen)


if __name__ == "__main__":
    name, modes = sys.argv[1], sys.argv[2:]
    os.makedirs(OUT, exist_ok=True)
    adb("input", "keyevent", "KEYCODE_HOME")      # the camera app would block Termux stills
    post("/app/youtube", 8)
    for n, mode in enumerate(modes, 1):
        with eyes.Approver(GATELOG) as a:
            reply = post(f"/sound/{mode}")
        time.sleep(2)
        still = os.path.join(OUT, f"{name}_{n:02d}_{mode}.jpg")
        read_back(still)
        print(n, mode, "reply", reply["msg"], "| checks", a.log, "| read-back", *judge(still, mode), flush=True)
