# CLAUDE.md

Local audiobook and voice-over generator: turns texts (mostly **Russian**, sometimes English,
never mixed within one text) into audio with TTS models running **fully locally** on Apple
Silicon (developed on an M-series MacBook Pro, 24 GB unified memory). Python, uv, MLX. Used
from the command line, and through a local web app («Озвучка», Dock icon) by people who don't
use a terminal and mostly make voice-overs.

Read before working: `docs/ARCHITECTURE.md` (how the code fits together, incl. the web API),
`docs/ROADMAP.md` (open questions, what's next).

## Working on this

- Output is judged **by ear**. You cannot listen to audio: never claim stress, intonation or
  voice quality is correct. Produce something to listen to (`listen.html`, a short wav) and
  ask.
- Whisper CER is the only automatic audio check and it is **blind to stress errors**
  (за́мок and замо́к transcribe identically). It catches skipped/repeated/garbled words.
- Text-level outputs (`*.prepared.review.md`) you *can* check yourself: do it before asking
  for a listen. Use what you know of Russian stress to sanity-check homograph decisions.
- **Commit when a task is done** (tests + ruff passing, docs updated): one commit per task.
  Don't commit local user files: untracked source documents, voices made locally under
  `voices/<name>/` that aren't part of the task.

## Commands

```bash
uv sync --all-extras                       # deps incl. silero+torch
uv run pytest                              # unit tests: no models, no network, ~6 s
uv run ruff check src tests

# prep: text -> LLM normalization + homograph stress -> *.prepared.txt + *.prepared.review.md
#   LLM runs in-process (mlx-lm, Qwen3.5-9B 8-bit, ~10 GB download on first use);
#   --base-url http://localhost:1234/v1 sends it to LM Studio/Ollama instead
uv run audiobook-prep story.txt

# the pipeline: document -> audiobook (M4B) or voice-over (WAV); needs ffmpeg
# project = projects/<name>/ with exactly one source.<docx|md|txt>; all output goes next to it
uv run audiobook build mybook                     # all engines for the language -> projects/mybook/
uv run audiobook build mybook -e qwen3-ru --chapters 2   # one engine, one chapter
uv run audiobook build mybook --prep-only         # stop after prep, read text/*.review.md
# project.yaml (docs/projects.md): kind audiobook|voiceover, engine, voice, title, pauses, output
cp -r examples/voiceover projects/demo && uv run audiobook build demo   # -> demo.qwen3-ru.wav

# web app (docs/ARCHITECTURE.md "Web API"): JSON API on 127.0.0.1:8765, opens the browser
uv run audiobook serve                            # --no-browser, --port, --projects
# the Mac app (docs/mac-app.md): Dock icon, a second macOS account, updates
uv run audiobook install-app                      # ~/Applications/Озвучка.app (--pull: 2nd checkout)
uv run audiobook stop | restart | start           # restart after a commit; the Dock app stays

# voice library (voices/README.md)
uv run audiobook voices list
uv run audiobook voices compare --lang ru         # every voice reads the same text -> listen page
uv run audiobook voices design NAME --instruct "..." -n 6   # then: voices save NAME SEED
uv run audiobook voices clone NAME recording.m4a --start 3 --end 15
uv run audiobook voices export -o v.zip           # voices (git-ignored wavs) -> another checkout

# homograph lexicon (src/audiobook/data/homographs.yaml)
uv run audiobook-homographs check          # validate + cross-check stresses vs RUAccent
uv run audiobook-homographs scan book.txt  # curated hits + uncurated candidates
```

First runs download models to the HF cache (~10 GB total). TTS needs the Mac (MLX/Metal);
there is no CPU fallback for Qwen3.

## Hard-won rules (measured; don't re-learn them)

- **Qwen3-TTS reads `+` aloud ("плюс") and is garbled by U+0301 accents.** The only stress
  notation it follows is an **uppercase stressed vowel** (`замОк`), and only partially
  (10/12 vs 8/12 unmarked). Never send whole-text auto-stress to Qwen3.
- **Silero v5 obeys `+`** (its native syntax). Its built-in homograph resolution is unreliable
  in real paragraphs, even sentence-split.
- **Source-of-truth notation is `+` before the stressed vowel** in `*.prepared.txt`;
  engines render it (`marks: caps` for Qwen3, `marks: plus` for Silero) in `textprep.render_marks`.
- **Do not let an LLM place stress marks in free text** — right meaning, wrong vowel.
- **The full RUAccent homograph dictionary is too broad** to drive LLM questions: it flags
  ~4% of words in real prose, mostly ordinary (устали, писали, потом, была); the LLM then breaks
  them. Only the curated `data/homographs.yaml` drives prep; RUAccent is a cross-check source.
- **qwen3.5-9b maps meaning → stress option poorly** (writes "крепость", picks замОк), but
  picks a *gloss* well. Never show it stressed spellings; when it errs, the fix
  is usually a gloss that doesn't cover the usage — edit the YAML.
- **LLM numeral expansion must be value-checked**: "1995" came back as "девяностом".
  `normalize.check_expansion` does it; qwen3.5-9b ignores some prompt rules but fixes them when
  told exactly what's wrong. A repair is accepted only if it adds **no new** problem — "fewer
  problems" once accepted «тысячу» with "двести пятьдесят" dropped.
- **ё restoration is conservative on purpose** (`textprep.AMBIGUOUS_YO`): stressonnx turned
  "Все устали" into "Всё устали".
- **Qwen3 VoiceDesign samples a new voice per call** → design once into a reference wav, then
  clone it with the Base model for every chunk (`QwenDesignedVoiceEngine`). CustomVoice preset
  speakers are Chinese/English natives — not for Russian.
- One MLX model in memory at a time (`engines.load_mlx_model` swaps). Plenty of RAM for one
  1.7B TTS + Whisper sequentially. The prep LLM (`llm.MlxLLM`) lives in the same slot, so
  a TTS load evicts it; never keep a reference to its weights outside `load_mlx_model`.

## Code conventions

- src layout, package `audiobook`, CLIs with click, configs in YAML, ruff line length 100.
- Small modules with one job; dataclasses for results; type hints; `from __future__ import annotations`.
- Heavy/optional imports (mlx, torch, silero, stressonnx, openai, razdel) are **lazy, inside
  functions**, so tests and `--help` run without models.
- Every LLM call goes through `llm.LLM.complete` (temperature 0, cached in `.cache/llm.json`
  keyed on model+messages — changing a prompt invalidates its entries automatically).
- Anything an LLM produces is validated by code and surfaced in a review file; the LLM never
  silently edits the user's prose.
- Comments explain *why* (usually: which measurement forced this). Keep that habit.
- Unit-test pure logic with fakes (fake LLM callables, fake stressors); see tests/.

## Repo state

- Feature-complete for now (`docs/ROADMAP.md`): pipeline, voice library, web app, Dock app.
- `voices/ru-narrator/ref.wav` (git-ignored) is the designed Russian narrator (seed 42). Don't
  delete it: regenerating it re-rolls the voice, and every project using it re-renders.
- Engine choice for Russian (Silero vs Qwen3) is **not decided**: `audiobook build` renders
  both by default; the app uses the engine of the voice picked.
- The browser UI has no build step. It was checked headless with JavaScriptCore + a stub DOM
  (a scratch harness, not in the repo) and by hand in a real browser.
