// "Голос из записи" (on the New voice page): upload a recording, pick 5-20 s on the
// waveform, listen, check what Whisper heard, name it -> a library voice (recordings.py).
// The transcript must match the piece word for word: Qwen3 clones from the (audio, text) pair.

import { html, useEffect, useRef, useState } from "../vendor/htm-preact.js";
import { api, waitJob } from "./api.js";
import { langStore, t } from "./i18n.js";
import { play, playerStore, stop } from "./player.js";
import { useStore } from "./store.js";
import { showError, showNote, Spinner } from "./ui.js";

const LOW = 5, HIGH = 20; // voice_ops.CLONE_SECONDS

const clock = (s) => {
  const m = Math.floor(s / 60);
  const rest = (s - m * 60).toFixed(1).padStart(4, "0");
  return `${m}:${rest}`;
};
// "0:03", "3", "1:02.5", "3,5" -> seconds; null if unreadable
const parseClock = (text) => {
  const m = String(text).trim().replace(",", ".").match(/^(?:(\d+):)?(\d+(?:\.\d*)?)$/);
  return m ? (Number(m[1] || 0) * 60 + Number(m[2])) : null;
};

function TimeField({ id, label, value, onChange }) {
  const [text, setText] = useState(clock(value));
  useEffect(() => setText(clock(value)), [value]);
  const commit = () => {
    const s = parseClock(text);
    if (s == null) setText(clock(value));
    else onChange(s);
  };
  return html`<div class="row" style="gap:6px">
    <label for=${id} class="small">${label}</label>
    <input id=${id} class="field" style="width:84px;min-height:40px" value=${text}
      onInput=${(e) => setText(e.target.value)} onBlur=${commit}
      onKeyDown=${(e) => { if (e.key === "Enter") commit(); }} />
  </div>`;
}

// The waveform: drag to select, the selection in accent colour, a playhead while playing.
function Wave({ rec, sel, setSel }) {
  const box = useRef(null);
  const drag = useRef(null);
  const player = useStore(playerStore);
  const at = (e) => {
    const r = box.current.getBoundingClientRect();
    return Math.min(rec.seconds, Math.max(0, ((e.clientX - r.left) / r.width) * rec.seconds));
  };
  const down = (e) => {
    box.current.setPointerCapture?.(e.pointerId);
    drag.current = at(e);
    setSel([drag.current, drag.current]);
  };
  const move = (e) => {
    if (drag.current == null) return;
    const x = at(e);
    setSel([Math.min(drag.current, x), Math.max(drag.current, x)]);
  };
  const up = (e) => {
    if (drag.current == null) return;
    const x = at(e);
    const [a, b] = [Math.min(drag.current, x), Math.max(drag.current, x)];
    drag.current = null;
    // a click, not a drag: keep the length, move the piece to start there
    if (b - a < 0.3) setSel([a, Math.min(rec.seconds, a + (sel[1] - sel[0] || 12))]);
    else setSel([a, b]);
  };
  const n = rec.peaks.length;
  const playing = player.playing && player.id === `rec:${rec.id}`;
  return html`<div ref=${box} class="wave" onPointerDown=${down} onPointerMove=${move} onPointerUp=${up}
    role="img" aria-label=${t("clone.wave_label", { from: clock(sel[0]), to: clock(sel[1]) })}>
    ${rec.peaks.map((p, k) => {
      const mid = ((k + 0.5) / n) * rec.seconds;
      const inSel = mid >= sel[0] && mid <= sel[1];
      return html`<span class=${inSel ? "on" : ""} style=${`height:${Math.max(6, p * 100)}%`}></span>`;
    })}
    ${playing && html`<i class="head" style=${`left:${(player.time / rec.seconds) * 100}%`}></i>`}
  </div>`;
}

function lengthText(s) {
  const n = Math.round(s);
  if (s < LOW) return [t("clone.too_short", { n }), "warn"];
  if (s > HIGH) return [t("clone.too_long", { n }), "warn"];
  return [t("clone.good_length", { n }), "ok"];
}

