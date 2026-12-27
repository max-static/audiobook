"""Listen and fix a voice-over, line by line: what the main screen shows
and the edits it makes. The web server calls this; the CLI equivalent is editing
text/script.prepared.txt by hand and re-running `build`.

    script = open_script(ws, project_dir)       # the project's engine (project.yaml)
    script.state()                              # lines, their takes, words, prep notes, timing
    script.edit_line(3, "Новый текст.")         # text/script.prepared.txt is rewritten
    script.set_stress(3, word=1, vowel=3)       # a '+' before that vowel
    script.set_pause(3, blank_after=2)
    script.render_line(3, transcriber)          # renders what's missing (+ QA)
    script.new_take(3)                          # another seed; becomes the chosen take
    script.pick_take(3, chunk=0, attempt=1)     # the user's pick wins over QA
    script.assemble()                           # track.wav + the delivery wav, seconds

The source of truth stays the files a CLI user edits (prepared text, qa.json); nothing here
keeps state of its own between calls. Lines are numbered from 0. A line is usually one chunk (one TTS call); a line
longer than the profile's chunk_chars has several, each with its own takes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .errors import BuildError
from .export import Exported, export_wav
from .homographs import Lexicon, load_lexicon
from .project import load_project_config
from .qa import ChunkCheck, Transcriber
from .render import Renderer
from .script import Line, parse_script, pause_after, render_script
from .stress import Word, set_reading, set_stress, words
from .voiceover import MANIFEST, PREP_INFO, PREPARED, settings
from .workspace import Workspace


@dataclass
class Take:
    attempt: int
    path: Path
    check: ChunkCheck | None  # Whisper's verdict, if transcribed
    flagged: bool = False     # that verdict: skipped / garbled words


@dataclass
class ChunkState:
    text: str
    takes: list[Take]
    chosen: int               # the take used in the track
    picked: bool              # chosen by the user (else by QA, or the first take)
    flagged: bool             # the chosen take failed QA (skipped / garbled words)

    @property
    def rendered(self) -> bool:
        return bool(self.takes)


@dataclass
class LineState:
    index: int
    text: str                 # '+' notation, as narrated
    blank_after: int          # 0 = plain line break; the pause follows from it
    pause_s: float            # pause after this line (0 for the last line: the tail follows)
    chunks: list[ChunkState]
    words: list[Word]
    prep: dict | None         # source text, what prep changed (numbers read), problems
    span: list[float] | None  # [start, end] seconds in the current track; None if stale

    @property
    def rendered(self) -> bool:
        return all(c.rendered for c in self.chunks)

    @property
    def flagged(self) -> bool:
        return any(c.flagged for c in self.chunks)


@dataclass
class ScriptState:
    engine: str
    voice: str
    lines: list[LineState]
    track: Path | None        # the delivery wav, if assembled
    track_stale: bool         # lines/takes/pauses changed since: assemble() to update
    can_retake: bool          # the engine takes seeds (Qwen3 yes, Silero no)
    pauses: dict = field(default_factory=dict)  # line + blank_lines choices, seconds


def open_script(ws: Workspace, project_dir: Path, engine: str | None = None) -> VoiceoverScript:
    from .build import select_profiles

    cfg = load_project_config(project_dir)
    if cfg.kind != "voiceover":
        raise BuildError(f"{project_dir}: not a voice-over project", "not_voiceover")
    prepared = project_dir / "text" / PREPARED
    manifest_path = project_dir / MANIFEST
    if not prepared.exists() or not manifest_path.exists():
        raise BuildError(f"{project_dir}: not prepared yet; build it first", "not_prepared")
    lang = json.loads(manifest_path.read_text("utf-8"))["lang"]
    profiles = select_profiles(ws.config, ws.base_dir, lang,
                               [engine] if engine else cfg.engines, cfg.voice)
    if len(profiles) > 1:
        raise BuildError(f"{project_dir}: several engines ({', '.join(profiles)}); name one",
                         "engine_required", engines=list(profiles))
    (name, profile), = profiles.items()
    pauses, output = settings(ws.config, cfg)
    return VoiceoverScript(ws, project_dir, name, profile, pauses, output)


class VoiceoverScript:
    def __init__(self, ws: Workspace, project_dir: Path, engine: str, profile: dict,
                 pauses: dict, output: dict):
        self.ws = ws
        self.dir = project_dir
        self.engine = engine
        self.profile = profile
        self.pauses = pauses
        self.output = output
        self.prepared = project_dir / "text" / PREPARED
        self.renderer = Renderer(engine, profile, ws.base_dir, project_dir)
        raw = self.prepared.read_text(encoding="utf-8")
        # keep the prepared file's '#' header (where it came from, what '+' means); comments
        # further down are dropped on save (parse_script ignores them anyway)
        header = []
        for ln in raw.splitlines(keepends=True):
            if not ln.startswith("#"):
                break
            header.append(ln)
        self._header = "".join(header)
        self.lines = parse_script(raw)
        info = project_dir / "text" / PREP_INFO
        self._prep = json.loads(info.read_text("utf-8")) if info.exists() else []
        self._lexicon: Lexicon | None = None

    @property
    def lexicon(self) -> Lexicon:
        if self._lexicon is None:
            self._lexicon = load_lexicon() if self.profile["lang"] == "ru" else {}
        return self._lexicon

    @property
    def _max_cer(self) -> float:
        return float(self.ws.config.get("qa", {}).get("max_cer", 0.1))

    @property
    def delivery(self) -> Path:
        return self.dir / f"{self.dir.resolve().name}.{self.engine}.wav"

    # ------------------------------------------------------------------ reading

    def _line(self, index: int) -> Line:
        if not 0 <= index < len(self.lines):
            raise BuildError(f"no line {index} (script has {len(self.lines)})", "no_line",
                             line=index)
        return self.lines[index]

    def _chunk_text(self, index: int, chunk: int) -> str:
        chunks = self.renderer.chunks(self._line(index).text)
        if not 0 <= chunk < len(chunks):
            raise BuildError(f"line {index} has {len(chunks)} parts", "no_chunk", line=index,
                             chunk=chunk)
        return chunks[chunk]

    def _chunk_state(self, text: str) -> ChunkState:
        r = self.renderer
        entry = r.qa.get(r.key(text)) or {}
        takes = []
        for n in r.takes(text):
            check = r.take_check(text, n)
            takes.append(Take(n, r.path(text, n), check, bool(check and check.bad(self._max_cer))))
        chosen = r.chosen_attempt(text)
        return ChunkState(text, takes, chosen, "picked" in entry,
                          any(tk.flagged for tk in takes if tk.attempt == chosen))

    def _track_info(self) -> dict | None:
        path = self.renderer.dir / "track.json"
        return json.loads(path.read_text("utf-8")) if path.exists() else None

    def track_stale(self) -> bool:
        info = self._track_info()
        if info is None or not self.delivery.exists():
            return True
        # an edited line's chunks have new keys, a new pick a new file name: both change it
        recipe = self.renderer.track_recipe(self.lines, self.pauses)
        return {k: info.get(k) for k in recipe} != recipe

    def line_state(self, index: int, spans: list | None = None) -> LineState:
        line = self._line(index)
        last = index == len(self.lines) - 1
        prep = self._prep[index] if index < len(self._prep) else None
        return LineState(index, line.text, line.blank_after,
                         0.0 if last else pause_after(line, self.pauses),
                         [self._chunk_state(t) for t in self.renderer.chunks(line.text)],
                         words(line.text, self.lexicon), prep,
                         spans[index] if spans and index < len(spans) else None)

    def state(self) -> ScriptState:
        stale = self.track_stale()
        info = self._track_info()
        spans = None if stale or info is None else info.get("spans")
        return ScriptState(self.engine, self.profile["voice"],
                           [self.line_state(i, spans) for i in range(len(self.lines))],
                           self.delivery if self.delivery.exists() else None, stale,
                           self.renderer.seedable,
                           {"line": self.pauses["line"],
                            "blank_lines": list(self.pauses["blank_lines"])})

    # ------------------------------------------------------------------ text edits

    def _save(self) -> None:
        self.prepared.write_text(self._header + ("\n" if self._header else "")
                                 + render_script(self.lines), encoding="utf-8")

    def edit_line(self, index: int, text: str) -> LineState:
        """New text for a line (not rendered yet: render_line). A line break inside would be
        a new line with its own pause, so whitespace is collapsed."""
        clean = " ".join(text.split())
        if not clean:
            raise BuildError("a line can't be empty", "empty_line", line=index)
        self._line(index).text = clean
        self._save()
        return self.line_state(index)

    def set_stress(self, index: int, word: int, vowel: int | None) -> LineState:
        try:
            text = set_stress(self._line(index).text, word, vowel)
        except ValueError as e:
            raise BuildError(str(e), "bad_stress", line=index, word=word) from None
        return self.edit_line(index, text)

    def set_reading(self, index: int, word: int, reading: int) -> LineState:
        """Pick one of a homograph's readings (за́мок / замо́к)."""
        try:
            text = set_reading(self._line(index).text, word, reading, self.lexicon)
        except ValueError as e:
            raise BuildError(str(e), "bad_stress", line=index, word=word) from None
        return self.edit_line(index, text)

    def set_pause(self, index: int, blank_after: int) -> LineState:
        """Pause after a line = how many blank lines follow it (0 = just a line break)."""
        if not 0 <= blank_after <= len(self.pauses["blank_lines"]):
            raise BuildError(f"blank_after must be 0-{len(self.pauses['blank_lines'])}",
                             "bad_pause", line=index)
        self._line(index).blank_after = blank_after
        self._save()
        return self.line_state(index)

    # ------------------------------------------------------------------ audio

    def render_line(self, index: int, transcriber: Transcriber | None = None) -> LineState:
        """Render the line's chunks that have no take yet; with a transcriber, QA them the way
        a build does (re-rolls for bad chunks, a user's pick is final)."""
        qa = self.ws.config.get("qa", {})
        for text in self.renderer.chunks(self._line(index).text):
            if not self.renderer.takes(text):
                self.renderer.render(text)
            if transcriber:
                self.renderer.check(text, transcriber, float(qa.get("max_cer", 0.1)),
                                    int(qa.get("rerolls", 2)))
        self.renderer.save_qa()
        return self.line_state(index)

    def new_take(self, index: int, chunk: int = 0, transcriber: Transcriber | None = None,
                 pick: bool = True) -> LineState:
        """Another reading of the same text with a new seed. It becomes the chosen take
        (`pick`): the user asked for it because the old one sounded wrong; the old takes stay
        to compare and switch back to."""
        if not self.renderer.seedable:
            raise BuildError(f"{self.engine} reads the same text the same way every time",
                             "no_retake", engine=self.engine)
        text = self._chunk_text(index, chunk)
        attempt = self.renderer.new_take(text)
        if transcriber:
            self.renderer.transcribe_take(text, attempt, transcriber)
        if pick:
            self.renderer.pick(text, attempt)
        return self.line_state(index)

    def pick_take(self, index: int, chunk: int, attempt: int) -> LineState:
        text = self._chunk_text(index, chunk)
        if attempt not in self.renderer.takes(text):
            raise BuildError(f"line {index} has no take {attempt}", "no_take", line=index,
                             attempt=attempt)
        self.renderer.pick(text, attempt)
        return self.line_state(index)

    def assemble(self) -> Exported:
        """track.wav from the chosen takes + the delivery wav. Every line must be rendered."""
        missing = [i for i, line in enumerate(self.lines)
                   if not all(self.renderer.takes(t) for t in self.renderer.chunks(line.text))]
        if missing:
            raise BuildError(f"lines not rendered yet: {missing}", "lines_not_rendered",
                             lines=missing)
        track = self.renderer.assemble_track(self.lines, self.pauses)
        return export_wav(track, self.delivery, **self.output)
