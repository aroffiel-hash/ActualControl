// Visualizer "Battery": the last eight waveforms as concentric rings, newest inside, each a step further out and fainter.
(function () {
  // ---- Battery: the last eight waveforms as concentric rings, newest inside, each a step further out and fainter ----
  var R = { hist: [], i: 0 }, ring = new Float32Array(1024);
  VIS.add({ name: 'battery', scale: 2 / 3, presets: [{ name: 'Battery' }],
    init: function (G) { R.F = Feedback(G); for (var k = 0; k < 8; k++) R.hist.push(new Float32Array(256)); },
    draw: function (G, A, t) {
      var gl = G.gl, asp = G.W / G.H, F = R.F;
      R.i = (R.i + 1) % 8; for (var j = 0; j < 256; j++) R.hist[R.i][j] = A.wave[j * 2];
      F.step({ zoom: 1.004, rot: .002, decay: .88, blur: .5 });
      for (var k = 0; k < 8; k++) {
        var w = R.hist[(R.i - k + 8) % 8], r0 = .1 + k * .11, amp = .08 + k * .015;
        for (var i = 0; i < 256; i++) { var an = i / 256 * 6.2832 + t * (k % 2 ? .05 : -.05), r = r0 + w[i] * amp;
          ring[i * 2] = Math.cos(an) * r / asp; ring[i * 2 + 1] = Math.sin(an) * r; }
        var hue = (k / 8 + t * .02) % 1, c = [.5 + .5 * Math.cos(6.28 * hue), .5 + .5 * Math.cos(6.28 * (hue + .33)), .5 + .5 * Math.cos(6.28 * (hue + .67))];
        F.paint(ring, 256, gl.LINE_LOOP, c, (1 - k / 9) * (.5 + A.level), 2, k < 3);
      }
      F.swap(); F.show(.9);
    } });
})();
