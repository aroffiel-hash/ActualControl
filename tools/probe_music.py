#!/usr/bin/env python3
"""BUILD-TIME ONLY (round 6): every music visualizer on the TV with the same track at the same moment.
For each visualizer/preset: automatic changes off, switch, seek to SEEK s, measure fps and JS busy over the next
WINDOW s from the scene's own 5 s reports, then one eyes.py photo of the panel (so every photo is at SEEK + WINDOW s).
Usage: probe_music.py OUT_DIR [vis:preset ...]   (default: all of them)"""
import json, os, sys, time, urllib.request
import eyes

B = "http://192.168.1.81:8765"
SEEK, WINDOW = 30, 16


def retry(fn):
    for k in range(6):          # the phone's Wi-Fi drops out for a few seconds now and then
        try:
            return fn()
        except OSError:
            if k == 5:
                raise
            time.sleep(5)


def cmd(o):
    req = urllib.request.Request(B + "/music/cmd", data=json.dumps(o).encode(), method="POST")
    return retry(lambda: json.loads(urllib.request.urlopen(req, timeout=60).read()))


def get(path):
    return retry(lambda: json.loads(urllib.request.urlopen(B + path, timeout=10).read()))


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    vis = get("/music/state")["visualizers"]
    runs = sys.argv[2:] or [f"{m}:{i}" for m, ps in vis.items() for i in range(len(ps))]
    cmd({"op": "opts", "rotate": 0, "beat": False, "overlay": False})
    for r in runs:
        m, i = r.split(":")
        cmd({"op": "vis", "name": m, "preset": int(i)})
        time.sleep(2)
        cmd({"op": "seek", "t": SEEK})
        start = time.time()
        time.sleep(WINDOW)
        st = get(f"/tvapp/status?stats=20")
        rows = [s for s in st["stats"] if s["t"] >= start + 4 and s.get("opts", {}).get("vis") == m]
        tv = get("/music/state")["tv"]
        safe = "".join(ch for ch in vis[m][int(i)] if ch.isascii() and ch.isalnum())[:40]
        photo = os.path.join(out, f"{m}_{i}_{safe}.jpg")
        try:
            eyes.grab(photo)
        except Exception as e:
            photo = f"no photo: {e}"
        fps = [x["fps"] for x in rows]
        print(json.dumps({"vis": m, "preset": vis[m][int(i)], "fps": round(sum(fps) / len(fps), 1) if fps else None, "fps_min": min(fps) if fps else None,
                          "busy": round(sum(x["busy"] for x in rows) / len(rows), 1) if rows else None, "canvas": f'{rows[-1]["w"]}x{rows[-1]["h"]}' if rows else "",
                          "t_at_photo": tv.get("t"), "state": tv.get("state"), "errors": [e["text"][:120] for e in st["errors"] if e["t"] >= start], "photo": photo}), flush=True)
