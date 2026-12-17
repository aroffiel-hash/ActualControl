#!/usr/bin/env python3
"""Checks the phone after a power-cycle. Start it BEFORE the owner cycles the phone; it waits for the phone to
go away, then times everything that has to come back by itself:
  python3 tools/reboot_check.py
Needs the phone to be unlocked once after boot (Termux:Boot cannot run before the first unlock)."""
import json, os, socket, subprocess, sys, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHONE = "192.168.1.81"
SSH = ["ssh", "-p", "8022", "-i", os.path.join(ROOT, "phone_key"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
       "-o", "HostKeyAlias=[127.0.0.1]:18022", f"u0_a209@{PHONE}"]


def ping():
    return subprocess.run(["ping", "-c1", "-t1", PHONE], capture_output=True).returncode == 0


def port(p):
    try:
        socket.create_connection((PHONE, p), timeout=2).close()
        return True
    except OSError:
        return False


def health():
    try:
        return bool(json.load(urllib.request.urlopen(f"http://{PHONE}:8765/health", timeout=3)).get("ok"))
    except Exception:
        return False


def ssh(cmd):
    r = subprocess.run(SSH + [cmd], capture_output=True, text=True, timeout=25)
    return r.stdout.strip() if r.returncode == 0 else None


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


say("waiting for the phone to go away (3 missed pings)...")
misses, start = 0, time.time()
while misses < 3:
    if time.time() - start > 900:
        sys.exit("the phone never went away: no power-cycle seen")
    misses = 0 if ping() else misses + 1
    time.sleep(1)
down = time.time()
say("phone is down. Power it on and unlock it once.")
marks = {}
need = ["ping", "port 8765", "/health", "port 8022 (tvdoor)", "ssh", "run.sh", "one server", "heartbeat"]
while len(marks) < len(need) and time.time() - down < 900:
    now = time.time() - down
    got = {"ping": ping()}
    if got["ping"]:
        got["port 8765"] = port(8765)
        got["/health"] = health()
        got["port 8022 (tvdoor)"] = port(8022)
        if got["port 8022 (tvdoor)"]:
            up = ssh("cat /proc/uptime | cut -d. -f1")
            got["ssh"] = up is not None
            if up is not None:
                marks.setdefault("uptime at that moment (s)", int(up))
                got["run.sh"] = ssh('pgrep -f "[/]tv/run\\.sh$" | wc -l') not in (None, "0")
                got["one server"] = ssh('pgrep -f "^python server.py" | wc -l') == "1"
                beat = ssh("echo $(( $(date +%s) - $(stat -c %Y tv/heartbeat.log) ))")
                got["heartbeat"] = beat is not None and int(beat) < int(up) + 5   # written since boot
    for k, ok in got.items():
        if ok and k not in marks:
            marks[k] = round(now)
            say(f"{k}: up at +{marks[k]} s after the phone went away")
    time.sleep(2)
first_ping = marks.get("ping")
print("\nRESULT (seconds after the phone stopped answering; the first number includes your power-cycle time)")
for k in need:
    t = marks.get(k)
    print(f"  {k:22} {'MISSING' if t is None else f'{t} s' + (f'  ({t - first_ping} s after the network came back)' if first_ping is not None and k != 'ping' else '')}")
if "/health" in marks and first_ping is not None:
    print("  health within 2 minutes of the network coming back:", "YES" if marks["/health"] - first_ping <= 120 else "NO")
# the camera: a still of the (off) TV against the reference, only when the phone is on USB
ref = os.path.join(ROOT, "tools", "golden", "tv_off_reference.jpg")
if subprocess.run(["adb", "devices"], capture_output=True, text=True).stdout.count("\tdevice"):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import eyes
    shot = "/tmp/reboot_check_still.jpg"
    try:
        eyes.grab(shot)
        out = subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-i", shot, "-i", ref, "-lavfi", "ssim", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        print("  camera: still taken; compare it with tools/golden/tv_off_reference.jpg (TV off, same spot):", shot, out.strip()[-80:])
    except Exception as e:
        print("  camera: FAILED:", e)
else:
    print("  camera: skipped, no USB (eyes.py needs the cable)")
