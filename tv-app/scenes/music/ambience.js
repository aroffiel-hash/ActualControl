// Visualizer "Ambience": six soft glows drifting on slow orbits, size from their band, smeared by a gentle feedback.
(function () {
  // ---- Ambience: six soft glows drifting on slow orbits, size from their band, smeared by a gentle feedback ----
  var M = {}, blob = new Float32Array(12);
  VIS.add({ name: 'ambience', scale: .5, presets: [{ name: 'Ambience' }],
    init: function (G) {
      M.F = Feedback(G);
      M.p = G.prog('attribute vec2 a; uniform float ps; void main(){ gl_Position = vec4(a, 0., 1.); gl_PointSize = ps; }',
        'precision mediump float; uniform vec3 c;\n' +
        'void main(){ float r = length(gl_PointCoord - .5) * 2.; gl_FragColor = vec4(c * exp(-r * r * 4.) * .22, 1.); }');
    },
    draw: function (G, A, t) {
      var gl = G.gl, F = M.F, pal = [[.95, .55, .25], [.3, .5, 1], [.85, .3, .6], [.35, .9, .8], [1, .85, .5], [.6, .4, 1]];
      F.step({ zoom: 1.006 + .01 * Math.max(0, A.bass_att - 1), rot: .003, swirl: .05, warp: 1.5, wt: t * .5, decay: .962, blur: .8 });
      G.target(F.dst); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
      for (var k = 0; k < 6; k++) {
        var e = A.bands[3 + k * 5], an = t * (.07 + k * .013) + k * 1.05, r = .35 + .15 * Math.sin(t * .05 + k);
        blob[0] = Math.cos(an) * r * .6; blob[1] = Math.sin(an * 1.3) * r;
        M.p.use().set('ps', Math.min(255, G.H * (.12 + e * .35))).set('c', pal[k][0], pal[k][1], pal[k][2]);
        G.draw(blob, gl.POINTS, 1);
      }
      gl.disable(gl.BLEND); F.swap(); F.show(.85);
    } });
})();
