// One project: while it builds, its progress; then listen and fix (voice-over) or downloads
// (audiobook: per-line fixing for chapters comes later). Settings, duplicate, delete.

import { html, useEffect, useState } from "../vendor/htm-preact.js";
import { api, jobsStore, kick } from "./api.js";
import { t } from "./i18n.js";
import { JobProgress, VoicePicker } from "./projects.js";
import { ScriptView } from "./script.js";
import { useStore } from "./store.js";
import { Icon, showError, showNote, Spinner } from "./ui.js";

function Settings({ project, onChanged }) {
  const [open, setOpen] = useState(false);
  const [voices, setVoices] = useState(null);
  const [title, setTitle] = useState(project.title);
  useEffect(() => { if (open && !voices) api.voices().then(setVoices).catch(showError); }, [open]);
  const save = async (body) => {
    try { await api.settings(project.name, body); onChanged(); } catch (e) { showError(e); }
  };
  const duplicate = async () => {
    try {
      const p = await api.duplicate(project.name, null);
      location.hash = `#/p/${encodeURIComponent(p.name)}`;
    } catch (e) { showError(e); }
  };
  const remove = async () => {
    if (!confirm(t("project.delete_confirm", { title: project.title }))) return;
    try {
      await api.remove(project.name);
      showNote(t("project.deleted"));
      location.hash = "#/";
    } catch (e) { showError(e); }
  };
  if (!open) {
    return html`<div class="row" style="justify-content:center;padding:8px 24px 32px">
      <button class="btn" onClick=${() => setOpen(true)}>${t("project.settings")}</button></div>`;
  }
  return html`<section class="card stack" style="max-width:860px;margin:0 auto 40px;gap:16px">
    <h2 class="card-title">${t("project.settings")}</h2>
    <div class="stack" style="gap:6px">
      <label for="ptitle" class="label">${t("new.name")}</label>
      <div class="row"><input id="ptitle" class="field" style="flex:1" value=${title}
        onInput=${(e) => setTitle(e.target.value)} />
        <button class="btn" disabled=${title === project.title || !title.trim()}
          onClick=${() => save({ title })}>${t("common.save")}</button></div>
    </div>
    <div class="stack" style="gap:6px">
      <span class="label">${t("new.voice")}</span>
      <span class="small muted">${t("project.voice_hint")}</span>
      <${VoicePicker} voices=${voices} value=${project.voice} onChange=${(voice) => save({ voice })} />
    </div>
    <div class="row" style="border-top:1px solid var(--divider);padding-top:16px">
      <button class="btn primary" onClick=${async () => {
        try { await api.build(project.name); kick(); onChanged(); } catch (e) { showError(e); }
      }}>${t("project.rebuild")}</button>
      <button class="btn" onClick=${duplicate}>${t("project.duplicate")}</button>
      <button class="btn danger" onClick=${remove}>${t("project.delete")}</button>
      <button class="btn" onClick=${() => setOpen(false)}>${t("common.close")}</button>
    </div>
  </section>`;
}

export function ProjectPage({ name }) {
  const [project, setProject] = useState(null);
  const [error, setError] = useState(null);
  const { jobs } = useStore(jobsStore);
  const load = () => api.project(name).then(setProject).catch(setError);
  const build = jobs.find((j) => j.project === name && j.kind === "build");
  useEffect(() => { load(); }, [name, build ? build.id : null]);

  if (error) return html`<main class="page"><div class="card col-main">
    <p>${t(`err.${error.code}`, error.params || {}, error.message)}</p><a href="#/">${t("nav.projects")}</a></div></main>`;
  if (!project) return html`<div class="empty"><${Spinner} /></div>`;

  const retry = async () => {
    try { await api.build(name); kick(); } catch (e) { showError(e); }
  };
  if (build) {
    return html`<main class="page"><section class="card col-main" style="gap:18px">
      <h1 class="big">${project.title}</h1>
      <${JobProgress} job=${build} title=${t(build.status === "queued" ? "project.waiting" : "project.making")} />
      <p class="muted" style="margin:0">${t("new.can_close")}</p>
    </section></main>`;
  }
  const failed = project.job && project.job.kind === "build" && project.job.status === "failed";
  const failure = failed && html`<div class="notice err stack" style="max-width:860px;margin:16px auto 0">
    <span>${t("project.failed")}: ${t(`err.${project.job.error.code}`, project.job.error.params, project.job.error.message)}</span>
    <div><button class="btn" onClick=${retry}>${t("project.retry")}</button></div></div>`;

  if (project.kind === "voiceover" && project.prepared && !failed) {
    return html`<${ScriptView} project=${project} onChanged=${load} />
      <${Settings} project=${project} onChanged=${load} />`;
  }
  return html`<main class="page" style="display:block">
    <section class="card col-main" style="max-width:860px;margin:0 auto;gap:18px">
      <h1 class="big">${project.title}</h1>
      <span class="muted">${t(`kind.${project.kind}`)} · ${project.voice}</span>
      ${project.outputs.length > 0 ? html`<div class="row">${project.outputs.map((o) => html`
          <a class="btn dark" href=${`${o}?download=1`}>${Icon.download}${t(o.endsWith(".m4b") ? "project.download_m4b" : "main.download")}</a>`)}
          <button class="btn" onClick=${() => api.reveal(name).catch(showError)}>${t("main.finder")}</button></div>
          ${project.kind === "audiobook" && html`<p class="small muted" style="margin:0">${t("project.book_fix_later")}</p>`}`
        : !failed && html`<div><button class="btn primary big" onClick=${retry}>${t("new.go")}</button></div>`}
    </section>
    ${failure}
    <${Settings} project=${project} onChanged=${load} />
  </main>`;
}
