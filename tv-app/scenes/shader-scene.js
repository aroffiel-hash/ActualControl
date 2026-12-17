// Shared by the ambient candidates: one WebGL canvas at a fraction of the screen (?scale=, default per scene),
// stretched to full screen with smooth CSS upscaling, a full-screen triangle, and the frame meter from common.js.
// Options: ?scale=0.5 (render resolution), ?fps=30 (frame cap; 0 = every frame), ?clock=1 (small corner clock).
// runShader(fragSource, {scale, fps, uniforms: function(gl, prog, tSeconds) {}, setup(gl), draw(gl, t, quad)}).
window.runShader = function (frag, o) {
  o = o || {};
  var q = sceneParams(), scale = +(q.scale || o.scale || 0.5), cap = +(q.fps !== undefined ? q.fps : (o.fps || 0));
  var cv = document.createElement('canvas'); document.body.appendChild(cv);
  cv.style.cssText = 'position:absolute;left:0;top:0;width:100%;height:100%;image-rendering:auto';
  var W = Math.round(innerWidth * scale), H = Math.round(innerHeight * scale); cv.width = W; cv.height = H;
  var gl = cv.getContext('webgl', { antialias: false, alpha: false, depth: false, preserveDrawingBuffer: false });
  if (!gl) return sceneError('no WebGL');
  function sh(t, s) { var x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x);
    if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; }
  var vs = 'attribute vec2 a; varying vec2 v; void main(){ v = a*0.5+0.5; gl_Position = vec4(a,0.,1.); }';
  window.makeProgram = function (vsrc, fsrc) { var p = gl.createProgram(); gl.attachShader(p, sh(gl.VERTEX_SHADER, vsrc)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fsrc));
    gl.bindAttribLocation(p, 0, 'a'); gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p)); return p; };
  var buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  function quad() { gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0); gl.drawArrays(gl.TRIANGLES, 0, 3); }
  var prog = frag ? makeProgram(vs, frag) : null;
  var ctx = { gl: gl, W: W, H: H, quad: quad, vs: vs, prog: prog };
  if (o.setup) o.setup(ctx);
  window.SCENE_OPTS = { scale: scale, w: W, h: H, fps: cap };
  if (q.clock) { var c = document.createElement('div'); c.style.cssText = 'position:absolute;right:3vw;bottom:3vh;color:#fff;opacity:.35;font:300 4vh sans-serif';
    document.body.appendChild(c); (function tick() { var d = new Date(); c.textContent = d.getHours() + ':' + ('0' + d.getMinutes()).slice(-2); setTimeout(tick, 5000); })(); }
  var t0 = performance.now(), last = 0, seed = (Date.now() % 100000) / 10;   // a different start each launch
  function frame(now) {
    requestAnimationFrame(frame);
    if (cap && now - last < 1000 / cap - 2) return;
    last = now;
    var t = (now - t0) / 1000 + seed;
    try {
      if (o.draw) o.draw(ctx, t);
      else { gl.viewport(0, 0, W, H); gl.useProgram(prog);
        gl.uniform1f(gl.getUniformLocation(prog, 't'), t); gl.uniform2f(gl.getUniformLocation(prog, 'res'), W, H); quad(); }
    } catch (e) { sceneError(e.message || e); }
  }
  requestAnimationFrame(frame);
};
