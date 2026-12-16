#!/usr/bin/env python3
"""BUILD-TIME ONLY: POST /preset/movie N times, every OK photo-checked, then read back sound, picture,
volume and app; restore sound Amplificar, picture Natural, volume 15 muted between runs. Netflix is in
front throughout, so the moment the preset unmutes there is nothing audible."""
import os, subprocess, sys, time, json, urllib.request
import eyes, sound_set
from sound_set import post, OUT, GATELOG

HERE = os.path.dirname(os.path.abspath(__file__))


def state():
    return json.load(urllib.request.urlopen(eyes.SERVER + "/state", timeout=10))


def netflix_only():
    subprocess.run([os.path.join(HERE, "ytclose.sh")], check=True, timeout=60)
    post("/app/netflix", 8)


def sound_photo(path):
    post("/key/KEY_MENU", 2.5); post("/key/KEY_DOWN", 1.2); post("/key/KEY_RIGHT", 1.2)
    for _ in range(4):
        post("/key/KEY_UP", 0.5)
    time.sleep(1.5)
    eyes.grab(path)
    post("/app/youtube", 8)


def picture_photo(path, mode_index):
    post("/key/KEY_PMODE", 1.5)                     # opens on the current mode
    eyes.grab(path)
    post("/key/KEY_RETURN", 2)
    return eyes.verdict(f"picture_list:{mode_index}", eyes.load(path))


def approved(path):
    with eyes.Approver(GATELOG) as a:
        reply = post(path)
    return reply["msg"], a.log


if __name__ == "__main__":
    for n in range(1, int(sys.argv[1]) + 1):
        netflix_only()
        reply, checks = approved("/preset/movie")
        post("/mute/on")
        time.sleep(3)
        s = state()
        print(n, "preset:", reply, "| checks", checks, "| app", s["app"], "volume", s["volume"], flush=True)
        still = os.path.join(OUT, f"preset{n}_sound.jpg")
        sound_photo(still)
        netflix_only()
        print(n, "sound", *sound_set.judge(still, "adaptive"),
              "| picture Pelicula", picture_photo(os.path.join(OUT, f"preset{n}_picture.jpg"), 3), flush=True)
        post("/volume/15"); post("/mute/on")          # SetVolume unmutes this TV
        print(n, "restore:", *approved("/sound/amplify"), *approved("/picture/natural"), flush=True)
    netflix_only()
    still = os.path.join(OUT, "preset_end_sound.jpg")
    sound_photo(still)
    netflix_only()
    s = state()
    print("end: sound", *sound_set.judge(still, "amplify"), "| picture Natural",
          picture_photo(os.path.join(OUT, "preset_end_picture.jpg"), 2), "| volume", s["volume"], "muted", s["muted"])
