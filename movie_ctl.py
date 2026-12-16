"""Phone side of "Movies on the TV": drives the TV's DLNA player and remembers where you stopped."""
import json, os, re, threading, time, urllib.error, urllib.parse, urllib.request
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
RESUME_FILE = os.path.join(HERE, "resume.json")
NS = "urn:schemas-upnp-org:service:AVTransport:1"
TV_IP = "192.168.1.84"
HOST = {"base": None, "seen": 0.0}
CUR = {"id": None, "name": None, "sub": "off", "busy": False, "stopped": 0}
LOCK = threading.Lock()
try:
    with open(RESUME_FILE) as f:
        RESUME = json.load(f)
except Exception:
    RESUME = {}


def hello(ip, port):
    HOST.update(base=f"http://{ip}:{int(port)}", seen=time.time())


def mac(path, body=None, timeout=60):
    if not HOST["base"] or time.time() - HOST["seen"] > 70:
        raise RuntimeError("the Mac is not sharing movies (open Start Movie Sharing on it)")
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


def play(vid, sub="auto", start=None):
    """The TV must already be on. start=None resumes where this video was left."""
    if not re.fullmatch(r"[0-9a-f]{12}", vid or "") or not re.fullmatch(r"auto|off|[ex]\d+", sub or ""):
        return False, "bad request"
    with LOCK:
        info = mac("/api/prepare?" + urllib.parse.urlencode({"id": vid, "sub": sub}))
        if not info["ok"]:
            return False, info.get("msg", "the Mac could not open that video")
        start = RESUME.get(vid, 0) if start is None else start
        CUR.update(busy=True, stopped=0)
        try:
            url, caption, extra = HOST["base"] + info["path"], "", ""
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
            CUR.update(id=vid, name=info["name"], sub=info["sub"])
            for _ in range(30):
                time.sleep(1)
                state, pos, dur = position()
                if state == "PLAYING" and dur:
                    if start > 10:
                        seek(start - 3)
                    return True, f"playing from {clock(start)}" if start > 10 else "playing"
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
            CUR.update(id="cast", name=info["name"], sub="off")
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
            _state, pos, dur = position()
            save_resume(CUR["id"], pos, dur)
        soap("Pause" if action == "pause" else "Stop")
        if action == "stop":
            CUR["id"] = None
    elif action == "resume":
        soap("Play", "<Speed>1</Speed>")
    elif action == "seek":
        seek(int(arg))
    elif action == "skip":
        seek(position()[1] + int(arg))
    elif action == "sub":  # subtitles are fixed when playback starts, so restart at the same spot
        if not CUR["id"]:
            return False, "nothing is playing"
        return play(CUR["id"], arg, start=position()[1])
    return True, "ok"


def status():
    if not CUR["id"]:
        return {"ok": True, "playing": False, "busy": CUR["busy"]}
    state, pos, dur = position()
    return {"ok": True, "playing": True, "busy": CUR["busy"], "id": CUR["id"], "name": CUR["name"],
            "sub": CUR["sub"], "state": state, "pos": pos, "dur": dur, "cast": CUR["id"] == "cast"}


def listing():
    data = mac("/api/list")
    for v in data["videos"]:
        v["resume"] = RESUME.get(v["id"], 0)
    return data


def tracker():
    while True:
        time.sleep(5)
        try:
            if CUR["id"] and not CUR["busy"]:
                state, pos, dur = position()
                if state in ("PLAYING", "PAUSED_PLAYBACK"):
                    CUR["stopped"] = 0
                    save_resume(CUR["id"], pos, dur)
                else:
                    CUR["stopped"] += 1
                    if CUR["stopped"] >= 3:  # stopped from the TV remote, or finished
                        CUR["id"] = None
        except Exception:
            pass
