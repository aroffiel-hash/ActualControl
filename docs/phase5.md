# Phase 5 (from the reviewer)

**Do not start** until git, the security mini-step, bug fixes, speed, deterministic presets and UI tasks 1-15 are done and smoke-tested.

## 5.2 transcoding test set

1. **Viva Riva** (the file that froze on the TV)
   - MP4 (brand isom), 1,945,624,764 bytes, 1:40:33, 2.58 Mb/s
   - Video: H.264 High, level 4.1, 1920x1036, 24 fps, progressive, yuv420p, 2 B-frames, 2.25 Mb/s
   - Audio: AAC LC, 5.1, 48 kHz, 384 kb/s
   - **The file is incomplete**: 425 of 1855 MiB blocks are all zeros, and decoding first fails at 17.4 s.
     Nothing about its codecs is at fault, and converting cannot restore the missing parts. Use it as the
     damaged-file case: the server should say the file is incomplete instead of playing it until it freezes.
2. HEVC 10-bit (to be made)
3. AV1 (to be made)

## Rules
- No AI model or external API key in the runtime app; no button that only works with a key. yt-dlp and TMDB allowed (TMDB free key is optional: Movies card looks the same without it, just no posters).
- Camera stays build-time only (tools/eyes.py).
- Each item ends with a probe or smoke test actually run, and a one-line result in docs/CHANGELOG.
- **Order: 1, 3, 5 first; report results before continuing.** Then the rest by value. Stop and report after each item; don't batch.

## Items
1. **Cast anything.** yt-dlp on Mac helper; POST /api/resolve (body URL) -> direct URL + mime, or ffmpeg remux to MP4/TS under /m/ for HLS/rejected codecs. Phone POST /cast -> resolve -> SetAVTransportURI -> Play (reuse movie_ctl). YouTube field becomes "Paste a link" (any site); lounge path only as fallback if DLNA fails. Audio-only plays as audio. **Probe first:** (a) plain MP4 URL from yt-dlp, (b) HLS .m3u8, (c) MP3; record what the TV accepts.
2. **Any file plays.** Deny list of rejected video codecs/profiles (HEVC 10-bit, AV1, VP9 in MKV...), transcode with VideoToolbox to cached MKV, serving the partial file while converting. Smoke: one HEVC 10-bit and one AV1.
3. **Series/binge.** Parse S01E03 / 1x03; group shows in /api/list with per-episode resume. "Continue watching" row above picker (last 3, episode label, resume time). Probe SetNextAVTransportURI; if supported queue next, else tracker starts it at end. Phone shows 15 s "Next: S01E04" countdown with Cancel.
4. **YouTube search and queue.** GET /api/ytsearch?q= (yt-dlp ytsearch10, --flat-playlist -j: title, duration, thumbnail, id). Search box under Send to TV; tap = play via item 1, long-press = queue. Queue persisted on phone, plays in order. Page shows QR of http://192.168.1.81:8765/queue for other phones.
5. **Deep links (probe before building).** samsungtvws run_app(app_id, "DEEP_LINK", meta_tag) for Netflix ("m=<titleId>"), Prime, Disney. If any lands on the title: POST /open (body web URL) + paste field. If none, write finding in docs/ and skip.
6. **TV as display.** Probe SetAVTransportURI with image/jpeg + object.item.imageItem. If it works: Pillow cards from the phone (morning board via schedule type "board": date, timers, unfinished movies), now-playing card while a film prepares, screensaver cycling JPEGs from a Mac folder at a set interval. No weather/calendar without a local keyless source.
7. **Mac screen to TV.** /api/screen start|stop: ffmpeg avfoundation -> MPEG-TS at /m/screen.ts, played via DLNA. 2-4 s latency accepted and documented.
8. **Subtitles (local model only).** No text subs -> "Generate (English)" via whisper.cpp (brew, base/small model, offline) in background, shows as a track. Dual subs: merge two SRTs, second line italic. **If the owner says no models at all, skip.**
9. **iPhone/Mac remotes.** "TV cast" share-sheet shortcut -> /cast; regenerate set with make_shortcuts.py. docs/shortcuts.md: leave home -> /power/off; Sleep Focus -> /preset/night; arrive after 18:00 -> /power/on. Hammerspoon init.lua: F10/F11/F12 -> /toggle/mute, KEY_VOLDOWN, KEY_VOLUP (ship, don't install).
10. **Auto-off / fall asleep.** idle_off_minutes (0 = off): DLNA stopped, no known app visible, no key/volume change that long -> power_off(). "Fall asleep" in Timers: -1 volume/min for N min, then off; any key cancels.
11. **iPhone media to TV.** Upload video/*, image/* to phone ~/tv/media (cap by free space, 2 GB/file), serve like /m/, play via DLNA; progress; delete per item.
12. **Companion view.** While a film plays: current subtitle line, chapters from ffprobe (tap = seek), cast list if TMDB configured. Nothing shown when nothing plays.
13. **Watch log.** ~/tv/log/watch.jsonl (ts, app/title, event), rotated weekly; folded "This week" card (hours per app, films finished); Movies marks unwatched.
14. **Remote parity.** Table of every TM2180 button -> key; verify each with tools/eyes.py; add missing (numbers, colours, EXIT, settings, e-Manual) behind "More keys"; record in docs/keys.md.
15. **Self-healing.** On startup/TV failure: SSDP by UDN, update config.json atomically. Server IP change: regenerate shortcuts, one-line notice in health strip. Movies card notices Mac helper appear/disappear within 20 s.
