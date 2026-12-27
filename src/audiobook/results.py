"""What `build` hands back: the CLI prints it; the web server stores it in the job state."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .errors import Note
from .render import RenderResult


@dataclass
class EngineResult:
    name: str                  # engine profile, e.g. qwen3-ru
    voice: str
    render: RenderResult
    wavs: list[Path]           # one per listen-page row: chapter wavs, or the delivery track
    audio_s: float
    output: Path | None = None  # the deliverable: <name>.<engine>.m4b / .wav (None: partial)
    lufs: float | None = None   # voice-over: measured loudness after export
    peak_limited: bool = False  # voice-over: gain was capped so peaks don't clip


@dataclass
class BuildResult:
    kind: str                  # audiobook | voiceover
    title: str
    lang: str
    prepared: Path             # text/ (audiobook) or text/script.prepared.txt (voice-over)
    notes: list[Note] = field(default_factory=list)
    chapters: int = 0          # audiobook: chapters in the source
    engines: dict[str, EngineResult] = field(default_factory=dict)  # empty after prep only
    listen_page: Path | None = None
