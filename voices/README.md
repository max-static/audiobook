# Voice library

One folder per voice: `voices/<name>/voice.yaml`, plus `ref.wav` (Qwen3 voices) and
`sample.wav` (the voice reading the standard sample text, to compare voices by ear).
`voice.yaml` files are committed. Audio (`*.wav`, a cloned voice's `source.*`) and html files
are git-ignored.

An engine profile in `config/engines.yaml` has a default voice (`qwen3-ru` → `ru-narrator`,
`silero-ru` → `silero-eugene`). A project picks another one with `voice:` in its
`project.yaml`. The voice has to match the engine: Qwen3 voices for `qwen3-*`, Silero
speakers for `silero-*`.

## Commands

```bash
uv run audiobook voices list                    # what's there
uv run audiobook voices compare --lang ru       # renders missing samples -> voices/listen-ru.html
uv run audiobook voices try ru-narrator         # (re)render sample.wav
uv run audiobook voices try ru-narrator --text "Любая фраза."   # -> try.wav
```

## Three kinds of voice

### Silero speaker
A built-in Silero speaker. Nothing to make; the library has all five: `silero-aidar`,
`silero-eugene` (male), `silero-baya`, `silero-kseniya`, `silero-xenia` (female).

```yaml
engine: silero
lang: ru
speaker: baya
description: Silero built-in female speaker.
```

### Qwen3 designed voice: from a text description
Qwen3 VoiceDesign makes a voice from a description, but every call invents a *new* voice. So
a designed voice is made once: VoiceDesign reads a fixed passage (`ref_text`) and saves it as
`ref.wav`, and everything after that clones `ref.wav`. Different seeds give different
voices for the same description, so you make several and keep the one you like:

```bash
uv run audiobook voices design calm-woman --lang ru -n 6 \
    --instruct "A calm adult woman, native Russian speaker, soft low voice, slow unhurried pace."
# -> voices/calm-woman/candidates/listen.html: per seed, the designed reference and a
#    cloned sample (the sample is what a book will actually sound like)
uv run audiobook voices save calm-woman 4 --description "Calm woman, soft and low"
```

Run `design` again with the same name and description to add seeds (`--seeds 7,8,9`). A
changed description starts over.

Writing the description (`--instruct`):
- Write it **in English**: the model follows English instructions best, even for a Russian voice.
- Say "native Russian speaker". Without it you may get an accent.
- Cover who it is (gender, rough age), pitch (low / mid / high), pace (slow / medium / brisk),
  mood (calm, warm, energetic, serious) and the use ("storyteller", "documentary narrator").
  Add "clear diction, no background noise".
- Small wording changes give a different voice. Keep the wording once you like a seed.

```yaml
engine: qwen3
lang: ru
description: Calm, warm adult male narrator, low-to-mid pitch.
ref_text: Добрый вечер. Сегодня я прочитаю вам ...   # exact words in ref.wav
design:              # how ref.wav was made; if ref.wav is deleted it is regenerated from this
  instruct: A calm, warm adult male narrator ...
  seed: 42
  language: Russian
```

### Qwen3 cloned voice: from a real recording
```bash
uv run audiobook voices clone my-voice ~/recordings/me.m4a --start 3 --end 15
```
- Use **5–20 s** of one person speaking naturally: no music, no noise, no other voices,
  no reverb. A good phone recording in a quiet room is enough. `--start/--end` (seconds)
  cut the piece out of a longer file. Any format ffmpeg reads works.
- `ref_text` has to match the clip **word for word**. Without `--transcript`, Whisper writes
  it; open `voice.yaml` and fix it (a clip cut mid-word: cut it elsewhere).
- The voice reads in the style of the clip: a calm recording gives a calm narrator.
- `ref.wav` is the only copy (git-ignored, can't be regenerated): back up the original.
- Only clone a voice you have the right to use.

```yaml
engine: qwen3
lang: ru
description: My own voice.
ref_text: Exact words spoken in ref.wav.
source: me.m4a
```

Changing a voice (its `ref.wav` or `voice.yaml`) re-renders that engine's audio in every project
that uses it: the render cache is keyed on the voice.

## In the app

- **Голоса** (Voices): the library. ▶ plays each voice's sample; «Изменить» renames it
  (`title:`, the name shown in the app; the directory name stays, since projects refer to
  it), edits the description, makes it the default for new projects, or deletes it (to
  `voices/.trash/`, refused while a project or an engine profile uses it).
- **Новый голос** (New voice) → «По описанию» (from a description): the same casting as
  `voices design`. One description gives 6 candidates (designed reference + the clone reading
  ordinary text), "more" adds seeds, stars mark favourites, and you keep one under a name. Each
  description is a session in `voices/.design/<id>/`, kept to come back to.
- **Новый голос** → «Из записи» (from a recording): the same as `voices clone`. Upload, pick
  the piece on the waveform, check Whisper's transcript word for word, name it. The original
  recording is kept as `voices/<name>/source.<ext>`.

## To another checkout or account

The audio is git-ignored, so a fresh clone has the committed `voice.yaml` files but no
`ref.wav`, and a designed voice without its `ref.wav` would be re-rolled: a different voice.
Move the audio as a zip (`docs/mac-app.md`):

```bash
uv run audiobook voices export -o voices.zip    # every voice with a ref.wav (--with-source)
uv run audiobook voices import voices.zip       # adds only the files missing here
```
