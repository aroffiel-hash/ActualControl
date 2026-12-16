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

Two-hour ping test: result to be added.

## Router (Huawei HG8145V5, checked 16 Dec 12:35)

- 192.168.1.81 has a DHCP reservation, and its hardware address matches the phone that is online.
- About 13 h of lease left, so a renewal was not due around the dropout.
- The router showed the phone online for 2 h 37 min, i.e. since about 10:00: by its count the phone
  stayed on the Wi-Fi through the dropout at about 12:10.
- Three old offline entries also carry .81 (one a Windows PC). Not a conflict while they are offline.
