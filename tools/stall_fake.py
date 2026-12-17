#!/usr/bin/env python3
"""How long do /health, /state and /key take when the TV is not really there? Runs a copy of the server on
this Mac against a fake TV. Nothing is sent to the real TV or the phone.
  silent     nothing answers at all
  halfdead   REST says the TV is on; the websocket and UPnP ports accept and then say nothing
usage: stall_fake.py [server.py]   (default: the one in the repo)"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "http://127.0.0.1:8799"


class Rest(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"device": {"PowerState": "on"}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def call(path, method="GET"):
    began = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(URL + path, method=method), timeout=200) as r:
            msg = json.load(r).get("msg", "ok")
    except OSError as e:
        msg = f"{type(e).__name__}: {e}"
    return time.time() - began, msg


def run(source, tv_ip):
    work = tempfile.mkdtemp()
    for name in ("movie_ctl.py", "jellyfin.py", "apps.default.json"):
        shutil.copy(os.path.join(ROOT, name), work)
    text = open(source).read()
    for key, value in (("TV_IP", f'"{tv_ip}"'), ("TV_MAC", '"00:00:00:00:00:00"'), ("BROADCAST", '"127.0.0.1"'),
                       ("PORT", "8799"), ("BIND", '"127.0.0.1"')):
        lines = text.split("\n")
        at = next(i for i, line in enumerate(lines) if line.startswith(key + " = "))
        lines[at] = f"{key} = {value}"
        text = "\n".join(lines)
    open(os.path.join(work, "server.py"), "w").write(text)
    server = subprocess.Popen([os.path.join(ROOT, ".venv/bin/python"), "server.py"], cwd=work,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(4)
        for path, method in (("/health", "GET"), ("/state", "GET"), ("/key/KEY_MUTE", "POST"), ("/key/KEY_VOLUP", "POST")):
            took, msg = call(path, method)
            print(f"  alone  {path:15} {took * 1000:7.0f} ms  {msg}")
        # ten presses 0.1 s apart, with /health and /state asked while they are pending
        results = [None] * 10

        def press(i):
            results[i] = call("/key/KEY_MUTE", "POST")

        threads = [threading.Thread(target=press, args=(i,)) for i in range(10)]
        began = time.time()
        for t in threads:
            t.start()
            time.sleep(0.1)
        for path in ("/health", "/state"):
            print(f"  during {path:15} {call(path)[0] * 1000:7.0f} ms")
        for t in threads:
            t.join()
        print(f"  10 presses: slowest {max(r[0] for r in results) * 1000:.0f} ms, all answered after {time.time() - began:.1f} s")
        for msg in sorted({r[1] for r in results}):
            print(f"    {sum(r[1] == msg for r in results)} x {msg}")
    finally:
        server.kill()
        server.wait()


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "server.py")
    print("silent TV")
    run(source, "10.255.255.1")
    rest = ThreadingHTTPServer(("127.0.0.1", 8001), Rest)
    threading.Thread(target=rest.serve_forever, daemon=True).start()
    mute = []
    for port in (8002, 9197):      # accept the connection, then never say anything
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(128)
        mute.append(s)
    print("half-dead TV")
    run(source, "127.0.0.1")
