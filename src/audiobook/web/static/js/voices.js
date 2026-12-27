// Voices (the library: everyone reads the same sample text, compare by ear) and the voice
// designer: one free-text description -> candidates
// to cast by ear, old descriptions kept; designer.py does the work.

import { html, useEffect, useState } from "../vendor/htm-preact.js";
import { api, kick, waitJob } from "./api.js";
import { CloneSection } from "./clone.js";
import { t } from "./i18n.js";
import { PlayButton, showError, showNote, Spinner } from "./ui.js";

function VoiceRow({ v, onChanged }) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(v.title);
  const [description, setDescription] = useState(v.description);
  const [sampling, setSampling] = useState(false);
  const act = async (f) => {
    try { await f(); onChanged(); } catch (e) { showError(e); }
  };
  const save = () => act(async () => {
    await api.editVoice(v.name, { title, description });
    setEditing(false);
  });
  const remove = () => {
    if (!confirm(t("voices.delete_confirm", { title: v.title }))) return;
    act(async () => { await api.deleteVoice(v.name); showNote(t("voices.deleted", { title: v.title })); });
  };
  const makeDefault = () => act(() => api.setSettings({ default_voice: v.default ? null : v.name }));
  const sample = async () => {
    setSampling(true);
    try {
      const job = await waitJob(await api.makeSample(v.name));
      if (job.status === "failed") showError(job.error);
      onChanged();
    } catch (e) { showError(e); }
    setSampling(false);
  };
  return html`<div class="take" style="flex-wrap:wrap;padding:10px 12px">
    <${PlayButton} id=${`voice:${v.name}`} url=${v.sample} label=${t("voices.listen", { name: v.title })} />
    <div style="flex:1 1 280px;min-width:0;display:flex;flex-direction:column;line-height:1.35">
      <span><span style="font-weight:600">${v.title}</span>
        ${v.default && html` <span class="badge run" style="margin-left:6px">${t("voices.default")}</span>`}</span>
      <span class="small muted">${t(`voicekind.${v.kind.replace(/ /g, "_")}`, {}, v.kind)}${v.description ? ` · ${v.description}` : ""}</span>
    </div>
    ${!v.sample && (sampling ? html`<span class="row small muted"><${Spinner} /> ${t("voices.sampling")}</span>`
      : html`<button class="btn" onClick=${sample}>${t("voices.make_sample")}</button>`)}
    <button class="btn" onClick=${() => setEditing(!editing)} aria-expanded=${editing}
      aria-label=${t("voices.edit_label", { name: v.title })}>${t("voices.edit")}</button>
    ${editing && html`<div class="stack" style="flex:1 1 100%;gap:10px;padding-top:10px;border-top:1px solid var(--divider);margin-top:6px">
      <label class="stack" style="gap:4px"><span class="label small">${t("voices.title_label")}</span>
        <input class="field" value=${title} onInput=${(e) => setTitle(e.target.value)} /></label>
      <label class="stack" style="gap:4px"><span class="label small">${t("voices.description_label")}</span>
        <textarea class="field" rows="2" value=${description} onInput=${(e) => setDescription(e.target.value)}></textarea></label>
      <div class="row">
        <button class="btn primary" disabled=${!title.trim()} onClick=${save}>${t("common.save")}</button>
        <button class="btn" onClick=${makeDefault}>${v.default ? t("voices.undefault") : t("voices.make_default")}</button>
        <button class="btn danger" onClick=${remove}>${t("voices.delete")}</button>
        <button class="btn" onClick=${() => setEditing(false)}>${t("common.close")}</button>
      </div>
    </div>`}
  </div>`;
}

export function VoicesPage() {
  const [voices, setVoices] = useState(null);
  const load = () => api.voices().then(setVoices).catch(showError);
  useEffect(() => { load(); }, []);
  if (!voices) return html`<div class="empty"><${Spinner} /></div>`;
  const byLang = ["ru", "en"].map((l) => [l, voices.filter((v) => v.lang === l)]).filter(([, vs]) => vs.length);
  return html`<main class="page" style="display:block">
    <section class="card stack" style="max-width:960px;margin:0 auto;gap:18px">
      <div class="row spread">
        <div class="stack" style="gap:2px">
          <h1 class="big">${t("voices.title")}</h1>
          <span class="muted">${t("voices.intro")}</span>
        </div>
        <a class="btn" href="#/designer">${t("voices.design_new")}</a>
      </div>
      ${byLang.map(([l, vs]) => html`<div class="stack">
        <h3 class="caps">${t(`lang.${l}`)}</h3>
        ${vs.map((v) => html`<${VoiceRow} key=${v.name} v=${v} onChanged=${load} />`)}
      </div>`)}
    </section>
  </main>`;
}

