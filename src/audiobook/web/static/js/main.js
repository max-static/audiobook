// App shell: header (sections, RU / EN), hash routing, toasts.
//   #/              projects + new project + what's being made
//   #/p/<name>      a project: listen and fix (voice-over) or downloads (audiobook)
//   #/voices        the voice library
//   #/designer[/<session>]  new voice: describe, cast by ear, keep one
//   #/designer/recording    new voice from a recording

import { html, render, useEffect, useState } from "../vendor/htm-preact.js";
import { serverStore, watchJobs } from "./api.js";
import { langStore, loadLanguages, setLang, t } from "./i18n.js";
import { ProjectPage } from "./project.js";
import { ProjectsPage } from "./projects.js";
import { useStore } from "./store.js";
import { Toast } from "./ui.js";
import { NewVoicePage, VoicesPage } from "./voices.js";

function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  return { page: parts[0] || "projects", arg: parts[1] };
}

function Header({ page }) {
  const { lang } = useStore(langStore);
  const link = (id, href) => html`<a href=${href} class=${page === id ? "on" : ""}>${t(`nav.${id}`)}</a>`;
  return html`<header class="topnav"><div class="topnav-in">
    <a class="brand" href="#/">${t("app.name")}</a>
    <nav class="nav" aria-label=${t("nav.label")}>
      ${link("projects", "#/")}${link("voices", "#/voices")}${link("designer", "#/designer")}
    </nav>
    <div class="lang" role="group" aria-label=${t("nav.language")}>
      ${["ru", "en"].map((l) => html`<button aria-pressed=${lang === l}
        onClick=${() => setLang(l)}>${l.toUpperCase()}</button>`)}
    </div>
  </div></header>`;
}

function ServerBanner() {
  const s = useStore(serverStore);
  if (s.down) return html`<div class="banner warn" role="status">${t("app.down")}</div>`;
  if (s.loaded && s.now && s.loaded !== s.now) {
    return html`<div class="banner" role="status">${t("app.updated")}
      <button class="btn primary" onClick=${() => location.reload()}>${t("app.reload")}</button></div>`;
  }
  return null;
}

function App() {
  const [r, setR] = useState(route());
  useStore(langStore); // re-render everything on a language switch
  useEffect(() => {
    const on = () => setR(route());
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  useEffect(() => { document.title = t("app.name"); });
  const page = r.page === "p" ? html`<${ProjectPage} name=${r.arg} key=${r.arg} />`
    : r.page === "voices" ? html`<${VoicesPage} />`
    : r.page === "designer" ? html`<${NewVoicePage} arg=${r.arg} />`
    : html`<${ProjectsPage} />`;
  return html`<${Header} page=${r.page === "p" ? "projects" : r.page} /><${ServerBanner} />${page}<${Toast} />`;
}

await loadLanguages();
setLang(langStore.get().lang);
watchJobs();
render(html`<${App} />`, document.getElementById("app"));
