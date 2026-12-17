// ActualControl shim for the npm package "query-state": fieldplay keeps its settings in the URL; on the TV they live
// in memory and come from the remote instead. Same surface as the parts fieldplay uses: get(), get(key), set(), on().
export default function queryState(initial) {
  var state = Object.assign({}, initial || {});
  return {
    get(key) { return key === undefined ? state : state[key]; },
    set(key, value) { if (typeof key === 'object') Object.assign(state, key); else state[key] = value; },
    unset(key) { delete state[key]; },
    on() {}, off() {}, onChange() {}, offChange() {}, dispose() {}, setPersistentState() {}
  };
}
