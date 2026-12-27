"""Prepared chapter text -> audio for one engine profile: chunk cache, QA re-rolls, assembly.

Layout under <book out>/audio/<profile>/:
    chunks/<key>.wav   one TTS call; key = sha(profile, voice wav, text sent to TTS, attempt)
    qa.json            per chunk: Whisper transcript + check for each attempt, the attempt QA
                       chose, and `picked`: the take the user chose by ear (wins over QA)
    chNN.wav           assembled chapter (audiobook)
    track.wav          assembled script (voice-over), before export to the delivery wav
    track.json         what track.wav was assembled from + where each line starts and ends

Editing a paragraph in *.prepared.txt changes only its chunks' keys, so only they re-render
(the fix loop). Switching or tweaking an engine changes its fingerprint and nothing else.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from .audio import join, save_wav, silence
from .chunking import chunk_paragraph
from .engines import QwenDesignedVoiceEngine, build_engine
from .progress import SILENT, Progress
from .qa import ChunkCheck, Transcriber, check_chunk
from .script import Line, pause_after
from .textprep import prepare_text

log = logging.getLogger(__name__)

SEED_STEP = 1000  # attempt n uses seed + n * SEED_STEP


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Renderer:
    def __init__(self, name: str, profile: dict, base_dir: Path, book_dir: Path):
        self.name = name
        self.profile = profile
        self.lang = profile["lang"]
        self.chunk_chars = int(profile.get("chunk_chars", 300))
        self.engine = build_engine(profile, base_dir)
        self.base_seed = profile.get("seed")
        self.dir = book_dir / "audio" / name
        self.qa_path = self.dir / "qa.json"
        self.qa: dict[str, dict] = (json.loads(self.qa_path.read_text("utf-8"))
                                    if self.qa_path.exists() else {})
        self._fingerprint: str | None = None

    # ------------------------------------------------------------------ chunks

    @property
    def seedable(self) -> bool:
        return self.base_seed is not None and hasattr(self.engine, "seed")

    def chunks(self, paragraph: str) -> list[str]:
        return chunk_paragraph(paragraph, self.chunk_chars)

    def tts_text(self, text: str) -> str:
        return prepare_text(text, self.lang, self.profile.get("stress", "none"),
                            self.profile.get("marks", "strip"))

    def fingerprint(self) -> str:
        if self._fingerprint is None:
            voice = b""
            if isinstance(self.engine, QwenDesignedVoiceEngine):
                self.engine.ensure_voice()  # designs it on first use
                voice = self.engine.voice_file.read_bytes()
            profile = {k: v for k, v in self.profile.items() if k != "chunk_chars"}
            self._fingerprint = _sha(json.dumps(profile, sort_keys=True, ensure_ascii=False)
                                     .encode() + _sha(voice).encode())
        return self._fingerprint

    def key(self, text: str, attempt: int = 0) -> str:
        payload = f"{self.fingerprint()}\n{self.tts_text(text)}\n{attempt}"
        return _sha(payload.encode())[:20]

    def path(self, text: str, attempt: int = 0) -> Path:
        return self.dir / "chunks" / f"{self.key(text, attempt)}.wav"

    def render(self, text: str, attempt: int = 0) -> Path:
        """Synthesize one chunk unless cached."""
        path = self.path(text, attempt)
        if path.exists():
            return path
        if attempt and not self.seedable:
            raise ValueError(f"{self.name}: engine has no seed, can't re-roll")
        if self.seedable:
            self.engine.seed = self.base_seed + attempt * SEED_STEP
        audio = self.engine.synthesize(self.tts_text(text))
        save_wav(path, audio, self.engine.sample_rate)
        return path

    def chosen_attempt(self, text: str) -> int:
        """The user's pick, else QA's choice, else the first take."""
        entry = self.qa.get(self.key(text)) or {}
        return entry.get("picked", entry.get("chosen", 0))

    def chosen(self, text: str) -> Path:
        return self.path(text, self.chosen_attempt(text))

    # ------------------------------------------------------------------ takes (listen and fix)

    def takes(self, text: str) -> list[int]:
        """Attempts rendered so far. They are contiguous from 0: QA re-rolls and new takes
        always add the next one."""
        n = 0
        while self.path(text, n).exists():
            n += 1
        return list(range(n))

    def new_take(self, text: str) -> int:
        """Render the next attempt (a new seed) and return its number. The first take needs
        no seed; later ones do (Silero has none: same text, same audio)."""
        attempt = len(self.takes(text))
        self.render(text, attempt)
        return attempt

    def pick(self, text: str, attempt: int) -> None:
        """The user chose this take by ear: it is used from now on, QA no longer re-picks."""
        if attempt not in self.takes(text):
            raise ValueError(f"{self.name}: no take {attempt} of {text!r}")
        entry = self.qa.setdefault(self.key(text), {"text": text, "attempts": {}})
        entry["picked"] = attempt
        self.save_qa()

    def take_check(self, text: str, attempt: int) -> ChunkCheck | None:
        """Whisper's verdict on one take, if it was transcribed."""
        entry = self.qa.get(self.key(text)) or {}
        found = entry.get("attempts", {}).get(str(attempt))
        return ChunkCheck(**found) if found else None

    def transcribe_take(self, text: str, attempt: int, transcriber: Transcriber) -> ChunkCheck:
        entry = self.qa.setdefault(self.key(text), {"text": text, "attempts": {}})
        sid = str(attempt)
        if sid not in entry["attempts"]:
            transcript = transcriber.transcribe(self.path(text, attempt), self.lang)
            entry["attempts"][sid] = asdict(check_chunk(text, transcript))
            self.save_qa()
        return ChunkCheck(**entry["attempts"][sid])

    # ------------------------------------------------------------------ QA

    def check(self, text: str, transcriber: Transcriber, max_cer: float,
              rerolls: int) -> ChunkCheck:
        """Transcribe attempt 0; while bad, try new seeds. Remember the best attempt.

        A take the user picked by ear is final: it is transcribed (so the UI can show
        Whisper's verdict) but never re-rolled or replaced."""
        entry = self.qa.setdefault(self.key(text), {"text": text, "attempts": {}})
        entry["text"] = text
        if "picked" in entry:
            picked = entry["picked"]
            if str(picked) not in entry["attempts"]:
                transcript = transcriber.transcribe(self.path(text, picked), self.lang)
                entry["attempts"][str(picked)] = asdict(check_chunk(text, transcript))
            return ChunkCheck(**entry["attempts"][str(picked)])
        tries = 1 + (rerolls if self.seedable else 0)
        for attempt in range(tries):
            sid = str(attempt)
            if sid not in entry["attempts"]:
                wav = self.render(text, attempt)
                transcript = transcriber.transcribe(wav, self.lang)
                entry["attempts"][sid] = asdict(check_chunk(text, transcript))
            if not ChunkCheck(**entry["attempts"][sid]).bad(max_cer):
                break
        best = min(entry["attempts"], key=lambda a: ChunkCheck(**entry["attempts"][a]).rank())
        entry["chosen"] = int(best)
        return ChunkCheck(**entry["attempts"][best])

    def save_qa(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.qa_path.write_text(json.dumps(self.qa, ensure_ascii=False, indent=1), "utf-8")

    # ------------------------------------------------------------------ assembly

    def _load(self, paragraphs: list[str], what: str) -> tuple[list[list[np.ndarray]], int]:
        """Chosen chunk audio per paragraph, and the sample rate."""
        sr = None
        blocks = []
        for paragraph in paragraphs:
            parts = []
            for text in self.chunks(paragraph):
                audio, sr_ = sf.read(str(self.chosen(text)), dtype="float32")
                if sr and sr_ != sr:
                    raise ValueError(f"{self.name}: mixed sample rates {sr} / {sr_}")
                sr = sr_
                parts.append(audio)
            blocks.append(parts)
        if sr is None:
            raise ValueError(f"{self.name}: {what} has no audio")
        return blocks, sr

    def assemble(self, number: int, paragraphs: list[str], has_title: bool,
                 pauses: dict[str, float]) -> Path:
        """Chapter wav: lead, paragraphs (chunks joined by sentence gaps), tail."""
        blocks, sr = self._load(paragraphs, f"chapter {number}")
        out = [silence(pauses["chapter_lead"], sr)]
        for i, parts in enumerate(blocks):
            if i:
                gap = pauses["title"] if i == 1 and has_title else pauses["paragraph"]
                out.append(silence(gap, sr))
            out.append(join(parts, sr, pauses["sentence"]))
        out.append(silence(pauses["chapter_tail"], sr))
        path = self.dir / f"ch{number:02d}.wav"
        save_wav(path, np.concatenate(out), sr)
        return path

    def track_recipe(self, lines: list[Line], pauses: dict) -> dict:
        """What a track assembled now would be made of: compare with track.json's to know
        whether track.wav is stale (a line edited, a take picked, a pause changed)."""
        return {"lines": [{"text": line.text, "blank_after": line.blank_after,
                           "chunks": [self.chosen(t).name for t in self.chunks(line.text)]}
                          for line in lines],
                "pauses": pauses}

    def assemble_track(self, lines: list[Line], pauses: dict) -> Path:
        """Voice-over wav: lead, lines with the pause each one's line breaks ask for, tail.
        track.json records the recipe and each line's [start, end] in seconds, so a player
        can follow along line by line."""
        blocks, sr = self._load([line.text for line in lines], "the script")
        out = [silence(pauses["lead"], sr)]
        spans = []
        at = len(out[0])
        for i, (line, parts) in enumerate(zip(lines, blocks)):
            if i:
                gap = silence(pause_after(lines[i - 1], pauses), sr)
                out.append(gap)
                at += len(gap)
            audio = join(parts, sr, pauses["sentence"])
            out.append(audio)
            spans.append([round(at / sr, 3), round((at + len(audio)) / sr, 3)])
            at += len(audio)
        out.append(silence(pauses["tail"], sr))
        path = self.dir / "track.wav"
        save_wav(path, np.concatenate(out), sr)
        recipe = self.track_recipe(lines, pauses) | {"spans": spans}
        (self.dir / "track.json").write_text(json.dumps(recipe, ensure_ascii=False, indent=1),
                                             "utf-8")
        return path


@dataclass
class RenderResult:
    renderer: Renderer
    flagged: list[tuple[str, ChunkCheck]]  # chunks QA still finds bad after the re-rolls
    render_s: float
    rendered: int                          # chunks synthesized now (the rest were cached)
    chunks: int


def render_all(renderer: Renderer, texts: list[str], transcriber: Transcriber | None,
               qa: dict, progress: Progress = SILENT) -> RenderResult:
    """Render missing chunks, then (with a transcriber) QA + re-roll every chunk."""
    texts = list(dict.fromkeys(texts))
    todo = [t for t in texts if not renderer.path(t).exists()]
    started = time.monotonic()
    for text in progress.track("render", todo, f"{renderer.name}: {len(todo)}/{len(texts)} "
                               "chunks to render"):
        renderer.render(text)
    render_s = time.monotonic() - started

    flagged: list[tuple[str, ChunkCheck]] = []
    if transcriber:
        max_cer, rerolls = float(qa.get("max_cer", 0.1)), int(qa.get("rerolls", 2))
        for i, text in enumerate(progress.track("check", texts, f"{renderer.name}: QA")):
            check = renderer.check(text, transcriber, max_cer, rerolls)
            if check.bad(max_cer):
                flagged.append((text, check))
            if i % 20 == 0:
                renderer.save_qa()
        renderer.save_qa()
    return RenderResult(renderer, flagged, render_s, len(todo), len(texts))
