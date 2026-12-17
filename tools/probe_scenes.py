#!/usr/bin/env python3
"""BUILD-TIME ONLY (Phase 6b): run each ambient scene setting on the TV for 60 s and record what the scene itself
reports every 5 s (fps, JS busy %, worst frame, canvas size) plus any error, and one photo per run.
CPU is not available: this retail TV's sdb has no shell (top, ps, /proc all return nothing), so "busy" is the share
of wall time spent inside frame callbacks, measured in the page. Usage: probe_scenes.py OUT_DIR [fluid|field|all]  or  OUT_DIR runs scene:query:label ..."""
import json, os, sys, time, urllib.request
import eyes

BASE = "http://192.168.1.81:8765"
SETTLE, WINDOW = 10, 60


def post(path, body=None):
    req = urllib.request.Request(BASE + path, method="POST", data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=90).read())


def status(n=40):
    return json.loads(urllib.request.urlopen(f"{BASE}/tvapp/status?stats={n}", timeout=10).read())


def run(out, scene, q, label):
    t0 = time.time()
    reply = post(f"/ambient/{scene}", {"q": q})
    time.sleep(SETTLE)
    start = time.time()
    time.sleep(WINDOW)
    st = status()
    stats = [s for s in st["stats"] if start <= s["t"] <= time.time() and s.get("scene") == scene]
    errs = [e for e in st["errors"] if e["t"] >= t0]
    photo = os.path.join(out, f"{label}.jpg")
    try:
        eyes.grab(photo)
    except Exception as e:      # a missed photo does not spoil the numbers
        photo = f"no photo: {e}"
    fps = [s["fps"] for s in stats]
    row = {"label": label, "scene": scene, "q": q, "reply": reply.get("msg"), "samples": len(stats),
           "fps_mean": round(sum(fps) / len(fps), 1) if fps else 0, "fps_min": min(fps) if fps else 0,
           "busy_mean": round(sum(s["busy"] for s in stats) / len(stats), 1) if stats else 0,
           "worst_ms": max((s["worst"] for s in stats), default=0),
           "canvas": f'{stats[-1]["w"]}x{stats[-1]["h"]}' if stats else "", "opts": stats[-1]["opts"] if stats else {},
           "errors": [e["text"][:200] for e in errs], "photo": photo}
    print(json.dumps(row), flush=True)
    return row


if __name__ == "__main__":
    out, which = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "all")
    os.makedirs(out, exist_ok=True)
    runs = []
    if which in ("fluid", "all"):
        for fx in (0, 1):
            for sim in (64, 128, 256):
                for dye in (512, 1024):
                    runs.append(("fluid", f"sim={sim}&dye={dye}&bloom={fx}&sunrays={fx}", f"fluid_s{sim}_d{dye}_fx{fx}"))
    if which in ("field", "all"):
        for n in (10000, 50000):
            runs.append(("field", f"n={n}&field=default", f"field_default_{n // 1000}k"))
        for f in ("calm", "turbulent"):
            for n in (10000, 50000):
                runs.append(("field", f"n={n}&field={f}", f"field_{f}_{n // 1000}k"))
    if which == "runs":       # explicit list: scene:query:label ...
        runs = [tuple(r.split(":", 2)) for r in sys.argv[3:]]
    with open(os.path.join(out, "results.jsonl"), "a") as fh:
        for scene, q, label in runs:
            fh.write(json.dumps(run(out, scene, q, label)) + "\n"); fh.flush()
