# Power-off behaviour of this TV (UN50AU7000)

Measured 16 Dec with the phone server on Wi-Fi.

- After KEY_POWER off, REST (:8001) says "standby" for under 20 s, then the TV stops answering altogether
  (measured: 18 s; at the first check after 2 min it was still silent). Ping gets no reply either.
- Wake-on-LAN still works from that state: /power/on about 3 min after off, REST said "on" after 5.1 s.
  About 2 min after off: on within about 2 s.
- The screen stays black for some seconds after "on" (black at +15 s, YouTube profile picker by +60 s).
- After the 4-hour idle-off (16:51) it was silent at 16:57 and 16:59, and on again at 17:01 before
  anything was sent from here. What turned it on is not known.
- Not measured yet: wake after hours off.

## Wake-time stall (the 12:10 question)
/power/on on the silent TV while calling /health, /state and /key/KEY_MUTE for 45 s (tools/stall_test.py):
- /health at most 217 ms, /state at most 216 ms: the server never stops answering.
- Keys: refused at once until the TV says "on"; then for about 30 s of booting some fail after 3-6 s
  (the per-step timeout, since fixed to 3 s in all); after that about 20 ms.
- Not reproduced on the real TV with the old code. Against a fake TV the old code gave 10 s per key,
  and queued keys waited for each other (100 s for ten presses).

## Standby network behaviour with Developer mode on (16 Dec 2026, 23:2x, one clean run)

Developer mode on, host IP 192.168.1.137. The TV was On and stable for 10 s (REST "on"), then `POST /power/off`
through the phone server. Times are seconds after that call returned (the server had already seen the TV go
standby). Mac polled every 0.5 s: ping, REST :8001, :8002, :9197, :26101.

| t | REST | ping | :8002 | :9197 | :26101 |
|---|---|---|---|---|---|
| while On | on | yes | open | open | open |
| +2.5 s | "standby" | yes | open | closed | open |
| +24.7 s | no answer | no | closed | closed | **closed** |
| to +300 s | no answer | no | closed | closed | closed |

- Power-off to REST unreachable: 24.7 s (the earlier 18 s figure was measured from the key press, this one from the
  server's confirmation, so they are not the same clock; both mean "about 20-25 s").
- :26101 (sdb) stays open for as long as the TV answers on the network (the "standby but reachable" window, about
  22 s) and closes with everything else. It did not reopen during the 5 minutes that followed. So sdb needs the TV
  awake: `sdb connect` fails once the TV has been in standby for more than about 25 s (seen at 22:5x).
- UPnP :9197 closes first, at the standby moment, before REST does.
- Not measured: whether a WoL wake brings :26101 back by itself (needs `sdb connect` again) and whether the
  developer flag survives a standby cycle (REST read developerMode 1 and developerIP 192.168.1.137 after the unplug
  reboot). Nothing was changed.

## Phase 6 tooling needs the TV awake
sdb (:26101) answers only while the TV is on the network (see above), so every sdb or install step needs the TV
On. Phase 6 scripts should wake it first (`POST /power/on?mute=1`), wait for REST "on", and then keep a key-free
activity going for the length of the job, for example `sdb -s 192.168.1.84:26101 shell true` every 30 s, so the
app idle-off (docs/power.md, idle timers) does not fire mid-install. Sending keys to keep it awake is not an
option: it would move focus and could trigger actions. Re-run `sdb connect` after any wake.
