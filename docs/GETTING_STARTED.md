# Getting started: text → WAV for a video

Turns a plain Russian text into one voice track to import into Premiere Pro or Audition.
Details: `docs/projects.md` (project settings), `voices/README.md` (voices).

## Once

```bash
brew install ffmpeg
cd ~/projects/audiobook
uv sync --all-extras
uv run audiobook install-app      # ~/Applications/Озвучка.app: drag it to the Dock
```

The first build downloads the models (~10 GB): TTS, Whisper and the prep LLM (Qwen3.5-9B).
Everything runs inside the app or the `audiobook` command: no LM Studio needed.

## In the app

1. Click «Озвучка» in the Dock. It opens in the browser.
2. **Новый проект** (new project): pick «Озвучка», paste the text (or upload a .txt), pick a
   voice (▶ plays its sample), press the button. Line breaks set the pauses, as below.
3. The project shows each stage while it is made. You can close the page: the work goes on.
4. **Listen and fix**: ▶ on a line plays it. Select a line to edit its text, try another
   take, set a word's stress or the pause after it. Only that line is re-read.
5. Download the WAV (top bar). It is ready for Premiere / Audition, details in
   "The result" below.

New voices: **Новый голос** (from a description, or from a recording). The library, with
names and the default voice: **Голоса**.

## On the command line

### 1. Create the project

```bash
cp -r examples/voiceover projects/my-video
```

Put your text into `projects/my-video/source.txt` (it must be called `source.txt`, and it
must be the only `source.*` in the folder). Line breaks set the pauses:

```
Осенью в деревне становилось тихо.        ← line break: short pause (0.4 s)
Дачники разъезжались.
                                          ← 1 blank line: paragraph pause (0.7 s)
Старый замок на воротах давно заржавел.
                                          ← 2 blank lines: 1.5 s, 3 or more: 3 s

Прошло пять лет.
```

### 2. Pick the engine and voice

`projects/my-video/project.yaml`:

```yaml
kind: voiceover
engine: qwen3-ru
voice: ru-narrator
```

`uv run audiobook voices list` shows the voices, and `uv run audiobook voices compare --lang ru`
puts them all on one page to listen to (`voices/listen-ru.html`). A Silero voice
(`silero-xenia`, …) needs `engine: silero-ru`, or drop the `engine:` line and the voice picks
its engine.

### 3. Prep the text

```bash
uv run audiobook build my-video --prep-only
```

This spells numbers out as words and marks stress on words with two possible stresses
(зАмок / замОк). Then check:

- `projects/my-video/text/script.prepared.review.md`: every change and stress decision, ⚠
  where to look.
- `projects/my-video/text/script.prepared.txt`: what will actually be read. Edit it freely:
  `+` before the stressed vowel (`зам+ок`), fix words, add or remove blank lines (pauses).

### 4. Render

```bash
uv run audiobook build my-video
```

Prep is up to date, so this step skips it. It renders every line, checks each one with
Whisper (re-rendering bad ones), and exports. (Without `--prep-only` in step 3, one command
does both: the prep LLM is unloaded before the TTS model loads.)

### 5. The result

- `projects/my-video/my-video.qwen3-ru.wav`: import this into Premiere / Audition. WAV,
  48 kHz, 24-bit, mono, about -18 LUFS, nothing else done to it. In Audition: EQ →
  compression, then master the whole video to -14 LUFS (YouTube's level).
- `projects/my-video/listen.html`: the track, plus any lines Whisper flagged. Whisper can't
  hear wrong stress: listen through anyway.

### Fixing things

Edit `text/script.prepared.txt` and run `uv run audiobook build my-video` again. Only the
changed lines re-render.

Editing `source.txt` instead makes prep run again. Your edited prepared
file is kept as `text/script.prepared.txt.bak`, so once you start editing the prepared file,
keep editing there.

## If something fails

- `Insufficient Memory`: something else holds GPU memory, usually LM Studio with a model
  loaded. Unload it or quit LM Studio; this project doesn't need it.
- `no source.<ext> file` / `more than one source file`: the project folder needs exactly one
  `source.*`.
- `unknown keys` in project.yaml: a typo in a key name; the message lists the valid ones.
- A voice doesn't fit the engine: Qwen3 voices go with `qwen3-ru`, `silero-*` with `silero-ru`.
- The app doesn't start: the log is `~/Library/Logs/Ozvuchka/server.log`.
