# Phase 6: our own Tizen web app

Status 17 Dec 2026: the probe works and replaces the "different app" trick. No player yet (not started, by decision).

## What exists
- `tv-app/`: `TvRmtBase1.Base` ("TV Remote Base", v1.0.2). Black screen, a dim clock, a WebSocket to
  `ws://192.168.1.81:8765/tvapp` that sends `hello` and `app:<id>` on open (reconnects every 5 s). Registers every
  remote key except the ones the TV must keep (Menu, Volume*, Mute, Power, Home, Source, Tools, Info, Search,
  SmartHub, Extra) and swallows all the others. A 2 s hold of RETURN exits (not tested on the real TV: the server has
  no way to hold RETURN yet). Privileges: `tv.inputdevice`, `internet`. Nothing else.
- `tools/tvapp_install.sh`: package, push and install (`tizen install` only prints "Failed" for the file name with
  spaces; the TV's own `vd_appinstall` shows the real result). Needs Tizen CLI on PATH, the TV On (docs/tizen-setup.md).
- Phone server: `GET /tvapp` (WebSocket upgrade, only from the TV's address; the origin guard is otherwise unchanged),
  `GET /tvapp/status` (connected count, last messages). `POST /reboot` (held KEY_POWER; the TV only goes to standby).
- `BASE_APP` in `server.py`: the menu routines (sound, TV sleep timer) now close Settings by launching it instead of
  Netflix/YouTube. If it is not installed the old switch is used and `base_app_missing` appears in /holdlog.

## The five checks (photos in the scratchpad, none committed: some show profile names)
1. REST launch by id (`POST /api/v2/applications/TvRmtBase1.Base`, from the phone): the clock is on screen. Pass.
2. Survives a reboot: a standby cycle and a real reboot (physical power button): still installed, launches. Pass.
3. KEY_MENU from inside it opens Settings: pass after a fix. The first builds swallowed it because the key-name
   pattern was upper case; Tizen names are `Menu`, `VolumeUp`. Never register or swallow what the TV owns.
4. Arrows and ENTER do nothing: four arrows and a photo-gated ENTER left the screen unchanged. Pass.
5. App switch away (YouTube) and back: pass; the WebSocket reconnects.

Photo check for this app: `tools/eyes.py` `clockapp` (dark frame, clock present; fails on Settings, YouTube, Apps,
dark standby, the Developer dialog).

## Step 6: the menu routines through the app
`close_menu_by_switching()` launches `TvRmtBase1.Base` and waits for its own WebSocket hello (the TV's REST status never
reports it as "visible", which made the first version time out and fall back to Netflix every time: 5 of 5). After the
fix the fallback was used 0 times. Sound route through it, `tools/prove_sound_base.py`, YouTube in front, every ENTER
through the photo gate, 5 runs: 4 passed (menu opened, mode picked, YouTube back in front, Sound panel photo shows the
mode), 1 refused by the gate (the Settings menu had not opened yet at the first check; nothing was changed). Before
the fix: 2 of 5 passed and 3 refused (1 menu not open, 2 on the first list item), so a refusal rate of about 1 in 5 is
normal for this gate and is the safe outcome. TV sleep timer uses the same close. The remote shows "Pauses what's
playing for ~10 s" before a sound-changing preset or a TV-timer sleep while something is playing; the movie path saves
the position and restarts there as the subtitle change does.

## What the TV needs from us (found on the way)
- Developer mode: Apps > 12345 > On + the Mac's IP, then a real restart (physical power button 2 s or unplug).
  A restart through the API (`POST /reboot`, held KEY_POWER) only gives standby.
- sdb (:26101) answers only while the TV is On and on the network (docs/power.md). A Phase 6 job wakes it first.
- The distributor certificate is tied to the TV's DUID and the Samsung account; it expires 16 Dec 2027. The app has to
  be reinstalled after that, and after Developer mode is switched off or the host IP changes.
- Everything Samsung-related lives outside the repo: `~/SamsungCertificate/TV`, `~/.tizen-private/`. `tizen package`
  writes signature files into `tv-app/`; they are gitignored (they hold certificates).

## What a player version would need
1. Playback through `webapis.avplay` (Samsung's AVPlay): privilege `http://developer.samsung.com/privilege/avplay`,
   `<script src="$WEBAPIS/webapis/webapis.js">`. It plays HTTP/HLS/DASH and local MKV, takes external subtitles
   (`setExternalSubtitlePath`, SRT/SMI/VTT), real seeking, and reports position. That replaces the DLNA route, which
   cannot seek a growing HLS stream and shows no subtitles on it (docs/codecs.md).
2. Codec table first: AVPlay may accept different codecs than the DLNA renderer (H.264 10-bit, DTS, TrueHD). Re-run
   the probe from docs/codecs.md through AVPlay before deciding what movie_share still has to convert.
3. Control channel: the app already holds a WebSocket to the phone. Commands (load url, play/pause, seek, subtitle,
   stop) go phone -> app, state (position, duration, ended, error) goes app -> phone. The phone page stays the only UI.
4. Source: the Mac's movie_share URLs (`http://192.168.1.137:8767/...`); needs the `internet` privilege (have it) and
   the Mac awake (docs/movie-sharing.md).
5. Keys: register the media keys (play, pause, stop, rewind, forward) and map them to the same commands; keep
   Menu/Volume/Power/Home with the TV. Keep the long-RETURN exit, and test it.
6. Idle: the TV's own auto power-off and the screen saver; AVPlay holds the screen on while playing, our app needs
   `tizen.power.request('SCREEN', 'SCREEN_NORMAL')` while a film plays and a release when it stops.
7. Subtitles on the fly: "Subtitles ready" no longer needs a restart if AVPlay can switch them live.
8. Install and update: `tools/tvapp_install.sh` bumps the version in `config.xml`, TV On, one command.
9. Risks: certificate expiry, Samsung changing Developer mode behaviour in a firmware update, and a firmware that
   rejects dev-signed apps after the TV is reset.

## Phase 6b, ambient scenes (take two: benchmark first)

Scope changed on 2026-12-17: benchmark first, then five original candidates written to that budget. Full numbers are in
docs/tv-bench.md. The owner picks from docs/photos/ambient/, and only picked scenes get tiles (`AMBIENT_TILES` in
server.py, empty until then). Final settings per scene:
- Ink: `scenes/ink.html`, 480x270 (scale 0.25), 3 octaves, 46.9 fps.
- Interference: `scenes/plasma.html`, 960x540, 59.8 fps.
- Lava lamp: `scenes/lava.html`, 960x540, 8 blobs, 58.4 fps.
- Trails: `scenes/trails.html`, 960x540, 8k particles, 58.2 fps (54% JS busy; cap at 30 fps if picked).
- Stars: `scenes/stars.html`, 1920x1080, 3x1500 stars, 58.9 fps.
- Fluid (earlier scope, kept): `scenes/fluid.html`, sim 128 / dye 512, no bloom, 32.5 fps.
- Field (earlier scope, kept): `scenes/field.html`, works on the Mac, not measured on the TV.
Routes: POST /ambient/<scene> (body {"q": settings, "bright": 0-100}), POST /ambient/off, POST /ambient/bright/<n>.
Idle-off: a showing scene is "ambient scene", off after ambient_off_minutes (default 120).
