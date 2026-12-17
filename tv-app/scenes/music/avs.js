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
      M.main.start();
    },
    // A preset webvs cannot build or draw is reported once and shows black; the page and the loop carry on.
    setPreset: function (i) {
      if (M.loaded === i) return;
      M.loaded = i; M.failed = false;
      try {
        var x = new XMLHttpRequest(); x.open('GET', 'music/avs/presets/' + list[i].id + '.json', false); x.send();
        this.fresh(); M.main.loadPreset(JSON.parse(x.responseText));
      } catch (e) { fail('load', e); }
    },
    draw: function () {
      show(true); if (M.failed) return;
      var cb = M.cb; M.cb = null;
      try { if (cb) cb(); } catch (e) { fail('draw', e); }
    },
    leave: function () { show(false); }
  });
})();
