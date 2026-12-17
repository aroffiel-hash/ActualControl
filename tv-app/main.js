// Phase 6 probe: black screen, a clock, a WebSocket hello to the phone, and every remote key swallowed.
// Only a long press of RETURN (2 s) leaves the app. MENU, volume, mute, power and home stay with the system
// on purpose, so KEY_MENU still opens Settings from in here.
(function () {
  var APP_ID = 'TvRmtBase1.Base';
  var WS_URL = 'ws://192.168.1.81:8765/tvapp';
  var RETURN = 10009, HOLD_MS = 2000;
  var SYSTEM = /^(MENU|VOLUME_UP|VOLUME_DOWN|VOLUME_MUTE|POWER|HOME|SOURCE|TOOLS|INFO)$/;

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

  var holdTimer = null;
  function leave() {
    try { tizen.application.getCurrentApplication().exit(); } catch (e) {}
  }
  document.addEventListener('keydown', function (e) {
    if (e.keyCode === RETURN) {
      if (!holdTimer) holdTimer = setTimeout(leave, HOLD_MS);
    }
    e.preventDefault(); e.stopPropagation();       // swallow: no action
  }, true);
  document.addEventListener('keyup', function (e) {
    if (e.keyCode === RETURN && holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    e.preventDefault(); e.stopPropagation();
  }, true);

  var ws, st = document.getElementById('st');
  function connect() {
    try { ws = new WebSocket(WS_URL); } catch (e) { return setTimeout(connect, 5000); }
    ws.onopen = function () { ws.send('hello'); ws.send('app:' + APP_ID); st.textContent = ''; };
    ws.onclose = function () { setTimeout(connect, 5000); };
    ws.onerror = function () { try { ws.close(); } catch (e) {} };
  }
  connect();
})();
