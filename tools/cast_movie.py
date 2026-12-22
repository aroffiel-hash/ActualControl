"""Play a movie file from this Mac on a Chromecast / Google TV (default media receiver), with subtitles.

  .venv/bin/python tools/cast_movie.py MOVIE [--sub SUBFILE] [--host 192.168.1.75] [--vol 0.15] [--yes] [--check]

1. ffprobe the movie. The default receiver plays MP4 with H.264 (8-bit) or HEVC video and AAC/MP3 audio.
   Container wrong only -> remux (-c copy). Audio wrong -> AAC. Video wrong -> h264_videotoolbox.
   Results go to ~/Library/Caches/actualcontrol/cast/ and are reused. A conversion estimated over a minute
   needs --yes (without it the script prints the plan and exits with code 2).
2. Subtitles: --sub (.srt/.vtt/.ass; Latin-1 files are fixed to UTF-8), else the first text subtitle stream
   inside the movie, converted to WebVTT.
3. Serves just those two files on <this Mac's en0 address>:8767 with Range and CORS (the receiver needs CORS
   for subtitle tracks).
4. Casts: volume first, then the movie with the .vtt as track 1, enabled. Prints status every 5 s.
   stdin commands: pause | play | seek <seconds> | vol <0-1> | subs on|off | stop
--check does steps 1-2 only and prints what would be served.
"""
import argparse, hashlib, json, os, re, subprocess, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FF = "/opt/homebrew/bin/"
CACHE = os.path.expanduser("~/Library/Caches/actualcontrol/cast")
PORT = 8767
TEXT_SUBS = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
SAFE_AUDIO = {"aac", "mp3"}


