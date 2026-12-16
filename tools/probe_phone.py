#!/usr/bin/env python3
"""Can the phone be reached the way a person would reach it? One TCP connect to the remote every
5 minutes for 2 hours, with the Mac helper's hello paused and nothing else from here talking to it.
usage: probe_phone.py LABEL"""
import os
import socket
import sys
import time

PAUSE = os.path.expanduser("~/Library/Caches/tvremote/hello.pause")


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


open(PAUSE, "w").close()
failed, skipped = [], 0
try:
    say(f"{sys.argv[1]}: 24 probes, one every 5 min; first in 5 min")
    start = time.time()
    for n in range(1, 25):
        time.sleep(max(0, start + 300 * n - time.time()))
        late = time.time() - start - 300 * n
        if late >= 300:       # the Mac slept through this slot: one probe after waking is enough
            skipped += 1
            continue
        began = time.time()
        try:
            socket.create_connection(("192.168.1.81", 8765), timeout=3).close()
            result = f"ok {1000 * (time.time() - began):.0f} ms"
        except OSError as e:
            result = f"FAILED ({type(e).__name__}: {e})"
            failed.append(time.strftime("%H:%M:%S"))
        say(f"probe {n}: {result}" + (f"  (Mac was {late:.0f} s late, it may have slept)" if late > 30 else ""))
    say(f"DONE {sys.argv[1]}: {len(failed)} of {24 - skipped} failed, {skipped} slots missed", failed or "")
finally:
    os.remove(PAUSE)
