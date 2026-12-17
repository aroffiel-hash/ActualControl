# Phone setup (Huawei Mate 20 Pro, EMUI 12.0.0)

Values on 16 Dec 2026. Screenshots are in docs/photos/phone/ (not committed).

| Setting | Before | Now | How |
|---|---|---|---|
| Battery whitelist: com.termux, com.termux.boot | listed | listed | `dumpsys deviceidle whitelist` |
| Battery whitelist: com.termux.api | not listed | listed | `dumpsys deviceidle whitelist +com.termux.api` |
| wifi_sleep_policy | 2 | 2 | `settings put global` |
| wifi_scan_always_enabled | 0 | 0 | `settings put global` |
| App launch: Termux | manual, 3 switches on | unchanged | Battery > App launch |
| App launch: Termux:Boot | manual, 3 switches on | unchanged | Battery > App launch |
| App launch: Termux:API | automatic | manual, auto-launch, secondary launch and background all on | Battery > App launch |
| Stay connected while asleep | on | on | Battery > More settings |
| Power-intensive prompt | not found | | No such option in Battery or in Settings search |
| Keep Wi-Fi on during sleep | no menu | | Not on this build (Wi-Fi > More settings) |

The App launch screen cannot be opened with `am start` (permission denied); go through Settings.

## Dropouts

One seen on 16 Dec: no answer to ping for up to 5 minutes while asleep; Wi-Fi stayed associated.
The health strip at the bottom of the remote shows "phone reachable since". It moves when the Mac
helper gets through again after failing for 30 s or more, so nothing is noticed while the Mac is off.

Two-hour reachability test (16 Dec; one TCP connect to :8765 every 5 min, phone on USB power):
- Heartbeat off: 0 of 24 failed. Weak: the Mac slept part of the time, so later probes came in bunches.
- Heartbeat on: 1 of 24 failed, 15:51:43 ("Host is down"). The phone's own ping to the Mac failed at
  15:51:42, so the phone was awake and running; its ping to the router in the same round did not fail.
  The break was between the phone and the Mac, not the phone asleep. The Mac's Wi-Fi log shows nothing.
- Neither run shows that the heartbeat helps. An iPhone reaching the phone is a separate path and was
  not tested; moving the phone to a wall charger changes its power regime, so test again there.

## Router (Huawei HG8145V5, checked 16 Dec 12:35)

- 192.168.1.81 has a DHCP reservation, and its hardware address matches the phone that is online.
- About 13 h of lease left, so a renewal was not due around the dropout.
- The router showed the phone online for 2 h 37 min, i.e. since about 10:00: by its count the phone
  stayed on the Wi-Fi through the dropout at about 12:10.
- Three old offline entries also carry .81 (one a Windows PC). Not a conflict while they are offline.

## Power and placement

- Charger: a wall charger, left plugged in all the time.
- Placement: on a stand facing the TV, rear camera seeing the whole screen. The camera is only used
  while building. **Moving the phone breaks the screen crop in tools/eyes.py**; refit it before any
  automated OK.

## Deploying without USB

`tools/deploy.sh` uses ssh to 192.168.1.81:8022 and falls back to the USB (adb) tunnel only if that
does not answer. The listener is `tvdoor`, started by run.sh: a copy of sshd under its own name, on the
Wi-Fi address and localhost only, public key only, and only the Mac's key (tv/door_keys on the phone).
It has its own name because the other project's boot script (start-physlab) keeps sshd on Tailscale and
kills processes called sshd. That script is unchanged.

## After a phone reboot

Not yet tried with a real reboot.

1. Unlock the phone once. Termux:Boot starts run.sh (server, heartbeat, tvdoor).
2. Wait two minutes, then open http://192.168.1.81:8765 from another device.
3. If it does not load: open Termux and run `nohup sh ~/tv/run.sh >/dev/null 2>&1 &`.
4. On the Mac run `tools/deploy.sh`; it should say "deploying over Wi-Fi".
5. On the Mac, start movie sharing; the health strip should show Mac with a green dot.
6. Heartbeat: it is off while the file tv/heartbeat.off exists.

## Power-cycle test (not run yet)

Start `python3 tools/reboot_check.py` on the Mac first, then have the owner power-cycle the phone and **unlock it
once** (Termux:Boot only runs after the first unlock). The script times: the network coming back, port 8765,
GET /health (must be within 2 minutes of the network coming back), the Wi-Fi sshd (tvdoor) on :8022, run.sh and one
server process, the heartbeat log written since boot, and, if the phone is on USB, a camera still to compare with
tools/golden/tv_off_reference.jpg (TV off, phone in the same spot).

Time to ready: *to be filled in after the test*.

## Other processes on the phone

An older plain `sshd` (pid 13600 at the time) listens on the Tailscale address only. It belongs to another
project and is **not managed by this project**; leave it alone. Ours is the `tvdoor` sshd on :8022.
