// Projects page: new project, what's being made now (and
// the queue), the project list.

import { html, useEffect, useRef, useState } from "../vendor/htm-preact.js";
import { api, jobsStore, kick } from "./api.js";
import { date, t } from "./i18n.js";
import { useStore } from "./store.js";
import { guessLang, Icon, PlayButton, showError, Spinner } from "./ui.js";

const STAGES = ["prep", "render", "check", "assemble"];
const WEIGHT = { prep: 0.1, render: 0.6, check: 0.25, assemble: 0.05 };

// One sentence per line, for a voice-over where each line is read (and re-read) on its own.
// Breaks after . ! ? … (and closing quotes/brackets) only when the next word starts with a
// capital, a digit, an opening quote or a dash, so «т. е.», «и т. д. и» stay put; a single
// capital before the dot is an initial (А. С. Пушкин), not a sentence end. Existing line
// breaks, blank lines and «#» comment lines are left as they are.
const SENTENCE_END = /(\p{L}*)([.!?…]+["»”')\]]*)[ \t]+(?=["«„“(—–-]?\s*[\p{Lu}\d])/gu;

export function splitSentences(text) {
  return text.split("\n").map((line) => {
    if (line.trim().startsWith("#")) return line;
    return line.replace(SENTENCE_END, (all, word, end) =>
      /^\p{Lu}$/u.test(word) && end.startsWith(".") ? all : `${word}${end}\n`);
  }).join("\n");
}

// Where a build job is: the stage it reports, with "assemble" once the last check is done.
export function stageOf(job) {
  if (job.status === "queued") return null;
  if (job.stage === "check" && job.total && job.done >= job.total) return "assemble";
  if (job.stage === "render" && job.total && job.done >= job.total && job.kind !== "build") {
    return "assemble";
  }
  return job.stage || "prep";
}

export function percent(job) {
  const stage = stageOf(job);
  if (!stage) return 0;
  const i = STAGES.indexOf(stage);
  const before = STAGES.slice(0, i).reduce((a, s) => a + WEIGHT[s], 0);
  const frac = job.total ? job.done / job.total : 0;
  return Math.round(100 * (before + WEIGHT[stage] * (stage === "assemble" ? 0.5 : frac)));
}

export function JobProgress({ job, title }) {
  const stage = stageOf(job);
  const at = STAGES.indexOf(stage);
  const eta = job.eta_s ? Math.max(1, Math.round(job.eta_s / 60)) : null;
  const cancel = async () => {
    try { await api.cancel(job.id); kick(); } catch (e) { showError(e); }
  };
  return html`<div class="stack" style="gap:14px">
    <div class="row spread">
      <span class="label">${title}</span>
      ${job.status === "queued" ? html`<span class="small muted">${t("job.queued")}</span>`
        : eta && html`<span class="small muted">${t("job.eta", { n: eta })}</span>`}
    </div>
    <div class="bar" role="progressbar" aria-label=${t("job.progress")} aria-valuemin="0"
      aria-valuemax="100" aria-valuenow=${percent(job)}><div style="width:${percent(job)}%"></div></div>
    ${job.kind === "build" && html`<ol class="stages">${STAGES.map((s, i) => {
      const done = stage && i < at;
      const now = i === at;
      const detail = now && job.total && s !== "assemble" && s !== "prep"
        ? t("job.chunks", { done: job.done, n: job.total }) : done ? t("job.stage_done") : "";
      return html`<li>
        <span class="dot ${done ? "done" : now ? "now" : ""}" aria-hidden="true">${done ? "✓" : i + 1}</span>
        <span style="flex:1;font-weight:${now ? 600 : 400}" class=${!done && !now ? "muted" : ""}>${t(`stage.${s}`)}</span>
        <span class="small muted num">${detail}</span>
      </li>`;
    })}</ol>`}
    ${job.resumed && html`<span class="small muted">${t("job.resumed")}</span>`}
    <div><button class="btn" onClick=${cancel} disabled=${job.cancel_requested}>
      ${job.status === "queued" ? t("job.remove") : t("job.cancel")}</button></div>
  </div>`;
}

function NowPanel({ projects }) {
  const { jobs } = useStore(jobsStore);
  const titleOf = (j) => (j.project ? projects.find((p) => p.name === j.project)?.title || j.project
    : t(`jobkind.${j.kind}`));
  const running = jobs.find((j) => j.status === "running");
  const queued = jobs.filter((j) => j.status === "queued");
  if (!running && !queued.length) return null;
  return html`<section class="card stack" style="gap:16px" aria-label=${t("now.title")}>
    <h2 class="card-title">${t("now.title")}</h2>
    ${running && html`<a href=${running.project ? `#/p/${encodeURIComponent(running.project)}`
      : running.kind === "design" ? `#/designer/${running.params.session}` : "#/voices"} style="color:inherit;text-decoration:none">
      <${JobProgress} job=${running} title=${running.project ? `${titleOf(running)} · ${t(`jobkind.${running.kind}`)}` : titleOf(running)} /></a>`}
    ${queued.length > 0 && html`<div class="stack" style="border-top:1px solid var(--divider);padding-top:12px;gap:4px">
      <h3 class="caps">${t("now.queue")}</h3>
      ${queued.map((j) => html`<span>${titleOf(j)}${j.project ? html` <span class="muted">· ${t(`jobkind.${j.kind}`)}</span>` : ""}</span>`)}
    </div>`}
  </section>`;
}

export function status(p) {
  const j = p.job;
  if (j && j.status === "running") return ["run", t("status.running")];
  if (j && j.status === "queued") return ["run", t("status.queued")];
  if (j && j.status === "failed" && j.kind === "build") return ["err", t("status.failed")];
  if (p.outputs.length) return ["ok", t("status.done")];
  return ["", t("status.new")];
}

function ProjectList({ projects }) {
  if (projects === null) return null;
  return html`<section class="card projects" style="padding:24px 8px 12px" aria-label=${t("list.title")}>
    <h2 class="card-title" style="margin:0 16px 8px">${t("list.title")}</h2>
    ${projects.length === 0 && html`<p class="muted" style="margin:0 16px 12px">${t("list.empty")}</p>`}
    ${projects.map((p) => {
      const [cls, label] = status(p);
      return html`<a class="proj" href="#/p/${encodeURIComponent(p.name)}">
        <span style="flex:1;min-width:0;display:flex;flex-direction:column;line-height:1.35">
          <span style="font-weight:600">${p.title}</span>
          <span class="small muted">${t(`kind.${p.kind}`)} · ${date(p.updated)}</span>
        </span>
        <span class="badge ${cls}">${label}</span>
      </a>`;
    })}
  </section>`;
}

export function VoicePicker({ voices, value, onChange }) {
  if (!voices) return html`<${Spinner} />`;
  if (!voices.length) return html`<p class="muted">${t("new.no_voices")}</p>`;
  return html`<div class="voices-grid">${voices.map((v) => html`
    <div class="voice ${value === v.name ? "on" : ""}">
      <${PlayButton} id=${`voice:${v.name}`} url=${v.sample} label=${t("voices.listen", { name: v.title })} />
      <button class="pick" aria-pressed=${value === v.name} onClick=${() => onChange(v.name)}>
        <span style="font-weight:600">${v.title}</span>
        <span class="desc">${v.description || t(`voicekind.${v.kind.replace(/ /g, "_")}`, {}, v.kind)}</span>
      </button>
    </div>`)}</div>`;
}

function NewProject({ onCreated }) {
  const [kind, setKind] = useState("voiceover");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [file, setFile] = useState(null);
  const [voices, setVoices] = useState(null);
  const [voice, setVoice] = useState(localStorage.getItem("voice") || "");
  const [busy, setBusy] = useState(false);
  const fileInput = useRef();
  const lang = guessLang(text);

  useEffect(() => { api.voices().then(setVoices).catch(showError); }, []);
  const shown = voices && voices.filter((v) => v.lang === lang);
  useEffect(() => {
    // the default voice (Voices page), else the one used last time, else the first
    if (!shown || !shown.length) return;
    const def = shown.find((v) => v.default);
    if (def && !localStorage.getItem("voice")) setVoice(def.name);
    else if (!shown.some((v) => v.name === voice)) setVoice((def || shown[0]).name);
  }, [voices, lang]);

  const pickFile = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    if (!title) setTitle(f.name.replace(/\.[^.]+$/, ""));
    if (kind === "voiceover") {
      // a voice-over is plain lines: read the file into the text box, it can still be edited
      if (!/\.(txt|md)$/i.test(f.name)) return showError({ code: "voiceover_needs_txt", params: {} });
      setText(await f.text());
      setFile(null);
      return;
    }
    setFile(f);
    setText("");
  };

  const lines = text.split("\n").filter((l) => l.trim() && !l.trim().startsWith("#")).length;
  const ready = title.trim() && voice && (text.trim() || file) && !busy;

  const submit = async () => {
    setBusy(true);
    try {
      const form = new FormData();
      form.set("title", title.trim());
      form.set("kind", kind);
      form.set("voice", voice);
      if (file) form.set("file", file);
      else form.set("text", text);
      const p = await api.create(form);
      localStorage.setItem("voice", voice);
      await api.build(p.name);
      kick();
      onCreated(p.name);
    } catch (e) {
      showError(e);
      setBusy(false);
    }
  };

  const kinds = [["voiceover", t("kind.voiceover"), t("new.voiceover_sub")],
                 ["audiobook", t("kind.audiobook"), t("new.audiobook_sub")]];
  return html`<section class="card col-main" style="padding:28px" aria-label=${t("new.title")}>
    <h1 class="big">${t("new.title")}</h1>
    <div class="row" role="group" aria-label=${t("new.what")}>
      ${kinds.map(([k, name, sub]) => html`<button class="choice" aria-pressed=${kind === k}
        onClick=${() => { setKind(k); setFile(null); }}>
        <span style="font-weight:600">${name}</span><span class="small muted">${sub}</span></button>`)}
    </div>
    <div class="stack" style="gap:6px">
      <label for="title" class="label">${t("new.name")}</label>
      <input id="title" class="field" value=${title} onInput=${(e) => setTitle(e.target.value)}
        placeholder=${t("new.name_hint")} />
    </div>
    <div class="stack" style="gap:6px">
      <label for="script" class="label">${t("new.text")}</label>
      ${file ? html`<div class="notice ok row spread"><span>${t("new.file", { name: file.name })}</span>
          <button class="btn" onClick=${() => setFile(null)}>${t("new.file_remove")}</button></div>`
        : html`<textarea id="script" class="field" rows="10" value=${text}
          onInput=${(e) => setText(e.target.value)} placeholder=${t("new.text_hint")}></textarea>`}
      <div class="row spread">
        <span class="small muted">${kind === "voiceover" ? t("new.lines_hint") : t("new.book_hint")}</span>
        <div class="row" style="gap:8px">
          ${kind === "voiceover" && !file ? html`<button class="btn" title=${t("new.split_hint")}
            disabled=${splitSentences(text) === text} onClick=${() => setText(splitSentences(text))}>
            ${t("new.split")}</button>` : null}
          <button class="btn" onClick=${() => fileInput.current.click()}>${Icon.upload}
            ${kind === "voiceover" ? t("new.upload_txt") : t("new.upload_book")}</button>
          <input ref=${fileInput} type="file" hidden onChange=${pickFile}
            accept=${kind === "voiceover" ? ".txt" : ".docx,.md,.txt"} />
        </div>
      </div>
    </div>
    <div class="stack" style="gap:10px">
      <div class="row spread">
        <h2 class="label" style="margin:0;font-family:inherit;font-size:15px">${t("new.voice")}</h2>
        <a href="#/voices" class="small">${t("new.all_voices")}</a>
      </div>
      <${VoicePicker} voices=${shown} value=${voice} onChange=${setVoice} />
    </div>
    <div class="row" style="border-top:1px solid var(--divider);padding-top:20px;gap:16px">
      <button class="btn primary big" disabled=${!ready} onClick=${submit}>
        ${busy ? html`<${Spinner} />` : null}${t("new.go")}</button>
      <span class="small muted">${kind === "voiceover" && lines
        ? t("new.lines_count", { n: lines }) + " · " : ""}${t("new.can_close")}</span>
    </div>
  </section>`;
}

export function ProjectsPage() {
  const [projects, setProjects] = useState(null);
  const { jobs } = useStore(jobsStore);
  const load = () => api.projects().then(setProjects).catch(showError);
  // reload the list whenever the set of active jobs changes (a build started or finished)
  const key = jobs.map((j) => `${j.id}:${j.status}`).join(",");
  useEffect(() => { load(); }, [key]);
  return html`<main class="page">
    <${NewProject} onCreated=${(name) => { location.hash = `#/p/${encodeURIComponent(name)}`; }} />
    <div class="col-side">
      <${NowPanel} projects=${projects || []} />
      <${ProjectList} projects=${projects} />
    </div>
  </main>`;
}

