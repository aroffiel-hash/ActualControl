"""Jellyfin client for the phone server (rounds 9-10).

The login lives in the phone's config.json under "jellyfin": url, user, password (the owner's, never in the repo),
plus the access token and user id this module stores there after logging in. Every call uses the token; a 401
logs in again once. Nothing here prints the password or the token.

Used for: (1) resume after a switch - the TV's Jellyfin app restarts whenever another app takes the screen, so the
position is read before and replayed after; (2) Jellyfin music through Music mode - browse, art proxy, audio URL and
playback reporting.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

CLIENT, DEVICE, DEVICE_ID, VERSION = "ActualControl", "Phone remote", "actualcontrol-phone", "1.0"
TV_CLIENT = "Jellyfin for Tizen"
TICKS = 10_000_000

CFG = {}            # the "jellyfin" dict inside the server's CONFIG (same object, so saving CONFIG saves it)
SAVE = [lambda: None]
LOCK = threading.Lock()
IMG_DIR = os.path.expanduser("~/tv/music/jfimg")
LIST_FILE = os.path.expanduser("~/tv/music/jflists.json")
LIST_MAX_AGE = 6 * 3600         # the long lists (all artists, all albums) are refreshed in the background this often
LISTS = {}                      # name -> {"t": fetched at, "items": [...]}
LISTS_LOCK = threading.Lock()


def setup(cfg, save):
    """cfg: CONFIG["jellyfin"] (mutated in place); save(): writes config.json."""
    global CFG
    CFG = cfg
    SAVE[0] = save
    try:
        with open(LIST_FILE) as f:
            LISTS.update(json.load(f))
    except (OSError, ValueError):
        pass
    if configured():
        threading.Thread(target=_refresh_loop, daemon=True).start()


# ---------------- long lists, kept on the phone ----------------
# Listing 3000 artists takes the server ~7 s. The page gets the saved copy at once; a background thread refreshes it
# every 6 h (and at start when it is older), the page's refresh button asks for a fresh one.
def _fetch_list(name):
    return {"artists": lambda: artists(), "albums": all_albums}[name]()


LIGHT = "Fields=ProductionYear,AlbumArtist,ImageTags"


def all_albums(page=500):
    """Every album, in pages of 500 with light fields (the full field set made one big request time out at 20 s)."""
    out, start = [], 0
    while True:
        r = api(f"/Users/{uid()}/Items?IncludeItemTypes=MusicAlbum&Recursive=true&SortBy=SortName&{LIGHT}"
                f"&StartIndex={start}&Limit={page}&EnableTotalRecordCount=false", timeout=60)
        got = r.get("Items", [])
        out += [_item(i) for i in got]
        if len(got) < page:
            return out
        start += page


def refresh_list(name):
    items = _fetch_list(name)
    with LISTS_LOCK:
        LISTS[name] = {"t": time.time(), "items": items}
        tmp = LIST_FILE + ".tmp"
        try:
            os.makedirs(os.path.dirname(LIST_FILE), exist_ok=True)
            with open(tmp, "w") as f:
                json.dump(LISTS, f)
            os.replace(tmp, LIST_FILE)
        except OSError:
            pass
    return items


def cached_list(name, refresh=False):
    """(items, fetched_at). The saved copy when there is one, else fetched now."""
    ent = LISTS.get(name)
    if refresh or not ent:
        items = refresh_list(name)
        return items, LISTS[name]["t"]
    return ent["items"], ent["t"]


def _refresh_loop():
    time.sleep(30)
    while True:
        for name in ("artists", "albums"):
            ent = LISTS.get(name)
            if not ent or time.time() - ent["t"] > LIST_MAX_AGE - 60:
                try:
                    refresh_list(name)
                except Exception:
                    pass
        time.sleep(600)


def configured():
    return bool(CFG.get("url") and CFG.get("user"))


def _auth(token=None):
    a = f'MediaBrowser Client="{CLIENT}", Device="{DEVICE}", DeviceId="{DEVICE_ID}", Version="{VERSION}"'
    return a + (f', Token="{token}"' if token else "")


def _request(path, body=None, method=None, token=None, timeout=20, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(CFG["url"].rstrip("/") + path, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Content-Type": "application/json", "X-Emby-Authorization": _auth(token)})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        payload = r.read()
        if raw:
            return payload, r.headers.get("Content-Type", "")
        return json.loads(payload) if payload else None


def login():
    """AuthenticateByName with the stored user and password; keeps the token and user id in config.json."""
    if not CFG.get("password"):
        raise RuntimeError("Jellyfin: no password in config.json to log in with")
    a = _request("/Users/AuthenticateByName", {"Username": CFG["user"], "Pw": CFG["password"]})
    with LOCK:
        CFG["token"], CFG["user_id"] = a["AccessToken"], a["User"]["Id"]
        SAVE[0]()
    return CFG["token"]


def api(path, body=None, method=None, timeout=20, raw=False):
    """A call with the stored token; on 401 log in again once."""
    if not configured():
        raise RuntimeError("Jellyfin is not set up in config.json")
    if not CFG.get("token"):
        login()
    try:
        return _request(path, body, method, CFG["token"], timeout, raw)
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        login()
        return _request(path, body, method, CFG["token"], timeout, raw)


def uid():
    if not CFG.get("user_id"):
        login()
    return CFG["user_id"]


# ---------- the TV's Jellyfin app: resume after a switch ----------

def tv_session():
    """The TV app's session, the most recently active one if there are several."""
    best = None
    for s in api("/Sessions", timeout=10):
        if s.get("Client") == TV_CLIENT and (best is None or s.get("LastActivityDate", "") > best.get("LastActivityDate", "")):
            best = s
    return best


