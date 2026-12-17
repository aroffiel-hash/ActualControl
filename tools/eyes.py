#!/usr/bin/env python3
"""BUILD-TIME ONLY: photograph the TV with the phone camera, straighten and save it.
The server must never import this, and no feature may depend on it.
Usage: eyes.py OUT.jpg [OUT2.jpg ...]   (needs USB/adb, Termux:API on the phone, ffmpeg)"""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = os.path.join(ROOT, "phone_key")
SSH_OPTS = ["-P", "18022", "-i", KEY, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no"]
PHONE = "u0_a209@127.0.0.1"
# Screen area in the frame scaled to 1600 px wide: (x, y, width, height). The phone lies sideways.
# Redo this if the phone or TV is moved.
SCREEN = (588, 295, 638, 1171)
# Every still comes out as a W x H frame in the coordinates the checks use (fitted once on this backend).
W, H = 1140, 660
FRAME = "scale=1231:698,crop=1140:660:47:24"
WARP = "perspective=x0=-14.1:y0=-29.0:x1=1129.2:y1=8.5:x2=-30.0:y2=686.3:x3=1124.2:y3=672.4:sense=source"   # the phone sees the screen at a slight angle


WIFI = ["-P", "8022", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "HostKeyAlias=[127.0.0.1]:18022"]


def usb():
    try:
        return "\tdevice" in subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return False


def grab(out, frame=None, screen=None):
    # With the cable: adb forward. Without it (phone on the wall charger): the Wi-Fi sshd on :8022.
    cable = usb()
    opts, host, port = (SSH_OPTS, PHONE, "18022") if cable else (WIFI, "u0_a209@192.168.1.81", "8022")
    if cable:
        subprocess.run(["adb", "forward", "tcp:18022", "tcp:8022"], check=True, capture_output=True)
    for attempt in range(3):  # Huawei tends to freeze Termux:API between shots; restarting it clears that
        if cable:
            subprocess.run(["adb", "shell", "am", "force-stop", "com.termux.api"], check=True, timeout=20)
        r = subprocess.run(["ssh", "-p", port, *opts[2:], host,
                            "mkdir -p cap && rm -f cap/eye.jpg && timeout 15 termux-camera-photo -c 0 cap/eye.jpg && test -s cap/eye.jpg"],
                           timeout=30)
        if r.returncode == 0:
            break
    else:
        raise RuntimeError("the phone camera did not answer")
    with tempfile.TemporaryDirectory() as tmp:
        raw = os.path.join(tmp, "raw.jpg")
        subprocess.run(["scp", "-q", *opts, f"{host}:cap/eye.jpg", raw], check=True, timeout=60)
        x, y, w, h = screen or SCREEN
        subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", "-i", raw, "-vf",
                        f"scale=1600:-1,crop={w}:{h}:{x}:{y},transpose=2,{frame or FRAME + ',' + WARP}", "-q:v", "2", out],
                       check=True, timeout=60)


# ---------- The OK gate: no KEY_ENTER without a passing look at the screen ----------
# Termux stills only (about 5 s each); the camera app must be closed.
import json, threading, time, urllib.request

SERVER = "http://192.168.1.81:8765"
REFS = os.path.join(ROOT, "tools", "golden", "gate_refs")


def screen():
    """A fresh still as raw RGB, W x H."""
    with tempfile.TemporaryDirectory() as tmp:
        still = os.path.join(tmp, "still.jpg")
        grab(still)
        return load(still)


def load(path):
    raw = subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                         check=True, capture_output=True, timeout=30).stdout
    assert len(raw) == W * H * 3, "unexpected frame size"
    return raw


def save(frame, path):
    subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", f"{W}x{H}", "-i", "pipe:0", "-frames:v", "1", path], input=frame, check=True, timeout=30)


def pixels(frame, box):
    x0, y0, x1, y1 = box
    for y in range(y0, y1):
        for x in range(x0, x1):
            i = (y * W + x) * 3
            yield frame[i], frame[i + 1], frame[i + 2]


def share(frame, box, test):
    hits = [test(*p) for p in pixels(frame, box)]
    return sum(hits) / len(hits)


def white(frame, box):
    return share(frame, box, lambda r, g, b: min(r, g, b) > 170) > 0.8


def blue(frame, box):
    return share(frame, box, lambda r, g, b: b > r + 40) > 0.85


