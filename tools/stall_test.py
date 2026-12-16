#!/usr/bin/env python3
"""Reproduce 12:10: with the TV off, ask the phone to wake it and, while the wake loop runs,
time /health, /state and /key/KEY_MUTE, each in its own thread so one stall cannot hide another.
Only run when the owner says the TV is free. Afterwards it mutes the TV and puts it back in standby.
usage: stall_test.py [--no-wake]   (--no-wake: time the three calls only, no power on/off; for a fake TV)"""
import json
import os
import sys
import threading
import time
import urllib.request

URL = os.environ.get("TV_SERVER", "http://192.168.1.81:8765")
SECONDS = float(os.environ.get("STALL_SECONDS", 45))
CALLS = (("health", "GET", "/health"), ("state", "GET", "/state"), ("mute", "POST", "/key/KEY_MUTE"))


def call(method, path):
    began = time.time()
    try:
        req = urllib.request.Request(URL + path, method=method)
        with urllib.request.urlopen(req, timeout=90) as r:
            answer = json.load(r)
    except (OSError, ValueError) as e:
        answer = {"ok": False, "msg": f"{type(e).__name__}: {e}"}
    return time.time() - began, answer


def main(wake):
    if wake:
        power = call("GET", "/state")[1].get("power")
        if power not in ("standby", "unreachable"):     # this set drops off the network within 2 min of power-off
            sys.exit(f"not run: the TV is '{power}', it has to be off")
        print(f"TV before: {power}", flush=True)
    start, times = time.time(), {name: [] for name, _, _ in CALLS}

    def loop(name, method, path):
        while time.time() - start < SECONDS:
            at = time.time() - start
            took, answer = call(method, path)
            times[name].append(took)
            detail = " ".join(f"{k}={answer[k]}" for k in ("ok", "msg", "power", "waking") if k in answer)
            print(f"{at:6.1f}s {name:6} {took * 1000:7.0f} ms  {detail}", flush=True)
            time.sleep(1)

    if wake:
        print("power on:", call("POST", "/power/on?mute=1")[1].get("msg"), flush=True)
    threads = [threading.Thread(target=loop, args=c) for c in CALLS]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        if wake:
            print("mute:", call("POST", "/mute/on")[1].get("msg"))
            print("power off:", call("POST", "/power/off")[1].get("msg"))
    for name, took in times.items():
        print(f"{name}: {len(took)} calls, slowest {max(took) * 1000:.0f} ms")


if __name__ == "__main__":
    main("--no-wake" not in sys.argv)
