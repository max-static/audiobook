// Listen and fix: the whole track on top, the script line by
// line, the selected line editable in place, everything about it in the sidebar.
// Lines carry no status in the list (only a flagged line's number is marked); takes, stress,
// numbers and the pause are in the sidebar for the selected line.

import { html, useEffect, useMemo, useRef, useState } from "../vendor/htm-preact.js";
import { api, jobsStore, waitJob } from "./api.js";
import { clock, num, t } from "./i18n.js";
import { play, playerStore, playList, seek, toggle } from "./player.js";
import { useStore } from "./store.js";
import { accented, Icon, PlayButton, showError, Spinner } from "./ui.js";

const GAP_PX = [0, 16, 36, 60];          // blank lines after a line -> space in the list
const LINE_JOBS = ["render_line", "new_take", "pick", "assemble"];
const VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ";

// the textarea shows stress as an accent (замо́к); the file stores '+' (зам+ок)
const toPlus = (s) => s.replace(new RegExp(`([${VOWELS}])\u0301`, "g"), "+$1");

function bars(i, n) {
  const seed = [5, 8, 6, 9, 4, 7, 10, 6, 8, 5, 9, 7];
  return Array.from({ length: n }, (_, k) => 30 + seed[(k + i * 3) % seed.length] * 6.5);
}

function TrackBar({ project, state, version, onFlagged, onReveal }) {
  const p = useStore(playerStore);
  const url = state.track && `${state.track}?v=${version}`;
  const lines = state.lines;
  const total = lines.length && lines[lines.length - 1].span ? lines[lines.length - 1].span[1] + 1 : 0;
  const onTrack = p.url && url && p.url.startsWith(state.track);
  const now = onTrack ? lines.findIndex((l) => l.span && p.time >= l.span[0] - 0.05 && p.time < l.span[1] + 0.3) : -1;
  const playing = onTrack && p.playing;
  const flagged = lines.filter((l) => l.flagged).length;
  const togglePlay = () => {
    if (!url) return;
    if (onTrack) toggle(p.id);
    else play(url, { id: "track" });
  };
  const jump = (l) => {
    if (!url || !l.span) return;
    if (onTrack) { seek(l.span[0]); if (!p.playing) toggle(p.id); }
    else play(url, { id: "track", start: l.span[0] });
  };
  const usable = url && !state.track_stale;
  return html`<div class="trackbar">
    <div style="display:flex;flex-direction:column;line-height:1.25;min-width:0">
      <h1>${project.title}</h1>
      <span class="small muted">${t("kind.voiceover")} · ${state.voice} · ${t("main.lines", { n: lines.length })}${total ? ` · ${clock(total)}` : ""}</span>
    </div>
    <button class="play accent" onClick=${togglePlay} disabled=${!url}
      aria-label=${playing ? t("common.pause") : t("main.play_all")}>${playing ? Icon.pause : Icon.play}</button>
    <div style="flex:1 1 320px;min-width:0;display:flex;align-items:center;gap:12px">
      <div class="segments">${lines.map((l, i) => {
        const dur = l.span ? l.span[1] - l.span[0] : 1 + l.text.length / 14;
        const cls = i === now ? "now" : now >= 0 && i < now ? "past" : l.flagged ? "flag" : "";
        return html`<button class=${cls} style="flex-grow:${dur}" onClick=${() => jump(l)}
          aria-label=${t("main.line_n", { n: i + 1 })}>
          ${bars(i, Math.max(3, Math.round(dur * 2))).map((h) => html`<span style="height:${h}%"></span>`)}
        </button>`;
      })}</div>
      <span class="small muted num" style="flex:none">${clock(onTrack ? p.time : 0)} / ${clock(total)}</span>
    </div>
    ${flagged > 0 && html`<button class="btn warn" onClick=${onFlagged}>${t("main.listen_flagged", { n: flagged })} ›</button>`}
    <button class="btn" onClick=${onReveal}>${t("main.finder")}</button>
    ${state.track_stale
      ? html`<span class="badge warn" title=${t("main.stale_hint")}>${t("main.stale")}</span>`
      : html`<a class="btn dark" href=${usable ? `${state.track}?download=1` : null}
          aria-disabled=${!usable}>${Icon.download}${t("main.download")}</a>`}
  </div>`;
}

