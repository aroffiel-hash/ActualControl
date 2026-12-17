# ActualControl

Local-first companion app for one Samsung AU7000 TV (UN50AU7000, Tizen 6, Spanish menus). It replaces the physical
remote with a web page on the owner's iPhone. No SmartThings, no cloud: everything talks to the TV over the home LAN.

## Architecture

```
 iPhone (Safari, home-screen icon)
        |  http://192.168.1.81:8765   (LAN only, Host/Origin checked)
        v
 Android phone (Huawei, Termux) -- server.py, run.sh supervisor, one persistent TV socket
        |  WebSocket :8002 (keys, token)  REST :8001 (apps, power state)  UPnP :9197 (volume, mute, DLNA)
        |  WoL (wake)   /tvapp WebSocket <- our TV app
        v
 Samsung AU7000 (192.168.1.84) -- runs tv-app/ (ActualControl, TvRmtBase1.Base) in Developer mode
        ^
        |  HLS / MP4 over http :8767
 Mac (192.168.1.137) -- movie_share.py launch agent: film list, conversion (ffmpeg/VideoToolbox), subtitles,
                        link casting (yt-dlp); build-time tools (camera checks, deploy, Tizen CLI)
```

## Hardware
- TV: Samsung UN50AU7000FXZX, Tizen 6.0, no HDMI sources or antenna in use.
- Phone server: Huawei Mate 20 Pro with Termux (sshd on :8022), on a wall charger, pointed at the TV (its camera is
  used only at build time, for photo checks).
- Mac: holds the films and the movie helper; deploys to the phone over Wi-Fi.

## How to run
- **Phone**: `tools/deploy.sh` copies server.py, movie_ctl.py and friends to `~/tv` on the phone over Wi-Fi and
  verifies the running version. `run.sh` keeps the server alive (Termux:Boot). See docs/phone-setup.md.
- **Mac**: movie sharing runs as the launch agent `com.actualcontrol.movieshare` (docs/movie-sharing.md). Logs in
  `~/Library/Logs/actualcontrol/`, cache in `~/Library/Caches/actualcontrol/`.
- **TV app**: `tools/tvapp_install.sh` (TV on, Developer mode on, Tizen CLI and the Samsung certificate profile;
  docs/tizen-setup.md).
- **Tests**: `.venv/bin/python tools/monitor_test.py`, `tools/idle_test.py`; proof scripts in `tools/prove_*.py`.
- Copy `config.example.json` to `config.json`. Secrets (TV token, phone SSH key, certificates) are never in the repo.

## What works
Volume, mute, power on (WoL) and off, app launching, picture mode, TV sleep timer, sound mode (photo-gated menu
route), presets, idle-off, films from the Mac with resume, subtitles and conversion, casting a link, YouTube queue,
our own TV app as the quiet screen the menu routines switch to. Details: docs/HANDOFF.md.

## What doesn't
Deep links into apps (both launch routes ignore them), any app list or event over the TV socket, sound-mode
read-back without the camera, rebooting the TV from software (only standby). See docs/HANDOFF.md, section 4.

## Docs
- docs/HANDOFF.md: start here (for people and assistants).
- docs/decisions.md: standing rules and why.
- docs/devlog/: one entry per work day. docs/reports/: the round reports. docs/photos/: curated proof photos.
- docs/codecs.md, docs/power.md, docs/phase5.md, docs/phase6.md, docs/tizen-setup.md, docs/movie-sharing.md,
  docs/phone-setup.md.
