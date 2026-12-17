// "Alchemy" (after WMP Alchemy): strong radial zoom outward, the colours drifting a little in hue as they stream out,
// and a bright oscilloscope (a ring, or a line in the second preset) redrawn on top every frame. Colour enters as
// spectrum dots around the centre; the zoom and blur turn them into streaks.
// Tuned in round 8 against reference stills in ~/Downloads/dot_plane: "Line" toward a WMP Alchemy frame (slate-teal
// ground, violet streaks, a doubled warm-white scope line on a slow diagonal, a few yellow blots); "Ring" toward
// another (tan ground, a magenta-pink star burst around a pale ring).
(function () {
  var F, xy = new Float32Array(1024 * 2), mode = 0, gl;
  var LOOK = [
    { bg: [.84, .68, .57], bga: .04, hue: .88, spread: .05, seed: 1, a: .4, line: [1, .85, .95], zoom: 1.05 },   // Ring
    { bg: [.3, .49, .57], bga: .04, hue: .73, spread: .07, seed: .85, a: .6, line: [1, .97, .75], zoom: 1.045 }     // Line
  ];
  function hsv(h, s, v) { var i = Math.floor(h * 6), f = h * 6 - i, p = v * (1 - s), q = v * (1 - f * s), u = v * (1 - (1 - f) * s);
    return [[v, u, p], [q, v, p], [p, v, u], [p, q, v], [u, p, v], [v, p, q]][((i % 6) + 6) % 6]; }
  function turn(n, an, asp, dx, dy) {          // rotate a clip-space line about the centre, keeping the screen's aspect
    var c = Math.cos(an), s = Math.sin(an);
    for (var i = 0; i < n; i++) { var x = xy[i * 2] * asp, y = xy[i * 2 + 1];
      xy[i * 2] = (x * c - y * s) / asp + dx; xy[i * 2 + 1] = x * s + y * c + dy; }
  }
  VIS.add({ name: 'alchemy', scale: .5, presets: [{ name: 'Ring' }, { name: 'Line' }],
    init: function (G) { F = Feedback(G); gl = G.gl; },
    setPreset: function (i) { mode = i; },
    draw: function (G, A, t) {
      var asp = G.W / G.H, L = LOOK[mode], h0 = L.hue + L.spread * Math.sin(t * .05);
      F.step({ zoom: L.zoom + .04 * Math.max(0, A.bass_att - 1), rot: .004 * Math.sin(t * .13), decay: .985, blur: .2, hue: 0,
               swirl: .04 * Math.sin(t * .07), warp: .25, bg: L.bg, bga: L.bga });
      // colour seeds: two rings of 32 dots around the centre, pushed out by each band
      for (var i = 0; i < 64; i++) {
        var an = i / 32 * 6.2832 + t * .2 + (i >= 32 ? .1 : 0), r = (i >= 32 ? .3 : .1) + A.bands[i % 32] * .16;
        xy[i * 2] = Math.cos(an) * r / asp; xy[i * 2 + 1] = Math.sin(an) * r;
      }
      F.paint(xy, 64, gl.POINTS, hsv(h0 % 1, L.seed, 1), L.a + A.level * .6, 9);
      if (mode === 1 && A.bass_att > 1.15) {     // now and then a soft yellow blot that the zoom carries out
        var a2 = t * 1.7; xy[0] = Math.cos(a2) * .35 / asp; xy[1] = Math.sin(a2) * .35;
        F.paint(xy, 1, gl.POINTS, [1, .92, .35], .7, 16);
      }
      var n, lm;
      if (mode === 0) { n = WaveShape(A, 'circle', { amp: .55, r: .16 + .05 * A.bass_att, spin: t * .05, asp: asp }, xy); lm = gl.LINE_LOOP; }
      else { n = WaveShape(A, 'line', { amp: .3, y: 0 }, xy); turn(n, -1.05 + .35 * Math.sin(t * .021), asp, 0, 0); lm = gl.LINE_STRIP; }
      F.paint(xy, n, lm, hsv((h0 + .5) % 1, .5, 1), .3, 2);          // a coloured copy feeds the streaks
      F.swap(); F.show(.95);
      F.paint(xy, n, lm, L.line, .95, 2, true);                       // the scope itself sits on top, crisp
      if (mode === 1) { turn(n, 0, asp, .012, .008); F.paint(xy, n, lm, L.line, .6, 2, true); }   // doubled, like the reference
    } });
})();
