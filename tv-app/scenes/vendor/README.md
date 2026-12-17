# Vendored scenes (no build tooling)

| Folder | Upstream | Commit | Licence |
|---|---|---|---|
| fluid/ | https://github.com/PavelDoGreat/WebGL-Fluid-Simulation | a2d292931f19d9b3b9f564e23e6c32729d2121c3 (12 Nov 2024) | MIT (fluid/LICENSE) |
| fieldplay/ | https://github.com/anvaka/fieldplay | f6953ad71ccacf3b07d3d45b19d79bc33072489a (21 Nov 2026) | MIT (fieldplay/LICENSE) |

**fluid/**: `script.js` and its dithering texture `LDR_LLL1_0.png`, unmodified. `../fluid.html` gives it inert
stand-ins for the promo box, Google Analytics and dat.GUI (the settings panel), then sets the config and drops random
splats on a timer.

**fieldplay/**: only the renderer, `src/lib` files reachable from `programs/screenProgram.js` and
`programs/drawParticlesProgram.js` (34 files), not the Vue UI, editor, pan/zoom or sound. fieldplay's published dist is
one minified bundle with Vue and the UI inside, so the renderer was taken from source instead. One mechanical patch:
import paths got their `.js` extension, and the two npm imports point to `shims/` (`query-state`: settings in memory
instead of the URL; `ngraph.events`: on/off/fire). The TV does not run `<script type="module">` from the app package,
so `../esm-lite.js` loads these files at run time (fetch, rewrite import/export, run).
