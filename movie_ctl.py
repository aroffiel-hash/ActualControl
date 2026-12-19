"""Phone side of "Movies on the TV": drives the TV's DLNA player and remembers where you stopped."""
import json, os, re, threading, time, urllib.error, urllib.parse, urllib.request
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
RESUME_FILE = os.path.join(HERE, "resume.json")
NS = "urn:schemas-upnp-org:service:AVTransport:1"
TV_IP = "192.168.1.84"
HOST = {"base": None, "seen": 0.0}
CUR = {"id": None, "name": None, "sub": "off", "busy": False, "stopped": 0,
       "next": None, "queued": None, "cancelled": False, "left": None, "length": None, "at": 0}
RECENT_FILE = os.path.join(HERE, "recent.json")     # video id -> last time it was started
LOCK = threading.Lock()
OPT = {"next": True}          # "play the next episode automatically", set by the server from config.json
try:
    with open(RESUME_FILE) as f:
        RESUME = json.load(f)
except Exception:
    RESUME = {}
try:
    with open(RECENT_FILE) as f:
        RECENT = json.load(f)
except Exception:
    RECENT = {}


QUEUE_FILE = os.path.join(HERE, "queue.json")
QUEUE_LOCK = threading.Lock()
try:
    with open(QUEUE_FILE) as f:
        QUEUE = json.load(f)
except Exception:
    QUEUE = []


def save_queue():
    with open(QUEUE_FILE, "w") as f:
        json.dump(QUEUE, f)


def queue_add(item):
    vid, title, dur = str(item.get("id")), str(item.get("title") or "")[:120], item.get("duration")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        return False, "not a YouTube video"
    with QUEUE_LOCK:
        if len(QUEUE) >= 50:
            return False, "the queue is full"
        n = max((q["n"] for q in QUEUE), default=0) + 1
        QUEUE.append({"n": n, "id": vid, "title": title or vid, "duration": dur if isinstance(dur, (int, float)) else None})
        save_queue()
    return True, f"queued, {len(QUEUE)} waiting"


def queue_remove(n):
    with QUEUE_LOCK:
        QUEUE[:] = [q for q in QUEUE if q["n"] != n]
        save_queue()
    return True, "removed"


def queue_pop():
    """The next link to play, taken off the queue, or None."""
    with QUEUE_LOCK:
        if not QUEUE:
            return None
        first = QUEUE.pop(0)
        save_queue()
    return "https://www.youtube.com/watch?v=" + first["id"]


def hello(ip, port):
    HOST.update(base=f"http://{ip}:{int(port)}", seen=time.time())


def mac(path, body=None, timeout=60):
    if not HOST["base"] or time.time() - HOST["seen"] > 70:
        raise RuntimeError("the Mac is not sharing movies (is it awake? run Restart Movie Sharing on it)")
    with urllib.request.urlopen(HOST["base"] + path, data=body, timeout=timeout) as r:
        return json.load(r)


def soap(action, args=""):
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action} xmlns:u="{NS}">'
            f'<InstanceID>0</InstanceID>{args}</u:{action}></s:Body></s:Envelope>')
    req = urllib.request.Request(f"http://{TV_IP}:9197/upnp/control/AVTransport1", data=body.encode(), headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{NS}#{action}"'})
    try:
        return urllib.request.urlopen(req, timeout=8).read().decode()
    except urllib.error.HTTPError as e:
        why = re.findall(r"<errorDescription>([^<]+)<", e.read().decode())
        raise RuntimeError("TV refused " + action + (": " + why[0] if why else ""))


def seconds(t):
    m = re.match(r"(\d+):(\d\d):(\d\d)", t or "")
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else 0


def position():
    tag = lambda name, s: (re.findall(f"<{name}>([^<]*)<", s) or [""])[0]
    state = tag("CurrentTransportState", soap("GetTransportInfo"))
    info = soap("GetPositionInfo")
    return state, seconds(tag("RelTime", info)), seconds(tag("TrackDuration", info))


def whole():
    """position(), with the film's real length while it is still being converted (the TV only knows the part made)."""
    state, pos, dur = position()
    return state, pos, CUR["length"] if CUR.get("partial") else dur


def clock(s):
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def seek(sec):
    soap("Seek", f"<Unit>REL_TIME</Unit><Target>{clock(max(0, int(sec)))}</Target>")


def save_resume(vid, pos, dur):
    if vid == "cast":
        return
    if dur and pos > dur * 0.95:
        RESUME.pop(vid, None)
    elif pos > 30:
        RESUME[vid] = pos
    else:
        return
    with open(RESUME_FILE, "w") as f:
        json.dump(RESUME, f)


def media(info):
    """(url, DIDL metadata) for what the Mac's /api/prepare answered."""
    url, caption = HOST["base"] + info["path"], ""
    if info["sub_path"]:
        srt = HOST["base"] + info["sub_path"]
        url += "?sub=" + info["sub_path"].rsplit("/", 1)[1]
        caption = (f'<sec:CaptionInfoEx sec:type="srt">{srt}</sec:CaptionInfoEx>'
                   f'<sec:CaptionInfo sec:type="srt">{srt}</sec:CaptionInfo>')
    didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" xmlns:sec="http://www.sec.co.kr/">'
            f'<item id="0" parentID="-1" restricted="1"><dc:title>{escape(info["name"])}</dc:title>'
            '<upnp:class>object.item.videoItem</upnp:class>'
            f'<res protocolInfo="http-get:*:{info["mime"]}:DLNA.ORG_OP=01">{escape(url)}</res>{caption}</item></DIDL-Lite>')
    return url, didl


