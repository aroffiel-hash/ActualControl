#!/usr/bin/env python3
"""Mac side of "Movies on the TV": shares videos from ~/Downloads and ~/Movies with the TV.
  movie_share.py            run the share server
  movie_share.py play FILE  play FILE on the TV (server must be running)
The TV may read videos and subtitles; the phone remote may list and prepare them."""
import glob, hashlib, json, os, re, shutil, subprocess, sys, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import cast_resolve


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # the TV drops range requests mid-transfer when it seeks; that is not worth a traceback
        if not isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError)):
            super().handle_error(request, client_address)

TV_IP, PHONE_IP, PHONE = "192.168.1.84", "192.168.1.81", "http://192.168.1.81:8765"
PORT = 8767
ROOTS = [os.path.expanduser("~/Downloads"), os.path.expanduser("~/Movies")]
CACHE = os.path.expanduser("~/Library/Caches/actualcontrol")
FF = "/opt/homebrew/bin/"
VIDEO_EXT = {".mkv": "video/x-mkv", ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".avi": "video/x-msvideo"}
TEXT_SUBS = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
# What this TV refuses, measured with generated clips (docs/codecs.md). Anything not listed is sent as it is.
BAD_AUDIO = {"dts", "truehd"}           # in any container
BAD_AUDIO_MP4 = {"flac"}                # plays from MKV, not from MP4
MP4_LIKE = {".mp4", ".m4v", ".mov"}
CACHE_LIMIT = 30e9                      # converted films kept, oldest deleted first
ADDED, PROBES, CONVERTING = set(), {}, {}
CONVERT_LOCK = threading.Lock()
JOINED = {}     # playlist -> when the TV first asked for it since Play was pressed


def vid(path):
    return hashlib.sha1(path.encode()).hexdigest()[:12]


EPISODE = re.compile(r"^(.*?)[ ._\-\[(]+(?:s(\d{1,2})[ ._-]?e(\d{1,3})|(\d{1,2})x(\d{2,3}))(?!\d)", re.I)


def episode(path):
    """{show, season, episode, label} from a name like Show.S01E03 or Show 1x03, else None."""
    m = EPISODE.match(os.path.splitext(os.path.basename(path))[0])
    if not m:
        return None
    season, number = int(m[2] or m[4]), int(m[3] or m[5])
    show = re.sub(r"[._]+", " ", m[1]).strip(" -")
    return {"show": show, "season": season, "episode": number, "label": f"S{season:02d}E{number:02d}"}


def following(path, all_):
    """The next episode of the same show among the shared videos, or None."""
    this = episode(path)
    if not this:
        return None
    later = sorted((e["season"], e["episode"], i, e["label"]) for i, p in all_.items()
                   if (e := episode(p)) and e["show"].lower() == this["show"].lower()
                   and (e["season"], e["episode"]) > (this["season"], this["episode"]))
    return {"id": later[0][2], "label": later[0][3]} if later else None


AUDIO_EXT = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac", ".wav": "audio/wav",
             ".ogg": "audio/ogg", ".opus": "audio/ogg", ".aiff": "audio/aiff", ".aif": "audio/aiff"}
MUSIC_ROOTS = [os.path.expanduser("~/Music"), os.path.expanduser("~/Downloads")]


def songs():
    """Music for the phone's Music mode: audio files under ~/Music and ~/Downloads (3 levels deep), id -> path."""
    found = {}
    for root in MUSIC_ROOTS:
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and not d.endswith(".app") and base[len(root):].count(os.sep) < 3]
            for f in files:
                if os.path.splitext(f)[1].lower() in AUDIO_EXT and not f.startswith("."):
                    p = os.path.join(base, f)
                    found[vid(p)] = p
    return found


