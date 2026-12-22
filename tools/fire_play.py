"""Play a film from this Mac on the Fire TV Stick in VLC, with subtitles, over adb (network debugging).

  .venv/bin/python tools/fire_play.py FILM [SUBTITLES] [--fire 192.168.2.100] [--mode subtitles_location|item_location|burn]
                                          [--from SECONDS] [--resume|--no-resume]

- Serves the film (and the subtitle file) from this Mac on its current en0 address, port 8768, with Range
  (VLC seeks with Range requests) and CORS. Every request is logged, so you can see whether VLC fetched the .srt.
- Subtitles: SUBTITLES if given, else the first text subtitle stream of FILM extracted to .srt with ffmpeg
  (no re-encoding), copied onto the Fire TV (VLC's own folder) and given to VLC as subtitles_location = that path.
  VLC 3.7.1 reads subtitles_location as a path on the device, never as a URL; item_location must be a Parcelable
  Uri, which `am start` can't send. Both URL forms are kept as --mode options for the record.
  --mode burn re-encodes with the subtitles drawn into the picture (ffmpeg-full + VideoToolbox, ~6 min for 2 h
  at 720p), for when the extras don't work.
- Keys while it plays (in a terminal): space = pause/play, left/right = 10 s back/forward, q = stop.
  Without a terminal (stdin not a tty) the same as lines: pause | left | right | q
- On stop the position goes to ~/Library/Caches/actualcontrol/fire_positions.json; the next play of the same
  file asks whether to resume (or --resume / --no-resume).
Never touches the TV volume.
"""
import argparse, hashlib, json, os, re, select, subprocess, sys, termios, threading, time, tty
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cast_movie import Files, my_ip, TEXT_SUBS, to_utf8      # Range + CORS server, UTF-8 fix for old .srt

FF = "/opt/homebrew/bin/"
FFFULL = "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"          # the one with the subtitles (libass) filter
CACHE = os.path.expanduser("~/Library/Caches/actualcontrol")
POSITIONS = os.path.join(CACHE, "fire_positions.json")
PORT = 8768                     # 8767 is movie_share.py (ActualControl's Mac helper)
VLC = "org.videolan.vlc"
ACTIVITY = VLC + "/.gui.video.VideoPlayerActivity"
LOG = []


class LoggedFiles(Files):
    def log_message(self, fmt, *args):
        LOG.append((time.strftime("%H:%M:%S"), self.command, self.path, self.headers.get("Range", "")))


def adb(fire, *args, timeout=20):
    r = subprocess.run(["adb", "-s", f"{fire}:5555", *args], capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip()


def connect(fire):
    out = subprocess.run(["adb", "connect", f"{fire}:5555"], capture_output=True, text=True, timeout=20).stdout
    state = subprocess.run(["adb", "-s", f"{fire}:5555", "get-state"], capture_output=True, text=True).stdout.strip()
    if state != "device":
        sys.exit(f"Fire TV at {fire} is not usable over adb ({out.strip()} / {state or 'no state'}). "
                 "If it says unauthorized, accept 'Allow USB debugging?' on the TV.")


def vlc_state(fire):
    """(state, position seconds now) of VLC's media session, or (None, None). state: 3 playing, 2 paused."""
    dump = adb(fire, "shell", "dumpsys media_session")
    up_ms = float(adb(fire, "shell", "cat /proc/uptime").split()[0]) * 1000
    block = re.search(r"package=" + re.escape(VLC) + r"(.*?)(?:\n\s*package=|\Z)", dump, re.S)
    if not block:
        return None, None
    m = re.search(r"state=PlaybackState \{state=(\d+), position=(-?\d+).*?speed=([\d.]+), updated=(\d+)", block[1])
    if not m:
        return None, None
    state, pos, speed, upd = int(m[1]), int(m[2]), float(m[3]), int(m[4])
    if pos < 0:
        return state, None
    now = pos + (up_ms - upd) * speed if state == 3 else pos
    return state, now / 1000


def film_key(path):
    st = os.stat(path)
    return hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}".encode()).hexdigest()[:16]


def load_positions():
    try:
        with open(POSITIONS) as f:
            return json.load(f)
    except Exception:
        return {}


