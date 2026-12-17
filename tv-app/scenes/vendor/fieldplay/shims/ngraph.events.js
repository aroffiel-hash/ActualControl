// ActualControl shim for the npm package "ngraph.events" (MIT, Andrei Kashcha): on/off/fire on any object.
export default function eventify(subject) {
  var handlers = Object.create(null);
  subject.on = function (name, cb, ctx) { (handlers[name] = handlers[name] || []).push({ cb: cb, ctx: ctx }); return subject; };
  subject.off = function (name, cb) {
    if (!name) { handlers = Object.create(null); return subject; }
    if (!cb) { delete handlers[name]; return subject; }
    handlers[name] = (handlers[name] || []).filter(function (h) { return h.cb !== cb; }); return subject;
  };
  subject.fire = function (name) {
    var args = Array.prototype.slice.call(arguments, 1);
    (handlers[name] || []).slice().forEach(function (h) { h.cb.apply(h.ctx, args); }); return subject;
  };
  return subject;
}
