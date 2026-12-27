"""Progress reporting for long work (prep, render, QA, voice design).

The pipeline wraps each loop in `progress.track(stage, items, label)`; the base class just
iterates. The CLI subclass draws click progress bars; the web server's records the stage and
counts in the job state. Stages: prep, render, check, design, sample.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TypeVar

from .errors import Note

T = TypeVar("T")


class Progress:
    def track(self, stage: str, items: Iterable[T], label: str | None = None) -> Iterator[T]:
        items = list(items)
        self.on_stage(stage, len(items), label or stage)
        for done, item in enumerate(items):
            yield item
            self.on_step(stage, done + 1, len(items))

    def on_stage(self, stage: str, total: int, label: str) -> None:
        pass

    def on_step(self, stage: str, done: int, total: int) -> None:
        pass

    def note(self, note: Note) -> None:
        """Something to tell the user mid-run (results come back from the call instead)."""


SILENT = Progress()
