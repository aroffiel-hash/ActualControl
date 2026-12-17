// "Alchemy" (after WMP Alchemy): strong radial zoom outward, the colours drifting through hues as they stream out,
// and a bright white oscilloscope (a ring, or a line in the second preset) redrawn on top every frame. Colour enters
// as spectrum dots around the ring; the hue drift spreads it.
(function () {
  var F, xy = new Float32Array(1024 * 2), mode = 0, gl;
  function hsv(h, s, v) { var i = Math.floor(h * 6), f = h * 6 - i, p = v * (1 - s), q = v * (1 - f * s), u = v * (1 - (1 - f) * s);
    return [[v, u, p], [q, v, p], [p, v, u], [p, q, v], [u, p, v], [v, p, q]][((i % 6) + 6) % 6]; }
  VIS.add({ name: 'alchemy', scale: .5, presets: [{ name: 'Ring' }, { name: 'Line' }],
    init: function (G) { F = Feedback(G); gl = G.gl; },
    setPreset: function (i) { mode = i; },
    draw: function (G, A, t) {
      var asp = G.W / G.H;
      F.step({ zoom: 1.045 + .04 * Math.max(0, A.bass_att - 1), rot: .004 * Math.sin(t * .13), decay: .945, blur: .12, hue: .06,
               swirl: .04 * Math.sin(t * .07), warp: .25 });
      // colour seeds: 32 dots on a ring, hue moving slowly, size from each band
      for (var i = 0; i < 32; i++) {
        var an = i / 32 * 6.2832 + t * .2, r = .14 + A.bands[i] * .12;
        xy[i * 2] = Math.cos(an) * r / asp; xy[i * 2 + 1] = Math.sin(an) * r;
      }
      F.paint(xy, 32, gl.POINTS, hsv((t * .03) % 1, .9, 1), .8 + A.level, 7);
      var n = mode === 0 ? WaveShape(A, 'circle', { amp: .55, r: .2 + .05 * A.bass_att, spin: t * .05, asp: asp }, xy)
                         : WaveShape(A, 'line', { amp: .55, y: 0 }, xy);
      var lm = mode === 0 ? gl.LINE_LOOP : gl.LINE_STRIP;
      F.paint(xy, n, lm, hsv((t * .03 + .5) % 1, .7, 1), .35, 2);      // a coloured copy feeds the streaks
      F.swap(); F.show(.95);
      F.paint(xy, n, lm, [1, 1, 1], .95, 2, true);                      // the white scope itself sits on top, crisp
    } });
})();
