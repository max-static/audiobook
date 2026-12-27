"""Automatic QA: transcribe generated audio with Whisper and compute CER.

CER catches skipped / repeated / garbled words and mangled numbers. It can NOT
catch wrong stress (замо́к vs за́мок transcribe identically) - you still have
to listen for that.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_WS = re.compile(r"\s+")


def normalize_for_cer(text: str) -> str:
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")  # stress marks, ё->е
    text = unicodedata.normalize("NFC", text).lower().replace("+", "")
    text = _PUNCT.sub(" ", text)
    return _WS.sub(" ", text).strip()


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    ref, hyp = normalize_for_cer(reference), normalize_for_cer(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return levenshtein(ref, hyp) / len(ref)


class Transcriber:
    """Whisper via mlx-audio. Loaded lazily, one instance per run."""

    def __init__(self, model_id: str):
        self.model_id = model_id
        self._model = None

    def transcribe(self, path: Path, lang: str) -> str:
        if self._model is None:
            from mlx_audio.stt.utils import load

            self._model = load(self.model_id)
        try:
            result = self._model.generate(str(path), language=lang)
        except TypeError:
            result = self._model.generate(str(path))
        return getattr(result, "text", str(result)).strip()


_NUMBER_TOKEN = re.compile(r"\d+|[А-Яа-яЁё+]+|[^\s]", re.UNICODE)


def strip_numbers(text: str) -> str:
    """Drop digits and Russian number words, so "42" and "сорок два" don't count as errors."""
    from .numerals import lookup

    return " ".join(t for t in _NUMBER_TOKEN.findall(text)
                    if not t[0].isdigit() and not (t[0].isalpha() and lookup(t)))


@dataclass
class ChunkCheck:
    cer: float  # with numbers removed from both sides
    numbers_ok: bool  # same number values in the same order (Whisper writes digits)
    transcript: str

    def bad(self, max_cer: float) -> bool:
        return self.cer > max_cer or not self.numbers_ok

    def rank(self) -> tuple[bool, float]:
        """Sort key: number errors first, then CER (lower is better)."""
        return (not self.numbers_ok, self.cer)


def check_chunk(reference: str, transcript: str) -> ChunkCheck:
    from .numerals import numbers

    return ChunkCheck(
        cer=cer(strip_numbers(reference), strip_numbers(transcript)),
        numbers_ok=[n for n in numbers(reference) if n] == [n for n in numbers(transcript) if n],
        transcript=transcript,
    )
