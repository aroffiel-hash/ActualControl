# Changes to the vendored webvs 3.0.0 (webvs.min.js, from npm, MIT)

Each change is a plain text replacement in `webvs.min.js`, made by hand and listed here so it can be redone on a fresh copy.

1. **`getspec(band, width, channel)` added.** AVS presets call it to read the spectrum; webvs 3.0.0 only had `getosc`
   (the waveform). It is added beside `getosc`, averaging `getSpectrum()` over the band, and registered in the function
   table (`getspec:3`) and the JS-only list (`B=[...]`). Needed by 8 of the first 21 presets (all UnConeD and Tuggummi ones).
2. **No `__` in generated GLSL names.** webvs named shader variables `__PC_*`, `__REG_*`, `__randSeed`, `__randStep`.
   GLSL ES reserves identifiers containing `__`; strict compilers (Safari/ANGLE here, and possibly the TV's driver)
   refuse the shader. Renamed to `wvPC_*`, `wvREG_*`, `wvRandSeed`, `wvRandStep` everywhere they occur (JS and GLSL).
3. **`exp` and `sign` added** to the plain math list (`P=[...]`, emitted as `Math.exp`/`Math.sign` in JS and as
   themselves in GLSL) and to the function table. AVS has both; webvs 3.0.0 did not.

Not changed (presets that need these stay out): `assign()`, `getkbmouse()` (mouse/keyboard input), `megabuf`/`gmegabuf`.

## Round 8 (no change to webvs.min.js; all in music/avs.js and tools/avs_build.py)

Effects webvs lacks, registered on each webvs Main through its component registry (written for this app from
AVS's documented behaviour, not ported code):
- **FastBrightness**: x2 or x0.5 per channel, saturating. Exact.
- **Water**: each pixel = (sum of its 4 neighbours) / 2 - the previous frame's input, clamped; then the current
  input becomes "previous". Same rule as AVS; two private textures in webvs's temp buffer set.
- **Bump**: light position (x, y) and intensity bi come from the preset's own scripts (run through a webvs
  GlobalVar); each pixel is lit by how its brightness slope faces the light, falling to zero ~127 AVS pixels
  away (distances measured on a 640-wide screen). Depth 1..100 and on-beat depth/duration as in AVS. **Approximation**:
  the falloff curve and brightness scale are close to AVS, not bit-exact; "show dot" is not drawn; a depth buffer
  other than the current frame is read from webvs's buffer<n> when the preset saved one.
- **AvsFadeOut** (replaces webvs FadeOut at build time): each channel moves toward the colour by speed/255 every
  frame, as AVS does. webvs's FadeOut reads AVS's 0..92 speed as a fraction and so never fired.

Build-time unit fixes (tools/avs_build.py): MovingParticle distance AVS 1..32 -> 0..1; Movement now runs on a
32 x 18 grid (cells 30 px on the 960 x 540 canvas) instead of per pixel.

"Lite" presets (index.json "lite": true): each SuperScope is capped at 256 points and its per-point script runs
every other frame; in between, the per-frame script still runs and the previous points are redrawn.

Dynamic Movement grid size (tools/avs_build.py): AVS stores the grid as a cell COUNT (0 = its default 16), but
webvs reads gridW/gridH as a cell SIZE in pixels. A preset asking for a 1 x 1 grid therefore got a cell per pixel,
about half a million cells a frame. The build now turns the count into a size for the 960 x 540 canvas
(960/count by 540/count, at least 8 px). This one fix took several "too heavy" presets from 3-6 fps to 29-36 fps.