const STAR = (on) => html`<svg width="20" height="20" viewBox="0 0 24 24" fill=${on ? "#F2B441" : "none"}
  stroke=${on ? "#B45309" : "#8C93A0"} stroke-width="1.8" stroke-linejoin="round" aria-hidden="true">
  <path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/></svg>`;

// What a candidate is waiting for, from the session's job: designs come first for the whole
// batch (one model load), then the clones read the ordinary text (a second load).
function pendingText(session, c) {
  const job = session.job;
  const batch = job ? job.params.seeds : [];
  const k = batch.indexOf(c.seed);
  if (!job || k < 0) return c.ref ? t("designer.no_sample") : t("designer.not_made");
  if (!c.ref) return job.status === "running" && job.stage === "design" && k === job.done
    ? t("designer.making") : t("designer.waiting");
  return job.status === "running" && job.stage === "sample" && k === job.done
    ? t("designer.making_sample") : t("designer.ref_ready");
}

function CandidateCard({ session, c, n, onChange }) {
  const [naming, setNaming] = useState(false);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const star = async () => {
    try { onChange(await api.designStar(session.id, c.seed, !c.starred)); } catch (e) { showError(e); }
  };
  const keep = async () => {
    setBusy(true);
    try {
      const v = await api.designKeep(session.id, c.seed, title);
      showNote(t("designer.kept", { title: v.title }));
      setNaming(false);
      onChange(await api.designSession(session.id));
    } catch (e) { showError(e); }
    setBusy(false);
  };
  const ready = c.ref && c.sample;
  return html`<div class="card stack" style="padding:14px;gap:10px;border:${c.kept_as ? "2px solid var(--ok-fg)" : c.starred ? "2px solid #E3B25A" : "1px solid var(--border)"}">
    <div class="row spread">
      <span class="label">${t("designer.variant", { n })}</span>
      ${c.ref && html`<button class="btn" style="border:0;padding:0 6px" onClick=${star} aria-pressed=${c.starred}
        aria-label=${t("designer.star", { n })}>${STAR(c.starred)}</button>`}
    </div>
    ${c.ref && html`<div class="row" style="gap:8px">
      <span class="row" style="gap:6px"><${PlayButton} cls="small" id=${`ref:${session.id}:${c.seed}`} url=${c.ref}
        label=${t("designer.play_ref", { n })} /><span class="small">${t("designer.ref")}</span></span>
      <span class="row" style="gap:6px"><${PlayButton} cls="small" id=${`sample:${session.id}:${c.seed}`} url=${c.sample}
        label=${t("designer.play_sample", { n })} /><span class="small">${t("designer.sample")}</span></span>
    </div>`}
    ${!ready && html`<span class="row small muted">${session.job ? html`<${Spinner} />` : null} ${pendingText(session, c)}</span>`}
    ${c.kept_as ? html`<span class="small" style="color:var(--ok-fg);font-weight:600">${t("designer.in_library")}</span>`
      : ready && !naming ? html`<button class="btn" onClick=${() => setNaming(true)}>${t("designer.keep")} →</button>`
      : ready && html`<div class="stack" style="gap:6px">
          <label class="label small" for=${`vn-${c.seed}`}>${t("designer.name")}</label>
          <div class="row" style="flex-wrap:nowrap">
            <input id=${`vn-${c.seed}`} class="field" style="min-height:40px" value=${title}
              onInput=${(e) => setTitle(e.target.value)} placeholder=${t("designer.name_hint")}
              onKeyDown=${(e) => { if (e.key === "Enter" && title.trim()) keep(); }} />
            <button class="btn primary" disabled=${!title.trim() || busy} onClick=${keep}>${t("common.save")}</button>
          </div>
        </div>`}
  </div>`;
}

