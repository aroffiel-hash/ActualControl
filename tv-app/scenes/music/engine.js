// Music mode (round 6): the player, the analyser and a small WebGL host that the visualizer modules share.
// Audio: the phone cuts each track into 10 s FLAC segments (lossless, so the joins are sample-exact). This page
// fetches up to 2 ahead, decodes each with decodeAudioData and schedules AudioBufferSourceNodes back to back on the
// AudioContext clock. The <audio> element is not used: on this TV it plays but Web Audio only ever reads silence
// from it (round 5). Graph: sources -> gain (volume) -> analyser -> speakers.
// Commands arrive from the app page by postMessage: {music: {op: load|play|pause|seek|vis|opts|stop, ...}}.
// Reports go back every second: {kind: 'music', state, key, t, dur, vis, preset, ahead}.
(function () {
  'use strict';
  var AC = new (window.AudioContext || window.webkitAudioContext)();
  var gain = AC.createGain(), an = AC.createAnalyser();
  an.fftSize = 2048; an.smoothingTimeConstant = 0.5;
  gain.connect(an); an.connect(AC.destination);
  var freq = new Uint8Array(an.frequencyBinCount), wave = new Float32Array(an.fftSize);

  // ---------------- player ----------------
  var DBG = {};
  var P = { key: '', base: '', info: null, gen: 0, next: 0, inflight: 0, decoded: {}, sched: 0, nextStart: 0,
            firstOffset: 0, srcs: [], state: 'idle', title: '', dur: 0, loadT: 0, firstSound: 0, ended: false, waitInfo: 0 };
  window.PLAYER = P;
  function segStart(n) { var s = P.info && P.info.starts; return s && s[n] !== undefined ? s[n] : n * 10; }
  function report(extra) {
    var m = { kind: 'music', state: P.state, key: P.key, t: Math.round(position() * 10) / 10, dur: P.dur,
              vis: VIS.cur, preset: VIS.presetName(), ahead: Math.round(Math.max(0, P.nextStart - AC.currentTime) * 10) / 10,
              ctx: AC.state, sr: AC.sampleRate, decoder: DECODER, under: STATS.underruns, dbg: DBG };
    for (var k in extra || {}) m[k] = extra[k];
    try { window.parent.postMessage(m, '*'); } catch (e) {}
  }
  function position() {
    var now = AC.currentTime;
    for (var i = 0; i < P.srcs.length; i++) { var s = P.srcs[i]; if (now >= s.at && now < s.at + s.len) return s.t + (now - s.at); }
    if (P.srcs.length) { var l = P.srcs[P.srcs.length - 1]; if (now >= l.at + l.len) return l.t + l.len; return P.srcs[0].t; }
    return P.seekTo || 0;
  }
  function stopAll() {
    P.srcs.forEach(function (s) { try { s.node.onended = null; s.node.stop(); } catch (e) {} });
    P.srcs = []; P.decoded = {}; P.inflight = 0; P.gen++;
  }
  function load(c) {
    stopAll();
    var changed = c.key !== P.key;
    P.key = c.key; P.base = c.base; P.infoUrl = c.info; P.title = c.title || ''; P.dur = +c.duration || 0; P.info = null;
    P.artist = c.artist || ''; P.album = c.album || ''; P.art = c.art || '';
    setArt(); if (changed) { P.bigPending = true; showBig(); }
    P.loadT = performance.now(); P.firstSound = 0; P.ended = false; DBG = {};
    seekTo(+c.start || 0);
    if (AC.state !== 'running' && c.autoplay !== false) AC.resume();
    P.state = 'buffering'; overlay(); report();
  }
  function seekTo(t) {
    stopAll();
    var n = 0;
    if (P.info && P.info.starts) { while (n + 1 < P.info.starts.length && P.info.starts[n + 1] <= t) n++; }
    else n = Math.floor(t / 10);
    P.next = n; P.sched = n; P.firstOffset = Math.max(0, t - segStart(n)); P.seekTo = t;
    P.nextStart = AC.currentTime + 0.15; P.ended = false;
    if (P.state === 'playing') P.state = 'buffering';
  }
  function fetchInfo() {
    if (!P.infoUrl || P.waitInfo > performance.now()) return;
    P.waitInfo = performance.now() + 900;
    var g = P.gen, x = new XMLHttpRequest(); x.open('GET', P.infoUrl); x.timeout = 5000;
    x.onloadend = function () { DBG.info = x.status; if (g !== P.gen && P.key !== x._key) return; try { var j = JSON.parse(x.responseText); if (j.ok) { P.info = j; if (j.duration) P.dur = j.duration; } } catch (e) {} };
    x._key = P.key; x.send();
  }
  function fetchSeg(n) {
    var g = P.gen, t0 = performance.now(), x = new XMLHttpRequest();
    P.inflight++;
    x.open('GET', P.base + n); x.responseType = 'arraybuffer'; x.timeout = 20000;
    x.onloadend = function () {
      if (g !== P.gen) return;
      DBG.seg = x.status; DBG.segN = n;
      if (x.status !== 200 && x.status !== 206) { P.inflight--; if (P.next > n) P.next = n; P.waitInfo = 0; return; }   // not cut yet: ask again later
      var t1 = performance.now();
      if (DECODER === 'js') {          // 16-bit PCM WAV straight into an AudioBuffer: no decoder, no resampling
        var b = wavToBuffer(x.response);
        if (b) { P.inflight--; P.decoded[n] = b; STATS.decode.push(performance.now() - t1); STATS.fetch.push(t1 - t0);
                 if (STATS.decode.length > 20) { STATS.decode.shift(); STATS.fetch.shift(); }
                 DBG.dec = Math.round(STATS.decode[STATS.decode.length - 1]); DBG.fetch = Math.round(t1 - t0); schedule(); return; }
      }
      AC.decodeAudioData(x.response, function (buf) {
        if (g !== P.gen) return;
        P.inflight--;   // counted until decoded: parallel decodes starve each other on this CPU
        P.decoded[n] = buf; STATS.decode.push(performance.now() - t1); STATS.fetch.push(t1 - t0);
        if (STATS.decode.length > 20) { STATS.decode.shift(); STATS.fetch.shift(); }
        DBG.dec = Math.round(STATS.decode[STATS.decode.length - 1]); DBG.fetch = Math.round(STATS.fetch[STATS.fetch.length - 1]);
        schedule();
      }, function (err) { DBG.decErr = String(err); if (g === P.gen) { P.inflight--; report({ error: 'decode failed seg ' + n }); P.decoded[n] = null; P.sched = Math.max(P.sched, n + 1); schedule(); } });
    };
    x.send();
  }
  var DECODER = sceneParams().decoder || 'js';
  function wavToBuffer(ab) {
    var dv = new DataView(ab), p = 12, ch = 2, sr = 44100, bits = 16, start = -1, len = 0;
    if (dv.getUint32(0, false) !== 0x52494646) return null;            // 'RIFF'
    while (p + 8 <= ab.byteLength) {
      var id = dv.getUint32(p, false), size = dv.getUint32(p + 4, true);
      if (id === 0x666d7420) { ch = dv.getUint16(p + 10, true); sr = dv.getUint32(p + 12, true); bits = dv.getUint16(p + 22, true); }
      if (id === 0x64617461) { start = p + 8; len = Math.min(size, ab.byteLength - start); break; }
      p += 8 + size + (size & 1);
    }
    if (start < 0 || bits !== 16) return null;
    var frames = Math.floor(len / (2 * ch)), buf = AC.createBuffer(ch, frames, sr), pcm = new Int16Array(ab, start, frames * ch);
    for (var c = 0; c < ch; c++) { var out = buf.getChannelData(c); for (var i = 0, k = c; i < frames; i++, k += ch) out[i] = pcm[k] / 32768; }
    return buf;
  }
  function schedule() {
    while (P.sched in P.decoded) {
      var n = P.sched, buf = P.decoded[n]; delete P.decoded[n]; P.sched++;
      if (!buf) continue;
      var now = AC.currentTime, off = P.firstOffset; P.firstOffset = 0;
      if (off >= buf.duration) continue;
      var late = P.nextStart < now + 0.02;
      if (late) { P.nextStart = now + 0.08; if (P.srcs.length) STATS.underruns++; }
      var src = AC.createBufferSource(); src.buffer = buf; src.connect(gain);
      src.start(P.nextStart, off);
      var e = { node: src, at: P.nextStart, len: buf.duration - off, t: segStart(n) + off, n: n };
      P.srcs.push(e); P.nextStart += e.len;
      if (!P.firstSound) { P.firstSound = performance.now(); report({ first_sound_ms: Math.round(P.firstSound - P.loadT) }); }
      if (P.bigPending) { P.bigPending = false; showBig(); overlay(); }     // the 5 s count from the first sound
      if (P.state === 'buffering') P.state = AC.state === 'running' ? 'playing' : 'paused';
    }
  }
  function pump() {
    if (!P.key) return;
    while (P.srcs.length > 1 && P.srcs[0].at + P.srcs[0].len < AC.currentTime - 1) P.srcs.shift();
    var have = P.info ? P.info.count : 0, done = P.info && P.info.done;
    if (!P.info || (!done && P.next >= have)) fetchInfo();
    var ahead = P.nextStart - AC.currentTime;
    while (P.inflight < (P.srcs.length ? 2 : 1) && (P.next < have) && ahead < 25 && Object.keys(P.decoded).length < 3) { fetchSeg(P.next++); }
    if (done && P.next >= have && !P.inflight && P.sched >= have && AC.currentTime >= P.nextStart - 0.05 && !P.ended && P.srcs.length) {
      P.ended = true; P.state = 'ended'; report();
    } else if (P.state === 'playing' && AC.currentTime > P.nextStart + 0.1 && !done) {
      P.state = 'buffering';
    }
  }
  setInterval(pump, 200);
  setInterval(function () { if (P.key) report(); overlay(); }, 1000);
  var STATS = { decode: [], fetch: [], underruns: 0 };
  window.MUSIC_STATS = STATS;

  // ---------------- analyser features ----------------
  // bands: 32 log-spaced bands 30 Hz..16 kHz (0..1); spec128: 128 log bins for the dot plane; wave: 512 samples -1..1;
  // bass/mid/treb: current energy over its own ~6 s average (1 = usual), *_att the same smoothed; beat: this frame.
  var A = { bands: new Float32Array(32), spec128: new Float32Array(128), wave: new Float32Array(512), bass: 1, mid: 1, treb: 1,
            bass_att: 1, mid_att: 1, treb_att: 1, level: 0, beat: false, sinceBeat: 99, t: 0, frame: 0 };
  window.AUDIO = A;
  A.fft = freq; A.raw = wave;           // the analyser's own arrays (1024 bins 0..255, 2048 samples -1..1), for webvs (AVS)
  var avg = { bass: 0.01, mid: 0.01, treb: 0.01 }, bassLong = 0.01, lastBeat = 0, bins = an.frequencyBinCount, hz = AC.sampleRate / an.fftSize;
  function edges(n, lo, hi) { var e = []; for (var i = 0; i <= n; i++) e.push(Math.max(1, Math.round(lo * Math.pow(hi / lo, i / n) / hz))); return e; }
  var E32 = edges(32, 30, 16000), E128 = edges(128, 30, 16000);
  function bandsInto(out, E) {
    for (var i = 0; i < out.length; i++) {
      var a = E[i], b = Math.max(a + 1, E[i + 1]), s = 0, m = 0;
      for (var k = a; k < b && k < bins; k++) { s += freq[k]; if (freq[k] > m) m = freq[k]; }
      out[i] = (0.5 * s / (b - a) + 0.5 * m) / 255;
    }
  }
  function energy(lo, hi) { var a = Math.floor(lo / hz), b = Math.ceil(hi / hz), s = 0; for (var k = a; k < b; k++) s += freq[k] * freq[k]; return s / ((b - a) * 65025); }
  // ?demo=1 (build-time look tuning on the Mac, where nothing plays): a synthetic 120 bpm song shape instead of the analyser
  var DEMO = !!sceneParams().demo;
  function demoFill(t) {
    var beat = t * 2 % 1, kick = Math.exp(-beat * 9), sn = Math.exp(-((t * 2 + .5) % 1) * 12) * (Math.floor(t * 2) % 2);
    for (var k = 0; k < bins; k++) { var f = k * hz, base = 150 * Math.exp(-f / 3000) + 30 * Math.sin(t * .7 + k * .05) + 20;
      if (f < 150) base += 110 * kick; if (f > 1500 && f < 8000) base += 70 * sn; freq[k] = Math.max(0, Math.min(255, base)); }
    for (var i = 0; i < 1024; i++) wave[i] = .45 * kick * Math.sin(i * .05 + t * 9) + .25 * Math.sin(i * .21 + t * 3) * (.5 + .5 * Math.sin(t * .4)) + .12 * sn * Math.sin(i * 1.7);
  }
  function analyse(dt) {
    if (DEMO) demoFill(performance.now() / 1000);
    else { an.getByteFrequencyData(freq); if (an.getFloatTimeDomainData) an.getFloatTimeDomainData(wave); }
    for (var i = 0; i < 512; i++) A.wave[i] = wave[i * 2];
    bandsInto(A.bands, E32); bandsInto(A.spec128, E128);
    var raw = { bass: energy(20, 250), mid: energy(250, 2000), treb: energy(2000, 12000) }, k = Math.min(1, dt / 6);
    ['bass', 'mid', 'treb'].forEach(function (n) {
      avg[n] += (raw[n] - avg[n]) * k;
      var r = raw[n] / Math.max(avg[n], 0.004);
      A[n] = Math.min(3, r);
      A[n + '_att'] += (A[n] - A[n + '_att']) * Math.min(1, dt * 4);
    });
    A.level = Math.min(1, Math.sqrt(raw.bass + raw.mid + raw.treb));
    bassLong += (raw.bass - bassLong) * Math.min(1, dt / 1.2);
    var now = performance.now() / 1000;
    A.beat = raw.bass > bassLong * 1.35 && raw.bass > 0.04 && now - lastBeat > 0.28;
    if (A.beat) lastBeat = now;
    A.sinceBeat = now - lastBeat;
  }

  // ---------------- WebGL host ----------------
  var cv = document.getElementById('c');
  var gl = cv.getContext('webgl', { antialias: false, alpha: false, depth: false, preserveDrawingBuffer: false });
  if (!gl) { sceneError('no WebGL'); return; }
  var qb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, qb); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  function sh(t, s) { var x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x);
    if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x) + ' in ' + s.slice(0, 80)); return x; }
  var G = {
    gl: gl, W: 960, H: 540,
    VS: 'attribute vec2 a; varying vec2 v; void main(){ v = a*0.5+0.5; gl_Position = vec4(a,0.,1.); }',
    prog: function (vs, fs, attrs) {
      var p = gl.createProgram(); gl.attachShader(p, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
      (attrs || ['a']).forEach(function (n, i) { gl.bindAttribLocation(p, i, n); });
      gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
      var locs = {};
      return { p: p, use: function () { gl.useProgram(p); return this; },
               set: function (n) { var l = locs[n] !== undefined ? locs[n] : (locs[n] = gl.getUniformLocation(p, n)); if (l === null) return this;
                 var a = arguments; if (a.length === 2) gl.uniform1f(l, a[1]); else if (a.length === 3) gl.uniform2f(l, a[1], a[2]);
                 else if (a.length === 4) gl.uniform3f(l, a[1], a[2], a[3]); else gl.uniform4f(l, a[1], a[2], a[3], a[4]); return this; },
               tex: function (n, unit, t) { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, t);
                 var l = locs[n] !== undefined ? locs[n] : (locs[n] = gl.getUniformLocation(p, n)); gl.uniform1i(l, unit); gl.activeTexture(gl.TEXTURE0); return this; } };
    },
    quad: function () { gl.bindBuffer(gl.ARRAY_BUFFER, qb); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0); gl.drawArrays(gl.TRIANGLES, 0, 3); },
    fbo: function (w, h) {
      var t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      var f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
      gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT); gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      return { tex: t, fb: f, w: w, h: h };
    },
    target: function (f) { gl.bindFramebuffer(gl.FRAMEBUFFER, f ? f.fb : null); gl.viewport(0, 0, f ? f.w : cv.width, f ? f.h : cv.height); },
    // a dynamic vertex buffer for lines and points: G.lines(prog, Float32Array xy in clip space, mode, count)
    dyn: gl.createBuffer(),
    draw: function (arr, mode, n, stride) { gl.bindBuffer(gl.ARRAY_BUFFER, G.dyn); gl.bufferData(gl.ARRAY_BUFFER, arr, gl.DYNAMIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, (stride || 2) * 4, 0); gl.drawArrays(mode, 0, n); },
    resize: function (w, h) { if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; } G.W = w; G.H = h; }
  };
  window.GLH = G;
  // shared present pass: texture to screen, capped so black stays black and whites do not glare
  G.present = G.prog(G.VS, 'precision mediump float; varying vec2 v; uniform sampler2D s; uniform float cap;\n' +
    'void main(){ gl_FragColor = vec4(min(texture2D(s, v).rgb, vec3(cap)), 1.); }');

  // ---------------- visualizer registry ----------------
  // A module: {name, scale (of 1920x1080), presets: [{name,...}], init(G), draw(G, A, t, dt), setPreset(i)}
  var VIS = { mods: {}, order: [], cur: '', preset: 0, changedAt: 0, rotateMin: 0, rotatedAt: 0, beatChange: true,
    add: function (m) { VIS.mods[m.name] = m; VIS.order.push(m.name); },
    presetName: function () { var m = VIS.mods[VIS.cur]; return m && m.presets ? m.presets[VIS.preset].name : ''; },
    use: function (name, preset) {
      var m = VIS.mods[name]; if (!m) return;
      var was = VIS.mods[VIS.cur]; if (was && was !== m && was.leave) was.leave();     // AVS draws on its own canvas
      if (!m.ready) { G.resize(Math.round(1920 * m.scale), Math.round(1080 * m.scale)); m.init(G); m.ready = true; }   // ready only once init worked
      G.resize(Math.round(1920 * m.scale), Math.round(1080 * m.scale));
      VIS.cur = name; VIS.preset = Math.max(0, Math.min((m.presets || [0]).length - 1, preset | 0));
      if (m.setPreset) m.setPreset(VIS.preset);
      VIS.changedAt = performance.now() / 1000;
      window.SCENE_OPTS = { vis: name, preset: VIS.presetName(), w: G.W, h: G.H };
      report();
    },
    // auto-rotate (and the beat change) walk every preset of every module in turn, leaving out the ones the owner
    // switched off ("vis:n" in VIS.skip). With everything switched off nothing changes.
    skip: {},
    step: function () {
      var pool = [];
      VIS.order.forEach(function (name) {
        var n = (VIS.mods[name].presets || [0]).length;
        for (var i = 0; i < n; i++) if (!VIS.skip[name + ':' + i]) pool.push([name, i]);
      });
      if (!pool.length) return;
      var at = -1;
      pool.forEach(function (x, k) { if (x[0] === VIS.cur && x[1] === VIS.preset) at = k; });
      if (at < 0) {      // the current one is switched off: the next included one after it in the full order
        var key = VIS.order.indexOf(VIS.cur) * 100 + VIS.preset;
        at = pool.length - 1;
        for (var k = 0; k < pool.length; k++) if (VIS.order.indexOf(pool[k][0]) * 100 + pool[k][1] > key) { at = k - 1; break; }
      }
      var nx = pool[(at + 1) % pool.length];
      if (nx[0] !== VIS.cur || nx[1] !== VIS.preset) VIS.use(nx[0], nx[1]);
    }
  };
  window.VIS = VIS;

  // ---------------- overlay (round 10): cover, title, artist, album, time ----------------
  // Small in a corner while the overlay option is on; large for 5 s at every track change.
  var ov = document.getElementById('ov'), big = document.getElementById('big'), showOv = true, bigUntil = 0;
  function part(root, cls) { return root.querySelector('.' + cls); }
  function clock(s) { s = Math.max(0, Math.floor(s)); return Math.floor(s / 60) + ':' + ('0' + s % 60).slice(-2); }
  function setArt() {
    [ov, big].forEach(function (root) {
      var img = root.querySelector('img');
      if (!P.art) { img.style.display = 'none'; img.removeAttribute('src'); return; }
      img.onload = function () { img.style.display = 'block'; };
      img.onerror = function () { img.style.display = 'none'; };
      if (img.getAttribute('src') !== P.art) { img.style.display = 'none'; img.src = P.art; }
    });
  }
  function showBig() { bigUntil = performance.now() + 5000; }
  function timeText() {
    return clock(position()) + (P.dur ? ' / ' + clock(P.dur) : '') +
           (P.state === 'buffering' ? '  ·  loading' : P.state === 'paused' ? '  ·  paused' : '');
  }
  function overlay() {
    var bigOn = !!P.key && performance.now() < bigUntil;
    if (bigOn) {
      part(big, 't').textContent = P.title; part(big, 'a').textContent = P.artist; part(big, 'al').textContent = P.album;
      part(big, 'tm').textContent = timeText();
    }
    big.className = bigOn ? 'on' : '';
    if (!showOv || !P.key || bigOn) { ov.style.display = 'none'; return; }
    ov.style.display = 'flex';
    part(ov, 't').textContent = P.title;
    part(ov, 'a').textContent = [P.artist, P.album].filter(Boolean).join('  ·  ');
    part(ov, 'tm').textContent = timeText();
  }

  // ---------------- commands ----------------
  window.addEventListener('message', function (e) {
    var c = e.data && e.data.music; if (!c) return;
    try {
      if (c.op === 'load') load(c);
      else if (c.op === 'play') { AC.resume(); if (P.state === 'paused') P.state = 'playing'; report(); }
      else if (c.op === 'pause') { AC.suspend(); if (P.state === 'playing' || P.state === 'buffering') P.state = 'paused'; report(); }
      else if (c.op === 'seek') { seekTo(Math.max(0, +c.t || 0)); P.state = AC.state === 'running' ? 'buffering' : 'paused'; report(); }
      else if (c.op === 'stop') { stopAll(); P.key = ''; P.state = 'idle'; report(); }
      else if (c.op === 'vis') VIS.use(c.name, c.preset);
      else if (c.op === 'next-vis') VIS.step();
      if (c.op === 'opts' || c.volume !== undefined) {
        if (c.volume !== undefined) gain.gain.value = Math.pow(Math.max(0, Math.min(100, +c.volume)) / 100, 2);
        if (c.rotate !== undefined) { VIS.rotateMin = +c.rotate; VIS.rotatedAt = performance.now() / 1000; }
        if (c.overlay !== undefined) showOv = !!c.overlay;
        if (c.beat !== undefined) VIS.beatChange = !!c.beat;
        if (c.skip) { VIS.skip = {}; c.skip.forEach(function (k) { VIS.skip[k] = true; }); }
        if (c.decoder === 'js' || c.decoder === 'native') DECODER = c.decoder;
        overlay();
      }
    } catch (x) { sceneError('music ' + c.op + ': ' + (x.message || x)); }
  });

  // ---------------- frame loop ----------------
  var last = performance.now(), held = 0;
  function frame(now) {
    requestAnimationFrame(frame);
    var dt = Math.min(0.1, (now - last) / 1000); last = now;
    analyse(dt); A.t = now / 1000; A.frame++;
    var T = now / 1000;
    if (VIS.rotateMin > 0 && T - VIS.rotatedAt > VIS.rotateMin * 60) { VIS.rotatedAt = T; VIS.step(); }
    // a beat-driven preset change: bass well above its own level for 0.4 s, at least 20 s after the last change
    var m = VIS.mods[VIS.cur];
    held = A.bass_att > 1.4 ? held + dt : 0;
    if (VIS.beatChange && m && held > 0.4 && T - VIS.changedAt > 20) { held = 0; VIS.step(); }
    if (!m) return;
    try { m.draw(G, A, T, dt); } catch (x) { sceneError(VIS.cur + ': ' + (x.message || x)); VIS.cur = ''; }
  }
  window.SCENE_NAME = 'music';
  window.addEventListener('load', function () {
    var q = sceneParams();
    requestAnimationFrame(frame);                     // first, so a visualizer that fails to start cannot stop the loop
    try { VIS.use(q.vis && VIS.mods[q.vis] ? q.vis : VIS.order[0], +(q.preset || 0)); } catch (x) { sceneError('music start: ' + (x.message || x)); }
    try { window.parent.postMessage({ kind: 'music-ready', sr: AC.sampleRate }, '*'); } catch (e) {}
  });
})();
