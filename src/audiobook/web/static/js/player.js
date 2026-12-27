// One audio element for the whole app: starting anything stops what was playing.
//   play(url, {id, start, end})   a file, or a stretch of it (a line inside the track)
//   playList([urls], {id})        one after another (a line made of several chunks)
// playerStore: {id, playing, time, url} — `id` says what is playing ("track", "take:3:0:1").

import { store } from "./store.js";

const audio = new Audio();
audio.preload = "auto";
export const playerStore = store({ id: null, playing: false, time: 0, url: null });

let stopAt = null;
let queue = [];

audio.addEventListener("timeupdate", () => {
  if (stopAt != null && audio.currentTime >= stopAt) {
    audio.pause();
    stopAt = null;
    playerStore.set({ playing: false });
    return;
  }
  playerStore.set({ time: audio.currentTime });
});
audio.addEventListener("ended", () => {
  if (queue.length) return start(queue.shift());
  playerStore.set({ playing: false });
});
audio.addEventListener("pause", () => playerStore.set({ playing: false }));
audio.addEventListener("play", () => playerStore.set({ playing: true }));

function start(url, startS = 0) {
  if (audio.src !== new URL(url, location.href).href) audio.src = url;
  const go = () => {
    audio.currentTime = startS;
    audio.play().catch(() => playerStore.set({ playing: false }));
  };
  if (audio.readyState >= 1) go();
  else audio.addEventListener("loadedmetadata", go, { once: true });
}

export function play(url, { id = url, start: s = 0, end = null } = {}) {
  queue = [];
  stopAt = end;
  playerStore.set({ id, url, playing: true });
  start(url, s);
}

export function playList(urls, { id } = {}) {
  if (!urls.length) return;
  stopAt = null;
  queue = urls.slice(1);
  playerStore.set({ id, url: urls[0], playing: true });
  start(urls[0]);
}

export function toggle(id) {
  const s = playerStore.get();
  if (s.id !== id) return false;
  if (s.playing) audio.pause();
  else audio.play();
  return true;
}

export function seek(seconds) {
  audio.currentTime = seconds;
}

export function stop() {
  queue = [];
  audio.pause();
}