export function CloneSection({ onCreated }) {
  const { lang: uiLang } = useStore(langStore);
  const [rec, setRec] = useState(null);
  const [sel, setSel] = useState([0, 0]);
  const [heard, setHeard] = useState(null);      // the selection the transcript is for
  const [transcript, setTranscript] = useState("");
  const [lang, setLang] = useState(uiLang === "en" ? "en" : "ru");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(null);         // "upload" | "transcribe" | "create"
  const file = useRef(null);

  const transcribe = async (r = rec, s = sel, l = lang) => {
    setBusy("transcribe");
    try {
      const job = await waitJob(await api.transcribePiece(r.id, s[0], s[1], l));
      if (job.status === "failed") showError(job.error);
      else if (job.status === "done") {
        setTranscript(job.result.transcript);
        setHeard(s);
      }
    } catch (e) { showError(e); }
    setBusy(null);
  };
  const upload = async (f) => {
    if (!f) return;
    setBusy("upload");
    stop();
    try {
      const form = new FormData();
      form.append("file", f);
      const r = await api.uploadRecording(form);
      setRec(r);
      setSel(r.suggested);
      setTranscript("");
      setHeard(null);
      if (!title) setTitle(f.name.replace(/\.[^.]+$/, ""));
      setBusy(null);
      transcribe(r, r.suggested);
    } catch (e) { showError(e); setBusy(null); }
  };
  const create = async () => {
    setBusy("create");
    try {
      const job = await waitJob(await api.cloneRecording(rec.id, {
        start: sel[0], end: sel[1], transcript, title, lang }));
      if (job.status === "failed") showError(job.error);
      else if (job.status === "done") {
        showNote(t("clone.created", { title: job.result.title }));
        setRec(null); setTranscript(""); setTitle(""); setHeard(null);
        onCreated();
      }
    } catch (e) { showError(e); }
    setBusy(null);
  };

  const setSelClamped = ([a, b]) => setSel([Math.max(0, a), Math.min(rec.seconds, Math.max(a, b))]);
  const length = sel[1] - sel[0];
  const [lenText, lenKind] = lengthText(length);
  const stale = heard && (Math.abs(heard[0] - sel[0]) > 0.05 || Math.abs(heard[1] - sel[1]) > 0.05);
  const pick = html`<input ref=${file} type="file" hidden accept="audio/*,.m4a,.mp3,.wav,.aac,.ogg,.flac,.mp4,.mov"
    onChange=${(e) => { upload(e.target.files[0]); e.target.value = ""; }} />`;

  return html`<section class="card stack" style="gap:16px" aria-label=${t("clone.title")}>
    <span class="muted">${t("clone.intro")}</span>
    ${pick}
    ${!rec ? html`<div class="row">
        <button class="btn primary" disabled=${busy === "upload"} onClick=${() => file.current.click()}>
          ${busy === "upload" ? html`<${Spinner} /> ${t("clone.uploading")}` : t("clone.choose")}</button>
        <span class="small muted">${t("clone.formats")}</span>
      </div>`
    : html`
      <div class="row spread">
        <span><span style="font-weight:600">${rec.name}</span> <span class="muted">· ${clock(rec.seconds)}</span></span>
        <button class="btn" disabled=${!!busy} onClick=${() => file.current.click()}>${t("clone.other_file")}</button>
      </div>
      <div class="stack" style="gap:10px">
        <span class="label">${t("clone.select")}</span>
        <${Wave} rec=${rec} sel=${sel} setSel=${setSelClamped} />
        <div class="row" style="gap:14px">
          <${TimeField} id="from" label=${t("clone.from")} value=${sel[0]} onChange=${(s) => setSelClamped([s, sel[1]])} />
          <${TimeField} id="to" label=${t("clone.to")} value=${sel[1]} onChange=${(s) => setSelClamped([sel[0], s])} />
          <span class=${`badge ${lenKind}`}>${lenText}</span>
          <button class="btn" disabled=${length < 1}
            onClick=${() => play(rec.audio, { id: `rec:${rec.id}`, start: sel[0], end: sel[1] })}>
            ▶ ${t("clone.play_piece")}</button>
        </div>
      </div>
      <div class="stack" style="gap:6px">
        <div class="row spread">
          <label for="transcript" class="label">${t("clone.transcript")}</label>
          <div class="row">
            <div class="seg" role="group" aria-label=${t("clone.speaks")}>
              ${["ru", "en"].map((l) => html`<button aria-pressed=${lang === l}
                onClick=${() => { setLang(l); if (l !== lang) transcribe(rec, sel, l); }}>${t(`designer.lang_${l}`)}</button>`)}
            </div>
            <button class="btn" disabled=${!!busy || length < 1} onClick=${() => transcribe()}>
              ${busy === "transcribe" ? html`<${Spinner} /> ${t("clone.listening")}` : t("clone.retranscribe")}</button>
          </div>
        </div>
        <textarea id="transcript" class="field" rows="3" value=${transcript}
          onInput=${(e) => setTranscript(e.target.value)}
          placeholder=${busy === "transcribe" ? t("clone.listening") : ""}></textarea>
        ${stale ? html`<span class="small" style="color:#8A4200">${t("clone.stale")}</span>`
          : html`<span class="small muted">${t("clone.check")}</span>`}
      </div>
      <div class="stack" style="gap:6px;max-width:420px">
        <label for="clone-name" class="label">${t("clone.name")}</label>
        <input id="clone-name" class="field" value=${title} onInput=${(e) => setTitle(e.target.value)} />
      </div>
      <div class="row">
        <button class="btn primary" disabled=${!!busy || !title.trim() || !transcript.trim() || length < 1}
          onClick=${create}>${busy === "create" ? html`<${Spinner} /> ${t("clone.creating")}` : t("clone.create")}</button>
        <span class="small muted">${t("clone.consent")}</span>
      </div>`}
  </section>`;
}
