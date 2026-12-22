# ActualControl: handoff (read this first)

## 1. What this is
ActualControl is a private, one-user companion app for the owner's Samsung AU7000 TV (UN50AU7000FXZX, Tizen 6.0,
Spanish menus). The owner runs it from an icon on his iPhone home screen; the goal is that the physical remote is
never needed. Three machines: an **Android phone** (Huawei Mate 20 Pro, Termux) runs the server (`server.py`, port
8765) and talks to the TV; the **Mac** runs the movie helper (`movie_share.py`, port 8767, launch agent) and all
build-time tools; the **TV** runs our own Tizen web app (`tv-app/`, id `TvRmtBase1.Base`, shown as ActualControl).
Everything stays on the LAN: TV 192.168.1.84, phone 192.168.1.81, Mac 192.168.1.137. No cloud.

## 2. How to resume
- **Clone:** `gh repo clone aroffiel-hash/ActualControl ~/ActualControl`.
- **Secrets are not in the repo:** `token.txt` (TV pairing token), `phone_key` (SSH key for the phone),
  `config.json` (copy from `config.example.json`), `~/SamsungCertificate/TV` (Samsung author/distributor
  certificates, profile "TV", expires 16 Dec 2027), `~/.tizen-private/` (DUID, capability dump, author password).
  The owner holds `~/ActualControl-backup-<date>.tgz` with all of them. Never print their contents.
- **Python:** `python3 -m venv .venv && .venv/bin/pip install samsungtvws` (plus Pillow/numpy for tools/eyes.py).
- **Deploy to the phone (Wi-Fi):** `tools/deploy.sh`. It copies over sshd on 192.168.1.81:8022 (user u0_a209,
  HostKeyAlias `[127.0.0.1]:18022`), restarts, and checks the running file hashes. Never deploy another way.
- **Tests:** `.venv/bin/python tools/monitor_test.py` and `tools/idle_test.py` (fake TV, no hardware).
- **Camera checks:** `tools/eyes.py` grabs a still from the phone camera (adb, or the Wi-Fi sshd fallback) and judges
  it with a named check (`sound_row`, `sound_list:N`, `devdialog`, `clockapp`, ...). `eyes.Approver` approves each
  server KEY_ENTER while the file `~/tv/gate.on` exists on the phone. Build-time only.
- **TV app:** edit `tv-app/`, bump the version in `config.xml`, run `tools/tvapp_install.sh`. Needs the Tizen CLI
  (`~/tizen-studio`, Java 8 first on PATH: `$HOME/.package-manager/jdk/Contents/Home/bin`), the TV **on** and in
  **Developer mode** (host 192.168.1.137), and `sdb connect 192.168.1.84:26101`. Port 26101 only answers while the TV
  is on; wake it first (WoL) and keep it on.
- **Mac helper:** launch agent `com.actualcontrol.movieshare`; restart with "Restart Movie Sharing.command".

## 3. Standing rules (and why)
1. Camera is build-time only: the server must work with no camera.
2. Never send KEY_HOME: it opens the Smart Hub bar, which RETURN never closes.
3. No KEY_ENTER without a passing photo check (while building/testing): an OK on the wrong screen can change a
   setting or start a purchase.
4. Deploy verifies the running version: "copied" once differed from "running".
5. No AI model or API key in the runtime app: nothing outside the LAN to fail or leak.
6. Menu routines close by REST-launching a different app, then the original one again (relaunching the same app
   does not close menus). The different app is now our own `TvRmtBase1.Base`; another streaming app is the fallback.
7. Sound and sleep routines run over the TV app (wired 17 Dec): it is black, silent and ignores keys.
8. Status says "sent, unverified" when nothing confirmed the result.
9. TV settings are changed only with the owner's explicit OK; never sign in, accept or buy anything.
10. Never print secrets; reuse the saved token and never re-pair (keep the TV-side client names `TV Remote` /
    `PhoneTvRemote`).
11. One persistent TV socket. 12. Never move a threshold to turn an unreadable frame into a pass.
13. No photos with account names in the repo. 14. Stop only processes you started.
15. Git: everything on main, no branches; commit after each completed step; end every session (and at least daily)
    with the devlog entry, `git push`, `git status` clean and `git diff origin/main` empty. Owner: `tools/sync.sh`.
16. Fire TV: never send BACK or HOME while VLC is playing or paused on a film unless the owner asks (a BACK closed
    VLC mid-film on 2026-12-21). Seek with MEDIA_REWIND / FAST_FORWARD; stop with fire_play's q.
Full list: docs/decisions.md.

