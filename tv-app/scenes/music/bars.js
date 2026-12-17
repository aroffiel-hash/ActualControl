// Visualizer "Bars and Waves": 32 log bands as bars with falling peak caps, the waveform across the middle.
(function () {
  // ---- Bars and Waves: 32 log bands as bars with falling peak caps, the waveform across the middle ----
  var B = {}, peaks = new Float32Array(32), xy = new Float32Array(2048);
  VIS.add({ name: 'bars', scale: 2 / 3, presets: [{ name: 'Bars and Waves' }],
    init: function (G) {
      B.p = G.prog('attribute vec2 a; varying float vy; void main(){ vy = a.y; gl_Position = vec4(a, 0., 1.); }',
        'precision mediump float; varying float vy; uniform vec3 lo, hi; uniform float al;\n' +
        'void main(){ gl_FragColor = vec4(mix(lo, hi, clamp((vy + .8) / 1.4, 0., 1.)) * al, 1.); }');
      B.l = G.prog('attribute vec2 a; void main(){ gl_Position = vec4(a, 0., 1.); }',
        'precision mediump float; uniform vec4 c; void main(){ gl_FragColor = vec4(c.rgb * c.a, 1.); }');
      B.quads = new Float32Array(32 * 12); B.caps = new Float32Array(32 * 12);
    },
    draw: function (G, A, t, dt) {
      var gl = G.gl; G.target(null); gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
      function rect(arr, i, x0, y0, x1, y1) { arr.set([x0, y0, x1, y0, x0, y1, x0, y1, x1, y0, x1, y1], i * 12); }
      for (var i = 0; i < 32; i++) {
        var h = Math.min(1, A.bands[i] * 1.15), x0 = -.9 + i * 1.8 / 32, x1 = x0 + 1.8 / 32 * .72, y0 = -.82, y1 = y0 + h * 1.25;
        peaks[i] = Math.max(h, peaks[i] - dt * .35);
        rect(B.quads, i, x0, y0, x1, y1);
        var py = y0 + peaks[i] * 1.25; rect(B.caps, i, x0, py + .008, x1, py + .022);
      }
      B.p.use().set('lo', .05, .35, .55).set('hi', .55, .85, .95).set('al', .9); G.draw(B.quads, gl.TRIANGLES, 32 * 6);
      B.l.use().set('c', .95, .8, .55, .9); G.draw(B.caps, gl.TRIANGLES, 32 * 6);
      var n = WaveShape(A, 'line', { amp: .22, y: .45 }, xy);
      B.l.use().set('c', .85, .9, 1, .75); G.draw(xy, gl.LINE_STRIP, n);
    } });
})();
