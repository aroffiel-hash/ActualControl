# Runs on the phone (Termux) with the server stopped: log every websocket message, with hard time limits.
import json, time, urllib.request
from samsungtvws import SamsungTVWS

tv = SamsungTVWS(host="192.168.1.84", port=8002, token_file="token.txt", timeout=10, name="PhoneTvRemote")
tv.open()
ws = tv.connection
ws.settimeout(1)


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def listen(seconds):
    end = time.time() + seconds
    while time.time() < end:          # pings reset the socket timeout, so the deadline is ours
        try:
            op, data = ws.recv_data(control_frame=True)
        except Exception as e:
            if "timed out" in str(e).lower():
                continue
            say("recv error:", e)
            return
        if op == 1:
            say("EVENT", data.decode("utf-8", "replace")[:6000])


def key(name, wait):
    say("SEND", name)
    tv.send_key(name)
    listen(wait)


def launch(app_id, wait):
    say("REST launch", app_id)
    urllib.request.urlopen(urllib.request.Request(f"http://192.168.1.84:8001/api/v2/applications/{app_id}", method="POST"), timeout=5).read()
    listen(wait)


say("ask for the installed app list")
ws.send(json.dumps({"method": "ms.channel.emit", "params": {"event": "ed.installedApp.get", "to": "host"}}))
listen(10)
key("KEY_MENU", 5)                    # Settings opens over YouTube
key("KEY_MENU", 5)                    # drops back to the Smart Hub bar
launch("3201907018807", 8)            # Netflix: clears the bar
launch("111299001912", 10)            # back to YouTube
key("KEY_LEFT", 2); key("KEY_UP", 2); key("KEY_ENTER", 6)   # YouTube home -> search screen
key("KEY_RETURN", 4)
say("done")
tv.close()