def probe(path):
    out = subprocess.run([FF + "ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format", path],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def plan(path, info):
    """(video_args, audio_args, needs_remux, reasons, estimated_seconds)"""
    streams = info["streams"]
    fmt = info["format"].get("format_name", "")
    v = next((s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s["codec_type"] == "audio" and s.get("disposition", {}).get("default")), None) \
        or next((s for s in streams if s["codec_type"] == "audio"), None)
    dur = float(info["format"].get("duration") or 0)
    reasons = []
    vcodec, pix = (v or {}).get("codec_name"), (v or {}).get("pix_fmt", "")
    ten_bit = "10" in pix or "12" in pix
    video_ok = v is None or vcodec == "hevc" or (vcodec == "h264" and not ten_bit)
    if not video_ok:
        reasons.append(f"video {vcodec} {pix}")
    audio_ok = a is None or a.get("codec_name") in SAFE_AUDIO
    if not audio_ok:
        reasons.append(f"audio {a.get('codec_name')} ({a.get('channels')} ch)")
    container_ok = "mp4" in fmt and os.path.splitext(path)[1].lower() in (".mp4", ".m4v")
    if not container_ok:
        reasons.append(f"container {fmt}")
    vargs = ["-c:v", "copy"] if video_ok else ["-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", "-b:v", "8M"]
    if video_ok and vcodec == "hevc":
        vargs += ["-tag:v", "hvc1"]
    aargs = ["-c:a", "copy"] if audio_ok else ["-c:a", "aac", "-ac", "2", "-b:a", "192k"]
    # rough speeds on Apple silicon: remux ~400x, AAC ~150x, VideoToolbox H.264 1080p ~6x real time
    est = dur / 6 if not video_ok else dur / 150 if not audio_ok else dur / 400
    convert = not (video_ok and audio_ok and container_ok)
    return v, a, vargs, aargs, convert, reasons, est, dur


def playable(path, yes):
    info = probe(path)
    v, a, vargs, aargs, convert, reasons, est, dur = plan(path, info)
    print(f"movie: {os.path.basename(path)} | {dur / 60:.0f} min | video {(v or {}).get('codec_name')} {(v or {}).get('pix_fmt')} "
          f"{(v or {}).get('width')}x{(v or {}).get('height')} | audio {(a or {}).get('codec_name')} {(a or {}).get('channels')} ch "
          f"| {info['format'].get('format_name')}")
    if not convert:
        print("plays as it is: no conversion")
        return path, info
    key = hashlib.sha1(f"{os.path.abspath(path)}|{os.path.getsize(path)}|{os.path.getmtime(path)}".encode()).hexdigest()[:12]
    out = os.path.join(CACHE, key + ".mp4")
    what = "remux only" if vargs[1] == "copy" and aargs[1] == "copy" else \
        "audio to AAC" if vargs[1] == "copy" else "video with VideoToolbox" + (" and audio to AAC" if aargs[1] != "copy" else "")
    print(f"needs: {what} (because {', '.join(reasons)}); estimated {est / 60:.1f} min")
    if os.path.exists(out):
        print("using the converted copy made earlier:", out)
        return out, probe(out)
    if est > 60 and not yes:
        print("that conversion takes over a minute: run again with --yes to start it")
        sys.exit(2)
    os.makedirs(CACHE, exist_ok=True)
    cmd = [FF + "ffmpeg", "-v", "error", "-stats", "-y", "-i", path, "-map", "0:v:0?", "-map", f"0:{a['index']}" if a else "0:a:0?",
           *vargs, *aargs, "-sn", "-movflags", "+faststart", out + ".part.mp4"]
    t = time.time()
    subprocess.run(cmd, check=True)
    os.replace(out + ".part.mp4", out)
    print(f"converted in {time.time() - t:.0f} s -> {out}")
    return out, probe(out)


def to_utf8(path):
    raw = open(path, "rb").read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    tmp = os.path.join(CACHE, "sub-src" + os.path.splitext(path)[1].lower())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    return tmp


def subtitles(movie, info, sub):
    os.makedirs(CACHE, exist_ok=True)
    key = hashlib.sha1(f"{os.path.abspath(sub or movie)}|{os.path.getmtime(sub or movie)}".encode()).hexdigest()[:12]
    out = os.path.join(CACHE, key + ".vtt")
    if sub:
        src = to_utf8(sub)
        subprocess.run([FF + "ffmpeg", "-v", "error", "-y", "-i", src, "-f", "webvtt", out], check=True)
        print("subtitles:", os.path.basename(sub), "-> WebVTT")
        return out
    s = next((x for x in info["streams"] if x["codec_type"] == "subtitle" and x.get("codec_name") in TEXT_SUBS), None)
    if not s:
        print("subtitles: none (no --sub and no text subtitle stream in the file)")
        return None
    subprocess.run([FF + "ffmpeg", "-v", "error", "-y", "-i", movie, "-map", f"0:{s['index']}", "-f", "webvtt", out], check=True)
    lang = (s.get("tags") or {}).get("language", "?")
    print(f"subtitles: stream {s['index']} ({s['codec_name']}, {lang}) from the movie -> WebVTT")
    return out


def cue_count(vtt):
    return len(re.findall(r"-->", open(vtt, encoding="utf-8").read())) if vtt else 0


class Files(BaseHTTPRequestHandler):
    FILES = {}           # url name -> (path, mime)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        name = urllib.parse.unquote(self.path.split("?")[0].lstrip("/"))
        if name not in self.FILES:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            return self.end_headers()
        path, mime = self.FILES[name]
        size = os.path.getsize(path)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2] or end), end)
            else:
                start = max(size - int(m[2]), 0)
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass             # the receiver jumped elsewhere

    def log_message(self, *a):
        pass