def locate(frame, name, box, reach=(-40, 80, 40)):
    """Find a saved heading near box. Returns its (dx, dy) shift, or None if it is not there."""
    with open(os.path.join(REFS, name + ".mask"), "rb") as f:
        want = f.read()
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    left, right, updown = reach     # recording shifts the preview sideways by 40-50 px
    big = bytes(min(p) > 170 for p in pixels(frame, (x0 + left, y0 - updown, x1 + right, y1 + updown)))
    stride, wanted = w + right - left, int.from_bytes(want, "big")
    count = bin(wanted).count("1")
    best = (0.0, None)
    for dy in range(-updown, updown + 1, 2):
        for dx in range(left, right + 1, 2):
            start = (dy + updown) * stride + dx - left
            got = int.from_bytes(b"".join(big[start + r * stride:start + r * stride + w] for r in range(h)), "big")
            both = bin(got & wanted).count("1")
            either = count + bin(got).count("1") - both
            if either and both / either > best[0]:
                best = (both / either, (dx, dy))
    return best[1] if best[0] > 0.5 else None


def moved(box, shift):
    return box[0] + shift[0], box[1] + shift[1], box[2] + shift[0], box[3] + shift[1]


def save_title(frame, name, box):
    os.makedirs(REFS, exist_ok=True)
    with open(os.path.join(REFS, name + ".mask"), "wb") as f:
        f.write(bytes(min(p) > 170 for p in pixels(frame, box)))


CHECKS = {}     # kind -> (frame, index) -> "pass" | "fail" | "unreadable"; anything unknown fails


def verdict(expect, frame):
    kind, _, index = expect.partition(":")
    check = CHECKS.get(kind)
    return check(frame, int(index or 0)) if check else "fail"


def passes(expect, frame):
    return verdict(expect, frame) == "pass"


SOUND_TITLE = (300, 118, 405, 168)


# Every check has three outcomes: pass, fail, unreadable. Only "pass" lets an ENTER through.
# A washed-out frame must be unreadable, so brightness alone never passes: the list's structure has to be there.
OUTSIDE = [(325, 385, 700, 500), (840, 200, 990, 500)]        # blank panel that is never highlighted
# Sound menu rows, as (box holding the row's text, blank part of the row used to tell whether it is highlighted)
ROWS = [((315, 183, 775, 208), (500, 185, 640, 208)),          # Salida del sonido
        ((295, 232, 800, 256), (460, 232, 640, 256)),          # Modo de Sonido
        ((312, 278, 650, 300), (680, 278, 780, 300)),          # Wi-Fi speaker setup (dimmed)
        ((310, 325, 492, 348), (600, 325, 780, 348))]          # Configuracion experta
ITEMS = [((580, y, 745, y + 24), (739, y, 766, y + 24)) for y in (231, 278, 325)]    # the mode popup


# Developer mode dialog (Apps, 1-2-3-4-5): the highlighted control is a white box. Aceptar may only be
# pressed when it is the white one and On, Off and Cancelar are not.
DEV_BOXES = {"on": (500, 188, 720, 228), "off": (745, 192, 960, 228), "aceptar": (395, 500, 600, 538),
             "cancelar": (625, 500, 830, 538)}
DEV_TITLE = (268, 192, 445, 216)      # "Developer mode: On"


def dev_dialog(frame, which):
    if not has_text(frame, DEV_TITLE):
        return "unreadable"            # the dialog is not there (or the frame is washed out)
    if saturated(frame, list(DEV_BOXES.values())) > 0.5:
        return "unreadable"
    whites = {k: share(frame, b, lambda r, g, b_: min(r, g, b_) > 170) for k, b in DEV_BOXES.items()}
    lit = [k for k, v in whites.items() if v > 0.5]
    if lit == [which]:
        return "pass"
    return "fail" if len(lit) <= 1 else "unreadable"


CHECKS["devdialog"] = lambda frame, _i: dev_dialog(frame, "aceptar")


# Our own Phase 6 app (tv-app/): black screen, a dim clock in the middle, nothing else. Measured on real frames:
# the app gives bright 0.05, blue 0.08, clock share 0.06-0.08; Settings over it gives bright 0.44, blue 0.53;
# YouTube 0.40 / 0.54; the Apps page 0.59 / 0.72; the dark standby screen has no clock (share 0).
CLOCK_BOX = (520, 270, 720, 350)


def clock_app(frame, _i):
    px = list(pixels(frame, (0, 0, W, H)))
    bright = sum(max(p) > 140 for p in px) / len(px)
    blue = sum(p[2] > 100 for p in px) / len(px)
    clock = share(frame, CLOCK_BOX, lambda r, g, b: min(r, g, b) > 150)
    if bright > 0.9:
        return "unreadable"                    # washed out
    if bright < 0.10 and blue < 0.15 and 0.02 < clock < 0.2 and has_text(frame, CLOCK_BOX):
        return "pass"
    return "fail"


CHECKS["clockapp"] = clock_app


def reds(frame, box):
    return sorted(p[0] for p in pixels(frame, box))