def started(vid, info):
    """Note what is on now, and what comes after it."""
    CUR.update(id=vid, name=info["name"], sub=info["sub"], next=info.get("next"), queued=None, cancelled=False, left=None,
               partial=bool(info.get("partial")), length=info.get("duration"), sub_pending=info.get("sub_pending"))
    RECENT[vid] = int(time.time())
    with open(RECENT_FILE, "w") as f:
        json.dump(RECENT, f)


def play(vid, sub="auto", start=None):
    """The TV must already be on. start=None resumes where this video was left."""
    if not re.fullmatch(r"[0-9a-f]{12}", vid or "") or not re.fullmatch(r"auto|off|[ex]\d+", sub or ""):
        return False, "bad request"
    with LOCK:
        info = mac("/api/prepare?" + urllib.parse.urlencode({"id": vid, "sub": sub}))
        if not info["ok"]:
            return False, info.get("msg", "the Mac could not open that video")
        start = RESUME.get(vid, 0) if start is None else start
        if CUR["id"] and CUR["id"] != vid:      # switching films: keep the place in the one that was playing
            try:
                _state, pos, dur = whole()
                save_resume(CUR["id"], pos, dur)
            except Exception:
                pass
        CUR.update(busy=True, stopped=0)
        try:
            url, didl = media(info)
            try:
                soap("Stop")
            except Exception:
                pass
            for attempt in range(8):  # the player needs a moment after power-on
                try:
                    soap("SetAVTransportURI", f"<CurrentURI>{escape(url)}</CurrentURI><CurrentURIMetaData>{escape(didl)}</CurrentURIMetaData>")
                    soap("Play", "<Speed>1</Speed>")
                    break
                except Exception:
                    if attempt == 7:
                        raise
                    time.sleep(3)
            started(vid, info)
            for _ in range(30):
                time.sleep(1)
                state, pos, dur = position()
                if state == "PLAYING" and (dur or info.get("partial") and pos >= 1):
                    if start > 10:
                        try:
                            seek(start - 3)
                        except Exception:
                            if not info.get("partial"):
                                raise
                            return True, "playing from the start: it cannot jump while the film is being converted"
                    note = " without subtitles until the film is converted" if info.get("sub_pending") else ""
                    return True, (f"playing from {clock(start)}" if start > 10 else "playing") + note
            return False, "the TV did not start the video"
        finally:
            CUR["busy"] = False


