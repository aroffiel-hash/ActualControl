#!/usr/bin/env python3
"""BUILD-TIME ONLY: each picture mode once through POST /picture/<mode>, photo of the list after. Ends on natural."""
import os
import eyes
from prove_pictures import key
from prove_sound_server import post

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "picture_server_runs")
os.makedirs(OUT, exist_ok=True)
for mode in ["movie", "dynamic", "standard", "filmmaker", "natural"]:
    reply = post(f"/picture/{mode}", 2)
    key("KEY_PMODE", 1.5)
    eyes.grab(os.path.join(OUT, f"{mode}.jpg"))
    key("KEY_RETURN", 1.5)
    print(mode, reply, flush=True)
