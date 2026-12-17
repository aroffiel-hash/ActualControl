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
