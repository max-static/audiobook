"""Paragraph -> TTS chunks on sentence boundaries.

Qwen3 gets ~200-400 chars per call (longer inputs drift; the 400-char test sentence was
fine). Silero gets one sentence per call: its homograph handling and its ~1000-char limit
both prefer short inputs, and we mark stress ourselves anyway.
"""

from __future__ import annotations

import re

SILERO_HARD_LIMIT = 800  # chars; Silero rejects ~1000+
_CLAUSE = re.compile(r"(?<=[,;:—–])\s+")


def sentences(text: str) -> list[str]:
    from razdel import sentenize

    return [s.text for s in sentenize(text)] or [text]


def _split_long(sentence: str, limit: int) -> list[str]:
    """Break an over-long sentence at clause punctuation into pieces of at most ~limit."""
    pieces, current = [], ""
    for clause in _CLAUSE.split(sentence):
        if current and len(current) + 1 + len(clause) > limit:
            pieces.append(current)
            current = clause
        else:
            current = f"{current} {clause}".strip()
    if current:
        pieces.append(current)
    return pieces


def chunk_paragraph(text: str, max_chars: int) -> list[str]:
    """max_chars <= 0: one sentence per chunk. Otherwise pack whole sentences greedily.

    A single sentence longer than 2 x max_chars (or the Silero limit) is split at commas.
    """
    limit = 2 * max_chars if max_chars > 0 else SILERO_HARD_LIMIT
    parts = [p for s in sentences(text)
             for p in (_split_long(s, limit // 2 or limit) if len(s) > limit else [s])]
    if max_chars <= 0:
        return parts
    chunks, current = [], ""
    for part in parts:
        if current and len(current) + 1 + len(part) > max_chars:
            chunks.append(current)
            current = part
        else:
            current = f"{current} {part}".strip()
    if current:
        chunks.append(current)
    return chunks
