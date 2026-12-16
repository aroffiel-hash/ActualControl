# Phase 6: our own Tizen web app (queued after Phase 5.2, transcoding; not started)

## Probe
1. Owner, with the physical remote: Apps > 12345 > Developer mode on, host IP = the Mac.
2. Mac: install Tizen Studio CLI; create a Samsung certificate (needs the owner's Samsung account once;
   store nothing in the repo); `sdb connect 192.168.1.84:26101`.
3. Build and install a minimal web app: black screen, a clock, swallows all keys, opens a WebSocket to
   the phone and reports "hello".

## Verify
- Launches over REST by its id.
- Survives a TV reboot.
- KEY_MENU from inside it opens Settings.
- Arrows and ENTER inside it do nothing.

Report. If all pass, it becomes the switch-to app for the sound and sleep routines, and we plan the player.
