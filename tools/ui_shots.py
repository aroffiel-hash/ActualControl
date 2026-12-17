"""Screenshot the remote page in fixed states with a fake server: python3 ui_shots.py OUTDIR. Never touches the TV."""
import json, os, shutil, subprocess, sys, tempfile, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_server(folder):
    """server.py as the phone would run it, from a throwaway copy so no config.json appears here."""
    for f in ("server.py", "movie_ctl.py", "jellyfin.py", "apps.default.json"):
        shutil.copy(os.path.join(ROOT, f), folder)
    for name in ("websocket", "samsungtvws"):
        sys.modules.setdefault(name, types.SimpleNamespace(SamsungTVWS=None))
    sys.path.insert(0, folder)
    import server
    return server


ON = {"ok": True, "power": "on", "waking": False, "guard": True, "sleep_left": 0, "ad_left": 0, "app": "YouTube",
      "app_key": "youtube", "running": ["YouTube", "Netflix"], "running_keys": ["youtube", "netflix"], "sleep_tv": True, "volume": 24, "muted": False,
      "cap_now": 30, "preset": "movie", "sleep_set": 60, "ad_set": 0, "mac": True}
FILM = {"id": "abc", "name": "Paper.Tiger.2026.1080p.WEB-DL.DDP5.1.H264-GRP",
        "subs": [{"id": "e3", "label": "eng English SDH"}], "resume": 1410, "seen": 2, "dur": 6840}
EP = {"id": "ep2", "name": "Test.Show.S01E02.1080p", "subs": [], "resume": 750, "seen": 1, "dur": 2700, "show": "Test Show", "season": 1, "episode": 2, "label": "S01E02"}
LIST = {"ok": True, "videos": [FILM, EP]}
BROKEN = {"ok": True, "videos": [{**FILM, "incomplete": 23}, EP]}
IDLE = {"ok": True, "playing": False}
STATES = {
    "tv_off": ({**ON, "ok": False, "power": "standby", "app": None, "app_key": None, "running": [], "running_keys": [], "preset": None, "sleep_set": 0}, LIST, IDLE, ""),
    "tv_on": (ON, LIST, IDLE, ""),
    "movie": ({**ON, "app": None, "app_key": None, "running": [], "running_keys": [], "sleep_tv": False, "sleep_left": 3300},
              LIST, {"ok": True, "playing": True, "id": "abc", "name": FILM["name"], "state": "PLAYING", "pos": 1410, "dur": 6840, "sub": "e3", "next": {"label": "S01E03", "in": 9}}, ""),
    "incomplete": (ON, BROKEN, IDLE, ""),
    "mac_off": ({**ON, "mac": False}, {"ok": False, "msg": "the Mac is not sharing movies"}, IDLE, ""),
    "preset_running": (ON, LIST, IDLE, "document.querySelector('[data-p=\"/preset/night\"]').click()"),
    "error": (ON, LIST, IDLE, "document.querySelector('[data-p=\"/preset/sports\"]').click()"),
    "search": (ON, LIST, IDLE, "document.getElementById('ys').value='blender';document.getElementById('ysgo').click();document.getElementById('d_qr').open=true"),
}
STUB = """<script>
const S=%s,L=%s,M=%s,NAME=%s;
window.EventSource=undefined;window.confirm=()=>true;
const DRY={movie:['sound adaptive','picture movie','volume 25','mute off','open Netflix'],night:['sound standard','picture movie','volume 8','mute off'],
 sports:['sound amplify','picture standard','volume 25','mute off'],goodnight:['volume 10','power off'],reset:['sound amplify','picture natural']};
window.fetch=(u,o)=>{let j={ok:true,msg:'ok'};
 if(u==='/state')j=S;else if(u==='/movies')j=L;else if(u==='/movie/status')j=M;
 else if(u==='/config')j={ok:true,cap:100,night_cap:30,night_from:'22:00',night_to:'07:00',app_volume:{},schedules:[],cap_now:S.cap_now,next_episode:true,idle_off_minutes:90,app_idle_hours:4,paused_off_minutes:60,apps_complete:false,idle_warn:true};
 else if(u.startsWith('/queue/list'))j={ok:true,queue:[{n:1,id:'aqz-KE-bpKQ',title:'Big Buck Bunny',duration:635}]};
 else if(u.startsWith('/ytsearch'))j={ok:true,results:[{id:'aqz-KE-bpKQ',title:'Big Buck Bunny 60fps 4K',duration:635,channel:'Blender'},{id:'eRsGyueVLvQ',title:'Sintel',duration:888,channel:'Blender'}]};
 else if(u.includes('dry=1'))j={ok:true,msg:DRY[u.split('/')[2].split('?')[0]]};
 else if(u.startsWith('/preset/')){if(NAME==='preset_running')return new Promise(()=>{});if(NAME==='error')j={ok:false,msg:'TV unreachable: picture was not set'}}
 return Promise.resolve({json:()=>Promise.resolve(j)})};
</script>"""

if __name__ == "__main__":
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    work = tempfile.mkdtemp()
    server = load_server(tempfile.mkdtemp())
    PAGE = server.render_page()
    open(os.path.join(out, "page.js"), "w").write(PAGE.split("<script>")[-1].split("</script>")[0])
    open(os.path.join(out, "queue.js"), "w").write(server.render_queue_page().split("<script>")[-1].split("</script>")[0])
    binary = os.path.join(work, "webshot")
    subprocess.run(["swiftc", "-O", "-o", binary, os.path.join(ROOT, "tools", "webshot.swift")], check=True)
    for name, (state, movies, status, script) in STATES.items():
        stub = STUB % tuple(json.dumps(x) for x in (state, movies, status, name))
        html = PAGE.replace("<style>", stub + "<style>", 1)
        if script:
            html = html.replace("</script></html>", "\nsetTimeout(()=>{%s},600);</script></html>" % script)
        page = os.path.join(work, name + ".html")
        open(page, "w").write(html)
        subprocess.run([binary, page, os.path.join(out, name + ".png")], check=True)
        print(name)
    queue = os.path.join(work, "queue.html")
    stub = STUB % tuple(json.dumps(x) for x in (ON, LIST, IDLE, "queue"))
    open(queue, "w").write(server.render_queue_page().replace("<style>", stub + "<style>", 1).replace(
        "</script></html>", "\nsetTimeout(()=>{document.getElementById('ys').value='blender';search()},600);</script></html>"))
    subprocess.run([binary, queue, os.path.join(out, "queue.png")], check=True)
    print("queue")
