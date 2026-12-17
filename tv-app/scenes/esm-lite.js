// A tiny module loader for the vendored fieldplay renderer. The TV's web engine does not run <script type="module">
// from the app package, and the project has no build step, so at load time each file is fetched (same package),
// its import/export lines are rewritten into a plain registry, and it runs as an ordinary function. It handles only
// the forms the vendored files use: default and named imports; export default (function, class, expression) and
// export function. Usage: var m = sceneRequire('vendor/fieldplay/lib/gl-utils.js'); m.default(...)
(function () {
  var cache = {};
  function resolve(from, spec) {
    var parts = (spec.charAt(0) === '.' ? from.split('/').slice(0, -1).concat(spec.split('/')) : spec.split('/')), out = [];
    parts.forEach(function (p) { if (p === '..') out.pop(); else if (p !== '.' && p !== '') out.push(p); });
    return out.join('/');
  }
  function fetchText(path) {
    var x = new XMLHttpRequest(); x.open('GET', path, false); x.send();
    if (x.status !== 0 && x.status !== 200) throw new Error('cannot load ' + path + ' (' + x.status + ')');
    return x.responseText;
  }
  function transform(src) {
    var tail = [], n = 0;
    src = src.replace(/^[ \t]*import\s+([A-Za-z_$][\w$]*)\s+from\s+(['"])([^'"]+)\2[ \t]*;?/gm, function (_, name, q, p) {
      return 'var ' + name + ' = __req(' + JSON.stringify(p) + ').default;';
    });
    src = src.replace(/^[ \t]*import\s*\{([^}]*)\}\s*from\s*(['"])([^'"]+)\2[ \t]*;?/gm, function (_, names, q, p) {
      var m = '__m' + (n++), out = 'var ' + m + ' = __req(' + JSON.stringify(p) + ');';
      names.split(',').forEach(function (s) {
        s = s.trim(); if (!s) return;
        var ab = s.split(/\s+as\s+/); out += ' var ' + (ab[1] || ab[0]).trim() + ' = ' + m + '.' + ab[0].trim() + ';';
      });
      return out;
    });
    src = src.replace(/^([ \t]*)export\s+default\s+function\s+([A-Za-z_$][\w$]*)/gm, function (_, sp, name) { tail.push('__exports.default = ' + name + ';'); return sp + 'function ' + name; });
    src = src.replace(/^([ \t]*)export\s+default\s+class\s+([A-Za-z_$][\w$]*)/gm, function (_, sp, name) { tail.push('__exports.default = ' + name + ';'); return sp + 'class ' + name; });
    src = src.replace(/^([ \t]*)export\s+default\s+/gm, '$1__exports.default = ');
    src = src.replace(/^([ \t]*)export\s+function\s+([A-Za-z_$][\w$]*)/gm, function (_, sp, name) { tail.push('__exports.' + name + ' = ' + name + ';'); return sp + 'function ' + name; });
    return src + '\n' + tail.join('\n');
  }
  window.sceneRequire = function load(path) {
    if (cache[path]) return cache[path];
    var exports = cache[path] = {};
    var code = transform(fetchText(path)) + '\n//# sourceURL=' + path;
    var fn;
    try { fn = new Function('__req', '__exports', code); } catch (e) { throw new Error(path + ': ' + e.message); }
    fn(function (spec) { return load(resolve(path, spec)); }, exports);
    return exports;
  };
})();
