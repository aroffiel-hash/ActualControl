#!/usr/bin/env python3
"""BUILD-TIME ONLY: prove the fixed KEY_SLEEP sequence for the TV's countdown timer. Ends on Off."""
raise SystemExit("retired: sends OK without a photo check; use eyes.Approver with the server routes")
import os
import eyes
from prove_pictures import key

OPTIONS = ["off", "30", "60", "120", "180"]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "sleep_runs")


def open_list():
    key("KEY_SLEEP", 2.0)       # opens Tiempo with "Temporizador" focused
    key("KEY_ENTER", 1.5)


def close():
    key("KEY_RETURN", 1.0)
    key("KEY_RETURN", 1.0)


def select(option):
    open_list()
    for _ in range(4):
        key("KEY_UP")
    for _ in range(OPTIONS.index(option)):
        key("KEY_DOWN")
    key("KEY_ENTER", 1.5)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for i, option in enumerate(["60", "180", "30", "120", "off"]):
        select(option)
        eyes.grab(os.path.join(OUT, f"{i}_set_{option}.jpg"))
        key("KEY_RETURN", 1.5)
        eyes.grab(os.path.join(OUT, f"{i}_after_one_return.jpg"))
        key("KEY_RETURN", 1.0)
        print(option, flush=True)