def audio_url(yt_id):
    """The direct address of a YouTube video's audio, for the phone's ffmpeg (the Mac runs this in ~1.5 s; the phone
    needs ~20 s, most of it Node solving YouTube's player challenge). Same public IP, so the address works from the phone."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", yt_id or ""):
        return {"ok": False, "msg": "bad id"}
    got = subprocess.run([FF + "yt-dlp", "-f", "bestaudio[ext=m4a]/bestaudio", "--no-warnings", "--no-playlist",
                          "--print", "%(title)s", "--print", "%(duration)s", "--print", "%(url)s", "--",
                          "https://www.youtube.com/watch?v=" + yt_id], capture_output=True, text=True, timeout=60)
    lines = got.stdout.strip().splitlines()
    if got.returncode or len(lines) < 3:
        why = got.stderr.strip().splitlines()
        return {"ok": False, "msg": why[-1][:160] if why else "yt-dlp found no audio"}
    return {"ok": True, "title": lines[0], "duration": float(lines[1]) if lines[1].replace(".", "", 1).isdigit() else None, "url": lines[2]}


def videos():
    found = {}
    for root in ROOTS:
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and base[len(root):].count(os.sep) < 2]
            for f in files:
                p = os.path.join(base, f)
                if os.path.splitext(f)[1].lower() in VIDEO_EXT and not f.startswith(".") and os.path.getsize(p) > 50_000_000:
                    found[vid(p)] = p
    for p in ADDED:
        if os.path.isfile(p):
            found[vid(p)] = p
    return found


def probe(path):
    key = (path, os.path.getmtime(path))
    if key not in PROBES:
        out = subprocess.run([FF + "ffprobe", "-v", "error", "-of", "json", "-show_streams", path],
                             capture_output=True, text=True, timeout=60).stdout
        PROBES[key] = json.loads(out or "{}").get("streams", [])
    return PROBES[key]


HOLES_FILE, HOLES_LOCK = os.path.join(CACHE, "holes.json"), threading.Lock()
try:
    HOLES = json.load(open(HOLES_FILE))        # path -> [mtime, percent of the file that is blank]
except (OSError, ValueError):
    HOLES = {}


def blank_percent(path):
    """Percent of 1 MB blocks that are all zeros: the gaps an unfinished download leaves."""
    zero, blank, total = bytes(1 << 20), 0, 0
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            total += 1
            blank += block == zero[:len(block)]
    return 100 * blank / total if total else 0


def incomplete(path, scan=True):
    """The blank percent if the file is over 1% blank, 0 if it is fine, None if not looked at yet."""
    with HOLES_LOCK:       # one scan at a time
        mtime = os.path.getmtime(path)
        known = HOLES.get(path)
        if not known or known[0] != mtime:
            if not scan:
                return None
            HOLES[path] = known = [mtime, blank_percent(path)]
            os.makedirs(CACHE, exist_ok=True)
            with open(HOLES_FILE + ".tmp", "w") as f:
                json.dump(HOLES, f)
            os.replace(HOLES_FILE + ".tmp", HOLES_FILE)
    return max(1, round(known[1])) if known[1] > 1 else 0


def scanner():
    while True:       # look at new and changed files before anyone presses Play
        for path in list(videos().values()):
            try:
                incomplete(path)
            except OSError:
                pass
        time.sleep(60)


def known_incomplete(path):
    """Never waits for a scan in progress, so that listing stays quick."""
    known = HOLES.get(path)
    if not known or known[0] != os.path.getmtime(path):
        return None
    return max(1, round(known[1])) if known[1] > 1 else 0


def subtitles(path):
    """[(id, label, language, source)] : embedded text tracks, then .srt files next to the video."""
    subs = []
    for s in probe(path):
        if s.get("codec_type") == "subtitle" and s.get("codec_name") in TEXT_SUBS:
            tags = s.get("tags", {})
            lang = tags.get("language", "und")
            subs.append((f"e{s['index']}", " ".join(x for x in (lang, tags.get("title")) if x), lang, s["index"]))
    folder, stem = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    alone = folder not in ROOTS and sum(os.path.splitext(f)[1].lower() in VIDEO_EXT for f in os.listdir(folder)) == 1
    srts = glob.glob(os.path.join(glob.escape(folder), "*.srt")) + glob.glob(os.path.join(glob.escape(folder), "[Ss]ubs", "*.srt"))
    for n, f in enumerate(sorted(srts)):
        name = os.path.basename(f)
        if name.startswith(stem) or alone:
            low = name.lower()
            lang = "eng" if re.search(r"(^|[._ -])(en|eng|english)([._ -]|$)", low) else \
                   "spa" if re.search(r"(^|[._ -])(es|spa|spanish|espa\w+|latino)([._ -]|$)", low) else "und"
            subs.append((f"x{n}", "file: " + name[-40:], lang, f))
    return subs


def auto_sub(subs):
    for lang in ("eng", "spa"):
        match = sorted((s for s in subs if s[2] == lang), key=lambda s: ("sdh" in s[1].lower(), s[0][0] != "x"))
        if match:
            return match[0]
    return subs[0] if subs else None


def make_srt(path, sub):
    out = os.path.join(CACHE, f"{vid(path)}-{sub[0]}.srt")
    if sub[0].startswith("e"):
        if not os.path.exists(out):
            subprocess.run([FF + "ffmpeg", "-v", "error", "-y", "-i", path, "-map", f"0:{sub[3]}", "-f", "srt", out + ".tmp"],
                           check=True, timeout=600)
            os.replace(out + ".tmp", out)
    else:  # old .srt files are often Latin-1: the TV needs UTF-8 for accents
        raw = open(sub[3], "rb").read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
        with open(out, "w", encoding="utf-8-sig") as f:
            f.write(text)
    return out


LENGTHS = {}


def length(path):
    key = (path, os.path.getmtime(path))
    if key not in LENGTHS:
        LENGTHS[key] = _length(path)
    return LENGTHS[key]


def _length(path):
    out = subprocess.run([FF + "ffprobe", "-v", "error", "-of", "csv=p=0", "-show_entries", "format=duration", path],
                         capture_output=True, text=True, timeout=60).stdout
    return int(float(out or 0))


def plan(path):
    """What has to be converted for this TV: None, or (video arguments, audio arguments, can stream while converting)."""
    streams = probe(path)
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    bad_video = video.get("codec_name") == "h264" and video.get("pix_fmt") not in ("yuv420p", "yuvj420p", None)
    codec = audio.get("codec_name")
    mp4 = os.path.splitext(path)[1].lower() in MP4_LIKE
    bad_audio = codec in BAD_AUDIO or (mp4 and codec in BAD_AUDIO_MP4)
    if not bad_video and not bad_audio:
        return None
    v = ["-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", "-b:v", "10M"] if bad_video else ["-c:v", "copy"]
    if codec in BAD_AUDIO:
        a = ["-c:a", "eac3", "-ac", str(min(int(audio.get("channels") or 2), 6)), "-b:a", "640k"]
    else:
        a = ["-c:a", "copy"]            # includes FLAC from MP4: only the container was the problem
    # the pieces served while converting are MPEG-TS, which takes H.264 and HEVC but not AV1, VP9 or FLAC
    live = (bad_video or video.get("codec_name") in ("h264", "hevc")) and not (a[1] == "copy" and codec == "flac")
    return v, a, live


def prune(keep):
    films = sorted((os.path.join(CACHE, f) for f in os.listdir(CACHE) if f.endswith("-tv.mkv")), key=os.path.getmtime)
    total = sum(map(os.path.getsize, films))
    for f in films:
        if total <= CACHE_LIMIT or f == keep:
            continue
        total -= os.path.getsize(f)
        os.remove(f)
    for folder in glob.glob(os.path.join(CACHE, "h-*")):     # pieces: kept a while, the TV may still be on them
        if os.path.basename(folder)[2:] not in CONVERTING and time.time() - os.path.getmtime(folder) > 4 * 3600:
            shutil.rmtree(folder, ignore_errors=True)


def finish(key, job, folder, out, live):
    """Wait for the conversion, keep one seekable MKV, and forget the job."""
    try:
        keep(job, folder, out, live)
    finally:
        CONVERTING.pop(key, None)


def keep(job, folder, out, live):
    if job.wait() != 0:
        return
    if live:
        done = subprocess.run([FF + "ffmpeg", "-v", "error", "-y", "-i", os.path.join(folder, "index.m3u8"), "-map", "0",
                               "-c", "copy", "-f", "matroska", out + ".part"])
        if done.returncode != 0:
            return
    os.replace(out + ".part", out)
    prune(out)


def percent(path):
    """How much of the conversion is done, or None."""
    try:
        with open(os.path.join(CACHE, "h-" + vid(path), "index.m3u8")) as f:
            done = sum(float(line[8:].split(",")[0]) for line in f if line.startswith("#EXTINF:"))
        return min(99, int(100 * done / length(path)))
    except (OSError, ZeroDivisionError, ValueError):
        return None


def playable(path, wait=45):
    """(file to stream, None) when nothing needs converting or it is already done; (None, message) otherwise.
    While an H.264/HEVC result is being made the "file" is its growing HLS playlist (it shows no subtitles)."""
    how = plan(path)
    if not how:
        return path, None
    v, a, live = how
    key = vid(path)
    out, folder = os.path.join(CACHE, key + "-tv.mkv"), os.path.join(CACHE, "h-" + key)
    if os.path.exists(out):
        return out, None
    with CONVERT_LOCK:
        job = CONVERTING.get(key)
        if not job:
            shutil.rmtree(folder, ignore_errors=True)       # leftovers of a run that was stopped half way
            cmd = [FF + "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-map", "0:v:0", "-map", "0:a:0?", *v, *a]
            if live:
                os.makedirs(folder)
                cmd += ["-f", "hls", "-hls_time", "6", "-hls_playlist_type", "event",
                        "-hls_segment_filename", os.path.join(folder, "seg%d.ts"), os.path.join(folder, "index.m3u8")]
            else:
                cmd += ["-f", "matroska", out + ".part"]
            job = CONVERTING[key] = subprocess.Popen(cmd)
            threading.Thread(target=finish, args=(key, job, folder, out, live), daemon=True).start()
    playlist = os.path.join(folder, "index.m3u8")
    end = time.time() + wait
    while True:
        if os.path.exists(out):
            return out, None
        if live and os.path.exists(playlist):
            with open(playlist) as f:
                text = f.read()
            if text.count("#EXTINF") >= 3 or "#EXT-X-ENDLIST" in text:
                return playlist, None
        if job.poll() not in (None, 0):
            return None, "the conversion failed"
        if time.time() > end:
            return None, "converting for this TV, try again in a few minutes"
        time.sleep(1)


class Awake:
    """Keep the Mac from idle-sleeping while the TV is reading (and 15 minutes after)."""
    lock, active, proc = threading.Lock(), 0, None

    @classmethod
    def change(cls, delta):
        with cls.lock:
            cls.active += delta
            if cls.proc:
                cls.proc.terminate()
            cls.proc = subprocess.Popen(["/usr/bin/caffeinate", "-i"] + ([] if cls.active else ["-t", "900"]))


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_POST(self):
        if self.path == "/api/resolve" and self.client_address[0] in (PHONE_IP, "127.0.0.1"):
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= 2100:
                self.close_connection = True
                return self.reply(400, {"ok": False, "msg": "bad link"})
            try:
                return self.reply(200, cast_resolve.resolve(self.rfile.read(size).decode().strip()))
            except Exception as e:
                print("resolve error", type(e).__name__, flush=True)
                return self.reply(200, {"ok": False, "msg": f"{type(e).__name__} while reading that link"})
        if self.client_address[0] != "127.0.0.1" or self.path != "/api/add":
            return self.reply(403, {"ok": False})
        path = os.path.realpath(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        if not os.path.isfile(path) or os.path.splitext(path)[1].lower() not in VIDEO_EXT:
            return self.reply(400, {"ok": False, "msg": "not a video file"})
        ADDED.add(path)
        self.reply(200, {"ok": True, "id": vid(path)})

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        who = self.client_address[0]
        url = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        try:
            if url.path == "/api/search" and who in (PHONE_IP, "127.0.0.1"):
                return self.reply(200, cast_resolve.search(q.get("q")))
            if url.path == "/api/audiourl" and who in (PHONE_IP, "127.0.0.1"):
                return self.reply(200, audio_url(q.get("id")))
            if url.path == "/api/music" and who in (PHONE_IP, "127.0.0.1"):
                items = sorted(songs().items(), key=lambda kv: -os.path.getmtime(kv[1]))[:500]
                return self.reply(200, {"ok": True, "songs": [{"id": i, "name": os.path.splitext(os.path.basename(p))[0][-90:],
                                                               "ext": os.path.splitext(p)[1].lower()} for i, p in items]})
            m = re.fullmatch(r"/a/([0-9a-f]{12})", url.path)
            if m and who in (PHONE_IP, "127.0.0.1"):
                path = songs().get(m[1])
                if path:
                    return self.send_file(path, AUDIO_EXT[os.path.splitext(path)[1].lower()], None)
            if url.path.startswith("/api/") and who in (PHONE_IP, "127.0.0.1"):
                all_ = videos()
                if url.path == "/api/list":
                    items = sorted(all_.items(), key=lambda kv: -os.path.getmtime(kv[1]))
                    return self.reply(200, {"ok": True, "videos": [
                        {"id": i, "name": os.path.splitext(os.path.basename(p))[0][-90:],
                         "subs": [{"id": s[0], "label": s[1]} for s in subtitles(p)], "incomplete": known_incomplete(p), "dur": length(p),
                         **(episode(p) or {})} for i, p in items]})
                path = all_.get(q.get("id"))
                if url.path == "/api/ready" and path:
                    return self.reply(200, {"ok": True, "ready": os.path.exists(os.path.join(CACHE, vid(path) + "-tv.mkv")),
                                            "pct": percent(path)})
                if url.path == "/api/prepare" and path:
                    blank = incomplete(path)
                    if blank:
                        return self.reply(200, {"ok": False, "msg": f"this file is incomplete ({blank}% of it is blank)"})
                    subs, want = subtitles(path), q.get("sub", "auto")
                    sub = auto_sub(subs) if want == "auto" else next((s for s in subs if s[0] == want), None)
                    stream, waiting = playable(path)
                    if waiting:
                        return self.reply(200, {"ok": False, "msg": waiting})
                    ext = os.path.splitext(stream)[1].lower()
                    partial = ext == ".m3u8"
                    JOINED.pop(stream, None)
                    pending = sub[0] if partial and sub else None     # subtitles come once the finished copy is ready
                    if partial:
                        sub = None
                    srt = os.path.basename(make_srt(path, sub)) if sub else None
                    return self.reply(200, {"ok": True, "name": os.path.splitext(os.path.basename(path))[0][-90:],
                                            "path": f"/h/{vid(path)}/index.m3u8" if partial else f"/m/{vid(path)}{ext}",
                                            "mime": "application/vnd.apple.mpegurl" if partial else VIDEO_EXT[ext],
                                            "partial": partial, "duration": length(path) if partial else None,
                                            "next": following(path, all_), "sub": sub[0] if sub else "off", "sub_pending": pending, "sub_path": f"/s/{srt}" if srt else None})
            elif who in (TV_IP, "127.0.0.1"):
                cast = cast_resolve.file_for(url.path)
                if cast:
                    kind = {".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t", ".mp3": "audio/mpeg"}
                    return self.send_file(cast, kind[os.path.splitext(cast)[1]], None)
                m = re.fullmatch(r"/m/([0-9a-f]{12})\.\w+", url.path)
                if m and m[1] in videos():
                    stream = playable(videos()[m[1]])[0]
                    return self.send_file(stream, VIDEO_EXT[os.path.splitext(stream)[1].lower()], q.get("sub"))
                m = re.fullmatch(r"/h/([0-9a-f]{12})/(index\.m3u8|seg\d+\.ts)", url.path)
                if m:
                    piece = os.path.join(CACHE, "h-" + m[1], m[2])
                    if os.path.isfile(piece):
                        if m[2].endswith("m3u8"):
                            return self.send_playlist(piece)
                        return self.send_file(piece, "video/mp2t", None)
                m = re.fullmatch(r"/s/([0-9a-f]{12}-[ex]\d+\.srt)", url.path)
                if m:
                    return self.send_file(os.path.join(CACHE, m[1]), "text/srt", None)
            self.reply(404 if who in (TV_IP, PHONE_IP, "127.0.0.1") else 403, {"ok": False})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            print("error", type(e).__name__, e, flush=True)
            self.reply(500, {"ok": False, "msg": f"{type(e).__name__}: {e}"})

    def send_playlist(self, path):
        with open(path) as f:
            text = f.read()
        if time.time() - JOINED.setdefault(path, time.time()) < 8:     # the TV joins near the newest end, so at first that end is the beginning
            lines = text.splitlines(True)
            third = [i for i, line in enumerate(lines) if line.startswith("#EXTINF")][3:4]
            if third:
                text = "".join(lines[:third[0]])
        body = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.apple.mpegurl")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path, mime, sub):
        size = os.path.getsize(path)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2] or end), end)
            else:
                start = max(size - int(m[2]), 0)
        if start > end:
            return self.reply(416, {"ok": False})
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("transferMode.dlna.org", "Streaming")
        self.send_header("contentFeatures.dlna.org", "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000")
        if sub and re.fullmatch(r"[0-9a-f]{12}-[ex]\d+\.srt", sub):
            self.send_header("CaptionInfo.sec", f"http://{self.headers.get('Host')}/s/{sub}")
        self.end_headers()
        if self.command == "HEAD":
            return
        Awake.change(1)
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
        finally:
            Awake.change(-1)

    def log_message(self, *a):
        pass


def post(url, data, timeout=90):
    req = urllib.request.Request(url, data=data.encode(), method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def hello():
    failed_at, pause = None, os.path.join(CACHE, "hello.pause")
    while True:  # tells the remote where the Mac is, even when its address changes
        # tools/probe_phone.py makes this file so that nothing of ours talks to the phone; it lapses after 3 h
        if os.path.exists(pause) and time.time() - os.path.getmtime(pause) < 3 * 3600:
            failed_at = None
            time.sleep(20)
            continue
        try:
            lost = 0 if failed_at is None else int(time.monotonic() - failed_at)
            post(PHONE + "/media/hello", f"{PORT} {lost}" if lost >= 30 else str(PORT), timeout=5)
            failed_at = None
        except Exception:     # remember since when, so the phone can show that it could not be reached
            failed_at = time.monotonic() if failed_at is None else failed_at
        time.sleep(20)


if __name__ == "__main__":
    os.makedirs(CACHE, exist_ok=True)
    if sys.argv[1:2] == ["play"]:
        r = post(f"http://127.0.0.1:{PORT}/api/add", os.path.abspath(sys.argv[2]))
        if r["ok"]:
            post(PHONE + "/media/hello", str(PORT), timeout=5)
            r = post(PHONE + "/movie/play", json.dumps({"id": r["id"], "sub": "auto"}))
        print(r.get("msg", "ok"))
        sys.exit(0 if r["ok"] else 1)
    server = QuietServer(("0.0.0.0", PORT), H)
    threading.Thread(target=hello, daemon=True).start()
    threading.Thread(target=scanner, daemon=True).start()
    print("Movie sharing is on. Keep this window open; close it to stop sharing.", flush=True)
    server.serve_forever()
