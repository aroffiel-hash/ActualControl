#!/usr/bin/env python3
"""BUILD-TIME ONLY: prove the fixed KEY_PMODE sequence by photographing the list after each run."""
import os, sys, time, urllib.request
import eyes

BASE = "http://192.168.1.81:8765"
MODES = ["dynamic", "standard", "natural", "movie", "filmmaker"]   # order of the on-screen list
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "pmode_runs")


# set by hand only after `touch gate.on` on the phone and an eyes.Approver is running
GATE_ARMED = "/nonexistent"


def key(name, wait=0.5):
    assert name != "KEY_ENTER" or os.path.exists(GATE_ARMED), "OK only with the gate armed"
    urllib.request.urlopen(urllib.request.Request(f"{BASE}/key/{name}", method="POST"), timeout=10).read()
    time.sleep(wait)


def select(mode):
    key("KEY_PMODE", 1.2)
    for _ in range(4):               # the list does not wrap, so this always lands on the first entry
        key("KEY_UP")
    for _ in range(MODES.index(mode)):
        key("KEY_DOWN")
    key("KEY_ENTER", 1.5)            # selects and closes the list


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for target in ["movie", "natural", "dynamic", "standard"]:
        for start in MODES:
            select(start)
            select(target)
            key("KEY_PMODE", 1.2)
            eyes.grab(os.path.join(OUT, f"{target}_from_{start}.jpg"))
            key("KEY_RETURN", 1.2)
            print(target, "from", start, flush=True)
    select("natural")                # the mode the TV was in before the test
    print("done")
