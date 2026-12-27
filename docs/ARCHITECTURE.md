# Architecture

## Layers

```
 browser UI (web/static: Preact + htm, no build)     terminal
        │ JSON over 127.0.0.1                            │
 web/app.py (FastAPI) ── web/jobs.py (job queue)      cli.py (click)
        │                                                │
        └──────────── the pipeline (library) ────────────┘
          build · voiceover · lines · prep · render · voices · designer · recordings
          Workspace in, Progress for reporting, dataclasses out, AudiobookError(code) up

 launcher.py: the Dock app (AppleScript applet) → `audiobook start|stop` → `serve`
```

Rules the layers keep:
- The pipeline knows nothing about click or HTTP. Its loops report through
  `Progress.track(stage, items)`; the CLI draws progress bars, the job queue stores the
  progress for the page.
- Errors the user can fix are `AudiobookError(message, code, **params)`. The CLI prints the
  message; the API sends `{code, message, params}` and the page shows its own wording from
  `i18n/{ru,en}.json` (`tests/test_i18n.py`: every code has one). Non-errors are `Note`s.
- All model work runs on one queue lane (one model in memory, `engines.load_mlx_model`);
  everything that writes `qa.json` or a track goes through the queue, so writes never
  interleave.
- Heavy imports (mlx, torch, silero, …) stay inside functions: tests and `--help` load no
  models.

## Data flow: `audiobook build` (the product)

```
projects/<name>/source.<docx|md|txt> (exactly one; project.find_source)
   ─ingest─▶ Book(title, author, chapters) ─▶ projects/<name>/text/chNN.txt
   prep (per chapter, skipped if up to date)       ─▶ text/chNN.prepared.txt + .review.md
   per engine profile (config/engines.yaml):
     chunking.chunk_paragraph ─▶ Renderer.render (cache audio/<engine>/chunks/<key>.wav)
     Renderer.check: Whisper ─▶ qa.check_chunk (CER w/o numbers + number values) ─▶ re-roll
     Renderer.assemble ─▶ audio/<engine>/chNN.wav ─▶ m4b.build_m4b ─▶ <name>.<engine>.m4b
   listen.html: chapters side by side per engine + chunks flagged by QA
```

Chunk key = sha(profile without chunk_chars, voice wav bytes, text after `prepare_text`,
attempt). `book.json` records which source text each prepared file came from: an unchanged
chapter is never re-prepped (user edits survive); a changed one is, with the old file kept as
`.bak`.

## Data flow: `audiobook build` on a voice-over project (`kind: voiceover`)

```
projects/<name>/source.txt ─script.parse_script─▶ Line(text, blank_after) per non-empty line
   prep per line (layout kept)                ─▶ text/script.prepared.txt + .review.md
   per engine profile + voice:
     chunking per line ─▶ Renderer.render / check (same cache + QA as books)
     Renderer.assemble_track: lead, lines, pause_after(line) from its line breaks, tail
       ─▶ audio/<engine>/track.wav ─export.export_wav─▶ <name>.<engine>.wav (48k/24-bit/mono)
   listen.html
```

`project.yaml` (project.load_project_config) picks kind, engines, voice; `build.select_profiles`
merges each profile with its voice (`voices.with_voice`).

## Data flow: listen and fix (voice-over)

```
lines.open_script(ws, dir) ─▶ VoiceoverScript.state(): lines → chunks → takes (attempt 0..n,
   Whisper verdict each), words (stress, homograph readings), prep details, span in the track
   edit_line / set_stress / set_reading / set_pause ─▶ rewrite text/script.prepared.txt
   render_line / new_take (next seed, picked) / pick_take ─▶ qa.json (`picked` wins over QA)
   assemble ─▶ track.wav + track.json (recipe: stale when lines or picks changed) ─▶ export
```

## Data flow: voices

```
description ─designer (session voices/.design/<id>/)─▶ voice_ops.design_into: per seed
   VoiceDesign reads DESIGN_TEXT ─▶ ref.wav, then Base clones it reading SAMPLE_TEXT ─▶ sample.wav
   keep(seed, title) ─▶ voices/<slug>/ (voice.yaml with design {instruct, seed}, ref, sample)
recording ─recordings.upload─▶ 24 kHz audio.wav + peaks + suggested piece
   transcribe(piece) (Whisper draft) ─▶ the user fixes it ─▶ make_voice ─▶ voices/<slug>/ref.wav
```

## Data flow: prep on its own (`audiobook-prep`)