def play_url(key, name, url, mime, srt=None, start=0):
    """Play any http video the TV can read (e.g. a Jellyfin film the phone passes through), optionally with an .srt.
    The TV must already be on. key names it for the resume list and status."""
    with LOCK:
        if CUR["id"] and CUR["id"] != key:
            try:
                _state, pos, dur = whole()
                save_resume(CUR["id"], pos, dur)
            except Exception:
                pass
        caption = (f'<sec:CaptionInfoEx sec:type="srt">{escape(srt)}</sec:CaptionInfoEx>'
                   f'<sec:CaptionInfo sec:type="srt">{escape(srt)}</sec:CaptionInfo>') if srt else ""
        didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" xmlns:sec="http://www.sec.co.kr/">'
                f'<item id="0" parentID="-1" restricted="1"><dc:title>{escape(name)}</dc:title>'
                '<upnp:class>object.item.videoItem</upnp:class>'
                f'<res protocolInfo="http-get:*:{mime}:DLNA.ORG_OP=01">{escape(url)}</res>{caption}</item></DIDL-Lite>')
        CUR.update(busy=True, stopped=0)
        try:
            try:
                soap("Stop")
            except Exception:
                pass
            for attempt in range(8):
                try:
                    soap("SetAVTransportURI", f"<CurrentURI>{escape(url)}</CurrentURI><CurrentURIMetaData>{escape(didl)}</CurrentURIMetaData>")
                    soap("Play", "<Speed>1</Speed>")
                    break
                except Exception:
                    if attempt == 7:
                        raise
                    time.sleep(3)
            CUR.update(id=key, name=name, sub="file" if srt else "off", next=None, queued=None, cancelled=False, left=None,
                       partial=False, length=None, sub_pending=None, at=start)
            for _ in range(40):
                time.sleep(1)
                state, pos, dur = position()
                if state == "PLAYING" and dur:
                    if start > 10:
                        seek(start - 3)
                    return True, (f"playing from {clock(int(start))}" if start > 10 else "playing") + (" with subtitles" if srt else "")
            CUR["id"] = None
            return False, "the TV did not start the video"
        finally:
            CUR["busy"] = False


def cast(link):
    """Play a web link: the Mac turns it into something the TV takes. The TV must already be on."""
    with LOCK:
        if CUR["id"]:
            try:
                _state, pos, dur = position()
                save_resume(CUR["id"], pos, dur)
            except Exception:
                pass
        info = mac("/api/resolve", link.encode(), timeout=240)
        if not info["ok"]:
            return False, info.get("msg", "the Mac could not read that link")
        CUR.update(busy=True, stopped=0)
        try:
            url = HOST["base"] + info["path"]
            item = "videoItem" if info["kind"] == "video" else "audioItem.musicTrack"
            didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
                    f'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"><item id="0" parentID="-1" restricted="1"><dc:title>{escape(info["name"])}</dc:title>'
                    f'<upnp:class>object.item.{item}</upnp:class>'
                    f'<res protocolInfo="http-get:*:{info["mime"]}:DLNA.ORG_OP=01">{escape(url)}</res></item></DIDL-Lite>')
            try:
                soap("Stop")
            except Exception:
                pass
            for attempt in range(4):  # the player sometimes refuses the first try, e.g. while an app is closing
                try:
                    soap("SetAVTransportURI", f"<CurrentURI>{escape(url)}</CurrentURI><CurrentURIMetaData>{escape(didl)}</CurrentURIMetaData>")
                    soap("Play", "<Speed>1</Speed>")
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    time.sleep(3)
            CUR.update(id="cast", name=info["name"], sub="off", next=None, queued=None, cancelled=False, left=None, partial=False, sub_pending=None,
                       length=info.get("duration"), at=0)
            for _ in range(20):
                time.sleep(1)
                state, pos, _dur = position()
                if state == "PLAYING" and pos >= 1:
                    return True, "playing " + info["name"][:40]
            CUR["id"] = None
            return False, "the TV did not start it"
        finally:
            CUR["busy"] = False


def control(action, arg=None):
    if action in ("pause", "stop"):
        if action == "stop" and CUR["id"]:
            _state, pos, dur = whole()
            save_resume(CUR["id"], pos, dur)
        soap("Pause" if action == "pause" else "Stop")
        if action == "stop":
            CUR["id"] = None
    elif action == "nextcancel":
        CUR["cancelled"] = True
        if CUR["queued"]:   # try to take it back; the tracker stops the TV if it switches anyway
            try:
                soap("SetNextAVTransportURI", "<NextURI></NextURI><NextURIMetaData></NextURIMetaData>")
            except Exception:
                pass
    elif action == "resume":
        soap("Play", "<Speed>1</Speed>")
    elif action in ("seek", "skip") and CUR.get("partial"):
        # the TV cannot jump in a stream that is still being made: start over on the finished copy once there is one
        target = int(arg) if action == "seek" else position()[1] + int(arg)
        info = prepare(CUR["id"])
        if not info or info.get("partial"):
            return False, "cannot jump yet: the film is still being converted"
        return play(CUR["id"], CUR.get("sub_pending") or CUR["sub"], start=max(0, target))
    elif action == "seek":
        seek(int(arg))
    elif action == "skip":
        seek(position()[1] + int(arg))
    elif action == "sub":  # subtitles are fixed when playback starts, so restart at the same spot
        if not CUR["id"]:
            return False, "nothing is playing"
        return play(CUR["id"], arg, start=position()[1])
    return True, "ok"


