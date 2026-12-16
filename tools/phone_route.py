# Runs on the phone (Termux): the sound route with the app's own pauses, logging phone time per key.
import json, sys, time, urllib.request
MODES = ["standard", "adaptive", "amplify"]
idx = MODES.index(sys.argv[1])
ROUTE = [("KEY_MENU", 2.5), ("KEY_DOWN", 1.2), ("KEY_RIGHT", 1.2)] + [("KEY_UP", .5)] * 4 + \
        [("KEY_DOWN", 1.2), ("KEY_ENTER", 1.5)] + [("KEY_UP", .5)] * 3 + [("KEY_DOWN", .5)] * idx + [("KEY_ENTER", 1.5)]
for key, pause in ROUTE:
    sent = time.time()
    r = json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:8765/key/{key}", method="POST"), timeout=20))
    print(f"{sent:.3f} {time.time():.3f} {pause} {key} {r.get('msg')}", flush=True)
    time.sleep(pause)
