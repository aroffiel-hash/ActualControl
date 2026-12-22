"""Play a video file from this Mac on a Roku, without mirroring the screen.

  .venv/bin/python tools/roku_play.py FILE.mp4 [--roku 192.168.2.104] [--title "Name"]

Serves FILE on <this Mac's en0 address>:8767 (Range + CORS) and asks the Roku (ECP, port 8060) to play it in its
built-in player ("Play on Roku", app 15985). Subtitles must already be drawn into the picture: the Roku player
takes no subtitle file this way (make one with ffmpeg-full's subtitles filter).
Prints the player state every 10 s. stdin: pause | play (both toggle Play/Pause) | fwd | rev | back | stop
Keeps serving until 'stop' or Ctrl-C (the Roku reads the file as it plays).
"""
import argparse, os, re, subprocess, sys, threading, time, urllib.parse, urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cast_movie import Files, my_ip, PORT       # same Range + CORS file server


def ecp(roku, path, post=True):
    req = urllib.request.Request(f"http://{roku}:8060{path}", data=b"" if post else None, method="POST" if post else "GET")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def player(roku):
    code, body = ecp(roku, "/query/media-player", post=False)
    if code != 200:
        return f"(media-player query answered {code})"
    state = (re.findall(r'<player[^>]*state="([^"]+)"', body) or ["?"])[0]
    pos = (re.findall(r"<position>(\d+) ms", body) or ["0"])[0]
    dur = (re.findall(r"<duration>(\d+) ms", body) or ["0"])[0]
    return f"{state} {int(pos) // 1000}/{int(dur) // 1000} s"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--roku", default="192.168.2.104")
    ap.add_argument("--title")
    args = ap.parse_args()
    bind = my_ip()
    Files.FILES = {"movie.mp4": (args.file, "video/mp4")}
    srv = ThreadingHTTPServer((bind, PORT), Files)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://{bind}:{PORT}/movie.mp4"
    title = args.title or re.sub(r"[._]+", " ", os.path.splitext(os.path.basename(args.file))[0])
    print("serving", url, flush=True)
    q = urllib.parse.urlencode({"t": "v", "u": url, "videoName": title, "videoFormat": "mp4", "k": "(null)"})
    code, body = ecp(args.roku, f"/input/15985?{q}")
    print(f"Roku play request answered {code}" + (f": {body[:200]}" if body.strip() else ""), flush=True)
    if code >= 400:
        print("refused: the Roku's 'Control by mobile apps' setting blocks this. Use QuickTime's AirPlay button instead.")
        srv.shutdown()
        sys.exit(3)
    stop = threading.Event()

    def report():
        while not stop.wait(10):
            print(f"[{time.strftime('%H:%M:%S')}] {player(args.roku)}", flush=True)

    threading.Thread(target=report, daemon=True).start()
    keys = {"pause": "Play", "play": "Play", "fwd": "Fwd", "rev": "Rev", "back": "Back"}
    for line in sys.stdin:
        cmd = line.strip()
        if cmd == "stop":
            break
        if cmd in keys:
            print(cmd, "->", ecp(args.roku, "/keypress/" + keys[cmd])[0], flush=True)
        elif cmd:
            print("commands: pause | play | fwd | rev | back | stop", flush=True)
    stop.set()
    ecp(args.roku, "/keypress/Back")
    srv.shutdown()
    print("stopped", flush=True)


if __name__ == "__main__":
    main()
