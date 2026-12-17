# Scene sources and licences

| File | Source | Licence |
|---|---|---|
| ink.html | Original, written for ActualControl (domain-warped value-noise fbm, a standard technique) | Same as this repo |
| plasma.html | Original, written for ActualControl (sum of sine fields) | Same as this repo |
| lava.html | Original, written for ActualControl (metaballs, implicit surface) | Same as this repo |
| trails.html | Original, written for ActualControl (particles + feedback fade, in the spirit of fieldplay) | Same as this repo |
| stars.html | Original, written for ActualControl (parallax points + gradient) | Same as this repo |
| shader-scene.js, common.js, esm-lite.js | Original, written for ActualControl | Same as this repo |
| vendor/fluid/ | PavelDoGreat/WebGL-Fluid-Simulation, commit a2d2929 | MIT, vendor/fluid/LICENSE |
| vendor/fieldplay/ | anvaka/fieldplay (renderer only), commit f6953ad | MIT, vendor/fieldplay/LICENSE |
| fluid.html, field.html | ActualControl wrappers around the two vendored projects | Same as this repo |
| music.html, music/*.js | Original, written for ActualControl (round 6). Milkdrop, WMP Alchemy, WMP Battery/Ambience and Winamp AVS Dot Plane are the inspiration only: no code, shaders or preset files from them are included. The Dot Plane presets' numbers (rotation, tilt, the five colours) were read from the owner's own .avs files. | Same as this repo |
| music/avs/webvs.min.js | azeem/webvs 3.0.0 from npm, with the small text patches listed in music/avs/PATCHES.md | MIT, music/avs/LICENSE |
| music/avs/res/avsres_*.bmp | webvs 3.0.0's built-in texture pack (the same files also sit in the owner's AVS folder) | MIT, music/avs/LICENSE |
| music/avs/presets/*.json | The owner's own Winamp AVS presets (~/Downloads/AVS/avs, by their named authors), converted at build time with grandchild/avs-file-decoder (MIT, music/avs/LICENSE.avs-file-decoder) and tools/avs_build.py | Preset authors' own; for the owner's private use |
| music/avs.js | Original, written for ActualControl (round 7): hands webvs our analyser and frame loop | Same as this repo |
| vendor/butterchurn/ | jberg/butterchurn 2.6.7 + butterchurn-presets 2.4.7 (round 5 benchmark only; not used by Music mode) | MIT, vendor/butterchurn/LICENSE* |

No Shadertoy code is used. If any is added later, its author, URL and licence (most are CC BY-NC-SA 3.0) go
in the file header and in this table.

AVS plugins (.ape) in the owner's folder (AddBorder, colormap, convolution, fyrewurx, multifilter, texer, texer2) are
Windows DLLs and cannot run in the TV's browser; they are not shipped. Presets that need an effect only a plugin gave
(FyrewurX, Multiplier, MultiFilter, Channel Shift's plugin version...) stay out unless webvs has its own version
(Color Map, Convolution, Texer II and Channel Shift are built into webvs). Of the folder's 16 .bmp textures, the five
avsres_* ones are webvs's built-in pack and ship with it; the other eleven (flow3.0-5, skupers_lp6_02, skupers_lp7_01,
sv_architectimage_256, sv_architectimage_buffer, sv_texer_simplefade, tug_3dpack_texer4, tug_bit2_texer5,
tug_ti_texer2, whacko6-06, whacko6-07) are only used by presets that need an effect webvs lacks, so none ships yet;
tools/avs_build.py copies a texture into music/avs/res/ automatically when a preset that uses it becomes playable.

## AVS presets that ship (round 8, 26)

Authors as the file names give them; the .avs files carry no author field. Presets whose name names no author are
listed under "author not named in the file".

- elvis (el-vis): elvis_real3d_beatspiral, elvis_real3d_freefall, elvis_real3d_negative
- Justin: Justin - groove, justin - quite nice, justin - scope 3d ring thing, justin - sexyfast, justin - spiro,
  justin - superscope neatness, justin-new2
- mig: mig - Spirostar - Negster., mig-new4
- Nic01: Nic01 - Rototronik
- nemoorange: smooth operator (too cool rmx) by nemoorange
- Tuggummi: Tuggummi - Aqua-fumes, Tuggummi -Aqua-fumes, Tuggummi - Magma Flow II
- UnConeD: UnConeD - Seismogrid
- Zen-X: Zen-X -Early Doctor Who
- Author not named in the file: inward, Many colors, Mosaical rainbow, new2, Non yellow tiles road, outandin3, Waves
