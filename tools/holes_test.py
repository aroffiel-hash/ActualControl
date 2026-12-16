#!/usr/bin/env python3
"""Smoke test for the unfinished-download check."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import movie_share as m

with tempfile.TemporaryDirectory() as d:
    m.CACHE, m.HOLES_FILE, m.HOLES = d, os.path.join(d, "holes.json"), {}
    full, holed = os.path.join(d, "full"), os.path.join(d, "holed")
    block = os.urandom(1 << 20)
    open(full, "wb").write(block * 200 + bytes(1 << 20))          # 0.5% blank
    open(holed, "wb").write(block * 90 + bytes(10 << 20))         # 10% blank
    assert m.known_incomplete(holed) is None
    assert m.incomplete(full) == 0 and m.incomplete(holed) == 10
    assert m.known_incomplete(holed) == 10 and m.incomplete(holed, scan=False) == 10
    open(holed, "wb").write(block * 100)                          # the download finished
    os.utime(holed, (1, 1))
    assert m.known_incomplete(holed) is None and m.incomplete(holed) == 0
print("holes ok")
