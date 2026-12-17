"""Mac side of "Paste a link": yt-dlp finds the media, ffmpeg repackages it as something the TV plays.
The TV takes plain-http MP4, HLS and MP3. Every link goes through the Mac, which also covers sites that
serve picture and sound separately, need request headers, or only offer https."""
import hashlib, json, os, re, shutil, subprocess, time, threading

BIN = "/opt/homebrew/bin/"
ROOT = os.path.expanduser("~/Library/Caches/actualcontrol/cast")
FORMAT = "bv*[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]/b[vcodec^=avc1][height<=1080]/bv*[height<=1080]+ba/b"
NET = ["-protocol_whitelist", "http,https,tcp,tls,crypto"]   # a link must never make ffmpeg read local files
JOB = {"proc": None, "id": None}
LOCK = threading.Lock()


def codecs(f):
    """(video codec, audio codec) of one yt-dlp format; None means it has none."""
    v, a = f.get("vcodec"), f.get("acodec")
    if v is None or a is None:          # a direct link: ask the file itself
        out = subprocess.run([BIN + "ffprobe", "-v", "error", *NET, "-of", "json", "-show_streams", f["url"]],
                             capture_output=True, text=True, timeout=60).stdout
        streams = json.loads(out or "{}").get("streams", [])
        found = {s["codec_type"]: s.get("codec_name") for s in streams if not s.get("disposition", {}).get("attached_pic")}
        v, a = found.get("video", "none"), found.get("audio", "none")
    return (None if v == "none" else v), (None if a == "none" else a)


def inputs(formats):
    args = []
    for f in formats:
        headers = "".join(f"{k}: {v}\r\n" for k, v in (f.get("http_headers") or {}).items())
        args += NET + (["-headers", headers] if headers else []) + ["-i", f["url"]]
    return args


def stop():
    if JOB["proc"] and JOB["proc"].poll() is None:
        JOB["proc"].kill()
    JOB.update(proc=None, id=None)


def resolve(link):
    if not re.fullmatch(r"https?://[^\s\"'<>]{4,2000}", link or ""):
        return {"ok": False, "msg": "that is not a web link"}
    got = subprocess.run([BIN + "yt-dlp", "-J", "--no-playlist", "--no-warnings", "-f", FORMAT, "--", link],
                         capture_output=True, text=True, timeout=90)
    if got.returncode:
        why = [l for l in got.stderr.splitlines() if l.startswith("ERROR")]
        return {"ok": False, "msg": why[-1][:160] if why else "yt-dlp could not read that link"}
    info = json.loads(got.stdout)
    formats = info.get("requested_formats") or [info]
    kinds = [codecs(f) for f in formats]
    video = next((v for v, _ in kinds if v), None)
    audio = next((a for _, a in kinds if a), None)
    if not (video or audio):
        return {"ok": False, "msg": "no video or sound found at that link"}
    with LOCK:
        stop()
        shutil.rmtree(ROOT, ignore_errors=True)   # only the current cast is kept
        job = hashlib.sha1(f"{link}{time.time()}".encode()).hexdigest()[:12]
        folder = os.path.join(ROOT, job)
        os.makedirs(folder)
        cmd = [BIN + "ffmpeg", "-v", "error", "-nostdin", "-y", *inputs(formats)]
        if video:
            out, mime = "index.m3u8", "application/vnd.apple.mpegurl"
            if len(formats) > 1:
                cmd += ["-map", "0:v:0", "-map", "1:a:0"]
            h264 = video.startswith(("avc1", "h264"))
            cmd += ["-c:v", "copy"] if h264 else ["-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p"]
            cmd += ["-c:a", "copy"] if (audio or "").startswith(("mp4a", "aac")) else ["-c:a", "aac", "-b:a", "192k"]
            cmd += ["-f", "hls", "-hls_time", "4", "-hls_playlist_type", "event",
                    "-hls_segment_filename", os.path.join(folder, "seg%d.ts"), os.path.join(folder, out)]
        else:
            out, mime = "audio.mp3", "audio/mpeg"
            cmd += ["-vn", "-c:a", "copy" if audio == "mp3" else "libmp3lame", os.path.join(folder, out)]
        proc = subprocess.Popen(cmd, stderr=open(os.path.join(folder, "ffmpeg.log"), "w"))
        JOB.update(proc=proc, id=job)
    path = os.path.join(folder, out)
    for _ in range(240):   # up to 2 min: video can start after two segments, audio once it is whole
        done = proc.poll()
        if done is None and video and os.path.exists(path) and open(path).read().count("#EXTINF") >= 2:
            break
        if done is not None:
            if done or not os.path.exists(path):
                return {"ok": False, "msg": "could not convert that link"}
            break
        time.sleep(0.5)
    else:
        stop()
        return {"ok": False, "msg": "that link took too long"}
    return {"ok": True, "path": f"/c/{job}/{out}", "mime": mime, "kind": "video" if video else "audio",
            "name": (info.get("title") or "Link")[:90], "duration": info.get("duration")}


def search(words):
    """Ten YouTube results for the words: id, title, length in seconds, channel."""
    words = " ".join((words or "").split())[:100]
    if not words:
        return {"ok": False, "msg": "type something to search for"}
    got = subprocess.run([BIN + "yt-dlp", "-J", "--flat-playlist", "--no-warnings", "--", "ytsearch10:" + words],
                         capture_output=True, text=True, timeout=45)
    if got.returncode:
        return {"ok": False, "msg": "the search failed"}
    return {"ok": True, "results": [
        {"id": e["id"], "title": (e.get("title") or e["id"])[:120], "duration": e.get("duration"), "channel": (e.get("channel") or "")[:60]}
        for e in json.loads(got.stdout).get("entries", []) if re.fullmatch(r"[A-Za-z0-9_-]{11}", e.get("id") or "")]}


def file_for(url_path):
    """The file behind /c/<job>/<name>, or None."""
    m = re.fullmatch(r"/c/([0-9a-f]{12})/(index\.m3u8|seg\d+\.ts|audio\.mp3)", url_path)
    if not m:
        return None
    path = os.path.join(ROOT, m[1], m[2])
    return path if os.path.isfile(path) else None
