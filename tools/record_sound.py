#!/usr/bin/env python3
"""BUILD-TIME ONLY: record the phone's camera preview while the sound route runs, then cut one frame
just before each following key. Camera app must be open in video mode (not recording).
Usage: record_sound.py FIRST_RUN mode [mode ...]"""
import os, subprocess, sys, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "tools", "golden", "sound_frames")
SSH = ["-i", os.path.join(ROOT, "phone_key"), "-o", "BatchMode=yes"]
PHONE = "u0_a209@127.0.0.1"
CROP = "crop=1220:640:425:145,scale=480:-1"
RECORD = "input tap 540 1975"      # the shutter button, camera app in video mode


def sh(*a, **k):
    return subprocess.run(list(a), check=True, capture_output=True, text=True, timeout=120, **k).stdout


def app(name, wait):
    urllib.request.urlopen(urllib.request.Request(f"http://192.168.1.81:8765/app/{name}", method="POST"), timeout=20).read()
    time.sleep(wait)


os.makedirs(OUT, exist_ok=True)
sh("adb", "forward", "tcp:18022", "tcp:8022")
sh("scp", "-q", "-P", "18022", *SSH, os.path.join(ROOT, "tools", "phone_route.py"), f"{PHONE}:phone_route.py")
for n, mode in enumerate(sys.argv[2:], int(sys.argv[1])):
    sh("adb", "shell", "touch /sdcard/.tvmarker; " + RECORD)
    time.sleep(1.5)
    log = sh("ssh", "-p", "18022", *SSH, PHONE, f"python phone_route.py {mode}")
    time.sleep(1.0)
    stopped = float(sh("adb", "shell", "date +%s.%N; " + RECORD))
    time.sleep(3.0)
    # only the clip made just now: newer than the marker
    new = sh("adb", "shell", "find /sdcard/DCIM/Camera -newer /sdcard/.tvmarker -name 'VID_*.mp4'").split()
    assert len(new) == 1, new
    video = os.path.join(OUT, f"{n:02d}_{mode}.mp4")
    sh("adb", "pull", new[0], video)
    sh("adb", "shell", f"rm {new[0]} /sdcard/.tvmarker")
    dur = float(sh("/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video))
    t0 = stopped + 0.1 - dur                       # phone clock at the first frame
    rows = [l.split(None, 4) for l in log.splitlines()]
    frames = []
    for i, row in enumerate(rows):
        at = (float(rows[i + 1][0]) if i + 1 < len(rows) else float(row[1]) + 1.4) - t0 - 0.15
        frame = os.path.join(OUT, f"{n:02d}_{mode}_k{i:02d}.jpg")
        sh("/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", video, "-frames:v", "1", "-vf", CROP, frame)
        frames.append(frame)
    with open(os.path.join(OUT, f"{n:02d}_{mode}.log"), "w") as f:
        f.write(log)
    cols = 5
    inputs = [x for fr in frames for x in ("-i", fr)]
    layout = "|".join(f"{(i % cols) * 480}_{(i // cols) * 252}" for i in range(len(frames)))
    scale = "".join(f"[{i}]scale=480:252[v{i}];" for i in range(len(frames)))
    sh("/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
       scale + "".join(f"[v{i}]" for i in range(len(frames))) + f"xstack=inputs={len(frames)}:layout={layout}:fill=black",
       "-frames:v", "1", os.path.join(OUT, f"{n:02d}_{mode}_sheet.jpg"))
    print(n, mode, "keys:", len(rows), "replies not ok:", [r[3] for r in rows if r[4] != "ok"], flush=True)
    app("netflix", 9); app("youtube", 9)          # Home-free close
