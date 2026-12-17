// Shared by every scene: a frame meter. It wraps requestAnimationFrame before the scene's own code loads, so it
// sees every frame without touching the scene. Every 5 s it reports to the app page (window.parent), which passes
// it on to the phone: fps, the share of wall time spent in frame callbacks ("JS busy", not CPU: the TV gives no
// process figures), the worst frame, and the canvas size. ?q=1 in the URL turns reporting off.
(function () {
  var raf = window.requestAnimationFrame.bind(window);
  var frames = 0, busy = 0, worst = 0, last = 0, t0 = performance.now();
  window.requestAnimationFrame = function (cb) {
    return raf(function (ts) {
      var a = performance.now();
      if (last) worst = Math.max(worst, a - last);
      last = a; frames++;
      try { cb(ts); } finally { busy += performance.now() - a; }
    });
  };
  window.sceneError = function (msg) {
    try { window.parent.postMessage({ kind: 'scene-error', msg: String(msg).slice(0, 300) }, '*'); } catch (e) {}
  };
  window.addEventListener('error', function (e) { window.sceneError(e.message + ' @' + (e.filename || '').split('/').pop() + ':' + e.lineno); });
  setInterval(function () {
    var now = performance.now(), dt = (now - t0) / 1000;
    var c = document.querySelector('canvas');
    var stat = { kind: 'scene-stat', scene: window.SCENE_NAME || '?', fps: Math.round(frames / dt * 10) / 10,
                 busy: Math.round(busy / (now - t0) * 1000) / 10, worst: Math.round(worst),
                 w: c ? c.width : 0, h: c ? c.height : 0, opts: window.SCENE_OPTS || {} };
    frames = 0; busy = 0; worst = 0; t0 = now;
    try { window.parent.postMessage(stat, '*'); } catch (e) {}
  }, 5000);
  window.sceneParams = function () {
    var p = {}; location.search.replace(/^\?/, '').split('&').forEach(function (kv) {
      if (!kv) return; var i = kv.indexOf('='); p[decodeURIComponent(i < 0 ? kv : kv.slice(0, i))] = i < 0 ? '1' : decodeURIComponent(kv.slice(i + 1));
    }); return p;
  };
})();