```
source.txt ──audiobook-prep──▶ source.prepared.txt  (+ .prepared.review.md)
                1. normalize.normalize   numbers/abbreviations → words (LLM), value-checked,
                                         one repair round with hints; then diffed
                2. homographs.resolve    curated lexicon hit → LLM picks a gloss → '+' inserted
```

`'+' before the stressed vowel` is the one stress notation stored in text files. Engines get it
rendered by `textprep.render_marks`: `strip` | `plus` (Silero) | `caps` (Qwen3).

## Modules (`src/audiobook/`)

### Text prep

| Module | Job |
|---|---|
| `textprep.py` | paragraph split (`#` lines are comments), conservative ё restoration via stressonnx as a lookup, render `+` marks per engine, `prepare_text()` = per-engine text prep |
| `llm.py` | `LLM.complete(messages)`: temperature 0, JSON cache keyed on model + messages, strips `<think>`. `MlxLLM` (mlx-lm in-process, the default, in the shared model slot) or `ServerLLM` (any OpenAI-compatible server, `--base-url`) |
| `normalize.py` | normalization prompt + few-shots; `needs_normalization` skips paragraphs without digits/abbreviations/Roman numerals; `check_expansion` → `Problem`s (value mismatch, в./г. → век/год, «одна тысяча», со/во/ко) with Russian hints for one repair round; `diff_words` = word-level diff, change ✓ if explained by a number/abbreviation token and no ordinary word was lost |
| `numerals.py` | `numbers(text)`: digits, Roman numerals and Russian number words (all cases, ordinals, collectives, multipliers) → values in reading order |
| `homographs.py` | curated lexicon `data/homographs.yaml` → `parse_lexicon` (validates; indexes only forms whose stress differs between senses), `find` occurrences (skips hand-marked words, brackets the word in its sentence), question = numbered glosses (never stressed spellings), `parse_answer` (tolerant JSON), `apply_variant` (keeps case, applies ё) |
| `prep.py` | `prepare_paragraph` (both passes), `.prepared.txt` + review writers, `retire_prepared` (.bak on source change), `prepare_text_file` (what `audiobook-prep` runs) |
| `stress.py` | a line's words with their `+` stress and vowel positions, homograph readings from the lexicon; `set_stress(text, word, vowel)`, `set_reading` (listen and fix) |

### Audio

| Module | Job |
|---|---|
| `engines.py` | `Engine` protocol (`synthesize(text) -> np.ndarray`, `sample_rate`); `MlxAudioEngine` (any mlx-audio model + method + params, optional seed), `QwenDesignedVoiceEngine` (VoiceDesign once → wav → Base clone), `SileroEngine` (optional sentence split via razdel); `build_engine(variant)`; the single model slot `load_mlx_model` / `unload_models` |
| `chunking.py` | paragraph → chunks: whole sentences (razdel) packed to `chunk_chars`, 0 = one sentence; over-long sentences split at commas |
| `render.py` | `Renderer` per engine profile: chunk cache, `check` (QA + seed re-rolls, `qa.json`), takes (`takes`, `new_take`, `pick`: the user's pick is stored as `picked` and wins over QA, which then never re-rolls it), `assemble` chapter wav / `assemble_track` voice-over wav with pauses + `track.json` (recipe, so staleness is detectable, and each line's [start, end]); `render_all` (render missing + QA loop) |
| `qa.py` | `normalize_for_cer`, `cer`, `Transcriber` (Whisper via mlx-audio), `check_chunk` (CER with numbers stripped + number-value match, since Whisper writes digits) |
| `audio.py` | mx/torch → numpy, silence, join with gaps, save wav (PCM16, peak-safe) |
| `export.py` | track → delivery WAV: measure with loudnorm, one peak-capped gain to -18 LUFS, 48 kHz 24-bit mono |
| `m4b.py` | ffmetadata chapters + ffmpeg concat → loudnorm → AAC M4B |
| `listen.py` | `listen.html` for both kinds: rows × engines + QA-flagged chunks |

### Projects and builds