function LineRow({ line, selected, now, busy, onSelect, onPlay, draft, setDraft, dirty, onReread, onRevert }) {
  const textarea = useRef();
  useEffect(() => { if (selected && textarea.current) textarea.current.focus({ preventScroll: true }); }, [selected]);
  const p = useStore(playerStore);
  const playingThis = p.playing && p.id === `line:${line.index}`;
  return html`<div class="line ${selected ? "sel" : ""}" id="line-${line.index}">
    <button class="n num ${now || playingThis ? "now" : ""} ${line.flagged ? "flag" : ""}" onClick=${onPlay}
      aria-label=${t("main.play_line", { n: line.index + 1 })}>${line.index + 1}</button>
    ${selected ? html`<div class="edit">
        <label for="line-edit" class="sr">${t("main.line_text", { n: line.index + 1 })}</label>
        <textarea id="line-edit" ref=${textarea} rows="2" value=${draft}
          onInput=${(e) => setDraft(e.target.value)}
          onKeyDown=${(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && dirty) onReread(); }}></textarea>
        <div class="row">
          ${busy ? html`<span class="row small muted"><${Spinner} /> ${t("main.reading")}</span>`
            : dirty ? html`<button class="btn primary" onClick=${onReread}>${t("main.reread")}</button>
                ${draft !== accented(line.text) && html`<button class="btn" onClick=${onRevert}>${t("main.revert")}</button>`}`
            : html`<span class="small muted">${t("main.edit_hint")}</span>`}
        </div>
      </div>`
      : html`<button class="text ${line.rendered ? "" : "pending"}" onClick=${onSelect}>${accented(line.text)}</button>`}
  </div>
  <div aria-hidden="true" style="height:${GAP_PX[line.blank_after] ?? 60}px"></div>`;
}

function Takes({ line, canRetake, busy, onPick, onNewTake }) {
  return html`<div class="stack">
    <h3 class="caps">${t("main.takes")}</h3>
    ${line.chunks.map((c, ci) => html`
      ${line.chunks.length > 1 && html`<span class="small muted">${t("main.part", { n: ci + 1, of: line.chunks.length })}</span>`}
      ${c.takes.length === 0 && html`<span class="small muted">${t("main.not_read")}</span>`}
      ${c.takes.map((tk) => {
        const chosen = tk.attempt === c.chosen;
        const meta = [tk.attempt === 0 ? t("main.take_first") : t("main.take_new"),
                      tk.flagged ? t("main.take_doubt") : ""].filter(Boolean).join(" · ");
        return html`<div class="take ${chosen ? "chosen" : ""}">
          <${PlayButton} cls="small" id=${`take:${line.index}:${ci}:${tk.attempt}`} url=${tk.path}
            label=${t("main.play_take", { n: tk.attempt + 1 })} />
          <div style="flex:1;min-width:0;display:flex;flex-direction:column;line-height:1.3">
            <span style="font-weight:600">${t("main.take_n", { n: tk.attempt + 1 })}</span>
            <span class="small muted">${meta}</span>
          </div>
          ${chosen ? html`<span class="in-track">${t("main.in_track")}</span>`
            : html`<button class="btn" disabled=${busy} onClick=${() => onPick(ci, tk.attempt)}>${t("main.use")}</button>`}
        </div>`;
      })}
      ${canRetake && c.takes.length > 0 && html`<button class="btn dashed" disabled=${busy}
        onClick=${() => onNewTake(ci)}>${t("main.new_take")}</button>`}`)}
    ${!canRetake && html`<span class="small muted">${t("main.no_retake")}</span>`}
  </div>`;
}