def now_playing(s):
    """{item, name, pos (s), paused} from a session, or None when nothing plays."""
    np = (s or {}).get("NowPlayingItem")
    if not np:
        return None
    ps = s.get("PlayState") or {}
    return {"item": np["Id"], "name": np.get("Name"), "series": np.get("SeriesName"), "pos": (ps.get("PositionTicks") or 0) / TICKS,
            "paused": bool(ps.get("IsPaused")), "device": s.get("DeviceId")}


def lockscreen_info():
    """For the phone's lock screen: what the TV's Jellyfin plays, or None. Raises on network errors."""
    s = tv_session()
    np = (s or {}).get("NowPlayingItem")
    if not np:
        return None
    ps = s.get("PlayState") or {}
    img = np["Id"] if (np.get("ImageTags") or {}).get("Primary") else (np.get("SeriesId") or np.get("AlbumId") or np.get("ParentId"))
    return {"kind": "jellyfin", "session": s.get("Id"), "item": np["Id"], "title": np.get("Name") or "",
            "artist": np.get("SeriesName") or np.get("AlbumArtist") or ", ".join(np.get("Artists") or []) or "Jellyfin",
            "album": np.get("SeasonName") or np.get("Album") or "", "art": f"/jf/image/{img}" if img else "",
            "pos": round((ps.get("PositionTicks") or 0) / TICKS, 1), "dur": round((np.get("RunTimeTicks") or 0) / TICKS, 1),
            "playing": not ps.get("IsPaused")}


LANGS = {"eng": "English", "spa": "Spanish", "fre": "French", "fra": "French", "ger": "German", "deu": "German", "ita": "Italian",
         "por": "Portuguese", "jpn": "Japanese", "kor": "Korean", "chi": "Chinese", "zho": "Chinese", "rus": "Russian"}


def _sub_label(st):
    lang = st.get("Language") or ""
    name = LANGS.get(lang.lower(), lang.capitalize() if lang else "")
    title = (st.get("Title") or "").strip()
    bits = [name or title or f"Track {st['Index']}"]
    if title and name and title.lower() != name.lower():
        bits.append(title)
    if st.get("IsForced"):
        bits.append("forced")
    if st.get("IsHearingImpaired"):
        bits.append("SDH")
    if st.get("IsExternal"):
        bits.append("file")
    return " · ".join(bits)


