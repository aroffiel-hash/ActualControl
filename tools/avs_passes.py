#!/usr/bin/env python3
"""BUILD-TIME ONLY. Count the work in a webvs preset: full-screen passes (every trans effect, every buffer restore,
every effect list blended onto its parent) and drawn layers (scopes, texers, particles), recursively.
Usage: avs_passes.py PRESET.json [...]   -> "passes layers points name" per file"""
import json, re, sys

TRANS = {"DynamicMovement", "Convolution", "ColorMap", "FadeOut", "Invert", "Mirror", "Mosaic", "UniqueTone",
         "ChannelShift", "ColorClip"}
DRAW = {"SuperScope", "Texer", "MovingParticle", "Picture", "ClearScreen"}


POINTS = [0]


def count(n):
    p = d = 0
    for c in n.get("components", []):
        t = c.get("type")
        if t in TRANS:
            p += 1
        elif t == "BufferSave":
            p += c.get("action") != "SAVE"
        elif t in DRAW:
            d += 1
            if t in ("SuperScope", "Texer"):        # points per frame, as far as a plain "n=<number>" says
                code = " ".join((c.get("code") or {}).values())
                ns = [float(x) for x in re.findall(r"(?:^|[;\n])n=([0-9.]+)", code)]
                POINTS[0] += int(max(ns)) if ns else 0
        elif t == "EffectList":
            a, b = count(c)
            p += a + (c.get("output") not in ("REPLACE", "IGNORE", None)) + (c.get("input") not in ("IGNORE", None))
            d += b
    return p, d


if __name__ == "__main__":
    for f in sys.argv[1:]:
        j = json.load(open(f))
        POINTS[0] = 0
        a, b = count(j)
        print(a, b, POINTS[0], (j.get("meta") or {}).get("name", f))
