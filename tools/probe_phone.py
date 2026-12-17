#!/usr/bin/env python3
"""Can the phone be reached the way a person would reach it? Every 5 minutes for 2 hours, with the Mac
helper's hello paused and nothing else from here talking to it, three checks in this order:
  ping    ICMP: is the phone on the network at all
  tcp     connect to :8765: is something listening
  health  GET /health: is the server process answering (no TV involved)
The ping goes first, so it is the one that finds the phone asleep; tcp and health follow a woken radio.
usage: probe_phone.py LABEL"""
import os
import socket
import subprocess
import sys
import time
import urllib.request

PAUSE = os.path.expanduser("~/Library/Caches/actualcontrol/hello.pause")
HOST, PORT, SLOTS, EVERY = "192.168.1.81", 8765, 24, 300


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def ping():
    out = subprocess.run(["ping", "-c1", "-t3", HOST], capture_output=True, text=True)
    if out.returncode:
        lines = (out.stderr or out.stdout).strip().splitlines()
        raise OSError(lines[-1] if lines else "no reply")


def tcp():
    socket.create_connection((HOST, PORT), timeout=3).close()


def health():
    with urllib.request.urlopen(f"http://{HOST}:{PORT}/health", timeout=5) as r:
        return r.read().decode()


def timed(check):
    began = time.time()
    try:
        extra = check()
        return True, f"ok {1000 * (time.time() - began):.0f} ms" + (f" {extra}" if extra else "")
    except OSError as e:
        return False, f"FAILED after {1000 * (time.time() - began):.0f} ms ({type(e).__name__}: {e})"


def main(label):
    open(PAUSE, "w").close()
    failed, skipped = {"ping": [], "tcp": [], "health": []}, 0
    try:
        say(f"{label}: {SLOTS} slots, one every 5 min; first in 5 min")
        start = time.time()
        for n in range(1, SLOTS + 1):
            time.sleep(max(0, start + EVERY * n - time.time()))
            late = time.time() - start - EVERY * n
            if late >= EVERY:     # the Mac slept through this slot: one probe after waking is enough
                skipped += 1
                continue
            if late > 30:
                say(f"slot {n}: Mac was {late:.0f} s late, it may have slept")
            for name, check in (("ping", ping), ("tcp", tcp), ("health", health)):
                good, text = timed(check)
                say(f"slot {n} {name}: {text}")
                if not good:
                    failed[name].append(time.strftime("%H:%M:%S"))
        totals = ", ".join(f"{k} {len(v)} failed {v if v else ''}".strip() for k, v in failed.items())
        say(f"DONE {label}: {SLOTS - skipped} slots run, {skipped} missed; {totals}")
    finally:
        os.remove(PAUSE)


if __name__ == "__main__":
    main(sys.argv[1])