def save_position(path, secs):
    pos = load_positions()
    if secs is None:
        return
    dur = length(path)
    if dur and secs > dur - 120:          # near the end: finished, forget it
        pos.pop(film_key(path), None)
    elif secs > 30:
        pos[film_key(path)] = {"file": os.path.basename(path), "pos": round(secs, 1), "at": int(time.time())}
    os.makedirs(CACHE, exist_ok=True)
    with open(POSITIONS, "w") as f:
        json.dump(pos, f, indent=1)


def length(path):
    out = subprocess.run([FF + "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return None


def subtitle_file(film, sub):
    """An .srt (UTF-8) for VLC: the given file, or the film's first text subtitle stream."""
    os.makedirs(os.path.join(CACHE, "fire"), exist_ok=True)
    out = os.path.join(CACHE, "fire", film_key(film) + ".srt")
    if sub:
        src = to_utf8(sub) if sub.lower().endswith(".srt") else sub
        subprocess.run([FF + "ffmpeg", "-v", "error", "-y", "-i", src, "-f", "srt", out], check=True)
        return out, f"from {os.path.basename(sub)}"
    info = json.loads(subprocess.run([FF + "ffprobe", "-v", "error", "-of", "json", "-show_streams", film],
                                     capture_output=True, text=True, check=True).stdout)
    s = next((x for x in info["streams"] if x["codec_type"] == "subtitle" and x.get("codec_name") in TEXT_SUBS), None)
    if not s:
        return None, "none in the file and none given"
    if not os.path.exists(out):
        subprocess.run([FF + "ffmpeg", "-v", "error", "-y", "-i", film, "-map", f"0:{s['index']}", "-f", "srt", out], check=True)
    return out, f"stream {s['index']} ({(s.get('tags') or {}).get('language', '?')}) extracted, no re-encoding"


def burned(film, srt):
    out = os.path.join(CACHE, "fire", film_key(film) + "-burned.mp4")
    if os.path.exists(out):
        return out
    print("burning the subtitles in (re-encode, about 3 min per hour of 720p film)...", flush=True)
    subprocess.run([FFFULL, "-v", "error", "-stats", "-y", "-i", film, "-vf", f"subtitles=filename={srt}",
                    "-map", "0:v:0", "-map", "0:a:0", "-c:v", "h264_videotoolbox", "-b:v", "4M", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out + ".part.mp4"], check=True)
    os.replace(out + ".part.mp4", out)
    return out


def start_vlc(fire, url, title, mime, sub_url=None, mode="subtitles_location", pos_ms=0):
    adb(fire, "shell", "am", "force-stop", VLC)           # a fresh player, so the extras are read
    time.sleep(1)
    args = ["shell", "am", "start", "-n", ACTIVITY, "-a", "android.intent.action.VIEW", "-d", url, "-t", mime,
            "-e", "title", f"'{title}'"]
    if sub_url and mode in ("subtitles_location", "item_location"):
        args += ["-e", mode, sub_url]
    elif sub_url and mode == "push":           # sub_url is a path on the Fire TV here
        args += ["-e", "subtitles_location", sub_url]
    args += ["--ez", "from_start", "false" if pos_ms else "true"]
    if pos_ms:
        args += ["--el", "position", str(int(pos_ms))]
    return adb(fire, *args)


def keys(fire, path, stop):
    """Transport: space, left, right, q (raw keys in a terminal, else lines)."""
    def seek(key):
        # VLC sometimes leaves itself paused after a rewind, sometimes not: compare and restore the state
        before, _ = vlc_state(fire)
        adb(fire, "shell", "input", "keyevent", key)
        time.sleep(1.5)
        after, _ = vlc_state(fire)
        if before in (2, 3) and after in (2, 3) and after != before:
            adb(fire, "shell", "input", "keyevent", "KEYCODE_MEDIA_PLAY_PAUSE")

    def act(k):
        if k in (" ", "pause", "play"):
            adb(fire, "shell", "input", "keyevent", "KEYCODE_MEDIA_PLAY_PAUSE")
        elif k in ("\x1b[D", "left"):
            seek("KEYCODE_MEDIA_REWIND")
        elif k in ("\x1b[C", "right"):
            seek("KEYCODE_MEDIA_FAST_FORWARD")
        elif k in ("q", "stop"):
            return False
        return True

    if sys.stdin.isatty():
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        try:
            while not stop.is_set():
                if select.select([sys.stdin], [], [], 0.5)[0]:
                    k = os.read(fd, 3).decode(errors="ignore")
                    if not act(k):
                        break
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
    else:
        for line in sys.stdin:
            if not act(line.strip()):
                break
            print("ok:", line.strip(), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("film")
    ap.add_argument("subtitles", nargs="?")
    ap.add_argument("--fire", default="192.168.2.100")
    ap.add_argument("--mode", default="push", choices=["push", "subtitles_location", "item_location", "burn", "none"],
                    help="push (default): copy the .srt onto the Fire TV and give VLC its path; subtitles_location / "
                         "item_location: give VLC the .srt's http URL (VLC 3.7.1 ignores both); burn: re-encode")
    ap.add_argument("--from", dest="start", type=float, help="start at this many seconds")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--resume", action="store_true")
    g.add_argument("--no-resume", action="store_true")
    args = ap.parse_args()
    film = os.path.abspath(args.film)
    connect(args.fire)

    srt, how = subtitle_file(film, args.subtitles) if args.mode != "none" else (None, "off")
    print("subtitles:", how, flush=True)
    play, mime = film, "video/*"
    if args.mode == "burn" and srt:
        play, mime = burned(film, srt), "video/mp4"

    start = args.start
    saved = load_positions().get(film_key(film))
    if start is None and saved and not args.no_resume:
        ok = args.resume
        if not ok and sys.stdin.isatty():
            ok = input(f"resume at {int(saved['pos']) // 60}:{int(saved['pos']) % 60:02d}? [Y/n] ").strip().lower() in ("", "y", "yes")
        start = saved["pos"] if ok else None

    bind = my_ip()
    ext = os.path.splitext(play)[1].lower()
    LoggedFiles.FILES = {"film" + ext: (play, {".mkv": "video/x-matroska", ".mp4": "video/mp4"}.get(ext, "video/mp4"))}
    if srt:
        LoggedFiles.FILES["film.srt"] = (srt, "application/x-subrip; charset=utf-8")
    srv = ThreadingHTTPServer((bind, PORT), LoggedFiles)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://{bind}:{PORT}"
    title = re.sub(r"[._]+", " ", os.path.splitext(os.path.basename(film))[0])
    sub_arg = None
    if srt and args.mode == "push":
        # VLC hands subtitles_location to libVLC as a path on the device: put the file in VLC's own folder
        # (app storage, no permission needed) and pass that path
        remote = f"/sdcard/Android/data/{VLC}/files/subs/{film_key(film)}.srt"
        adb(args.fire, "shell", "mkdir", "-p", os.path.dirname(remote))
        adb(args.fire, "push", srt, remote, timeout=60)
        sub_arg = remote
    elif srt and args.mode in ("subtitles_location", "item_location"):
        sub_arg = f"{base}/film.srt"
    out = start_vlc(args.fire, f"{base}/film{ext}", title, mime, sub_arg, args.mode, (start or 0) * 1000)
    print("VLC:", out.splitlines()[-1] if out else "?", flush=True)
    print("keys: space pause/play | left/right 10 s | q stop", flush=True)

    stop = threading.Event()

    def status():
        while not stop.wait(15):
            st, pos = vlc_state(args.fire)
            fetched = sorted({p for _, _, p, _ in LOG})
            print(f"[{time.strftime('%H:%M:%S')}] VLC {'playing' if st == 3 else 'paused' if st == 2 else st} "
                  f"at {int(pos or 0) // 60}:{int(pos or 0) % 60:02d} | fetched {fetched}", flush=True)
            if pos:
                save_position(film, pos)

    threading.Thread(target=status, daemon=True).start()
    try:
        keys(args.fire, film, stop)
    except KeyboardInterrupt:
        pass
    stop.set()
    st, pos = vlc_state(args.fire)
    if st not in (2, 3):                   # VLC already closed: keep the last position the status loop saw
        pos = (load_positions().get(film_key(film)) or {}).get("pos")
    save_position(film, pos)
    adb(args.fire, "shell", "input", "keyevent", "KEYCODE_MEDIA_STOP")
    time.sleep(0.5)
    adb(args.fire, "shell", "input", "keyevent", "KEYCODE_HOME")
    srv.shutdown()
    print(f"stopped at {int(pos or 0) // 60}:{int(pos or 0) % 60:02d}; position saved; Fire TV home", flush=True)


if __name__ == "__main__":
    main()