def my_ip():
    return subprocess.run(["ipconfig", "getifaddr", "en0"], capture_output=True, text=True).stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("movie")
    ap.add_argument("--sub")
    ap.add_argument("--host", default="192.168.1.75")
    ap.add_argument("--vol", type=float, default=0.15)
    ap.add_argument("--bind", default=None, help="address to serve on (default: this Mac's en0 address)")
    ap.add_argument("--yes", action="store_true", help="allow a conversion estimated over a minute")
    ap.add_argument("--check", action="store_true", help="probe and prepare only; don't serve or cast")
    args = ap.parse_args()

    movie, info = playable(args.movie, args.yes)
    vtt = subtitles(args.movie, probe(args.movie), args.sub)        # subtitle streams come from the original file
    if vtt:
        print(f"  {cue_count(vtt)} cues -> {vtt}")
    if args.check:
        print("check only: nothing served or cast")
        return

    bind = args.bind or my_ip()
    Files.FILES = {"movie.mp4": (movie, "video/mp4")}
    if vtt:
        Files.FILES["subs.vtt"] = (vtt, "text/vtt; charset=utf-8")
    srv = ThreadingHTTPServer((bind, PORT), Files)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://{bind}:{PORT}"
    print("serving", base + "/movie.mp4", "and", base + "/subs.vtt" if vtt else "(no subtitles)")

    import pychromecast
    casts, browser = pychromecast.get_listed_chromecasts(known_hosts=[args.host], timeout=10)
    cast = next((c for c in casts if c.cast_info.host == args.host), None)
    if not cast:
        pychromecast.discovery.stop_discovery(browser)
        sys.exit(f"no Cast device answered at {args.host}")
    cast.wait(timeout=10)
    print(f"device: {cast.cast_info.friendly_name} ({cast.cast_info.manufacturer} {cast.cast_info.model_name})")
    cast.set_volume(args.vol)
    time.sleep(1)
    print(f"volume set to {cast.status.volume_level:.2f}")
    mc = cast.media_controller
    title = re.sub(r"[._]+", " ", os.path.splitext(os.path.basename(args.movie))[0])
    mc.play_media(base + "/movie.mp4", "video/mp4", title=title, stream_type="BUFFERED",
                  subtitles=base + "/subs.vtt" if vtt else None, subtitles_lang="en", subtitles_mime="text/vtt", subtitle_id=1)
    mc.block_until_active(timeout=30)
    if vtt:
        time.sleep(2)
        mc.enable_subtitle(1)
        print("subtitle track 1 enabled")

    stop = threading.Event()

    def report():
        while not stop.wait(5):
            s = mc.status
            print(f"[{time.strftime('%H:%M:%S')}] {s.player_state} {s.current_time or 0:.0f}/{s.duration or 0:.0f} s "
                  f"| vol {cast.status.volume_level:.2f} | subs active {s.current_subtitle_tracks}", flush=True)

    threading.Thread(target=report, daemon=True).start()
    print("commands: pause | play | seek <s> | vol <0-1> | subs on|off | stop", flush=True)
    for line in sys.stdin:
        cmd = line.strip().split()
        if not cmd:
            continue
        try:
            if cmd[0] == "pause":
                mc.pause()
            elif cmd[0] == "play":
                mc.play()
            elif cmd[0] == "seek" and len(cmd) == 2:
                mc.seek(float(cmd[1]))
            elif cmd[0] == "vol" and len(cmd) == 2 and 0 <= float(cmd[1]) <= 1:
                cast.set_volume(float(cmd[1]))
            elif cmd[:2] == ["subs", "on"] and vtt:
                mc.enable_subtitle(1)
            elif cmd[:2] == ["subs", "off"]:
                mc.disable_subtitle()
            elif cmd[0] == "stop":
                break
            else:
                print("unknown command:", line.strip(), flush=True)
                continue
            print("ok:", line.strip(), flush=True)
        except Exception as e:
            print(f"failed: {type(e).__name__}: {e}", flush=True)
    stop.set()
    mc.stop()
    time.sleep(1.5)
    cast.quit_app()
    print("stopped; receiver closed", flush=True)
    pychromecast.discovery.stop_discovery(browser)
    srv.shutdown()


if __name__ == "__main__":
    main()