## 4. TV capabilities (evidence in docs/reports and docs/photos)
| Capability | Status | Evidence |
|---|---|---|
| REST :8001 launch by app id, app status, power state | VERIFIED | used every day; tv_round_1 |
| WebSocket :8002 keys | VERIFIED, write-only: no events, app list never answers | tv_round_1 line 39, features_raw.md |
| UPnP volume, mute (:9197), DLNA playback | VERIFIED | server.py, codecs.md |
| Sideloaded apps (ours, Jellyfin) in REST status | VERIFIED: always running:false, visible:false; the launch POST answers only once the app is up (Jellyfin ~14 s) | tv_round_9 |
| UPnP eventing (Probe D) | UNVERIFIED (no result recorded in the repo) | - |
| KEY_PMODE opens the picture mode list | VERIFIED 20/20 | photos/01, 02 |
| KEY_SLEEP opens the timer list | VERIFIED | photos/03, 04 |
| A key for sound mode | NOT POSSIBLE; reached through MENU > Sonido | photos/05-07 |
| KEY_MENU opens full Settings, also over our app | VERIFIED | tv_round_1 a; phase6.md check 3 |
| RETURN closes the Smart Hub bar | NOT POSSIBLE (never closes it) | tv_round_1 c |
| REST relaunch of the same app closes menus | NOT POSSIBLE; a different app does | tv_round_1 d |
| YouTube over DIAL :8080 (open video, close) | VERIFIED | features_raw.md |
| YouTube lounge queue | LIKELY (built; not tested with real episodes) | server.py |
| Deep links into apps (REST and DIAL) | NOT POSSIBLE | docs/deeplinks.md |
| Network after power-off | VERIFIED: gone after ~18-25 s; WoL wakes in ~5 s | docs/power.md |
| Developer mode On, host 192.168.1.137, sdb :26101 only while on | VERIFIED | photos/10, power.md |
| Our app survives reboot, launches by REST | VERIFIED | photos/11-13, phase6.md |
| Codecs refused: H.264 10-bit, DTS, TrueHD, FLAC-in-MP4 | VERIFIED | codecs.md, tv_round_3 |
| Codecs playing: HEVC 8/10-bit, AV1, VP9, AAC/AC3/EAC3/Opus | VERIFIED (sound itself unheard, TV muted) | codecs.md |
| HLS and MP4 over http play; raw TS and direct https don't | VERIFIED | tv_round_2 5.1 |
| Software reboot | NOT POSSIBLE (held KEY_POWER gives standby) | power.md |
| SmartThings cloud setting picture/sound modes | LIKELY, but excluded by owner decision | - |

## 5. Decisions made with the owner
- SmartThings and any cloud: excluded (local only).
- No PIN or https on the LAN page (one user, home LAN; costs Paste & play).
- YouTube autoplay off. Next episode starts automatically with a 15 s Cancel.
- TV auto power-off Off; the app's idle-off replaces it: 4 h with an app open, 90 min on Home, 60 min on a paused
  movie, with a volume-dip warning first.
- YouTube profile pick on launch: LEFT x3, OK.
- Claro video (3201605009454) and ViX (3202009021815) found by a read-only id search on 2026-12-18 and added; MUBI still has no id.
- Firmware auto-update left to the owner.
- Phone moved to a wall charger; deploys over Wi-Fi.
- Gallery rejected as the switch-to app (it asks for a PIN); our own app took its place.
- Phase 6b scoped to two scenes only: WebGL Fluid Simulation and fieldplay.

## 6. Status
| Area | Status | Proof |
|---|---|---|
| Volume, mute, power, WoL, presets, app grid | done | tv_round_1-3 |
| Picture mode | done | photos/01-02, tools/golden/pmode_runs |
| TV sleep timer | done ("sent, unverified") | photos/03-04 |
| Sound mode (gated menu route) | done, ~4/5 pass, refusals change nothing | tv_round_4, photos/05-07 |
| Security (Host/Origin, key allowlist), speed (SSE, hold) | done | tv_round_2 |
| Idle-off | done | tools/idle_test.py |
| Movies from the Mac, resume, conversion, subtitles | done | codecs.md, tv_round_3 |
| Cast a link, series queue | done (generated clips) | tv_round_2 |
| Deep links | blocked (TV) | deeplinks.md |
| UI pass 2 | done on desktop screenshots; iPhone check pending | photos/08-09 |
| Mac launch agent | done; Mac restart test pending | movie-sharing.md |
| Phone power-cycle | not started | phone-setup.md |
| Phase 6 probe app + step 6 | done | phase6.md, tv_round_4 |
| Phase 6b ambient scenes | done: 5 tiles (Ink, Lava lamp, Stars, Interference, Trails), rotation, brightness; Fluid: no tile (owner) | tv_round_6, photos/ambient |
| Music mode | done: YouTube / phone / Mac audio in 10 s WAV segments, 6 WebGL visualizers (19 presets, all >= 43 fps), 10/10 transport checks | tv_round_6, photos/music |
| AVS presets (owner's Winamp folder) | done and closed: 26 presets on the AVS chip via webvs, all >= 24 fps; Milkdrop/Alchemy tuned to reference stills | tv_round_7, tv_round_8, photos/music/r8_* |
| Phone Music folder | done: storage granted over adb, lists and plays | tv_round_8 |
| Jellyfin (official Tizen app, built from source) | done: installed as AprZAARz4r.Jellyfin, tile, REST launch, idle-off and switch-back via "launched by us"; owner signed in; resume after a scene, menu routine or Music mode (exact position, playing again 22-25 s after the switch back) | tv_round_9, tv_round_10, docs/jellyfin.md, photos/jellyfin |
| Jellyfin music in Music mode | done: Jellyfin tab on the page (search, artists, albums, playlists, recent, favorites), queue kind jf, cover overlay small + large, play reports, all visualizers; first segment 0.6-3.5 s | tv_round_10, photos/jellyfin/r10_* |
| Screen section (remote) | done: ambient row + music card, tiles from config.json "screen", ids from tv-app/scenes/manifest.json | tv_round_6, photos/screen |
| Page layout (UI pass 3) | done: Remote first, foldable sections with live summaries, Arrange mode (phone: drag order; wide: Column / Spread / Grid), saved per browser; page reloads itself after a deploy | devlog 2026-12-18, photos/screen/ui3_* |
| Fire Stick (away) | done: ADRIAN's Fire TV (AFTKA) at 192.168.2.100 on the Tenda Wi-Fi, adb debugging allowed for this Mac, VLC 3.7.1 installed; tools/fire_play.py verified (MKV stream on :8768, .srt copied to VLC's folder, keyboard transport, resume). Toshiba/Hisense Android TV at 192.168.1.75 found and parked unpaired | devlog 2026-12-21 |
| iPhone lock-screen controls + Shortcuts (round 11) | built and checked against the live server (all 7 buttons on Music mode, WebKit Media Session); 4 new shortcuts, every shortcut has its own icon; real-iPhone test and background survival time pending the owner | tv_round_11, docs/iphone.md |