def subtitles():
    """Subtitle tracks of what the TV's Jellyfin plays now: {session, item, title, current, tracks}, or None.
    current is the selected track's index, -1 for off."""
    s = tv_session()
    np = (s or {}).get("NowPlayingItem")
    if not np:
        return None
    ps = s.get("PlayState") or {}
    it = api(f"/Users/{uid()}/Items/{np['Id']}", timeout=10)
    srcs = it.get("MediaSources") or [{}]
    src = next((x for x in srcs if x.get("Id") == ps.get("MediaSourceId")), srcs[0])
    tracks = [{"index": st["Index"], "label": _sub_label(st)} for st in src.get("MediaStreams") or [] if st.get("Type") == "Subtitle"]
    cur = ps.get("SubtitleStreamIndex")
    return {"session": s["Id"], "item": np["Id"], "title": np.get("Name") or "", "tracks": tracks,
            "current": -1 if cur is None else cur}


def set_subtitle(session, index):
    """Switch the TV's subtitle track; -1 turns them off. The TV app takes it as a remote command."""
    api(f"/Sessions/{urllib.parse.quote(session)}/Command", body={"Name": "SetSubtitleStreamIndex", "Arguments": {"Index": str(index)}},
        timeout=10)


def remote(session, cmd, seek_to=None):
    """PlayPause | Pause | Unpause | Stop | NextTrack | PreviousTrack | Seek (seek_to in seconds) on the TV's session."""
    q = f"?seekPositionTicks={int(max(0, seek_to) * TICKS)}" if cmd == "Seek" else ""
    api(f"/Sessions/{urllib.parse.quote(session)}/Playing/{cmd}{q}", body={}, timeout=10)


RESUME = {"snap": None, "log": []}


def _log(**kv):
    RESUME["log"] = (RESUME["log"] + [dict(t=round(time.time(), 1), **kv)])[-20:]


def snapshot():
    """Before something takes the screen from Jellyfin: remember what it plays. Never raises."""
    try:
        snap = now_playing(tv_session())
    except Exception as e:
        _log(what="snapshot failed", why=f"{type(e).__name__}: {e}"[:120])
        return None
    if snap:
        snap["t"], snap["launch"] = time.time(), None
    RESUME["snap"] = snap
    _log(what="snapshot", playing=bool(snap), **({k: snap[k] for k in ("name", "pos", "paused")} if snap else {}))
    return snap


def note_launch(asked):
    """The server launched Jellyfin (when the launch was sent). The first launch after a snapshot is the one that
    restarts the app; a later one finds it already in front and changes nothing (menu routines launch it twice)."""
    snap = RESUME["snap"]
    if snap and snap["launch"] is None and asked >= snap["t"]:
        snap["launch"] = asked


def restore(launched_at, wait=40):
    """After Jellyfin was launched again: once its app is back on the server (a session active after the launch),
    play the remembered item from the remembered position, and pause it again if it was paused. Runs in a thread."""
    snap = RESUME["snap"]
    RESUME["snap"] = None
    if not snap or time.time() - snap["t"] > 900:
        return
    gone = time.time() - snap["t"]          # playback stopped when the switch began; resume where it was then
    launched_at = snap["launch"] or launched_at
    deadline = time.time() + wait
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(launched_at))      # launched_at: when the launch was sent
    s = None
    while time.time() < deadline:
        try:
            s = tv_session()
        except Exception:
            s = None
        if s and s.get("LastActivityDate", "")[:19] >= since and s.get("SupportsRemoteControl"):
            break
        time.sleep(0.5)
    else:
        _log(what="restore gave up", why="the TV app did not come back on the server", after=round(time.time() - launched_at, 1))
        return
    back_s = round(time.time() - launched_at, 1)
    cur = now_playing(s)
    if cur and cur["item"] == snap["item"]:
        _log(what="restore skipped", why="still playing", pos=cur["pos"])
        return
    time.sleep(0.5)         # the session exists a moment before its page can take a play command
    ticks = int(max(0.0, snap["pos"]) * TICKS)
    for attempt in range(2):
        try:
            api(f"/Sessions/{s['Id']}/Playing?playCommand=PlayNow&itemIds={snap['item']}&startPositionTicks={ticks}", {}, method="POST")
        except Exception as e:
            _log(what="restore failed", why=f"{type(e).__name__}: {e}"[:120])
            return
        sent_s = round(time.time() - launched_at, 1)
        for _ in range(24):
            time.sleep(0.5)
            cur = now_playing(tv_session())
            if cur and cur["item"] == snap["item"]:
                if snap["paused"]:
                    api(f"/Sessions/{s['Id']}/Playing/Pause", {}, method="POST")
                _log(what="restored", name=snap["name"], left_at=round(snap["pos"], 1), now_at=round(cur["pos"], 1),
                     session_back_s=back_s, play_sent_s=sent_s, playing_s=round(time.time() - launched_at, 1), switch_s=round(gone, 1), paused=snap["paused"])
                return
    _log(what="restore not confirmed", name=snap["name"])