| Module | Job |
|---|---|
| `workspace.py` | `Workspace`: engine config + its dir, projects root, voices root; the app's settings (`projects/.settings.json`: default voice) |
| `project.py` | `resolve_project` (name under `projects/` or a directory path), `find_source`: exactly one `source.<ext>`, else error; `load_project_config` → `ProjectConfig` (validated `project.yaml`) |
| `ingest.py` | docx (python-docx, Heading/Заголовок N styles, Title), md, txt → `Book`; chapters split at the top heading level, sub-headings stay separate paragraphs; `detect_lang` |
| `script.py` | voice-over txt → `Line`s (`blank_after` = blank lines that follow), `render_script` (inverse), `pause_after` |
| `build.py` | `build_project(ws, dir, BuildOptions, progress) -> BuildResult`: kind dispatch, `select_profiles`, audiobook orchestration, `book.json` manifest |
| `voiceover.py` | `prep_script` (per line, layout kept, manifest `script.json`, per-line prep details `text/script.prep.json` for the UI), `build_voiceover`, `settings` (config `voiceover` + project overrides) |
| `lines.py` | listen and fix a voice-over: `open_script(ws, dir)` → `VoiceoverScript`: `state()`, `edit_line`, `set_stress`, `set_reading`, `set_pause`, `render_line`, `new_take`, `pick_take`, `assemble` (track + delivery wav). Lines numbered from 0; stateless between calls |
| `project_ops.py` | projects for the UI: `create_project` (pasted text or upload; engine follows the voice), `list_projects`, `summary`, `update_settings`, `duplicate_project` (no audio), `delete_project` (→ `projects/.trash/`) |
| `results.py` | `BuildResult`, `EngineResult` (per engine: `RenderResult`, wavs, deliverable, loudness) |
| `progress.py` | `Progress.track(stage, items, label)` (stages prep, render, check, design, sample); base = silent |
| `errors.py` | `AudiobookError(message, code, **params)` (`ProjectError`, `VoiceError`, `BuildError`, …), `Note` (same shape, not an error) |

### Voices

| Module | Job |
|---|---|
| `voices.py` | voice library `voices/<name>/voice.yaml`: `Voice` (qwen3 designed / cloned, silero speaker; optional display `title`), `load_voice` / `list_voices` (validated), `with_voice(profile, voice)` → dict for `build_engine`; `DESIGN_TEXT`, `SAMPLE_TEXT` |
| `voice_ops.py` | library operations: `try_voice`, `compare_samples` (samples + listen page), `design_into(cand_dir, spec, seeds)` (designs all, then clones all: two model loads; shared by CLI and web), `copy_candidate`, CLI `design_candidates` / `save_candidate`, `clone_voice` (CLI, one go), `update_voice` (title/description; the directory name never changes: projects and engine profiles refer to it), `voice_users`, `delete_voice` (→ `voices/.trash/`, refused while in use), `export_voices` / `import_voices` (the git-ignored wavs, to another checkout) |
| `designer.py` | the web voice designer: one description = a session in `voices/.design/<id>/` (id = hash of lang + description; the same text reopens it), `add_seeds` reserves the next batch (shown as waiting at once), `generate` → `design_into`, `set_star`, `keep` (→ library voice with `title`; the session stays) |
| `recordings.py` | voice from a recording, in web steps: `upload` (ffmpeg → 24 kHz mono `audio.wav`, waveform `peaks`, a `suggest`ed piece from speech start to a pause ~12 s on), `transcribe(start, end)` (a Whisper draft the user checks), `make_voice` (cut with 20 ms fades → `ref.wav`, original kept as `source.<ext>`, sample). Uploads live in `voices/.recordings/<id>/` until made into a voice |

### Web app and Mac app

| Module | Job |
|---|---|
| `web/app.py` | `create_app(ws)`: FastAPI JSON API (below), job handlers (`make_handlers`), `TrustedHostMiddleware` (127.0.0.1 only, against DNS rebinding), errors → `{code, message, params}` (404 / 409 / 400), static files |
| `web/jobs.py` | `JobQueue`: a **model** lane (one thread: builds, takes, designs, clones; one model in memory) and a **light** lane (pick + reassemble: ffmpeg only; waits for a model job on the same project queued before it); each job a JSON file in `projects/.jobs/`, re-queued after a restart; cooperative cancel at the next progress step; `eta_s` from the stage's pace; models unloaded (`on_idle`) after `IDLE_UNLOAD_S` = 10 min without a model job |
| `web/serialize.py` | dataclasses → JSON incl. `@property` values; paths → `/files/projects/...` / `/files/voices/...` URLs, never absolute paths |
| `web/static/` | the browser UI as plain files: `index.html`, `app.css` (design tokens), `vendor/htm-preact.js`, `fonts/` (Inter, Manrope, Cyrillic), `i18n/{ru,en}.json`. `js/`: `main` (shell, hash routes, update banner), `api` (fetch + job polling + server version), `store` (observable + hook), `i18n` (strings, plurals, error wording), `player` (one shared audio element), `ui` (icons, play button, toasts), `projects` (new project incl. `splitSentences`, progress, list), `project` (settings, downloads), `script` (listen and fix), `voices` (library, New voice page, designer), `clone` (voice from a recording) |
| `launcher.py` | the Mac app (`docs/mac-app.md`): `start` (detached `python -m audiobook serve`, log in `~/Library/Logs/Ozvuchka/`), `stop` (`/api/shutdown`, or kill), `restart`, `describe_jobs` (the Quit dialog), `code_version` (hash of the package files: the page offers a reload when it changes), `install_app` (stay-open AppleScript applet) |
| `app_icon.py` | the Dock icon, drawn with numpy → PNGs → `iconutil` (no image in git) |

