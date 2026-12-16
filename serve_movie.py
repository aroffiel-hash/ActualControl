"""Share ONE video (and optionally one .srt) with the TV only. Usage: serve_movie.py VIDEO [SRT]"""
import os, re, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TV_IP, PORT = "192.168.1.84", 8766
VIDEO = sys.argv[1]
SRT = sys.argv[2] if len(sys.argv) > 2 else None
TYPES = {".mkv": "video/x-mkv", ".mp4": "video/mp4", ".srt": "text/srt"}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def serve(self, body):
        if self.client_address[0] not in (TV_IP, "127.0.0.1"):
            return self.send_error(403)
        ext = os.path.splitext(self.path)[1].lower()
        path = SRT if ext == ".srt" else VIDEO if self.path.startswith("/movie") else None
        if not path:
            return self.send_error(404)
        size = os.path.getsize(path)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2] or end), end)
            else:
                start = max(size - int(m[2]), 0)
        if start > end:
            return self.send_error(416)
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("transferMode.dlna.org", "Streaming")
        self.send_header("contentFeatures.dlna.org", "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000")
        if SRT and ext != ".srt":
            self.send_header("CaptionInfo.sec", f"http://{self.headers.get('Host')}/subs.srt")
        self.end_headers()
        if not body:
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
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self.serve(True)

    def do_HEAD(self):
        self.serve(False)

    def log_message(self, fmt, *args):
        print(self.address_string(), self.command, self.path, self.headers.get("Range", ""), fmt % args, flush=True)


ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