def restore_async(launched_at):
    if RESUME["snap"]:
        threading.Thread(target=restore, args=(launched_at,), daemon=True).start()


# ---------- music library ----------

FIELDS = "Fields=RunTimeTicks,ProductionYear,AlbumArtist,Artists,Album,ChildCount,ImageTags,AlbumId,MediaSources"


def initials(name):
    words = [w for w in "".join(c if c.isalnum() else " " for c in (name or "")).split() if w]
    if not words:
        return "?"
    if len(words) == 1 or not words[0][0].isascii():
        return words[0][:1].upper() if words[0][0].isascii() else words[0][:1]
    return (words[0][0] + words[1][0]).upper()


def placeholder(name):
    """/jf/ph/<hue>/<initials>.svg: the same name always gets the same colour."""
    h = 0
    for c in (name or ""):
        h = (h * 31 + ord(c)) % 360
    return f"/jf/ph/{h}/{urllib.parse.quote(initials(name), safe='')}.svg"


def placeholder_svg(hue, text):
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="480" height="480">'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl({hue},45%,38%)"/>'
            f'<stop offset="1" stop-color="hsl({(hue + 40) % 360},50%,22%)"/></linearGradient></defs>'
            f'<rect width="100" height="100" fill="url(#g)"/>'
            f'<text x="50" y="50" dy=".35em" text-anchor="middle" font-family="Helvetica,Arial,sans-serif" font-size="{42 if len(text) < 2 else 36}" '
            f'font-weight="600" fill="#fff" fill-opacity=".88">{text}</text></svg>').encode()


def _item(i):
    secs = (i.get("RunTimeTicks") or 0) / TICKS
    img = i["Id"] if (i.get("ImageTags") or {}).get("Primary") else (i.get("AlbumId") if i.get("AlbumPrimaryImageTag") else None)
    codec = None
    for ms in i.get("MediaSources") or []:
        for st in ms.get("MediaStreams") or []:
            if st.get("Type") == "Audio":
                codec = st.get("Codec")
                break
    return {"id": i["Id"], "name": i.get("Name"), "type": i.get("Type"), "duration": round(secs) if secs else None,
            "year": i.get("ProductionYear"), "artist": i.get("AlbumArtist") or ", ".join(i.get("Artists") or []) or None,
            "album": i.get("Album"), "album_id": i.get("AlbumId"), "count": i.get("ChildCount"), "codec": codec,
            "image": f"/jf/image/{img}" if img else placeholder(i.get("Album") if i.get("Type") == "Audio" and i.get("Album") else i.get("Name"))}


def _items(query, limit=200):
    r = api(f"/Users/{uid()}/Items?{query}&{FIELDS}&Limit={limit}&EnableTotalRecordCount=false")
    return [_item(i) for i in r.get("Items", [])]


