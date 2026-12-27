// The JSON API (src/audiobook/web/app.py). Errors are {code, message, params}: thrown as
// ApiError, shown via i18n errorText().

import { store } from "./store.js";

export class ApiError extends Error {
  constructor(status, body) {
    super(body.message || body.code || `HTTP ${status}`);
    this.status = status;
    this.code = body.code || "internal";
    this.params = body.params || {};
  }
}

async function call(method, path, body, form) {
  const opts = { method, headers: {} };
  if (form) opts.body = form;
  else if (body !== undefined) {
    opts.body = JSON.stringify(body);
    opts.headers["content-type"] = "application/json";
  }
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, data);
  return data;
}

const p = (name) => `/api/projects/${encodeURIComponent(name)}`;

export const api = {
  voices: (lang) => call("GET", `/api/voices${lang ? `?lang=${lang}` : ""}`),
  projects: () => call("GET", "/api/projects"),
  project: (name) => call("GET", p(name)),
  create: (form) => call("POST", "/api/projects", undefined, form),
  settings: (name, body) => call("PATCH", p(name), body),
  duplicate: (name, title) => call("POST", `${p(name)}/duplicate`, { title }),
  remove: (name) => call("DELETE", p(name)),
  reveal: (name) => call("POST", `${p(name)}/reveal`),
  build: (name) => call("POST", `${p(name)}/build`, {}),
  script: (name) => call("GET", `${p(name)}/script`),
  editLine: (name, i, body) => call("PATCH", `${p(name)}/lines/${i}`, body),
  stress: (name, i, body) => call("POST", `${p(name)}/lines/${i}/stress`, body),
  renderLine: (name, i) => call("POST", `${p(name)}/lines/${i}/render`),
  newTake: (name, i, chunk) => call("POST", `${p(name)}/lines/${i}/takes`, { chunk }),
  pick: (name, i, chunk, attempt) => call("POST", `${p(name)}/lines/${i}/pick`, { chunk, attempt }),
  assemble: (name) => call("POST", `${p(name)}/assemble`),
  jobs: (active) => call("GET", `/api/jobs${active ? "?active=1" : ""}`),
  job: (id) => call("GET", `/api/jobs/${id}`),
  cancel: (id) => call("POST", `/api/jobs/${id}/cancel`),
  editVoice: (name, body) => call("PATCH", `/api/voices/${encodeURIComponent(name)}`, body),
  deleteVoice: (name) => call("DELETE", `/api/voices/${encodeURIComponent(name)}`),
  makeSample: (name) => call("POST", `/api/voices/${encodeURIComponent(name)}/sample`),
  setSettings: (body) => call("PATCH", "/api/settings", body),
  uploadRecording: (form) => call("POST", "/api/recordings", undefined, form),
  transcribePiece: (id, start, end, lang) => call("POST", `/api/recordings/${id}/transcribe`,
    { start, end, lang }),
  cloneRecording: (id, body) => call("POST", `/api/recordings/${id}/voice`, body),
  designSessions: () => call("GET", "/api/designer"),
  designStart: (instruct, lang) => call("POST", "/api/designer", { instruct, lang }),
  designSession: (id) => call("GET", `/api/designer/${id}`),
  designMore: (id) => call("POST", `/api/designer/${id}/more`),
  designStar: (id, seed, on) => call("POST", `/api/designer/${id}/star`, { seed, on }),
  designKeep: (id, seed, title) => call("POST", `/api/designer/${id}/keep`, { seed, title }),
};

// Active jobs, polled while there are any (and every few seconds otherwise, so a job started
// in another tab shows up). Screens read it with useStore(jobsStore).
export const jobsStore = store({ jobs: [] });
let timer = null;

async function poll() {
  clearTimeout(timer);
  try {
    const jobs = await api.jobs(true);
    jobsStore.set({ jobs });
    timer = setTimeout(poll, jobs.length ? 1000 : 4000);
  } catch {
    timer = setTimeout(poll, 4000);
  }
}

// The server's code version: after an update (git pull + restart) an open page runs old code
// against the new API, so it offers a reload. `down`: the server isn't answering (stopped).
export const serverStore = store({ loaded: null, now: null, down: false });

async function checkVersion() {
  try {
    const v = await call("GET", "/api/version");
    const s = serverStore.get();
    serverStore.set({ loaded: s.loaded || v.version, now: v.version, down: false });
  } catch (e) {
    if (!(e instanceof ApiError)) serverStore.set({ down: true });
  }
}

export function watchJobs() {
  poll();
  checkVersion();
  setInterval(checkVersion, 15000);
}

export const kick = poll;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Resolves with the finished job (done, failed or cancelled).
export async function waitJob(job) {
  kick();
  for (;;) {
    const j = await api.job(job.id);
    if (!["queued", "running"].includes(j.status)) {
      kick();
      return j;
    }
    await sleep(700);
  }
}
