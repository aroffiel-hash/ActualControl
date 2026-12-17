// Phase 6 probe: black screen, a clock, a WebSocket hello to the phone, and every remote key swallowed.
// Only a long press of RETURN (2 s) leaves the app. MENU, volume, mute, power and home stay with the system
// on purpose, so KEY_MENU still opens Settings from in here.
(function () {
  var APP_ID = 'TvRmtBase1.Base';
  var WS_URL = 'ws://192.168.1.81:8765/tvapp';
  var RETURN = 10009, HOLD_MS = 2000;
  var SYSTEM = /^(menu|volume|mute|power|home|source|tools|info|search|smarthub|extra)/i;   // Tizen names: Menu, VolumeUp, ...

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function tick() {
    var d = new Date();
    document.getElementById('clock').textContent = pad(d.getHours()) + ':' + pad(d.getMinutes());
  }
  tick(); setInterval(tick, 5000);

  // keys that need registering before the app gets them (colours, media, numbers...); the arrows, OK and RETURN
  // arrive anyway. Everything the system uses stays unregistered.
  try {
    var supported = tizen.tvinputdevice.getSupportedKeys();
    for (var i = 0; i < supported.length; i++) {
      if (!SYSTEM.test(supported[i].name)) {
        try { tizen.tvinputdevice.registerKey(supported[i].name); } catch (e) {}
      }
    }
  } catch (e) { /* not on a TV (desktop test): nothing to register */ }

  // key code -> name, so the keys the system owns can be told apart and left alone
  var NAMES = {};
  try {
    var all = tizen.tvinputdevice.getSupportedKeys();
    for (var j = 0; j < all.length; j++) NAMES[all[j].code] = all[j].name;
  } catch (e) {}
  function systemKey(e) { return SYSTEM.test(NAMES[e.keyCode] || ''); }

  var holdTimer = null;
  function leave() {
    try { tizen.application.getCurrentApplication().exit(); } catch (e) {}
  }
  document.addEventListener('keydown', function (e) {
    if (e.keyCode === RETURN) {
      if (!holdTimer) holdTimer = setTimeout(leave, HOLD_MS);
    }
    if (systemKey(e)) return;                        // MENU, volume...: the TV handles them
    e.preventDefault(); e.stopPropagation();       // swallow: no action
  }, true);
  document.addEventListener('keyup', function (e) {
    if (e.keyCode === RETURN && holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    if (systemKey(e)) return;
    e.preventDefault(); e.stopPropagation();
  }, true);

  var ws, st = document.getElementById('st');
  function connect() {
    try { ws = new WebSocket(WS_URL); } catch (e) { return setTimeout(connect, 5000); }
    ws.onopen = function () { ws.send('hello'); ws.send('app:' + APP_ID); if (current) ws.send('scene:' + current); st.textContent = ''; };
    ws.onmessage = function (e) { try { command(JSON.parse(e.data)); } catch (x) { send('err:bad command ' + String(x).slice(0, 80)); } };
    ws.onclose = function () { setTimeout(connect, 5000); };
    ws.onerror = function () { try { ws.close(); } catch (e) {} };
  }
  connect();
  setInterval(function () { send('alive'); }, 30000);     // keeps the phone's socket from timing out between scenes

  function send(text) { try { if (ws && ws.readyState === 1) ws.send(text); } catch (e) {} }

  // Ambient scenes (Phase 6b): the phone sends {"scene": "fluid"|"field"|null, "q": "sim=128&...", "bright": 0..1}.
  // A scene is a page in scenes/ shown in a full-screen frame over the clock; keys stay with this page (the frame
  // never takes focus). Brightness is a CSS filter on the frame. Each scene reports fps every 5 s; it goes to the phone.
  var frame = document.getElementById('scene'), current = '';
  var musicReady = false, musicQueue = [];
  function command(c) {
    if (c.music) {       // Music mode: commands go to the music page, held until it says it is ready
      if (current.split('?')[0] !== 'music') return send('err:music command with no music scene');
      if (!musicReady) { musicQueue.push(c); return; }
      return frame.contentWindow.postMessage(c, '*');
    }
    if (c.bright !== undefined) frame.style.filter = 'brightness(' + Math.max(0.05, Math.min(1, +c.bright)) + ')';
    if (c.scene === undefined) return send('ok:bright ' + c.bright);
    if (!c.scene) { frame.src = 'about:blank'; frame.style.display = 'none'; current = ''; return send('scene:'); }
    if (!/^[a-z]+$/.test(c.scene)) return send('err:bad scene');
    if (current && current === c.scene + (c.q ? '?' + c.q : '')) return send('scene:' + current);   // already showing
    current = c.scene + (c.q ? '?' + c.q : ''); musicReady = false; musicQueue = [];
    // scenes/music/index.html hosts every visualizer; each ambient scene is one page in scenes/ambient/ (see scenes/manifest.json)
    frame.src = (c.scene === 'bench' ? 'bench/index' : c.scene === 'music' ? 'scenes/music/index' : 'scenes/ambient/' + c.scene) + '.html' + (c.q ? '?' + c.q : '');
    frame.style.display = 'block';
    document.body.focus();
    send('scene:' + current);
  }
  window.addEventListener('message', function (e) {
    var d = e.data || {};
    if (d.kind === 'scene-stat') send('stat:' + JSON.stringify(d));
    else if (d.kind === 'scene-error') send('err:' + d.msg);
    else if (d.kind === 'bench') send('bench:' + JSON.stringify(d));
    else if (d.kind === 'music') send('music:' + JSON.stringify(d));
    else if (d.kind === 'music-ready') { musicReady = true; while (musicQueue.length) frame.contentWindow.postMessage(musicQueue.shift(), '*'); send('music:' + JSON.stringify({ state: 'ready', sr: d.sr })); }
  });
})();
