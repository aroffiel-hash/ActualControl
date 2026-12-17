#!/usr/bin/env python3
"""BUILD-TIME / TEST ONLY. Asks the Jellyfin server about the TV's session. Runs ON THE PHONE, where the login is:
   ssh <phone> "python3 - sessions" < tools/jf_session.py      (also: items | play SESSION ITEM | userdata ITEM)
Reads url/user/password from ~/tv/config.json "jellyfin" and never prints them."""
import json, os, sys, urllib.request
c = json.load(open(os.path.expanduser("~/tv/config.json")))["jellyfin"]
AUTH = 'MediaBrowser Client="ActualControl", Device="phone", DeviceId="actualcontrol-phone", Version="1"'
def call(path, body=None, token=None, method=None):
    h = {"Content-Type": "application/json", "X-Emby-Authorization": AUTH + (f', Token="{token}"' if token else "")}
    r = urllib.request.Request(c["url"] + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
    with urllib.request.urlopen(r, timeout=20) as f:
        t = f.read(); return json.loads(t) if t else None
a = call("/Users/AuthenticateByName", {"Username": c["user"], "Pw": c["password"]})
tok, uid = a["AccessToken"], a["User"]["Id"]
cmd = sys.argv[1] if len(sys.argv) > 1 else "sessions"
def sessions():
    out = []
    for s in call("/Sessions", token=tok):
        if s.get("DeviceId") == "actualcontrol-phone": continue
        np = s.get("NowPlayingItem") or {}; ps = s.get("PlayState") or {}
        out.append({"id": s["Id"], "client": s.get("Client"), "device": s.get("DeviceName"), "last": s.get("LastActivityDate"),
                    "playing": np.get("Name"), "series": np.get("SeriesName"), "item": np.get("Id"),
                    "pos_s": round((ps.get("PositionTicks") or 0) / 1e7, 1), "paused": ps.get("IsPaused"),
                    "remote": s.get("SupportsRemoteControl")})
    return out
if cmd == "sessions":
    print(json.dumps(sessions(), indent=0))
elif cmd == "items":
    r = call(f"/Users/{uid}/Items/Resume?Limit=5&MediaTypes=Video", token=tok)["Items"]
    r += call(f"/Users/{uid}/Items?IncludeItemTypes=Movie,Episode&Recursive=true&SortBy=Random&Limit=5&Fields=RunTimeTicks", token=tok)["Items"]
    print(json.dumps([{"id": i["Id"], "name": i["Name"], "type": i["Type"], "series": i.get("SeriesName"), "min": round((i.get("RunTimeTicks") or 0) / 6e8)} for i in r], indent=0))
elif cmd == "play":
    sid, item = sys.argv[2], sys.argv[3]
    call(f"/Sessions/{sid}/Playing?playCommand=PlayNow&itemIds={item}", {}, token=tok, method="POST"); print("sent")
if cmd == "userdata":
    i = call(f"/Users/{uid}/Items/{sys.argv[2]}", token=tok)
    print(i["Name"], "resume at", round(i["UserData"].get("PlaybackPositionTicks", 0) / 1e7, 1), "s; last played", i["UserData"].get("LastPlayedDate"))