### Entry points and tools

| Module | Job |
|---|---|
| `cli.py` | the only `click` code. `audiobook`: `build`, `serve`, `start`, `stop`, `restart`, `install-app`, `voices list|try|compare|design|save|clone|export|import`; `audiobook-prep`. Prints what the pipeline returns, does no work of its own |
| `__main__.py` | `python -m audiobook` = `audiobook` (how the launcher starts the server) |
| `homograph_tools.py` | `audiobook-homographs`: `check` (validate + cross-check stresses vs RUAccent), `scan FILE` (curated hits + uncurated candidates). The only place RUAccent's dictionary is used |

## Web API (`uv run audiobook serve` → http://127.0.0.1:8765/, docs at /api/docs)

Reads and text edits answer at once; audio work returns a job (202), the UI polls it.

```
projects
GET    /api/projects                            summaries + latest job, newest first
POST   /api/projects        form: title, kind, voice, text | file      -> summary (201)
GET    /api/projects/{name}                     summary + latest job
PATCH  /api/projects/{name} {title?, voice?}    voice switches the engine too
POST   /api/projects/{name}/duplicate {title?}  DELETE /api/projects/{name} (-> .trash)
POST   /api/projects/{name}/reveal              Show in Finder
POST   /api/projects/{name}/build {prep_only?}  -> job

listen and fix (voice-over)
GET    /api/projects/{name}/script              lines.py ScriptState
PATCH  /api/projects/{name}/lines/{i} {text?, blank_after?}            -> line
POST   /api/projects/{name}/lines/{i}/stress {word, vowel? | reading?}  -> line
POST   /api/projects/{name}/lines/{i}/render    -> job (render + QA + reassemble)
POST   /api/projects/{name}/lines/{i}/takes {chunk}                    -> job (new take, picked)
POST   /api/projects/{name}/lines/{i}/pick {chunk, attempt}            -> light job
POST   /api/projects/{name}/assemble            -> light job

voices
GET    /api/voices?lang=ru                      library: title, kind, default?, sample URL
PATCH  /api/voices/{name} {title?, description?}
DELETE /api/voices/{name}                       -> voices/.trash (409 voice_in_use)
POST   /api/voices/{name}/sample                -> job (the standard sample)
GET|PATCH /api/settings {default_voice}         app settings: projects/.settings.json

new voice: from a description
GET    /api/designer                            sessions, newest first
POST   /api/designer {instruct, lang}           session (+ first batch job)
GET    /api/designer/{id}                       candidates + running job
POST   /api/designer/{id}/more                  -> job (6 more seeds)
POST   /api/designer/{id}/star {seed, on}
POST   /api/designer/{id}/keep {seed, title}    -> library voice
DELETE /api/designer/{id}

new voice: from a recording
POST   /api/recordings (file)                   upload: {id, seconds, peaks, suggested, audio}
GET    /api/recordings/{id}
POST   /api/recordings/{id}/transcribe {start, end, lang}       -> job, result.transcript
POST   /api/recordings/{id}/voice {start, end, transcript, title, lang}  -> job (voice + sample)

jobs, files, the app
GET    /api/jobs?active=1   GET /api/jobs/{id}   POST /api/jobs/{id}/cancel
GET    /files/{projects|voices}/{path}?download=1   audio only
GET    /api/version                             {version, pid, started}
POST   /api/shutdown                            graceful exit (jobs re-queued at next start)
```

Text edits are refused (409 `project_busy`) while a build of that project is queued or
running; everything that writes qa.json or the track goes through the queue, so writes
never interleave.

## Config: `config/engines.yaml` (build)

