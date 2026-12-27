# Roadmap

Status (2026-12-27): **feature-complete for now.** The app makes voice-overs and audiobooks,
listen and fix works for voice-overs, voices are made from a description or a recording, and
it runs from the Dock. Further changes and fixes are separate items below. How it fits
together: `docs/ARCHITECTURE.md`.

## Done

- **Prep**: LLM normalization of numbers and abbreviations, value-checked
  by code with one repair round; curated homographs (`data/homographs.yaml`, 39 clusters,
  152 forms), where the LLM picks a gloss and code places the `+`. In-process LLM (mlx-lm),
  LM Studio optional.
- **Pipeline**: `audiobook build`: docx / md / txt → chapters → prep → chunks
  → cached TTS per engine → Whisper QA with seed re-rolls → M4B (chapters, -18 LUFS), or for
  a voice-over one WAV (48 kHz / 24-bit / mono, -18 LUFS). Edit the prepared text and only
  the changed chunks re-render.
- **Voice library**: Qwen3 designed and cloned voices, Silero speakers; display names,
  default voice, delete to trash; export / import between checkouts.
- **Web app**: projects, build progress and queue,
  listen and fix for voice-overs (takes, stress, homograph readings, text, pauses), voice
  designer, voice from a recording, RU / EN interface. The pipeline is a library under both
  the CLI and the JSON API.
- **Mac app** (`docs/mac-app.md`): Dock applet, start / stop / restart, models unloaded when
  idle, reload banner after an update, a second macOS account that follows a shared repo.

## Open questions (by ear, or a decision)

- **Engine for Russian**: Silero or Qwen3. Both read the prepared page with no stress
  errors heard and no preference yet, so `audiobook build` renders both by default (the app
  picks the engine from the voice).
- **Voice-over pauses**: are the lengths right (0.4 s line, 0.7 / 1.5 / 3 s for 1 / 2 / 3+
  blank lines) on a real script?
- **Markers** in voice-over WAVs (parked): a marker at every paragraph start, named with its
  first words, so Audition / Premiere can jump between paragraphs. Which format both editors
  read is still to be tested.
- **Grammatical homographs** (рУки / рукИ, слОва / словА) aren't handled: do the engines get
  them wrong often enough to matter?

## Next

1. **First-launch and missing states in the app**: the first build downloads ~10 GB of models
   with nothing on the page to show it; also a missing ffmpeg and a full disk. Matters most
   for the second account.
2. **Listen and fix for audiobooks**: chapters in the same screen (the pieces exist:
   `Renderer` takes and picks, `stress.py`); today an audiobook only builds and downloads.
3. **A real book** end to end: what breaks at book length (time, memory, review
   size).

## Later / ideas

- EPUB ingest (spine / TOC → chapters).
- English prep: normalization only, no homographs (today English text goes to TTS as is).
- Qwen3 `batch_generate` (~4× throughput at batch 4) for books.
- Homographs: grow the lexicon from real texts (`audiobook-homographs scan`); pass the
  paragraph to the LLM when one sentence is ambiguous; ё-homographs (все / всё) via RUAccent's
  `yo_homographs.json.gz` and the same gloss trick.
- Decimals and fractions aren't value-checked (false ⚠).
- Voice-over scripts in Markdown, if txt + blank lines stops being enough (explicit pauses?).
- Delivery styles per voice (calm / energetic) as separately designed voices.
- Dialogue: separate voices per speaker, only if wanted.
- A bigger prep model if 9B stays weak (prep runs apart from TTS, so a ~30B 4-bit model fits).
- Untested Russian-capable TTS models (Chatterbox v3, VoxCPM2, OmniVoice).