function Stress({ line, busy, onReading, onVowel }) {
  const [open, setOpen] = useState(null);
  useEffect(() => setOpen(null), [line.index]);
  const homographs = line.words.filter((w) => w.readings.length >= 2);
  const others = line.words.filter((w) => w.vowels.length >= 2 && w.readings.length < 2);
  const w = open != null ? line.words[open] : null;
  return html`<div class="stack">
    <h3 class="caps">${t("main.stress")}</h3>
    ${homographs.map((h) => {
      const chosen = h.chosen_reading;
      return html`<div class="stack" style="gap:4px">
        <div class="row">
          <div class="seg strong" role="group" aria-label=${t("main.stress_in", { word: h.letters })}>
            ${h.readings.map((r, ri) => html`<button aria-pressed=${chosen === ri} disabled=${busy}
              onClick=${() => onReading(h.index, ri)}>${accented(r.word)}</button>`)}
          </div>
          <span class="small muted">${chosen != null ? h.readings[chosen].gloss : t("main.stress_unset")}</span>
        </div>
      </div>`;
    })}
    ${others.length > 0 && html`<span class="small muted">${t("main.stress_other")}</span>
      <div class="words">${others.map((o) => html`<button aria-pressed=${open === o.index}
        onClick=${() => setOpen(open === o.index ? null : o.index)}>${accented(line.text.slice(o.start, o.end))}</button>`)}</div>`}
    ${w && html`<div class="row" role="group" aria-label=${t("main.stress_in", { word: w.letters })}>
      <div class="seg">${w.vowels.map((v) => html`<button aria-pressed=${w.stress === v} disabled=${busy}
        onClick=${() => onVowel(w.index, v)}>${w.letters.slice(0, v + 1)}\u0301${w.letters.slice(v + 1)}</button>`)}</div>
      <button class="btn" disabled=${busy || w.stress == null} onClick=${() => onVowel(w.index, null)}>${t("main.stress_auto")}</button>
    </div>`}
  </div>`;
}

function Sidebar({ state, line, busy, last, onPrev, onNext, actions }) {
  const pauses = [state.pauses.line, ...state.pauses.blank_lines];
  const changes = (line.prep?.changes || []).filter((c) => c.before !== c.after);
  const chosenTake = line.chunks.flatMap((c) => c.takes.filter((tk) => tk.attempt === c.chosen && tk.flagged));
  return html`<aside class="sidebar" aria-label=${t("main.line_n", { n: line.index + 1 })}><div class="sidebar-in">
    <div class="row">
      <h2 style="margin:0;flex:1;font-size:17px;font-weight:700">${t("main.line_n", { n: line.index + 1 })}</h2>
      <button class="btn" style="width:40px;padding:0" onClick=${onPrev} aria-label=${t("main.prev")}>${Icon.up}</button>
      <button class="btn" style="width:40px;padding:0" onClick=${onNext} aria-label=${t("main.next")}>${Icon.down}</button>
    </div>
    ${busy && html`<div class="notice ok row"><${Spinner} /> ${t("main.working")}</div>`}
    ${chosenTake.length > 0 && html`<div class="notice warn">${t("main.flag", { heard: chosenTake[0].check?.transcript || "…" })}</div>`}
    ${(line.prep?.problems || []).map((pr) => html`<div class="notice warn">${t("main.prep_problem")}: ${pr}</div>`)}
    <${Takes} line=${line} canRetake=${state.can_retake} busy=${busy}
      onPick=${actions.pick} onNewTake=${actions.newTake} />
    ${line.words.some((w) => w.vowels.length >= 2) && html`<${Stress} line=${line} busy=${busy}
      onReading=${actions.reading} onVowel=${actions.vowel} />`}
    ${changes.length > 0 && html`<div class="stack" style="gap:4px">
      <h3 class="caps">${t("main.how_read")}</h3>
      ${changes.map((c) => html`<span style="font-size:14px">${c.before} → «${accented(c.after)}»</span>`)}
    </div>`}
    ${!last && html`<div class="stack">
      <h3 class="caps">${t("main.pause_after")}</h3>
      <div class="seg grid" role="group" aria-label=${t("main.pause_after")}>
        ${pauses.map((s, k) => html`<button class="num" aria-pressed=${line.blank_after === k} disabled=${busy}
          onClick=${() => actions.pause(k)}>${num(s)}</button>`)}
      </div>
    </div>`}
    <div class="small muted" style="border-top:1px solid var(--divider);padding-top:12px">${t("main.footer")}</div>
  </div></aside>`;
}