def has_text(frame, box):
    values = reds(frame, box)
    middle = values[len(values) // 2]
    return sum(abs(v - middle) > 25 for v in values) / len(values) >= 0.02


def saturated(frame, boxes):
    px = [p for b in boxes for p in pixels(frame, b)]
    return sum(min(p) >= 250 for p in px) / len(px)


def mean(frame, box):
    values = reds(frame, box)
    return sum(values) / len(values)


# The camera's exposure moves with the scene behind the menu, so "dark" has no fixed number. The highlight is
# judged against the median brightness of the other rows: it must stand well clear of it, and everything that
# is not highlighted must sit below halfway between the two.
CONTRAST = 40


def is_bar(frame, at, bar, limit, side=(5, 10)):
    """The highlight itself, by shape: white just inside all of its top and bottom, darker (at most `limit`) just
    outside all four sides. Its text is not required: the camera clips the highlighted row when the scene behind
    is dark."""
    x0, y0, x1, y1 = moved(bar, at)
    inside = [(x0 + 8, y0 + 3, x1 - 8, y0 + 7), (x0 + 8, y1 - 7, x1 - 8, y1 - 3)]
    outside = [(x0 + 170, y0 - 9, x0 + 350 if x1 - x0 > 400 else x1 - 30, y0 - 5), (x0 + 30, y1 + 5, x1 - 30, y1 + 9),
               (x0 - side[1], y0 + 10, x0 - side[0], y1 - 10), (x1 + side[0], y0 + 10, x1 + side[1], y1 - 10)]
    if x1 - x0 <= 400:      # popup item: its neighbours touch it above and below
        outside[0], outside[1] = (x0 + 20, y0 - 9, x1 - 20, y0 - 5), (x0 + 20, y1 + 5, x1 - 20, y1 + 9)
    return (all(share(frame, b, lambda r, g, bl: r >= 225) > 0.95 for b in inside)
            and all(mean(frame, b) <= limit for b in outside))


def judge_rows(frame, at, rows, focus, bar, blank_area=OUTSIDE, side=(5, 10)):
    """Exactly the expected row stands out from the median of the others and is shaped like the highlight;
    every other row stays on the dim side and has its text."""
    others = [moved(blank, at) for i, (_, blank) in enumerate(rows) if i != focus]
    if saturated(frame, [moved(b, at) for b in blank_area] + others) > 0.05:
        return "unreadable"
    level = [mean(frame, moved(blank, at)) for _, blank in rows]
    rest = sorted(v for i, v in enumerate(level) if i != focus)
    median = (rest[(len(rest) - 1) // 2] + rest[len(rest) // 2]) / 2
    if not all(has_text(frame, moved(t, at)) for i, (t, _) in enumerate(rows) if i != focus):
        return "unreadable"
    if level[focus] - median < CONTRAST:
        return "fail" if max(rest) - median >= CONTRAST else "unreadable"
    limit = (median + level[focus]) / 2
    return "pass" if max(rest) <= limit and is_bar(frame, at, bar, limit, side) else "fail"


ROW_BARS = {0: (290, 171, 802, 217), 1: (290, 218, 802, 264)}
ITEM_BARS = [(570, 219 + 47 * i, 794, 266 + 47 * i) for i in range(3)]


def sound_row(frame, _index):
    at = locate(frame, "sonido", SOUND_TITLE)
    return judge_rows(frame, at, ROWS, 1, ROW_BARS[1]) if at else "fail"


def sound_value(frame, _index):
    """The read-back view: highlight parked on the row above, so the mode row is plain text."""
    at = locate(frame, "sonido", SOUND_TITLE)
    return judge_rows(frame, at, ROWS, 0, ROW_BARS[0]) if at else "fail"


def sound_list(frame, index):
    at = locate(frame, "sonido", SOUND_TITLE)
    if not at or white(frame, moved((460, 232, 540, 256), at)):     # row still white = list not open
        return "fail"
    return judge_rows(frame, at, ITEMS, index, ITEM_BARS[index])


CHECKS["sound_row"] = sound_row
CHECKS["sound_value"] = sound_value
CHECKS["sound_list"] = sound_list


# General page: seven rows at the Sound page's spacing. Used to open a submenu for reading; the rows below the
# seventh (Reiniciar) are off screen and never approved.
GENERAL_TITLE = (300, 118, 425, 168)
GENERAL_ROWS = [((315, 183 + 47 * i, 620, 208 + 47 * i), (650, 185 + 47 * i, 780, 208 + 47 * i)) for i in range(7)]


def general_row(frame, index):
    at = locate(frame, "general", GENERAL_TITLE)
    if not at or not 0 <= index < 7:
        return "fail"
    bar = (293 - 2 * index, 176 + 47 * index, 804, 222 + 47 * index)     # fitted to the bar, which the camera tilts
    return judge_rows(frame, at, GENERAL_ROWS, index, bar, blank_area=[(660, 200, 780, 350)])


CHECKS["general_row"] = general_row


# General > Ahorro de energia. Same row spacing; only the last row (auto power off) is ever opened.
ENERGY_TITLE = (310, 118, 575, 168)
ENERGY_ROWS = [((320, 183 + 47 * i, 520, 208 + 47 * i), (540, 185 + 47 * i, 610, 208 + 47 * i)) for i in range(6)]


def energy_row(frame, index):
    at = locate(frame, "energia", ENERGY_TITLE)
    if not at or index != 5:
        return "fail"
    bar = (293 - 2 * index, 176 + 47 * index, 804, 222 + 47 * index)
    return judge_rows(frame, at, ENERGY_ROWS, index, bar, blank_area=[(660, 200, 720, 300)])


CHECKS["energy_row"] = energy_row


# The auto power off list: Apagado, 4, 6, 8 horas, over the energy page.
AUTO_OFF_ITEMS = [((575, 340 + 48 * i, 670, 362 + 48 * i), (690, 340 + 48 * i, 745, 362 + 48 * i)) for i in range(4)]


def auto_off(frame, index):
    at = locate(frame, "energia", ENERGY_TITLE)
    if not at or not 0 <= index < 4:
        return "fail"
    bar = (566, 326 + 48 * index, 793, 372 + 48 * index)
    return judge_rows(frame, at, AUTO_OFF_ITEMS, index, bar, blank_area=[(540, 190, 610, 230)])


CHECKS["auto_off"] = auto_off


# Picture mode popup (KEY_PMODE). Items 0-3 sit at fixed places; the list scrolls for FILMMAKER, which is
# therefore never approved.
PICTURE_TITLE = (340, 546, 520, 580)
PICTURE_Y = (365, 414, 463, 512)
PICTURE_ROWS = [((640, y + 10, 820, y + 42), (795, y + 14, 825, y + 36)) for y in PICTURE_Y]


def picture_list(frame, index):
    at = locate(frame, "imagen", PICTURE_TITLE)
    if not at or index >= len(PICTURE_Y):
        return "fail"
    y = PICTURE_Y[index]
    return judge_rows(frame, at, PICTURE_ROWS, index, (628, y, 862, y + 50), blank_area=[], side=(2, 6))


CHECKS["picture_list"] = picture_list


# The Apps tile on the Smart Hub bar, focused (cataloguing). OK on it only opens the Apps screen.
APPS_HEADING = (254, 385, 466, 406)


def apps_tile(frame, _index):
    at = locate(frame, "apps", APPS_HEADING)
    if not at:
        return "fail"
    m = lambda b: moved(b, at)
    if saturated(frame, [m((700, 100, 1000, 220)), m((246, 560, 254, 640))]) > 0.05:
        return "unreadable"
    white_tile = all(share(frame, m(b), lambda r, g, b_: min(r, g, b_) >= 225) > 0.95
                     for b in [(150, 553, 232, 561), (147, 560, 160, 640), (222, 560, 235, 640)])
    drawn = has_text(frame, m((170, 562, 212, 600))) and has_text(frame, m((166, 613, 214, 633)))
    dark_sides = all(sum(reds(frame, m(b))) / len(reds(frame, m(b))) <= 194 for b in [(130, 560, 138, 640), (245, 560, 251, 640)])
    return "pass" if white_tile and drawn and dark_sides else "fail"


CHECKS["apps_tile"] = apps_tile


class Approver:
    """Answers the server's gate from the camera preview while the block runs."""

    def __init__(self, logdir):
        self.logdir, self.stop, self.log = logdir, threading.Event(), []

    def __enter__(self):
        os.makedirs(self.logdir, exist_ok=True)
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        time.sleep(1.5)
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(30)

    def run(self):
        while not self.stop.is_set():
            try:
                pending = json.load(urllib.request.urlopen(SERVER + "/gate", timeout=5))["pending"]
                if pending:
                    frame = screen()
                    ok = passes(pending["expect"], frame)
                    urllib.request.urlopen(urllib.request.Request(
                        f"{SERVER}/gate/{pending['id']}/{'ok' if ok else 'no'}", method="POST"), timeout=5).read()
                    name = f"{time.strftime('%H%M%S')}_{pending['expect'].replace(':', '')}_{'ok' if ok else 'REFUSED'}.jpg"
                    save(frame, os.path.join(self.logdir, name))
                    self.log.append((pending["expect"], ok))
            except Exception as e:
                self.log.append(("checker error: " + str(e), False))
            time.sleep(0.5)


if __name__ == "__main__":
    for name in sys.argv[1:] or ["tv.jpg"]:
        grab(name)
        print(name)