def artists(limit=5000):
    r = api(f"/Artists/AlbumArtists?UserId={uid()}&SortBy=SortName&Limit={limit}&Fields=ImageTags&EnableTotalRecordCount=false")
    return [_item(i) for i in r.get("Items", [])]


def albums(artist=None, limit=300):
    q = "IncludeItemTypes=MusicAlbum&Recursive=true&SortBy=" + ("ProductionYear,SortName" if artist else "SortName")
    if artist:
        q += "&AlbumArtistIds=" + urllib.parse.quote(artist)
    return _items(q, limit)


def playlists():
    return _items("IncludeItemTypes=Playlist&Recursive=true&MediaTypes=Audio&SortBy=SortName", 200)


def tracks(album=None, playlist=None):
    if playlist:
        r = api(f"/Playlists/{urllib.parse.quote(playlist)}/Items?UserId={uid()}&{FIELDS}")
        return [_item(i) for i in r.get("Items", []) if i.get("MediaType") == "Audio"]
    return _items("IncludeItemTypes=Audio&Recursive=true&SortBy=ParentIndexNumber,IndexNumber,SortName&ParentId=" + urllib.parse.quote(album), 500)


def search(q, limit=40):
    term = urllib.parse.quote(q)
    out = []
    for kind in ("MusicArtist", "MusicAlbum", "Audio", "Playlist"):
        out += _items(f"IncludeItemTypes={kind}&Recursive=true&SearchTerm={term}&SortBy=SortName", limit if kind == "Audio" else 15)
    return out


def recent(limit=24):
    r = api(f"/Users/{uid()}/Items/Latest?IncludeItemTypes=Audio&Limit={limit}&GroupItems=true&{FIELDS}")
    return [_item(i) for i in r]


def favorites(limit=100):
    return _items("Filters=IsFavorite&Recursive=true&IncludeItemTypes=MusicAlbum,Audio,Playlist,MusicArtist&SortBy=SortName", limit)


def info(item_id):
    return _item(api(f"/Users/{uid()}/Items/{urllib.parse.quote(item_id)}?{FIELDS}"))


def image(item_id, size=480):
    """Primary image bytes, cached on the phone; (bytes, content type) or (None, None)."""
    safe = "".join(c for c in item_id if c.isalnum())[:40]
    path = os.path.join(IMG_DIR, f"{safe}_{size}.jpg")
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read(), "image/jpeg"
    try:
        data, ctype = api(f"/Items/{safe}/Images/Primary?maxHeight={size}&maxWidth={size}&quality=85&format=Jpg", raw=True, timeout=15)
    except Exception:
        return None, None
    os.makedirs(IMG_DIR, exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return data, ctype or "image/jpeg"


def audio_url(item_id):
    """For ffmpeg: direct stream when the file is AAC, MP3 or FLAC; otherwise the server transcodes to AAC."""
    q = urllib.parse.urlencode({"UserId": uid(), "DeviceId": DEVICE_ID, "MaxStreamingBitrate": 140_000_000, "Container": "mp3,aac,m4a|aac,m4b|aac,flac",
                                "TranscodingContainer": "aac", "TranscodingProtocol": "http", "AudioCodec": "aac", "api_key": CFG["token"] if CFG.get("token") else login()})
    return f"{CFG['url'].rstrip('/')}/Audio/{urllib.parse.quote(item_id)}/universal?{q}"


# ---------- playback reporting, so play counts and resume stay right on the server ----------

def report(kind, item_id, pos_s=0.0, paused=False):
    """kind: start | progress | stop. Never raises (reporting must not break playback)."""
    path = {"start": "/Sessions/Playing", "progress": "/Sessions/Playing/Progress", "stop": "/Sessions/Playing/Stopped"}[kind]
    body = {"ItemId": item_id, "PositionTicks": int(max(0.0, pos_s) * TICKS), "IsPaused": paused, "CanSeek": True,
            "PlayMethod": "Transcode", "PlaySessionId": "ac-" + item_id[:12]}
    try:
        api(path, body, timeout=10)
        return True
    except Exception:
        return False
