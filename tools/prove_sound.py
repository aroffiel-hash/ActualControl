#!/usr/bin/env python3
"""BUILD-TIME ONLY: prove the fixed menu route for sound mode (no direct key exists). Ends on amplify."""
raise SystemExit("retired: sends OK without a photo check; use eyes.Approver with the server routes")
import os
import eyes
from prove_pictures import key

MODES = ["standard", "adaptive", "amplify"]     # order of the on-screen list
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "sound_runs")


def select(mode, photo=None):
    key("KEY_MENU", 2.5)              # opens Settings over the current app, "Imagen" selected
    key("KEY_DOWN")                   # sidebar: Sonido
    key("KEY_RIGHT", 1.2)
    for _ in range(4):
        key("KEY_UP", 0.4)
    key("KEY_DOWN")                   # row: Modo de Sonido
    key("KEY_ENTER", 1.5)
    for _ in range(3):
        key("KEY_UP", 0.4)
    for _ in range(MODES.index(mode)):
        key("KEY_DOWN")
    key("KEY_ENTER", 1.5)
    if photo:
        eyes.grab(photo)
    key("KEY_RETURN", 1.0)            # panel -> sidebar
    key("KEY_RETURN", 1.5)            # sidebar -> Smart Hub bar
    key("KEY_HOME", 2.5)              # close the bar


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for target in MODES:
        for start in MODES:
            select(start)
            select(target, os.path.join(OUT, f"{target}_from_{start}.jpg"))
            eyes.grab(os.path.join(OUT, f"{target}_from_{start}_closed.jpg"))
            print(target, "from", start, flush=True)
    select("amplify")
    print("done")