export function ScriptView({ project, onChanged }) {
  const name = project.name;
  const [state, setState] = useState(null);
  const [version, setVersion] = useState(Date.now());
  const [sel, setSel] = useState(0);
  const [draft, setDraft] = useState("");
  const [busyLocal, setBusyLocal] = useState(new Set());
  const p = useStore(playerStore);
  const { jobs } = useStore(jobsStore);

  const load = async () => {
    try {
      const s = await api.script(name);
      setState(s);
      setVersion(Date.now());
      return s;
    } catch (e) { showError(e); }
  };
  useEffect(() => { load().then((s) => {
    const first = s?.lines.findIndex((l) => l.flagged);
    if (first > 0) setSel(first);
  }); }, [name]);

  // lines with a job queued or running (also from another tab)
  const busyLines = useMemo(() => {
    const set = new Set(busyLocal);
    for (const j of jobs) if (j.project === name && LINE_JOBS.includes(j.kind)) set.add(j.params.line ?? "all");
    return set;
  }, [jobs, busyLocal]);
  const busyKey = [...busyLines].join(",");
  const prevBusy = useRef(busyKey);
  useEffect(() => { if (prevBusy.current && !busyKey) load(); prevBusy.current = busyKey; }, [busyKey]);

  const line = state?.lines[sel];
  useEffect(() => { if (line) setDraft(accented(line.text)); }, [sel, line?.text]);
  useEffect(() => {
    document.getElementById(`line-${sel}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [sel]);

  if (!state) return html`<div class="empty"><${Spinner} /></div>`;
  const last = state.lines.length - 1;
  const lineBusy = (i) => busyLines.has(i) || busyLines.has("all");
  const dirty = line && (toPlus(draft.trim()) !== line.text || !line.rendered);

  // run a job for a line, show it busy until done, then reload
  const run = async (i, start) => {
    setBusyLocal((s) => new Set(s).add(i));
    try {
      const job = await start();
      const done = await waitJob(job);
      if (done.status === "failed") showError(done.error);
      await load();
      onChanged?.();
    } catch (e) { showError(e); }
    setBusyLocal((s) => { const n = new Set(s); n.delete(i); return n; });
  };
  const replaceLine = (updated) => setState((s) => ({ ...s, track_stale: true,
    lines: s.lines.map((l) => (l.index === updated.index ? { ...updated, span: null } : l)) }));

  const actions = {
    reread: () => run(sel, async () => {
      const text = toPlus(draft);
      if (text.trim() !== line.text) replaceLine(await api.editLine(name, sel, { text }));
      return api.renderLine(name, sel);
    }),
    newTake: (chunk) => run(sel, () => api.newTake(name, sel, chunk)),
    pick: (chunk, attempt) => run(sel, () => api.pick(name, sel, chunk, attempt)),
    reading: async (word, reading) => {
      try { replaceLine(await api.stress(name, sel, { word, reading })); } catch (e) { showError(e); }
    },
    vowel: async (word, vowel) => {
      try { replaceLine(await api.stress(name, sel, { word, vowel })); } catch (e) { showError(e); }
    },
    pause: (k) => run(sel, async () => {
      replaceLine(await api.editLine(name, sel, { blank_after: k }));
      return api.assemble(name);
    }),
  };

  const playLine = (l) => {
    const id = `line:${l.index}`;
    if (toggle(id)) return;
    if (!state.track_stale && state.track && l.span) {
      play(`${state.track}?v=${version}`, { id, start: l.span[0], end: l.span[1] });
    } else {
      const urls = l.chunks.map((c) => c.takes.find((tk) => tk.attempt === c.chosen)?.path).filter(Boolean);
      if (urls.length) playList(urls, { id });
    }
  };
  const onTrack = p.url && state.track && p.url.startsWith(state.track) && p.id === "track";
  const nowLine = onTrack ? state.lines.findIndex((l) => l.span && p.time >= l.span[0] - 0.05 && p.time < l.span[1] + 0.3) : -1;
  const nextFlagged = () => {
    const flagged = state.lines.filter((l) => l.flagged).map((l) => l.index);
    const next = flagged.find((i) => i > sel) ?? flagged[0];
    if (next != null) { setSel(next); playLine(state.lines[next]); }
  };
  const reveal = () => api.reveal(name).catch(showError);

  return html`
    <${TrackBar} project=${project} state=${state} version=${version} onFlagged=${nextFlagged} onReveal=${reveal} />
    <div class="workspace">
      <section class="script" aria-label=${t("main.script")}>
        <div class="script-in">${state.lines.map((l) => html`<${LineRow} key=${l.index} line=${l}
          selected=${l.index === sel} now=${l.index === nowLine} busy=${lineBusy(l.index)}
          onSelect=${() => setSel(l.index)} onPlay=${() => playLine(l)}
          draft=${draft} setDraft=${setDraft} dirty=${dirty} onReread=${actions.reread}
          onRevert=${() => setDraft(accented(line.text))} />`)}</div>
      </section>
      ${line && html`<${Sidebar} state=${state} line=${line} busy=${lineBusy(sel)} last=${sel === last}
        onPrev=${() => setSel(Math.max(0, sel - 1))} onNext=${() => setSel(Math.min(last, sel + 1))}
        actions=${actions} />`}
    </div>`;
}