Engine profiles: `engine` (`qwen3` | `silero`), default `voice`, `model`/`design_model` or
`params`, `seed`, `stress`, `marks`, `chunk_chars`; plus `voices` (library path), `qa`
(max_cer, rerolls), `pauses` (audiobook), `voiceover` (pauses, output), `whisper_model`.
`voices.with_voice` turns profile + voice into
the engine dict (`qwen3_designed` with a separate `design_seed`, or `silero` with
`speaker`), so engines.py serves both. A cloned voice has no design params:
`QwenDesignedVoiceEngine.ensure_voice` raises instead of inventing one.

## External APIs (verified against docs/runs, Oct 2026)

mlx-audio (`from mlx_audio.tts.utils import load_model`):
- Qwen3 VoiceDesign `mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16`:
  `model.generate_voice_design(text=, language="Russian", instruct=)`
- Qwen3 Base (clone) `…-1.7B-Base-bf16`: `model.generate(text=, ref_audio=path, ref_text=str)`
  — don't pass `voice` together with ref_audio.
- Qwen3 CustomVoice `…-1.7B-CustomVoice-bf16`: `model.generate_custom_voice(text=, speaker=,
  language=, instruct=)`; speakers Vivian, Serena, Uncle_Fu, Dylan, Eric (zh), Ryan, Aiden (en).
- Qwen3 also has `batch_generate(texts=, voices=)` — ~4× throughput at batch 4; not used yet.
- Generators yield results with `.audio` (mx.array) and usually `.sample_rate` (24 kHz).
- STT: `from mlx_audio.stt.utils import load`; `load("mlx-community/whisper-large-v3-turbo-asr-fp16").generate(path, language=)` → `.text`.

Silero: `from silero import silero_tts; model, _ = silero_tts(language="ru", speaker="v5_5_ru")`;
`model.apply_tts(text=, speaker="eugene", sample_rate=48000, put_accent=True, put_yo=True,
put_stress_homo=True, put_yo_homo=True)`. Accepts `+` stress marks. ~1000 chars max per call.
Downloads `latest_silero_models.yml` into the CWD (git-ignored).

stressonnx (ё restoration, `homograph_tools`): RUAccent bundle on HF repo
`TigreGotico/stressonnx-models`, subdir `ru_ruaccent` (incl. `dictionary/omographs.json.gz`,
`yo_homographs.json.gz`). `homograph_tools` uses private `stressonnx.download._download_files`
to fetch the dictionary (maintenance only, not at prep time) — pin the version if it breaks.

LLM for prep (`llm.py`): `MlxLLM` by default, mlx-lm in-process, model
`mlx-community/Qwen3.5-9B-MLX-8bit`, thinking off via the chat template's `enable_thinking`. It
loads through `engines.load_mlx_model(id, loader=...)`, the same single slot as TTS, and
re-fetches from the slot on every call, so a TTS load frees it. `--base-url` (or
`AUDIOBOOK_LLM_BASE_URL`) switches to `ServerLLM`, any OpenAI-compatible server (LM Studio:
`http://localhost:1234/v1`, model `qwen/qwen3.5-9b`; thinking off there needs
`reasoning_effort: none`, LM Studio 2026-12 ignores the template flag). `--model` /
`AUDIOBOOK_LLM_MODEL` override the model. Both share the cache in `LLM.complete`.

## Files and caches

In git:
- `config/engines.yaml`, `examples/`
- `voices/<name>/voice.yaml` (the voices' audio is git-ignored)

Git-ignored, per checkout:
- `projects/<name>/`: one book or voice-over: `source.*`, `project.yaml`, `text/` (prepared
  text, reviews, `book.json` / `script.json`), `audio/<engine>/` (chunks, `qa.json`, tracks,
  `track.json`), the deliverables, `listen.html`, `.cache/llm.json` (its LLM answers)
- `projects/.jobs/*.json` (job queue), `projects/.trash/` (deleted projects),
  `projects/.settings.json` (the app's settings)
- `voices/<name>/{ref.wav, sample.wav, source.*}`, `voices/<name>/candidates/` (CLI design),
  `voices/.design/<id>/` (web design sessions), `voices/.recordings/<id>/` (uploads not yet
  made into a voice), `voices/.trash/` (deleted voices), `voices/listen-*.html`
- `<text dir>/.cache/llm.json` (`audiobook-prep`'s LLM answers)

Per user, outside the repo:
- `~/.cache/huggingface`: all model weights
- `~/Library/Logs/Ozvuchka/`: the server log and the launcher's AppleScript source
- `~/Applications/Озвучка.app`: the Dock app
