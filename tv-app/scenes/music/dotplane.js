// "Dot Plane", after Winamp AVS's Render / Dot Plane, with the six presets the owner sent (~/Downloads/dot_plane/*.avs,
// decoded byte by byte: effect id 1, rotation velocity, five colours, tilt angle). 128 x 64 GL points: each row is
// one past spectrum (128 log bins), newest at the front, heights fall back slowly; colour runs through the five
// AVS colours by height (green, blue, dark red, pink, salmon); point size grows with amplitude.
// Read from the files (round 6 recheck): tilt, rotation speed (AVS adds rotvel/5 degrees per frame; we count 60 frames
// a second), start angle (stored x32, in degrees: the whole view for the presets that don't spin), and "clear every
// frame". Dots, Fuzz and The Shakes keep the last frame: their effects run on it in the file's order, then the new
// dots go on top. Dots = mosaic on beat + grain, Fuzz = roto blitter, The Shakes = grain + Dynamic Shift
// (x=sin(d)*1.4, y=1.4*cos(d) px each frame, d+=0.01, d+=2 on beat: the trails drift and turn on each beat).
// Unlike AVS, the kept frame fades slowly so black stays black.
(function () {
  var NX = 128, NZ = 64;
  var AVS_COLORS = [[24, 107, 28], [35, 10, 255], [116, 29, 42], [217, 54, 144], [255, 136, 107]];
  var PRESETS = [
    { name: 'Clockwise', rotvel: -4, angle: 36, yaw: 9239 / 32, clear: 1 },
    { name: 'CounterClockwise', rotvel: 3, angle: 36, yaw: 1482 / 32, clear: 1 },
    { name: 'Static', rotvel: 0, angle: 29, yaw: 6736 / 32, clear: 1 },
    { name: 'Dots', rotvel: 0, angle: 39, yaw: 6993 / 32, clear: 0, keep: { decay: .86 }, grain: 1, mosaic: 1 },
    { name: 'Fuzz', rotvel: -10, angle: 39, yaw: 7825 / 32, clear: 0, keep: { zoom: 1.025, rot: .012, decay: .9, blur: .3 } },
    { name: 'The Shakes', rotvel: 0, angle: 39, yaw: 7544 / 32, clear: 0, keep: { decay: .88 }, grain: 1, shift: 1 }
  ];
  var gl, P, post, F, grid, hb, heights = new Float32Array(NX * NZ), vel = new Float32Array(NX), cur = PRESETS[0],
      head = 0, rot = PRESETS[0].yaw * Math.PI / 180, frameN = 0, d = 0, mos = 0, tgt;
  VIS.add({ name: 'dotplane', scale: 2 / 3, presets: PRESETS,
    init: function (G) {
      gl = G.gl;
      var g = new Float32Array(NX * NZ * 2);
      for (var z = 0; z < NZ; z++) for (var x = 0; x < NX; x++) { g[(z * NX + x) * 2] = x; g[(z * NX + x) * 2 + 1] = z; }
      grid = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, grid); gl.bufferData(gl.ARRAY_BUFFER, g, gl.STATIC_DRAW);
      hb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, hb); gl.bufferData(gl.ARRAY_BUFFER, heights, gl.DYNAMIC_DRAW);
      var cs = AVS_COLORS.map(function (c) { return 'vec3(' + c.map(function (v) { return (v / 255).toFixed(3); }).join(',') + ')'; });
      P = G.prog('attribute vec2 a; attribute float h; uniform float head, ry, tilt, asp, ps;\n' +
        'varying float vh, va;\n' +
        'void main(){\n' +
        '  float age = mod(head - a.y + 64., 64.);\n' +
        '  vec3 p = vec3(a.x / 127. * 2. - 1., h * .55 - .05, 1. - age / 63. * 2.);\n' +
        '  p.xz = mat2(cos(ry), sin(ry), -sin(ry), cos(ry)) * p.xz;\n' +
        '  p.yz = mat2(cos(tilt), -sin(tilt), sin(tilt), cos(tilt)) * p.yz;\n' +
        '  float dd = 2.6 - p.z;\n' +
        '  gl_Position = vec4(p.x * 2.1 / dd / asp * 1.78, p.y * 2.1 / dd - .05, 0., 1.);\n' +
        '  gl_PointSize = ps * (1. + h * 2.5) * 2.6 / dd;\n' +
        '  vh = h; va = 1. - age / 70.;\n' +
        '}',
        'precision mediump float; varying float vh, va;\n' +
        'vec3 ramp(float k){ k = clamp(k, 0., 1.) * 4.;\n' +
        '  vec3 c0=' + cs[0] + ', c1=' + cs[1] + ', c2=' + cs[2] + ', c3=' + cs[3] + ', c4=' + cs[4] + ';\n' +
        '  return k < 1. ? mix(c0, c1, k) : k < 2. ? mix(c1, c2, k - 1.) : k < 3. ? mix(c2, c3, k - 2.) : mix(c3, c4, k - 3.); }\n' +
        'void main(){ vec2 q = gl_PointCoord - .5; float r = smoothstep(.5, .25, length(q));\n' +
        '  gl_FragColor = vec4(ramp(vh * 1.3) * r * (.35 + .65 * va), 1.); }', ['a', 'h']);
      post = G.prog(G.VS, 'precision highp float; varying vec2 v; uniform sampler2D s; uniform float grain, cells, t; uniform vec2 sh, res;\n' +
        'float hash(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233)) + t) * 43758.5453); }\n' +
        'void main(){ vec2 u = v + sh;\n' +
        '  if (cells > 0.) u = (floor(u * vec2(cells * res.x / res.y, cells)) + .5) / vec2(cells * res.x / res.y, cells);\n' +
        '  vec3 c = texture2D(s, u).rgb;\n' +
        '  if (grain > 0.) c *= .75 + .5 * hash(floor(v * res));\n' +
        '  gl_FragColor = vec4(min(c, vec3(.92)), 1.); }');
      F = Feedback(G); tgt = G.fbo(G.W, G.H);
    },
    setPreset: function (i) { cur = PRESETS[i]; rot = cur.yaw * Math.PI / 180; },
    draw: function (G, A, t, dt) {
      frameN++;
      if (frameN % 2 === 0) {          // a new row every other frame: about two seconds of history on screen
        head = (head + 1) % NZ;
        for (var x = 0; x < NX; x++) {
          var v = Math.pow(A.spec128[x], 1.4) * 1.1;
          vel[x] = v > vel[x] ? v : vel[x] * .96;          // peaks rise at once and settle back
          heights[head * NX + x] = vel[x];
        }
        gl.bindBuffer(gl.ARRAY_BUFFER, hb); gl.bufferSubData(gl.ARRAY_BUFFER, head * NX * 4, heights.subarray(head * NX, head * NX + NX));
      }
      var fr = Math.min(dt, .1) * 60;                       // AVS frames this frame stands for
      rot += cur.rotvel / 5 * fr * Math.PI / 180;
      if (cur.shift) d += .01 * fr + (A.beat ? 2 : 0);
      var out = cur.clear ? tgt : F.dst;
      if (!cur.clear) {                                     // the kept frame, with the effects that come before the dots
        var k = cur.keep, o = { zoom: k.zoom || 1, rot: k.rot || 0, decay: k.decay, blur: k.blur || 0 };
        if (cur.shift) { o.dx = Math.sin(d) * 1.4 * fr / 640; o.dy = Math.cos(d) * 1.4 * fr / 480; }
        F.step(o);
      } else { G.target(tgt); gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT); }
      G.target(out);
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE);
      P.use().set('head', head).set('ry', rot).set('tilt', cur.angle * Math.PI / 180).set('asp', G.W / G.H).set('ps', G.H / 360);
      gl.bindBuffer(gl.ARRAY_BUFFER, grid); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, hb); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.POINTS, 0, NX * NZ); gl.disableVertexAttribArray(1); gl.disable(gl.BLEND);
      if (!cur.clear) F.swap();
      mos = cur.mosaic && A.beat ? 6 : Math.max(0, mos - 1);
      G.target(null);
      post.use().tex('s', 0, cur.clear ? tgt.tex : F.src.tex).set('grain', cur.grain ? 1 : 0).set('cells', mos ? 60 : 0).set('t', t % 100)
        .set('res', G.W, G.H).set('sh', 0, 0);
      G.quad();
    } });
})();
