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