export function DesignerPage({ sessionId }) {
  useEffect(() => { if (sessionId) lastSession = sessionId; }, [sessionId]);
  const [sessions, setSessions] = useState(null);
  const [session, setSession] = useState(null);
  const [prompt, setPrompt] = useState("");
  const [lang, setLang] = useState("ru");
  const [busy, setBusy] = useState(false);

  const loadAll = () => api.designSessions().then(setSessions).catch(showError);
  useEffect(() => { loadAll(); }, []);
  useEffect(() => {
    if (!sessionId) { setSession(null); return; }
    api.designSession(sessionId).then((s) => { setSession(s); setPrompt(s.instruct); setLang(s.lang); })
      .catch(showError);
  }, [sessionId]);
  // while a batch is being made, follow it: candidates fill in as their files appear
  useEffect(() => {
    if (!session || !session.job) return;
    const timer = setTimeout(async () => {
      try {
        const s = await api.designSession(session.id);
        setSession(s);
        if (!s.job) loadAll();
      } catch (e) { showError(e); }
    }, 1500);
    return () => clearTimeout(timer);
  }, [session]);

  const start = async () => {
    setBusy(true);
    try {
      const s = await api.designStart(prompt, lang);
      kick();
      setSession(s);
      loadAll();
      location.hash = `#/designer/${s.id}`;
    } catch (e) { showError(e); }
    setBusy(false);
  };
  const more = async () => {
    try {
      await api.designMore(session.id);
      kick();
      setSession(await api.designSession(session.id));
    } catch (e) { showError(e); }
  };
  // the description shown is the open session's: "Предложить" would only reopen it
  const same = !!session && session.lang === lang
    && session.instruct === prompt.split(/\s+/).filter(Boolean).join(" ");
  const others = (sessions || []).filter((s) => !session || s.id !== session.id);

  return html`<div class="stack" style="gap:24px">
      <section class="card stack" style="gap:16px" aria-label=${t("designer.describe")}>
        <span class="muted">${t("designer.intro")}</span>
        <label for="prompt" class="label">${t("designer.describe")}</label>
        <textarea id="prompt" class="field" rows="3" value=${prompt} onInput=${(e) => setPrompt(e.target.value)}
          placeholder=${t("designer.placeholder")}></textarea>
        <div class="row spread" style="align-items:flex-start">
          <span class="small muted" style="flex:1 1 420px">${t("designer.hint")}</span>
          <div class="row">
            <div class="seg" role="group" aria-label=${t("designer.speaks")}>
              ${["ru", "en"].map((l) => html`<button aria-pressed=${lang === l} onClick=${() => setLang(l)}>${t(`designer.lang_${l}`)}</button>`)}
            </div>
            <button class="btn primary" disabled=${!prompt.trim() || busy || same}
              onClick=${start}>${t("designer.go")}</button>
          </div>
        </div>
      </section>

      ${session && html`<section class="stack" style="gap:14px" aria-label=${t("designer.variants")}>
        <div class="row spread">
          <div class="stack" style="gap:2px">
            <h2 class="card-title">${t("designer.variants_n", { ready: session.ready, n: session.candidates.length })}</h2>
            <span class="small muted">${t("designer.ref_vs_sample")}</span>
          </div>
          <div class="row">
            ${session.job && session.job.eta_s && html`<span class="small muted">${t("job.eta", { n: Math.max(1, Math.round(session.job.eta_s / 60)) })}</span>`}
            <button class="btn" disabled=${!!session.job} onClick=${more}>${t("designer.more")}</button>
          </div>
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(min(260px,100%),1fr));gap:12px">
          ${session.candidates.map((c, i) => html`<${CandidateCard} key=${c.seed} session=${session} c=${c} n=${i + 1}
            onChange=${(s) => { setSession(s); loadAll(); }} />`)}
        </div>
      </section>`}

      ${others.length > 0 && html`<section class="card stack" style="gap:8px" aria-label=${t("designer.past")}>
        <h3 class="caps">${t("designer.past")}</h3>
        ${others.map((s) => html`<div class="row spread" style="flex-wrap:nowrap;padding:6px 0;border-top:1px solid var(--divider)">
          <span style="min-width:0">${s.instruct} <span class="small muted">· ${t("designer.past_meta", {
            n: s.candidates.length, starred: s.candidates.filter((c) => c.starred).length })}</span></span>
          <a class="btn" href="#/designer/${s.id}">${t("designer.open")}</a>
        </div>`)}
      </section>`}
    </div>`;
}

// The session last open here: switching to "from a recording" and back returns to it.
let lastSession = null;

// "Новый голос": one place to make a voice, the source is a switch at the top.
//   #/designer[/<session>]   from a description (DesignerPage)
//   #/designer/recording     from a recording (clone.js)
export function NewVoicePage({ arg }) {
  const fromRecording = arg === "recording";
  const go = (hash) => { location.hash = hash; };
  return html`<main class="page" style="display:block">
    <div class="stack" style="max-width:1100px;margin:0 auto;gap:18px">
      <div class="row spread">
        <h1 class="big">${t("designer.title")}</h1>
        <div class="seg strong" role="group" aria-label=${t("newvoice.source")}>
          <button aria-pressed=${!fromRecording}
            onClick=${() => go(lastSession ? `#/designer/${lastSession}` : "#/designer")}>${t("newvoice.describe")}</button>
          <button aria-pressed=${fromRecording} onClick=${() => go("#/designer/recording")}>${t("newvoice.recording")}</button>
        </div>
      </div>
      ${fromRecording ? html`<${CloneSection} onCreated=${() => go("#/voices")} />`
        : html`<${DesignerPage} sessionId=${arg} />`}
    </div>
  </main>`;
}
