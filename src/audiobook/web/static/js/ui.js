// Small shared pieces: icons, the play button, toasts.

import { html } from "../vendor/htm-preact.js";
import { errorText, t } from "./i18n.js";
import { play, playerStore, toggle } from "./player.js";
import { store, useStore } from "./store.js";

export const Icon = {
  play: html`<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13a1 1 0 0 0 1.5.9l10.4-6.5a1 1 0 0 0 0-1.7L9.5 4.6A1 1 0 0 0 8 5.5z"/></svg>`,
  pause: html`<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>`,
  download: html`<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 20h14"/></svg>`,
  upload: html`<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4"/><path d="M7 9l5-5 5 5"/><path d="M5 20h14"/></svg>`,
  up: html`<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg>`,
  down: html`<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>`,
};

// A round play/pause button for one audio file (or a stretch of it).
export function PlayButton({ id, url, start, end, label, cls = "", onPlay }) {
  const p = useStore(playerStore);
  const on = p.id === id && p.playing;
  const click = () => {
    if (onPlay) return onPlay();
    if (!toggle(id)) play(url, { id, start, end });
  };
  return html`<button class="play ${cls} ${on ? "on" : ""}" onClick=${click} disabled=${!url && !onPlay}
    aria-label=${on ? t("common.pause") : label || t("common.play")}
    title=${!url && !onPlay ? t("common.no_audio") : ""}>${on ? Icon.pause : Icon.play}</button>`;
}

export const Spinner = () => html`<span class="spinner" aria-hidden="true"></span>`;

// Toasts: one message at a time, an error (from the API) or a plain note.
export const toastStore = store({ text: null, kind: "err" });
let toastTimer = null;

export function showError(e) {
  console.error(e);
  toastStore.set({ text: errorText(e), kind: "err" });
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastStore.set({ text: null }), 8000);
}

export function showNote(text) {
  toastStore.set({ text, kind: "ok" });
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastStore.set({ text: null }), 4000);
}

export function Toast() {
  const s = useStore(toastStore);
  if (!s.text) return null;
  return html`<div class="toast notice ${s.kind}" role="status">
    <span>${s.text}</span>
    <button onClick=${() => toastStore.set({ text: null })} aria-label=${t("common.close")}>✕</button>
  </div>`;
}

// '+' notation -> an acute accent for display: "зам+ок" -> "замо́к"
export function accented(text) {
  return text.replace(/\+([аеёиоуыэюяАЕЁИОУЫЭЮЯ])/g, "$1\u0301");
}

// Is this text mostly Latin (English) or Cyrillic (Russian)? For picking voices.
export function guessLang(text) {
  const cyr = (text.match(/[А-Яа-яЁё]/g) || []).length;
  const lat = (text.match(/[A-Za-z]/g) || []).length;
  return lat > cyr ? "en" : "ru";
}
