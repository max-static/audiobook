// A tiny observable value + a hook, so screens re-render when shared state (language,
// player, jobs) changes. No framework state library needed.

import { useEffect, useState } from "../vendor/htm-preact.js";

export function store(initial) {
  let value = initial;
  const subs = new Set();
  return {
    get: () => value,
    set(patch) {
      value = { ...value, ...patch };
      subs.forEach((f) => f(value));
    },
    subscribe(f) {
      subs.add(f);
      return () => subs.delete(f);
    },
  };
}

export function useStore(s) {
  const [value, setValue] = useState(s.get());
  useEffect(() => s.subscribe(setValue), [s]);
  return value;
}
