// "Milkdrop": the feedback core driven by small JSON presets. Each warp parameter is
//   [base, band, amount, wobble, wobbleHz]  ->  base + amount * (band_att - 1) + wobble * sin(t * wobbleHz)
// with band one of bass | mid | treb (or null). Waves are painted on top every frame in the preset's palette.
// Tuned against reference stills in ~/Downloads/dot_plane (round 8): "Liquid" toward MilkDrop "Spikeball" (coral
// ground, cyan/navy liquid bands), "Kaleido" toward "Mandala Chasers" (mirrored, yellow-green/teal on red). "Radial"
// keeps the WMP Alchemy idea; the separate Alchemy module goes further on that.
(function () {
  var PRESETS = [
    { name: 'Liquid', pal: [[.1, .75, .95], [.05, .3, .95], [.03, .08, .3]], decay: .985, blur: .55, bg: [1.3, .56, .5], bga: .04,
      zoom: [1.006, 'bass', .022, .004, .31], rot: [0, 'mid', .006, .004, .13], swirl: [.08, 'treb', .14, .06, .21],
      warp: [2.2, 'mid', 1.6, .5, .17], dx: [-.0018, null, 0, .0012, .23], dy: [0, null, 0, .0012, .19],
      waves: [{ mode: 'line', c: 0, amp: .34, y: .18, thick: 1, alpha: .5 }, { mode: 'line', c: 1, amp: .34, y: -.18, thick: 1, alpha: .5 },
              { mode: 'xy', c: 1, amp: .7, alpha: .45 }, { mode: 'circle', amp: .6, r: .2, sub: [.5, .4, .25], alpha: .9, thick: 1 }] },
    { name: 'Ember', pal: [[1, .45, .08], [.95, .15, .05], [1, .85, .4]], decay: .965, blur: .4,
      zoom: [.992, 'bass', -.012, 0, 0], rot: [0, null, 0, .002, .11], dy: [.0022, 'mid', .002, 0, 0], warp: [.5, 'treb', .8, 0, 0],
      waves: [{ mode: 'line', c: 0, amp: .45, y: -.55, thick: 1 }, { mode: 'spectrum', c: 2, amp: .25, dots: 1 }] },
    { name: 'Tunnel', pal: [[.1, .85, .8], [.2, .4, 1], [.05, .3, .6]], decay: .955, blur: .3,
      zoom: [1.035, 'bass', .05, 0, 0], rot: [.008, 'mid', .01, 0, 0], swirl: [0, null, 0, .08, .07],
      waves: [{ mode: 'circle', c: 0, amp: .5, r: .22, thick: 1, alpha: .55 }, { mode: 'circle', c: 1, amp: .25, r: .1, alpha: .4 }] },
    { name: 'Vortex', pal: [[.6, .2, .95], [1, .75, .2], [.2, .1, .5]], decay: .975, blur: .5,
      zoom: [1.01, 'bass', .02, 0, 0], rot: [-.02, 'mid', -.01, 0, 0], swirl: [.35, 'treb', .3, .1, .09], warp: [.3, null, 0, 0, 0],
      waves: [{ mode: 'xy', c: 1, amp: .6, thick: 1, alpha: .5 }, { mode: 'circle', c: 0, amp: .3, r: .3, alpha: .6 }] },
    { name: 'Rain', pal: [[.2, 1, .55], [.1, .6, .9], [.8, 1, .9]], decay: .975, blur: .35,
      zoom: [1, null, 0, 0, 0], dy: [-.005, 'bass', -.005, 0, 0], dx: [0, null, 0, .0015, .3], warp: [.8, 'treb', 1, 0, 0],
      waves: [{ mode: 'line', c: 0, amp: .35, y: .7, thick: 1 }, { mode: 'xy', c: 1, amp: .9, alpha: .22 }, { mode: 'spectrum', c: 2, amp: .3, dots: 1 }] },
    { name: 'Kaleido', pal: [[.9, .9, .3], [.3, .75, .7], [1, .55, .15]], decay: .985, blur: .3, mirror: 1, bg: [1.09, .37, .2], bga: .04,
      zoom: [1.012, 'bass', .02, 0, 0], rot: [.006, null, 0, .006, .05], swirl: [.22, 'mid', .12, 0, 0], warp: [.9, 'treb', .6, 0, 0],
      waves: [{ mode: 'line', c: 0, amp: .4, y: .3, thick: 1, x: -.1, alpha: .45 }, { mode: 'circle', c: 1, amp: .4, r: .25, alpha: .5, thick: 1 },
              { mode: 'circle', amp: .5, r: .12, sub: [.4, .5, .5], alpha: .8, thick: 1 },
              { mode: 'xy', c: 2, amp: .8, alpha: .45, thick: 1 }, { mode: 'spectrum', c: 1, amp: .3, dots: 1, alpha: .6 }] },
    { name: 'Breath', pal: [[.95, .7, .8], [.6, .8, 1], [.9, .95, .7]], decay: .985, blur: .9,
      zoom: [1, 'bass', .035, .01, .15], rot: [0, null, 0, .003, .07], warp: [2, 'mid', 1, 0, 0],
      waves: [{ mode: 'circle', c: 0, amp: .25, r: .3, alpha: .55, dots: 1 }, { mode: 'spectrum', c: 1, amp: .2, dots: 1, alpha: .5 }] },
    { name: 'Radial', pal: [[1, 1, 1], [.3, .6, 1], [1, .45, .2]], decay: .95, blur: .15, hue: .05,
      zoom: [1.045, 'bass', .03, 0, 0], rot: [0, null, 0, .003, .1], fade: .0,
      waves: [{ mode: 'circle', c: 1, amp: .3, r: .12, alpha: .45, thick: 1 }, { mode: 'spectrum', c: 2, amp: .3, dots: 1, alpha: .6 },
              { mode: 'line', c: 0, amp: .5, y: 0, thick: 1, top: 1, alpha: .9 }] }
  ];
  function val(spec, A, t) {
    if (!spec) return undefined;
    return spec[0] + (spec[1] ? spec[2] * (A[spec[1] + '_att'] - 1) : 0) + (spec[3] ? spec[3] * Math.sin(t * spec[4] * 6.2832) : 0);
  }
  window.MilkPresetEngine = function (G, presets) {
    var F, xy = new Float32Array(4096 * 2), cur = presets[0], gl = G.gl;
    return {
      presets: presets,
      init: function (G) { F = Feedback(G); },
      setPreset: function (i) { cur = presets[i]; },
      draw: function (G, A, t) {
        var p = cur;
        F.step({ zoom: val(p.zoom, A, t), rot: val(p.rot, A, t), swirl: val(p.swirl, A, t), dx: val(p.dx, A, t), dy: val(p.dy, A, t),
                 warp: val(p.warp, A, t), wt: t, decay: p.decay, blur: p.blur, hue: p.hue, mirror: p.mirror, fade: p.fade, bg: p.bg, bga: p.bga });
        var tops = [];
        p.waves.forEach(function (w, k) {
          // each wave keeps its own palette colour, leaning a little toward the palette's third (accent) colour now and then
          var c0 = p.pal[w.c || 0], c1 = p.pal[2], m = (.5 + .5 * Math.sin(t * .23 + k * 2.1)) * .3;
          var col = [c0[0] + (c1[0] - c0[0]) * m, c0[1] + (c1[1] - c0[1]) * m, c0[2] + (c1[2] - c0[2]) * m];
          var lvl = Math.min(1, .35 + A.level * 1.6), n = WaveShape(A, w.mode, { amp: w.amp * (.7 + .5 * Math.min(2, A.bass_att)), y: w.y, r: w.r, x: w.x, spin: t * .1, asp: G.W / G.H }, xy);
          if (w.top) { tops.push({ xy: xy.slice(0, n * 2), n: n, a: (w.alpha || 1) * lvl }); return; }
          F.paint(xy, n, w.dots ? gl.POINTS : (w.mode === 'circle' ? gl.LINE_LOOP : gl.LINE_STRIP), w.sub || col, (w.alpha || 1) * lvl, w.dots ? 3 : 2, w.thick, !!w.sub);
        });
        F.swap(); F.show(.92);
        tops.forEach(function (w) { F.paint(w.xy, w.n, gl.LINE_STRIP, [1, 1, 1], w.a, 2, true); });   // crisp, not fed back
      }
    };
  };
  var eng;
  VIS.add({ name: 'milk', scale: .5, presets: PRESETS,
    init: function (G) { eng = MilkPresetEngine(G, PRESETS); eng.init(G); },
    setPreset: function (i) { eng.setPreset(i); },
    draw: function (G, A, t) { eng.draw(G, A, t); } });
})();