READY = {"id": None, "at": 0, "ready": False, "pct": None}


def conversion():
    """(finished copy ready, percent done) for a film that is playing without its subtitles; looked at every 10 s."""
    if READY["id"] != CUR["id"]:
        READY.update(id=CUR["id"], at=0, ready=False, pct=None)
    if not READY["ready"] and time.time() - READY["at"] > 10:
        READY["at"] = time.time()
        try:
            got = mac("/api/ready?" + urllib.parse.urlencode({"id": CUR["id"]}), timeout=5)
            READY.update(ready=bool(got.get("ready")), pct=got.get("pct"))
        except Exception:
            pass
    return READY["ready"], READY["pct"]


def status():
    if not CUR["id"]:
        return {"ok": True, "playing": False, "busy": CUR["busy"]}
    state, pos, dur = whole()
    upcoming = None
    if OPT["next"] and CUR["next"] and not CUR["cancelled"] and dur and dur - pos <= 15:
        upcoming = {"label": CUR["next"]["label"], "in": max(0, dur - pos)}
    return {"ok": True, "playing": True, "next": upcoming, "busy": CUR["busy"], "id": CUR["id"], "name": CUR["name"],
            "sub": CUR["sub"], "state": state, "pos": pos, "dur": dur, "cast": CUR["id"] == "cast", **pending_subs()}


def pending_subs():
    """For a film playing without subtitles that are on their way: whether the finished copy is ready."""
    if not CUR.get("sub_pending") or CUR["id"] == "cast":
        return {"sub_pending": False}
    ready, pct = conversion()
    return {"sub_pending": True, "sub_ready": CUR["sub_pending"] if ready else None, "convert_pct": pct}


def listing():
    data = mac("/api/list")
    for v in data["videos"]:
        v["resume"] = RESUME.get(v["id"], 0)
        v["seen"] = RECENT.get(v["id"], 0)
    return data


def prepare(vid):
    info = mac("/api/prepare?" + urllib.parse.urlencode({"id": vid, "sub": "off" if CUR["sub"] == "off" else "auto"}))
    return info if info["ok"] else None


def track():
    """One look at the player: keep the resume point, queue the next episode, notice when the TV moved on."""
    state, pos, dur = whole()
    queued = CUR["queued"]
    if queued and re.search(rf"/(m/{queued['id']}\.|h/{queued['id']}/)", soap("GetPositionInfo")):
        RESUME.pop(CUR["id"], None)              # the TV only moves on after the end
        if CUR["cancelled"] or not OPT["next"]:
            soap("Stop")
            CUR["id"] = None
        else:
            started(queued["id"], queued["info"])
        return
    if state == "TRANSITIONING":     # loading or seeking, not stopped: keep hold of the film
        CUR["stopped"] = 0
        return
    if state in ("PLAYING", "PAUSED_PLAYBACK"):
        CUR["stopped"] = 0
        CUR["left"] = dur - pos if dur else None
        CUR["at"] = pos or CUR["at"]
        save_resume(CUR["id"], pos, dur)
        if OPT["next"] and CUR["next"] and not queued and not CUR["cancelled"] and dur and dur - pos <= 9:
            info = prepare(CUR["next"]["id"])
            if info:
                url, didl = media(info)
                soap("SetNextAVTransportURI", f"<NextURI>{escape(url)}</NextURI><NextURIMetaData>{escape(didl)}</NextURIMetaData>")
                CUR["queued"] = {"id": CUR["next"]["id"], "info": info}
        return
    CUR["stopped"] += 1
    if CUR["stopped"] >= 3 and CUR["id"] == "cast":
        finished = bool(CUR["length"]) and CUR["at"] >= CUR["length"] - 10   # stopped early = someone meant it
        CUR["id"] = None
        link = queue_pop() if finished else None
        if link:
            cast(link)
        return
    if CUR["stopped"] >= 3:                      # stopped from the TV remote, or finished
        follow = CUR["next"] if not queued and not CUR["cancelled"] and CUR["left"] is not None and CUR["left"] <= 5 else None
        CUR["id"] = None
        if follow:                               # it ended before it could be queued
            play(follow["id"], "off" if CUR["sub"] == "off" else "auto", 0)


def tracker():
    while True:
        time.sleep(3)
        try:
            if CUR["id"] and not CUR["busy"]:
                track()
        except Exception:
            pass
