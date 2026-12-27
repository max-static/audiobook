# Projects

Everything about one audiobook or voice-over lives in its own folder under `projects/`
(git-ignored: your texts and all generated audio):

```
projects/my-story/
  source.txt          the text: exactly one source.<txt|md|docx> (none or several is an error)
  project.yaml        optional settings (below)
  text/               prepared text + review: what gets narrated, edit it here
  audio/<engine>/     render cache, QA results, assembled audio
  my-story.<engine>.wav | .m4b
  listen.html         every engine's result + the chunks Whisper flagged
```

```bash
mkdir -p projects/my-story && cp ~/texts/story.txt projects/my-story/source.txt
uv run audiobook build my-story               # prep LLM runs in-process (mlx-lm)
uv run audiobook build my-story --prep-only   # stop after prep, read text/*.review.md first
```

Examples to copy: `examples/voiceover/` (source + project.yaml) and `examples/audiobook/`.

```bash
cp -r examples/voiceover projects/demo && uv run audiobook build demo
```

## project.yaml

All keys are optional. A key that doesn't exist (say, a typo like `voise:`) is an error rather
than being silently ignored.

| key | default | meaning |
|---|---|---|
| `kind` | `audiobook` | `audiobook` (chapters → M4B) or `voiceover` (one WAV track) |
| `engine` | every engine for the text's language | an engine profile from `config/engines.yaml` (`qwen3-ru`, `silero-ru`, `qwen3-en`), or a list of them. Each one renders separately: two engines give two files. `-e` on the command line overrides it |
| `voice` | each engine's default | a voice from the library (`uv run audiobook voices list`, `voices/README.md`). It must fit the engine: Qwen3 voices for `qwen3-*`, `silero-*` speakers for `silero-ru`. Without `engine`, the voice picks it |
| `title`, `author` | from the document | audiobook metadata; `--title`/`--author` override |
| `cover` | none | audiobook cover image, relative to the project folder |
| `pauses` | `config/engines.yaml` → `voiceover.pauses` | voice-over only; override single keys |
| `output` | `config/engines.yaml` → `voiceover.output` | voice-over only; override single keys |

To compare two voices or engines on the same text, make two projects with the same source.
Renders are cached per engine + voice + text, so switching back and forth costs nothing after
the first run.

## Voice-over projects

`kind: voiceover` reads `source.txt` (plain text; markdown comes later if needed). It is read
line by line. **Line breaks set the pauses**, so paragraph boundaries are easy to spot in the
editor's waveform:

```
Осенью в деревне становилось тихо.          ┐ one line break: short pause (line, 0.4 s)
Дачники разъезжались,                       │
и по вечерам было слышно только ветер.      ┘
                                              1 blank line: paragraph pause (0.7 s)
Старый замок на воротах давно заржавел.
Дед обещал его сменить ещё в 2019 году.
                                              2 blank lines: longer pause (1.5 s)

Прошло пять лет.                              3 or more blank lines: 3 s
```

Each TTS clip also starts and ends with a little silence of its own, so a measured gap comes
out longer than the setting (about 0.25 s longer with Silero). Sentences on one line get
`sentence` (0.25 s) between them. All values are in `config/engines.yaml` → `voiceover.pauses`,
or per project:

```yaml
pauses:
  line: 0.3
  blank_lines: [0.8, 2.0, 4.0]   # after 1, 2, 3+ blank lines
  lead: 0.5                      # silence at the start
  tail: 1.0                      # and at the end
```

In the app, **One sentence per line** (under the text box of a new voice-over) breaks a pasted
text after each . ! ? … that is followed by a capital, a digit, a quote or a dash: each sentence
becomes its own line, to re-read and fix separately, with the `line` pause between them instead
of `sentence`. Abbreviations like «т. е.» and initials (А. С.) are left alone; English "Mr."
is not, so check the result.

Every line is read on its own. The model doesn't see the next line, so a sentence broken
across two lines is read with a slight pause where the break is. That's how the line break is
meant to sound.

Prep (numbers → words, homograph stress) works as for audiobooks and writes
`text/script.prepared.txt` with **the same line layout** as `source.txt`. Fix words, add `+`
before a stressed vowel, or change blank lines there and run `build` again: only changed lines
re-render. If you change `source.txt` itself, prep runs again and your edited prepared file is
kept as `script.prepared.txt.bak`.

### The output file

`projects/<name>/<name>.<engine>.wav` is made for importing into Premiere, Final Cut or
Audition:

- **WAV, 48 kHz, 24-bit, mono**: the standard for video. WAV is uncompressed, so nothing is
  lost before your own processing. A mono voice sits in the center of the mix.
- **Loudness about -18 LUFS, peaks ≤ -1.5 dBTP**, set with one plain volume change. Nothing
  else changes the dynamics (no compression, no limiter), so the voice arrives as rendered and
  your processing in Audition works on the original. The usual chain is EQ → compression →
  master the whole video to **-14 LUFS**, YouTube's playback level.
  TTS speech has sharp peaks, so the peak limit sometimes stops the gain a little short of
  -18. `build` prints the loudness actually reached.

Settings: `config/engines.yaml` → `voiceover.output` (`sample_rate`, `bit_depth` 16/24,
`loudness`, `true_peak`), or per project under `output:`.

Not done yet: markers at paragraph starts. For now the pauses mark the
boundaries.
