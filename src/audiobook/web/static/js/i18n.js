// UI strings: i18n/{ru,en}.json, keyed by id. The API sends codes, never UI text
// (docs/ARCHITECTURE.md "Web API"); everything the user reads comes from here.
//   t("main.new_take")                     plain
//   t("main.lines", {n: 22})               {n} substituted; a value {one, few, many, other}
//                                          picks the plural form for n (Russian has three)
//   t("err." + code, params, fallback)     unknown key -> fallback (or the key itself)

import { store } from "./store.js";

const dicts = {};
const LANGS = ["ru", "en"];

export async function loadLanguages() {
  await Promise.all(LANGS.map(async (l) => {
    dicts[l] = await (await fetch(`/i18n/${l}.json`)).json();
  }));
}

export function initialLang() {
  const saved = localStorage.getItem("lang");
  return LANGS.includes(saved) ? saved : "ru";
}

export const langStore = store({ lang: initialLang() });

export function setLang(lang) {
  localStorage.setItem("lang", lang);
  document.documentElement.lang = lang;
  langStore.set({ lang });
}

function lookup(key) {
  const d = dicts[langStore.get().lang] || {};
  return key.split(".").reduce((o, k) => (o == null ? undefined : o[k]), d);
}

export function t(key, params = {}, fallback) {
  let v = lookup(key);
  if (v && typeof v === "object" && "other" in v) {
    const rule = new Intl.PluralRules(langStore.get().lang).select(Number(params.n ?? 0));
    v = v[rule] ?? v.other;
  }
  if (typeof v !== "string") return fallback ?? key;
  return v.replace(/\{(\w+)\}/g, (_, k) => (params[k] ?? `{${k}}`));
}

export function has(key) {
  return typeof lookup(key) === "string" || typeof lookup(key) === "object";
}

// numbers the way the language writes them: 0,4 in Russian, 0.4 in English
export function num(x, digits = 1) {
  return new Intl.NumberFormat(langStore.get().lang, { maximumFractionDigits: digits }).format(x);
}

export function date(ts) {
  return new Intl.DateTimeFormat(langStore.get().lang, { day: "numeric", month: "short" })
    .format(new Date(ts * 1000));
}

export function clock(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function errorText(e) {
  if (e && e.code) return t(`err.${e.code}`, e.params || {}, e.message || e.code);
  return t("err.network", {}, String(e));
}
