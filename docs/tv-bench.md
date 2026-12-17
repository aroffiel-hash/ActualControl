# TV graphics benchmark (Phase 6b, take two)

Samsung UN50AU7000 (Tizen 6.0), measured 2026-12-17 inside our TV app (`tv-app/bench/index.html`, shown in the
app's full-screen frame, the same way the scenes run). Each test runs 1 s of warm-up, then 10 s measured.
fps is from requestAnimationFrame. **min** is the worst 1-second window, so min >= 30 means the test held 30 fps
for the whole 10 s.

**CPU:** not available. `sdb shell top` (and `ps`, `/proc/loadavg`) return nothing on this retail TV, because
intershell is disabled. **busy** is the substitute: the share of wall time spent inside our frame callbacks, measured
in the page. It covers JavaScript work only, not GPU time and not the browser's own threads.

## Device

| | |
|---|---|
| GPU | ARM Mali-G52 (WEBGL_debug_renderer_info) |
| Browser | Chromium 76 (Tizen 6.0 TV), WebGL 1.0 / GLSL ES 1.0 |
| WebGL2 | available; EXT_color_buffer_float yes, MAX_SAMPLES 4 |
| Float / half-float textures (WebGL1) | no / no (not readable, not renderable) |
| Max texture / viewport | 8192 / 8192x8192 |
| Window | 1920x1080, devicePixelRatio 1 |
| Extensions | ANGLE_instanced_arrays, EXT_blend_minmax, EXT_disjoint_timer_query, anisotropic, EXT_sRGB, OES_element_index_uint, OES_standard_derivatives, OES_vertex_array_object, ASTC + ETC1, depth texture, lose_context |

## Micro-tests

| Test | 1920x1080 fps (min) | 960x540 fps (min) | busy |
|---|---|---|---|
| Fill, 1 blended layer | 58.1 (6)* | 59.5 (57) | 2% |
| Fill, 2 layers | 59.3 (58) | 59.6 (58) | 2% |
| Fill, 4 layers | 58.4 (54) | 59.6 (57) | 2% |
| Fill, 8 layers | 43.3 (41) | 59.5 (58) | 1% |
| Noise fbm, 1 octave | 52.4 (48) | 59.2 (56) | 2% |
| Noise fbm, 2 octaves | 35.4 (33) | 59.1 (55) | 1% |
| Noise fbm, 4 octaves | 21.3 (20) | 54.7 (51) | 1% |
| Noise fbm, 8 octaves | 11.7 (10) | 35.7 (34) | 1% |
| Feedback blur+fade, 1 pass | | 54.3 (49) | 3% |
| Feedback, 2 passes | | 50.5 (47) | 3% |
| Feedback, 4 passes | | 41.2 (39) | 2% |
| gl.POINTS 10k (full screen) | 59.2 (58) | | 2% |
| gl.POINTS 50k | 47.6 (45) | | 1% |
| gl.POINTS 200k | 27.4 (25) | | 1% |
| Canvas 2D arcs 1k | 22.8 (22) | | 44% |
| Canvas 2D arcs 5k | 5.4 (5) | | 47% |
| Canvas 2D arcs 20k | 1.4 (1) | | 49% |
| Upscale 960x540 → full screen, smooth (4-octave noise) | | 48.2 (43) | 1% |
| Upscale 960x540 → full screen, pixelated | | 52.1 (46) | 1% |

\* The first test of every run stutters while the frame loads. It did so in both runs; the 2-layer test right after holds 58.
Upscaling: smooth and pixelated cost about the same, and the camera can't tell them apart at viewing distance.
The scenes use smooth.

## Budget (largest setting that stays >= 30 fps for the whole 10 s)

- **Fill:** 8 blended full-screen layers at 1080p (min 41); at half resolution, more than 8.
- **Fragment noise:** 2 octaves at 1080p; 8 octaves at 960x540.
- **Feedback chain:** 4 passes at 960x540.
- **Points:** 50k at 1080p (200k fails).
- **Canvas 2D:** none. Even 1k arcs reach only 22 fps, so canvas 2D is out for anything animated.
- **Rule of thumb:** render shaders at half resolution or less and upscale smoothly. Keep per-pixel work under about 8 noise octaves at 960x540 (about 2 at 1080p). Use WebGL points, never canvas 2D.

## Ambient candidates on the panel (60 s each, photo after 60 s)

| Scene | Resolution | fps (min 5 s window) | busy | Verdict |
|---|---|---|---|---|
| Ink (domain-warped fbm, 3 octaves, 2-level warp) | 480x270 → 1080p | 46.9 (45.8) | 2% | Holds with margin; soft by design. 960x540/3 oct gave 15.7 and 653x367/4 oct gave 24.8, both rejected; 653x367/2 oct gave 37.0 and is the alternative if the soft look is too soft. |
| Interference (4 sine fields, 4-colour bands) | 960x540 | 59.8 (59.2) | 3% | Cheapest shader; on the panel the dark gradients band visibly (8-bit gradient banding, or camera moiré). |
| Lava lamp (8 metaballs, implicit surface) | 960x540 | 58.4 (54.8) | 3% | Holds easily; the most "object-like" scene, warm. |
| Trails (8k particles, flow field, feedback fade) | 960x540 | 58.2 (54.0) | 54% | GPU fine, but particle updates on the CPU take half of every frame. Would run with a 30 fps cap; my meter misreads capped scenes (it reported 243 fps), so that setting is unmeasured. |
| Stars (3 parallax layers x 1500 + drifting gradient) | 1920x1080 | 58.9 (58.2) | 3% | The cheap fallback; crisp at full resolution. |

Photos: `docs/photos/ambient/1_ink.jpg` … `5_stars.jpg`. They are phone-camera shots of the panel with auto
exposure, so they look brighter than the room sees them. The TV's own mute icon is visible at the left edge,
because the TV was kept muted.

Earlier scope, kept for reference (fluid simulation, autonomous splats, no bloom: linear float filtering is missing,
so bloom and sunrays can't run): sim 128 / dye 512 = 32.5 fps (min 30.7), the only setting at or above 30.
sim 64/512 = 31.1 (27.1), 64/1024 = 23.3, 128/1024 = 23.3, 256/512 = 25.8, 256/1024 = 18.7. fieldplay was not
measured on the TV before the scope changed.

## Music checks (round 5)

Web Audio: `<audio>` + createMediaElementSource gives an all-zero analyser on this TV from every origin (tested
same-origin, the phone with CORS, and the phone without). fetch + decodeAudioData + AudioBufferSourceNode works: a 30 s
MP3 decodes in about 3 s, and a 130 s YouTube AAC in about 10 s after a 3 s fetch.

| Visualizer (decoded audio feeding the analyser) | fps (worst second) | JS busy |
|---|---|---|
| Butterchurn light, 960x540 | 18.7-27.4 (1-6) | 91-96% |
| Butterchurn light, 480x270 | 28.3-31.4 (17-23) | 93-95% |
| Butterchurn medium, 960x540 | 26.3-27.3 (3-11) | 94-96% |
| Butterchurn medium, 480x270 | 14.1-16.9 (0-13) | 87-98% |
| Butterchurn heavy, 960x540 | 2.5-2.9 (0-1) | 100% |
| Butterchurn heavy, 480x270 | 12.0-14.3 (8-12) | 98-99% |
| Canvas 2D 64 bars + 1024-point oscilloscope, 1080p | 38.5-50.1 (1-20) | 12-20% |

Butterchurn is CPU-bound (its equations run in JS), so no preset holds 24 fps. Canvas 2D isn't steady either, so
visualizers should be WebGL. Details: docs/reports/tv_round_5.txt.

## Round 6

Ambient after the round 5 decisions (60 s each, photos docs/photos/ambient/7_plasma_dithered.jpg, 8_trails_gpu.jpg):

| Scene | Resolution | fps (min) | JS busy | Verdict |
|---|---|---|---|---|
| Interference + dither | 960x540 | 59.5 (58.8) | 3.2% | Bands gone; tile added. |
| Trails, GPU particles (8192) | 960x540 | 58.2 (56.6) | 3.9% | Was 54%; tile added. |

Music visualizers (same track, photos at t = 44 s, docs/photos/music/r6_*):

| Visualizer | Canvas | fps (min) | JS busy |
|---|---|---|---|
| Milkdrop, 8 presets | 960x540 | 53.5-57.5 (50.4-57.4) | 11-15% |
| Alchemy, 2 presets | 960x540 | 55.0-56.2 (54-55) | 10-11% |
| Dot Plane Clockwise / CounterClockwise / Static (as in the .avs files) | 1280x720 | 53.4-56.7 (48.3-55.6) | 8-13% |
| Dot Plane Dots / Fuzz / The Shakes (kept frame) | 1280x720 | 42.0-43.7 (40.8-43.5) | 9% |
| Bars and Waves | 1280x720 | 47.4 (37.2) | 13% |
| Battery | 1280x720 | 45.0 (44.8) | 17% |
| Ambience | 960x540 | 55.9 (54.4) | 10% |

Audio decode on the TV, per 10 s segment: decodeAudioData WAV 1.9 s, FLAC 11.5 s then "EncodingError"; our JS WAV
reader 40 ms. AAC segments decoded one by one click at every join (sample step 2780 at the join, 183 inside).

## Round 7: Winamp AVS presets through webvs (TV app 1.0.29)

webvs 3.0.0 (WebGL1, no extensions) on its own canvas, 960x540, driven by our analyser and frame loop. 15 s per preset
on the panel, same track. Full table in docs/reports/tv_round_7.txt.

| Group | Presets | Result |
|---|---|---|
| Kept (steady >= 24 fps, draws correctly) | 10 | 24.9-58.0 fps |
| Runs >= 24 fps but renders wrong (white / black / flat) | 7 | not shipped |
| Too heavy (dips below 24) | 35 | 2.7-24.9 fps; most 80-97% JS busy (per-point scope scripts), 8 GPU-bound (per-pixel Movement) |
| Fails in webvs (script or shader gaps) | 28 | draws nothing |

Measuring note: a scene that draws nothing reads 400-490 fps on this TV (frame callbacks run unthrottled when
nothing changes on screen), so such rows are failures, not fast.

## Round 8: AVS final pass (TV app 1.0.33-1.0.35)

Added Fast Brightness, Water and Bump as webvs components; fixed three unit mistakes in the converted presets
(Fade Out speed, Moving Particle distance, Dynamic Movement grid count read as pixel size); Movement on a 32 x 18
grid; "lite" scopes (256 points, per-point script every other frame) for script-bound presets. Full tables in
docs/reports/tv_round_8.txt.

| Group (151 drawable presets) | Presets | Result |
|---|---|---|
| Kept (steady >= 24 fps, draws correctly) | 26 | 24.5-52.4 fps minimum; 5 of them with lite scopes |
| Holds 24 fps but draws wrong (white / flat / empty) | 41 | not shipped |
| Too heavy (dips below 24) | 43 | 6-25 fps; 30 still too heavy with lite |
| Fails in webvs (shader or script gaps) | 41 | draws nothing |

Grid-count fix, worst cases: shroom 2.8 -> 29.6 fps, if 60s were 90s 2.7 -> 35.8, Fizzypop 5.6 -> 33.5.
Lite scopes: A duck on the dancefloor 5.4 -> 32.1, smooth operator 2.7 -> 26.6, Zero-G Maze 5.6 -> 32.1.
