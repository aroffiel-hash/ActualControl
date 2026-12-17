// Shared feedback core (Milkdrop-style): last frame -> warp (zoom, rotate, swirl, dx/dy, wavy warp, optional mirror)
// -> decay (with a 1/255 floor so it fades to true black) -> optional 5-tap blur -> optional hue drift; then
// waves and dots are painted on top, and the result is shown capped. Two RGBA8 targets, ping-pong.
window.Feedback = function (G) {
  var gl = G.gl, W = G.W, H = G.H, a = G.fbo(W, H), b = G.fbo(W, H);
  var warp = G.prog(G.VS, 'precision highp float; varying vec2 v; uniform sampler2D s; uniform vec2 px;\n' +
    'uniform float zoom, rot, swirl, dx, dy, warp, wt, decay, blur, hue, mirror, asp, cx, cy, fade, bga; uniform vec3 bg;\n' +
    'void main(){\n' +
    '  vec2 c = vec2(cx, cy), p = (v - c) * vec2(asp, 1.);\n' +
    '  if (mirror > .5) p = abs(p);\n' +
    '  float r = length(p);\n' +
    '  float an = rot + swirl * (1. - smoothstep(0., .9, r));\n' +
    '  p = mat2(cos(an), sin(an), -sin(an), cos(an)) * p / zoom;\n' +
    '  p += warp * .006 * vec2(sin(p.y * 7. + wt * 1.3) + sin(p.y * 3.1 - wt * .7), cos(p.x * 6.3 - wt * 1.1) + cos(p.x * 2.7 + wt * .9));\n' +
    '  vec2 u = p / vec2(asp, 1.) + c - vec2(dx, dy);\n' +
    '  vec3 col = texture2D(s, u).rgb;\n' +
    '  if (blur > .0) col = mix(col, .25 * (texture2D(s, u + vec2(px.x, 0.)).rgb + texture2D(s, u - vec2(px.x, 0.)).rgb +\n' +
    '                                      texture2D(s, u + vec2(0., px.y)).rgb + texture2D(s, u - vec2(0., px.y)).rgb), blur);\n' +
    '  if (hue != 0.) { vec3 k = vec3(.57735); float c = cos(hue), sn = sin(hue); col = col * c + cross(k, col) * sn + k * dot(k, col) * (1. - c); }\n' +   // true hue rotation (Rodrigues about grey), keeps saturation
    '  if (u.x < 0. || u.x > 1. || u.y < 0. || u.y > 1.) col *= fade;\n' +
    '  gl_FragColor = vec4(mix(max(col * decay - 1.2/255., 0.), bg, bga), 1.);\n' +   // bga > 0: empty areas drift to bg

    '}');
  var line = G.prog('attribute vec2 a; uniform float ps; void main(){ gl_Position = vec4(a, 0., 1.); gl_PointSize = ps; }',
    'precision mediump float; uniform vec4 col; uniform float round;\n' +
    'void main(){ float k = 1.; if (round > .5) { vec2 d = gl_PointCoord - .5; k = smoothstep(.5, .2, length(d)); } gl_FragColor = vec4(col.rgb * col.a * k, 1.); }');
  var buf = new Float32Array(4096 * 2);
  var F = {
    src: a, dst: b,
    // o: {zoom, rot, swirl, dx, dy, warp, wt, decay, blur, hue, mirror, cx, cy, fade, bg: [r,g,b], bga}
    step: function (o) {
      G.target(F.dst);
      warp.use().tex('s', 0, F.src.tex).set('px', 1 / W, 1 / H).set('asp', W / H)
        .set('zoom', o.zoom || 1).set('rot', o.rot || 0).set('swirl', o.swirl || 0).set('dx', o.dx || 0).set('dy', o.dy || 0)
        .set('warp', o.warp || 0).set('wt', o.wt || 0).set('decay', o.decay || .97).set('blur', o.blur || 0).set('hue', o.hue || 0)
        .set('mirror', o.mirror ? 1 : 0).set('cx', o.cx === undefined ? .5 : o.cx).set('cy', o.cy === undefined ? .5 : o.cy).set('fade', o.fade === undefined ? 0 : o.fade)
        .set('bg', (o.bg || [0, 0, 0])[0], (o.bg || [0, 0, 0])[1], (o.bg || [0, 0, 0])[2]).set('bga', o.bga || 0);
      G.quad();
    },
    // draw xy pairs (clip space) into the current target, added on top. mode: gl.LINE_STRIP, gl.LINE_LOOP, gl.POINTS
    // sub: darken instead (reverse-subtract), for dark shapes the warp then smears like MilkDrop's
    paint: function (xy, n, mode, col, alpha, size, thick, sub) {
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); if (sub) gl.blendEquation(gl.FUNC_REVERSE_SUBTRACT);
      line.use().set('col', col[0], col[1], col[2], alpha === undefined ? 1 : alpha).set('ps', size || 2).set('round', mode === gl.POINTS ? 1 : 0);
      if (mode === gl.POINTS || !thick) G.draw(xy, mode, n);
      else {            // GL lines are 1 px here: draw three copies a pixel apart for a thicker stroke
        var o = [[0, 0], [1.5 / W, 0], [0, 1.5 / H]];
        for (var k = 0; k < 3; k++) { for (var i = 0; i < n; i++) { buf[i * 2] = xy[i * 2] + o[k][0]; buf[i * 2 + 1] = xy[i * 2 + 1] + o[k][1]; }
          G.draw(buf.subarray(0, n * 2), mode, n); }
      }
      if (sub) gl.blendEquation(gl.FUNC_ADD);
      gl.disable(gl.BLEND);
    },
    swap: function () { var t = F.src; F.src = F.dst; F.dst = t; },
    show: function (cap) { G.target(null); G.present.use().tex('s', 0, F.src.tex).set('cap', cap || .92); G.quad(); }
  };
  return F;
};

// waveform shapes in clip space, shared by the modules. mode: 'line' | 'circle' | 'xy' | 'spectrum'
window.WaveShape = function (A, mode, o, out) {
  var n = mode === 'spectrum' ? 32 : 256, w = A.wave, amp = o.amp || .35, i;
  for (i = 0; i < n; i++) {
    var f = i / (n - 1), x, y;
    if (mode === 'circle') { var an = f * 6.2832 + (o.spin || 0), r = (o.r || .35) + w[i * 2] * amp * .5; x = Math.cos(an) * r / (o.asp || 1.78); y = Math.sin(an) * r; }
    else if (mode === 'xy') { x = w[i * 2] * amp * 1.6 / (o.asp || 1.78); y = w[(i * 2 + 24) % 512] * amp * 1.6; }
    else if (mode === 'spectrum') { x = f * 1.8 - .9; y = -.75 + A.bands[i] * amp * 2.2; }
    else { x = f * 2 - 1; y = (o.y || 0) + w[i * 2] * amp; }
    out[i * 2] = x + (o.x || 0); out[i * 2 + 1] = y;
  }
  return n;
};
