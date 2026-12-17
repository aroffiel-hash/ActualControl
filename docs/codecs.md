# What this TV (UN50AU7000) plays over DLNA

Measured 16 Dec with generated 25 s 1080p24 clips, played from the Mac. Each was judged by the TV's transport
state and a photo of the screen. The TV was muted: "plays" means it started, the position advanced and no
warning appeared. It does not prove that sound came out.

## Video (MKV)
| Codec | Result |
|---|---|
| H.264 8-bit | plays |
| H.264 10-bit | **refused**: "Este formato de archivo es incompatible" |
| HEVC 8-bit, HEVC 10-bit | plays |
| AV1 8-bit, AV1 10-bit | plays |
| VP9 8-bit | plays |

## Audio
| Codec | in MKV | in MP4 |
|---|---|---|
| AAC, AC3, EAC3, Opus | plays | plays |
| FLAC | plays | **refused**: "Estos datos de audio son incompatibles" |
| DTS, TrueHD | **refused** (same warning) | **refused** |

Audio-only files agreed: DTS, TrueHD and FLAC-in-MP4 never left TRANSITIONING.

Not measured: 4K, HDR, high bit rates, HEVC profiles above Main10, VP9 10-bit, more than 2 audio channels, AVI.
So HEVC 10-bit, AV1 and VP9 are **not** converted, although the plan expected to have to.

## What movie_share.py does with a refused file
- H.264 10-bit: video re-encoded with VideoToolbox (H.264 8-bit, 10 Mbit/s). DTS/TrueHD: audio to E-AC3.
  FLAC in MP4: copied into MKV.
- It always starts at once, from a growing HLS playlist (8-9 s after Play), from the beginning. Until the copy
  is finished the TV cannot seek or skip, and shows no external subtitles.
- If subtitles were wanted, the movie card says "Subtitles after conversion (N%)", then shows a
  "Subtitles ready" button. The button restarts the film on the finished copy at the current position
  (about 4 s). It never restarts on its own. A skip or jump after conversion also restarts on the finished copy.
- The finished MKV is kept in ~/Library/Caches/actualcontrol (30 GB limit, oldest removed first).
- Streaming while converting needs H.264 or HEVC video in the result; otherwise (AV1, VP9, FLAC kept) it waits.
- Not tried with a real film: none in the library needs converting. Next-episode into a converting file
  is not tried either.
