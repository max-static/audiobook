# audiobook

Turns your own texts into audiobooks and voice-overs with TTS models running **fully locally**
on Apple Silicon (MLX). Russian first, English too, never mixed within one text.

- **The app** («Озвучка»): a local web app with a Dock icon. Make a voice-over or an
  audiobook, listen to it line by line and fix what sounds wrong (another take, stress, the
  text, pauses), download a WAV for the video editor or an M4B. Make voices: from a
  description, or from a recording.
- **The command line**: the same pipeline, plus a tool to maintain the homograph lexicon.

## Setup

```bash
brew install ffmpeg
uv sync --all-extras           # mlx-audio, mlx-lm, silero + torch, ...
uv run pytest                  # quick check, no models needed (~6 s)
```

Models download from Hugging Face on first use (~10 GB): Qwen3-TTS 1.7B (VoiceDesign + Base),
Whisper large-v3-turbo, the prep LLM Qwen3.5-9B 8-bit, RUAccent.

## The app

```bash
uv run audiobook install-app   # ~/Applications/Озвучка.app: drag it to the Dock
uv run audiobook serve         # or without the Dock app: http://127.0.0.1:8765/
```

The app is reachable from this Mac only (127.0.0.1). Quit from the Dock stops it, and
unfinished work carries on at the next launch. `uv run audiobook stop | restart` does the
same from the terminal (run `restart` after an update). A second macOS account, updates:
[`docs/mac-app.md`](docs/mac-app.md).

## The command line

```bash
# a project = projects/<name>/ with exactly one source.<docx|md|txt>; output goes next to it
cp -r examples/voiceover projects/my-video     # then put your text in source.txt
uv run audiobook build my-video                # -> projects/my-video/my-video.qwen3-ru.wav
uv run audiobook build my-book -e qwen3-ru --chapters 2 --prep-only

uv run audiobook voices list | compare --lang ru | design | save | clone | export | import
uv run audiobook-prep text.txt                 # prep only: -> text.prepared.txt + review
```

Step by step: [`docs/GETTING_STARTED.md`](docs/GETTING_STARTED.md). Every command:
`CLAUDE.md` → Commands, or `--help`.

## How it works

1. **Prep**: an LLM spells out numbers and abbreviations (value-checked by code), and picks
   the meaning of curated homographs (замок, мука, ...), whose stress code then marks with `+`.
   Every change goes to a `*.prepared.review.md`. The prepared text is what gets read, and
   you can edit it.
2. **Render**: sentence chunks → TTS (Qwen3 cloning a fixed reference voice, or Silero),
   cached per chunk, so a fix re-renders only what changed.
3. **Check**: Whisper transcribes each chunk. Skipped or garbled words get re-rolled with
   another seed. Whisper can't hear wrong stress or intonation: that part is for your ears.
4. **Deliver**: voice-over → one WAV (48 kHz / 24-bit / mono, -18 LUFS, ready for Premiere);
   audiobook → M4B with chapters.

## Docs

| | |
|---|---|
| [`docs/GETTING_STARTED.md`](docs/GETTING_STARTED.md) | first voice-over, in the app and on the command line |
| [`docs/projects.md`](docs/projects.md) | project folders, `project.yaml`, pauses, the output WAV |
| [`voices/README.md`](voices/README.md) | the voice library: designed, cloned, Silero voices |
| [`docs/mac-app.md`](docs/mac-app.md) | the Dock app, a second macOS account, updates |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | modules, data flow, web API, files and caches |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | what's done, open questions, what's next |
| [`CLAUDE.md`](CLAUDE.md) | working on this repo with Claude Code |

## Layout

```
src/audiobook/        the pipeline as a library; cli.py is the only click code
  web/                JSON API (FastAPI) + job queue; static/ = the browser UI (no build step)
  data/homographs.yaml  curated homograph lexicon
config/engines.yaml   engine profiles, QA, pauses, voice-over output
voices/               voice library: voice.yaml committed, audio git-ignored
examples/             example projects to copy into projects/
projects/             your projects (git-ignored)
tests/                unit tests: fakes instead of models, no network
docs/
```
