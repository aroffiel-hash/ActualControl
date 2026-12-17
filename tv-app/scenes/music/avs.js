// Visualizer "AVS": Winamp AVS presets (from the owner's AVS folder) played by webvs 3.0.0 (MIT, Azeem Arshad,
// vendored in music/avs/, licence in music/avs/LICENSE). The .avs files were turned into webvs JSON at build time by
// tools/avs_build.py with avs-file-decoder (MIT, grandchild and idleberg); only presets whose every effect webvs
// can draw are listed in music/avs/index.json.
// webvs gets its own canvas (it makes its own WebGL context) and our analyser instead of its <audio> hookup, which
// reads silence on this TV. Its frame loop runs inside ours: we hand it a requestAnimationFrame that only stores the
// callback, and call that callback from draw(), so the fps the engine reports is the real AVS rate.
(function () {
  var list = [];
  try { var x = new XMLHttpRequest(); x.open('GET', 'music/avs/index.json', false); x.send(); list = JSON.parse(x.responseText); } catch (e) {}
  if (!list.length || !window.Webvs) return;
  var M = { main: null, cb: null, cv: null, loaded: -1 };
  var sp = new Float32Array(256), wv = new Float32Array(512), A = window.AUDIO;
  // webvs reads a 512-point FFT (256 bins 0..1) and 512 samples -1..1; ours is 2048-point, so 4 bins make one
  var analyser = {
    update: function () {
      var f = A.fft, r = A.raw;
      for (var i = 0; i < 256; i++) sp[i] = (f[i * 4] + f[i * 4 + 1] + f[i * 4 + 2] + f[i * 4 + 3]) / 1020;
      for (var k = 0; k < 512; k++) wv[k] = r[k];
    },
    isBeat: function () { return !!A.beat; },
    getWaveform: function () { return wv; },
    getSpectrum: function () { return sp; }
  };

  // ---- Round 8: three AVS effects webvs lacks, registered on each Main (webvs takes components from outside) ----
  // Written for this app from AVS's documented behaviour; approximations are noted in music/avs/PATCHES.md.
  function component(name, defaults, init, draw, destroy) {
    var C = function (main, parent, opts) { return Webvs.Component.call(this, main, parent, opts) || this; };
    Object.setPrototypeOf(C, Webvs.Component);
    C.prototype = Object.create(Webvs.Component.prototype); C.prototype.constructor = C;
    C.componentName = name; C.componentTag = 'trans'; C.defaultOptions = defaults; C.optUpdateHandlers = {};
    C.prototype.init = init; C.prototype.draw = draw;
    C.prototype.destroy = function () { Webvs.Component.prototype.destroy.call(this); if (destroy) destroy.call(this); };
    return C;
  }
  var BM = { REPLACE: 1, MAXIMUM: 2, AVERAGE: 3, ADDITIVE: 4, SUBTRACTIVE1: 5, SUBTRACTIVE2: 6, MULTIPLY: 7 };
  function prog(main, src, uniforms, blend) {
    var u = {}; Object.keys(uniforms).forEach(function (k) { u[k] = { name: 'u_' + k, valueType: uniforms[k] }; });
    return new Webvs.ShaderProgram(main.getRctx(), { swapFrame: true, blendMode: BM[blend] || 1, bindings: { uniforms: u }, fragmentShader: src });
  }
  // Fast Brightness: x2 or x0.5, saturating
  var FastBrightness = component('FastBrightness', { factor: 2 }, function () {
    this.p = prog(this.main, 'uniform float u_f; void main(){ setFragColor(vec4(min(getSrcColor().rgb * u_f, 1.), 1.)); }', { f: '1f' });
  }, function () { this.p.run(this.parent.getTSM(), { f: this.opts.factor }); }, function () { this.p.destroy(); });
  // Water: out = (sum of the 4 neighbours) / 2 - last frame's input, per channel; then this input becomes "last"
  var wid = 0;
  var Water = component('Water', {}, function () {
    var T = this.main.getTempTSM(); this.a = 'wvWaterA' + (++wid); this.b = 'wvWaterB' + wid; T.addTexture(this.a); T.addTexture(this.b);
    this.p = prog(this.main, 'uniform sampler2D u_last; void main(){ vec2 d = 1. / u_resolution;' +
      ' vec3 n = getSrcColorAtPos(v_position + vec2(d.x, 0.)).rgb + getSrcColorAtPos(v_position - vec2(d.x, 0.)).rgb +' +
      ' getSrcColorAtPos(v_position + vec2(0., d.y)).rgb + getSrcColorAtPos(v_position - vec2(0., d.y)).rgb;' +
      ' setFragColor(vec4(clamp(n * .5 - texture2D(u_last, v_position).rgb, 0., 1.), 1.)); }', { last: 'texture2D' });
  }, function () {
    var T = this.main.getTempTSM(), tsm = this.parent.getTSM();
    T.setAsRenderTarget(this.a); this.main.getCopier().run(null, { srcTexture: tsm.getCurrentTexture() }); T.unsetAsRenderTarget();
    this.p.run(tsm, { last: T.getTexture(this.b) });
    var x = this.a; this.a = this.b; this.b = x;
  }, function () { var T = this.main.getTempTSM(); T.removeTexture(this.a); T.removeTexture(this.b); this.p.destroy(); });
  // Bump: light at (x, y) from the preset's script; each pixel lit by how its brightness slope faces the light,
  // within ~127 AVS pixels of it (distances measured on a 640-wide screen, as AVS ran). depth 1..100, bi scales it.
  var Bump = component('Bump', { onBeat: false, duration: 15, depth: 30, onBeatDepth: 100, blendMode: 'REPLACE',
      code: { init: '', perFrame: '', onBeat: '' }, invertDepth: false, depthBuffer: 0 }, function () {
    var GV = this.main.getComponentRegistry().getComponentClass('GlobalVar');
    this.gv = new GV(this.main, this.parent, { code: this.opts.code });
    this.gv.code.x = .5; this.gv.code.y = .5; this.gv.code.bi = 1; this.beatLeft = 0;
    this.p = prog(this.main, 'uniform sampler2D u_depth; uniform vec2 u_light; uniform float u_k, u_inv;' +
      ' float dp(vec2 q){ vec3 c = texture2D(u_depth, q).rgb; float m = max(c.r, max(c.g, c.b)); return mix(m, 1. - m, u_inv) * 255.; }' +
      ' void main(){ vec2 d = 1. / u_resolution, p = v_position;' +
      '  float gx = dp(p + vec2(d.x, 0.)) - dp(p - vec2(d.x, 0.)), gy = dp(p + vec2(0., d.y)) - dp(p - vec2(0., d.y));' +
      '  vec2 L = (p - u_light) * u_resolution * (640. / u_resolution.x);' +
      '  float c1 = 127. - abs(gx - L.x), c2 = 127. - abs(gy - L.y);' +
      '  float f = (c1 > 0. && c2 > 0.) ? c1 * c2 / 16129. : 0.;' +
      '  setFragColor(vec4(min(getSrcColor().rgb * f * u_k, 1.), 1.)); }',
      { depth: 'texture2D', light: '2fv', k: '1f', inv: '1f' }, this.opts.blendMode);
  }, function () {
    var c = this.gv.code, beat = this.main.getAnalyser().isBeat(), o = this.opts;
    c.isBeat = beat ? -1 : 1; c.isLBeat = c.isBeat;
    this.gv.draw();
    if (beat && o.onBeat) this.beatLeft = o.duration;
    var depth = this.beatLeft > 0 ? o.onBeatDepth : o.depth; if (this.beatLeft > 0) this.beatLeft--;
    var T = this.main.getTempTSM(), tsm = this.parent.getTSM(), src = tsm.getCurrentTexture();
    if (o.depthBuffer > 0 && o.depthBuffer <= 8) { try { src = T.getTexture('buffer' + o.depthBuffer) || src; } catch (e) {} }
    this.p.run(tsm, { depth: src, light: [c.x, 1 - c.y], k: depth / 50 * (c.bi === undefined ? 1 : c.bi), inv: o.invertDepth ? 1 : 0 });
  }, function () { this.p.destroy(); this.gv.destroy(); });
  // Lighter scopes (round 8 item 4): presets marked "lite" cap each SuperScope at 256 points and run the
  // per-point script every other frame; in between, the per-frame script still runs and the last points are redrawn.
  var liteOn = false, frameNo = 0, patched = false;
  function patchScope(main) {
    if (patched) return; patched = true;
    var SS = main.getComponentRegistry().getComponentClass('SuperScope'), orig = SS.prototype.drawScope;
    SS.prototype.drawScope = function (code, color, runInit) {
      if (!liteOn) return orig.call(this, code, color, runInit);
      if (!code.wvCapped) { var pf = code.perFrame; code.perFrame = function () { pf.call(this); if (this.n > 256) this.n = 256; }; code.wvCapped = 1; }
      var self = this, pr = this.program;
      if (pr.wvRun === undefined) { pr.wvRun = pr.run; pr.run = function (t, v, b, bv) { self.wvVals = v; return pr.wvRun.call(pr, t, v, b, bv); }; }
      if (frameNo % 2 && this.wvVals && !runInit) {
        var beat = this.main.getAnalyser().isBeat(); code.b = beat ? 1 : 0; code.perFrame(); if (beat) code.onBeat();
        return pr.run(this.parent.getTSM(), this.wvVals);
      }
      return orig.call(this, code, color, runInit);
    };
  }
  // AVS Fade Out: every frame each channel moves toward the colour by speed/255 (webvs's own FadeOut averages
  // every 1/speed frames and reads AVS's 0..92 slider as a fraction, so it never fired)
  var AvsFadeOut = component('AvsFadeOut', { speed: 16, color: '#000000' }, function () {
    var h = (this.opts.color || '#000000').replace('#', ''), n = parseInt(h.length === 6 ? h : '000000', 16);
    this.col = [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255];
    this.p = prog(this.main, 'uniform vec3 u_c; uniform float u_k; void main(){ vec3 c = getSrcColor().rgb;' +
      ' setFragColor(vec4(c + clamp(u_c - c, -u_k, u_k), 1.)); }', { c: '3fv', k: '1f' });
  }, function () { this.p.run(this.parent.getTSM(), { c: this.col, k: this.opts.speed / 255 }); }, function () { this.p.destroy(); });
  function register(main) { main.getComponentRegistry().addComponent([FastBrightness, Water, Bump, AvsFadeOut]); patchScope(main); }
  function fail(what, e) {
    M.failed = true; sceneError('avs ' + what + ' ' + (list[M.loaded] || {}).name + ': ' + (e && e.message || e));
    try { M.main.loadPreset({ clearFrame: true, components: [] }); } catch (x) {}
  }
  function show(on) { if (M.cv) M.cv.style.display = on ? 'block' : 'none'; document.getElementById('c').style.display = on ? 'none' : 'block'; }
  VIS.add({ name: 'avs', scale: .5, presets: list.map(function (p) { return { name: p.name, id: p.id }; }),
    init: function () {
      var cv = M.cv = document.createElement('canvas');
      cv.width = 960; cv.height = 540; cv.style.cssText = 'position:absolute;left:0;top:0;width:100%;height:100%;display:none';
      document.body.insertBefore(cv, document.getElementById('ov'));
    },
    // A fresh webvs per preset: one Main shared across presets kept a dead buffer ("Unknown texture 'buffer40'")
    // after a preset with Buffer Save, and every preset loaded after it failed. The canvas and its GL context stay.
    fresh: function () {
      if (M.main) { try { M.main.stop(); M.main.destroy(); } catch (e) {} }
      M.cb = null;
      M.main = new Webvs.Main({ canvas: M.cv, analyser: analyser, resourcePrefix: 'music/avs/res/',
        requestAnimationFrame: function (cb) { M.cb = cb; return 1; }, cancelAnimationFrame: function () { M.cb = null; } });
      register(M.main);
      M.main.start();
    },
    // A preset webvs cannot build or draw is reported once and shows black; the page and the loop carry on.
    setPreset: function (i) {
      if (M.loaded === i) return;
      M.loaded = i; M.failed = false;
      try {
        var x = new XMLHttpRequest(); x.open('GET', 'music/avs/presets/' + list[i].id + '.json', false); x.send();
        liteOn = !!list[i].lite; this.fresh(); M.main.loadPreset(JSON.parse(x.responseText));
      } catch (e) { fail('load', e); }
    },
    draw: function () {
      show(true); if (M.failed) return;
      frameNo++; var cb = M.cb; M.cb = null;
      try { if (cb) cb(); } catch (e) { fail('draw', e); }
    },
    leave: function () { show(false); }
  });
})();
