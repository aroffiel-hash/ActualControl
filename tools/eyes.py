#!/usr/bin/env python3
"""BUILD-TIME ONLY: photograph the TV with the phone camera, straighten and save it.
The server must never import this, and no feature may depend on it.
Usage: eyes.py OUT.jpg [OUT2.jpg ...]   (needs USB/adb, Termux:API on the phone, ffmpeg)"""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = os.path.join(ROOT, "phone_key")
SSH_OPTS = ["-P", "18022", "-i", KEY, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no"]
PHONE = "u0_a209@127.0.0.1"
# Screen area in the frame scaled to 1600 px wide: (x, y, width, height). The phone lies sideways.
# Redo this if the phone or TV is moved.
SCREEN = (560, 565, 630, 1105)


def grab(out):
    subprocess.run(["adb", "forward", "tcp:18022", "tcp:8022"], check=True, capture_output=True)
    for attempt in range(3):  # Huawei tends to freeze Termux:API between shots; restarting it clears that
        subprocess.run(["adb", "shell", "am", "force-stop", "com.termux.api"], check=True, timeout=20)
        r = subprocess.run(["ssh", "-p", "18022", *SSH_OPTS[2:], PHONE,
                            "mkdir -p cap && rm -f cap/eye.jpg && timeout 15 termux-camera-photo -c 0 cap/eye.jpg && test -s cap/eye.jpg"],
                           timeout=30)
        if r.returncode == 0:
            break
    else:
        raise RuntimeError("the phone camera did not answer")
    with tempfile.TemporaryDirectory() as tmp:
        raw = os.path.join(tmp, "raw.jpg")
        subprocess.run(["scp", "-q", *SSH_OPTS, f"{PHONE}:cap/eye.jpg", raw], check=True, timeout=60)
        x, y, w, h = SCREEN
        subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", "-i", raw, "-vf",
                        f"scale=1600:-1,crop={w}:{h}:{x}:{y},transpose=2,scale=960:-1", "-q:v", "3", out],
                       check=True, timeout=60)


if __name__ == "__main__":
    for name in sys.argv[1:] or ["tv.jpg"]:
        grab(name)
        print(name)