## 7. Backlog (priority order)
1. Phone reboot test (tools/reboot_check.py; owner power-cycles).
2. Mac restart test (agent comes back by itself).
3. Hold-button bug (one hold sent 1 press where repeat sent 6).
4. Trackpad gestures and volume drag, tested by touch on the iPhone.
4b. Lock-screen controls on the real iPhone (Safari and home-screen app): card, artwork, each button, survival time
   from ~/tv/lockscreen.log. Then add the Shortcuts to Control Center and the lock-screen corners (docs/iphone.md).
5. RETURN-hold exit of the TV app (untested).
6a. AVS is closed (round 8: 26 presets) unless the owner asks. If he does: Roto Blitter, Simple, Colorfade (~70 more
   presets complete), then why several fast presets draw a white or flat screen. Rebuild: avs-file-decoder (Node)
   -> tools/avs_build.py --allow Movement,Blur,FastBrightness,Bump,Water -> probe on the panel. PATCHES.md lists changes.
6b. Recalibrate tools/eyes.py if the phone stays where it moved during round 8 (the fixed crop gives black frames).
    The values that worked for that position: SCREEN = (500, 150, 1100, 1300); FRAME = "perspective=x0=130:y0=377:
    x1=1238:y1=413:x2=68:y2=1008:x3=1255:y3=1027:sense=source,scale=1140:660"; WARP = "null".
6e. Jellyfin video through our own player (separate task): browse films and episodes on the phone page, direct
    stream or server HLS, resume through the Jellyfin playstate API. Music already does this (round 10).
6c. Fix the frame meter for scenes with a frame cap (it reported 243 fps for trails at fps=30).
7. TV as a display (Mac screen to TV).
8. Whisper subtitles for films without them.
9. iPhone media drop zone.
10. Companion view.
11. Watch log.
12. Remote-parity audit (every physical key has a page equivalent).
13. Shortcuts automations.
14. YouTube queue playback test with real episodes.
15. Seeking on prepared (still converting) streams.
Parked: own-app deep-link probe; two-video PiP probe; standby-network probe with our app running.

## 8. Owner preferences
One user. No HDMI or antenna. Runs the remote from the iPhone home-screen icon. Nothing may depend on the CLI being
open. Wants the physical remote to be unnecessary. Plain language, no corporate filler. Keep the TV muted (or as
low as possible) while testing.

## 9. Paste this into a new Claude chat
```
You are continuing ActualControl, a local-only companion app for one Samsung AU7000 TV.
Read first: README.md, docs/HANDOFF.md, docs/decisions.md, and the newest file in docs/devlog/.
Code: server.py (runs on the Android phone), movie_share.py (Mac launch agent), tv-app/ (Tizen app).
Never print secrets (token.txt, phone_key, certificates, DUID); they are not in the repo.
Never send KEY_HOME; never send KEY_ENTER without a passing tools/eyes.py photo check.
Change no TV setting and accept/sign in/buy nothing without the owner's explicit OK. Keep the TV muted.
Deploy only with tools/deploy.sh; reuse the saved token, never re-pair; stop only processes you started.
Report results as "sent, unverified" when nothing confirmed them.
For a status report, write ~/Downloads/tv_round_<n>.txt: STATE AS LEFT, RESULTS BY STEP, BLOCKED, QUESTIONS.
Git: main only. End every session with a docs/devlog entry, git push, clean status, empty diff vs origin/main.
```
