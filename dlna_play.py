"""Run on the phone: tell the TV to play a URL over DLNA. Usage: dlna_play.py play URL SUBURL | status | stop"""
import sys, time, re, urllib.request
from xml.sax.saxutils import escape

CTL = "http://192.168.1.84:9197/upnp/control/AVTransport1"
NS = "urn:schemas-upnp-org:service:AVTransport:1"


def soap(action, args=""):
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action} xmlns:u="{NS}">'
            f'<InstanceID>0</InstanceID>{args}</u:{action}></s:Body></s:Envelope>')
    req = urllib.request.Request(CTL, data=body.encode(), headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{NS}#{action}"'})
    try:
        return urllib.request.urlopen(req, timeout=15).read().decode()
    except urllib.error.HTTPError as e:
        return "ERROR " + " ".join(re.findall(r"<error(?:Code|Description)>([^<]+)<", e.read().decode()))


def status():
    a, b = soap("GetTransportInfo"), soap("GetPositionInfo")
    f = lambda tag, s: (re.findall(f"<{tag}>([^<]*)<", s) or ["?"])[0]
    print(f("CurrentTransportState", a), f("CurrentTransportStatus", a), f("RelTime", b), "/", f("TrackDuration", b))


if sys.argv[1] == "play":
    url, sub = sys.argv[2], sys.argv[3]
    didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" xmlns:sec="http://www.sec.co.kr/">'
            '<item id="0" parentID="-1" restricted="1"><dc:title>Movie</dc:title>'
            '<upnp:class>object.item.videoItem</upnp:class>'
            f'<res protocolInfo="http-get:*:video/x-mkv:DLNA.ORG_OP=01">{url}</res>'
            f'<sec:CaptionInfoEx sec:type="srt">{sub}</sec:CaptionInfoEx>'
            f'<sec:CaptionInfo sec:type="srt">{sub}</sec:CaptionInfo></item></DIDL-Lite>')
    print("set:", soap("SetAVTransportURI", f"<CurrentURI>{url}</CurrentURI><CurrentURIMetaData>{escape(didl)}</CurrentURIMetaData>")[:200].split("<s:Body>")[-1][:80])
    print("play:", soap("Play", "<Speed>1</Speed>").split("<s:Body>")[-1][:80])
    for _ in range(4):
        time.sleep(5)
        status()
elif sys.argv[1] == "stop":
    print(soap("Stop").split("<s:Body>")[-1][:80])
elif sys.argv[1] in ("seek", "pause", "resume"):
    if sys.argv[1] == "seek":
        r = soap("Seek", f"<Unit>REL_TIME</Unit><Target>{sys.argv[2]}</Target>")
    else:
        r = soap("Pause") if sys.argv[1] == "pause" else soap("Play", "<Speed>1</Speed>")
    print(r.split("<s:Body>")[-1][:80])
    time.sleep(1)
    status()
else:
    status()
