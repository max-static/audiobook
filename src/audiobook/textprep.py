"""Text preparation: paragraph splitting, ё restoration, stress marks.

Two independent knobs per engine profile:

stress (automatic, whole text, Russian only):
    none        unchanged
    yo          restore ё only, conservatively (never touches ambiguous forms like все/всё)

    No whole-text auto-stress: Qwen3 is garbled by U+0301 accents and reads '+' aloud, and
    stress placed on every word by a model is often wrong for homographs anyway. Only the
    curated homographs get marks (homographs.py).

marks (how *explicit* marks already in the source are rendered; source syntax is
'+' before the stressed vowel, e.g. 'сам зам+ок на двери'):
    strip   remove them (plain text)
    plus    keep '+'                 (Silero's native syntax)
    caps    uppercase stressed vowel ('замОк'; the only notation Qwen3 partly follows)
"""

from __future__ import annotations

import logging
import re
from typing import Literal

log = logging.getLogger(__name__)

StressMode = Literal["none", "yo"]
MarkMode = Literal["strip", "plus", "caps"]

COMBINING_ACUTE = "\u0301"
VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"

_BLANK_LINES = re.compile(r"\n\s*\n")
_WS = re.compile(r"\s+")
_PLUS_MARK = re.compile(rf"\+(?=[{VOWELS}])")
_WORD = re.compile(r"[А-Яа-яЁё]+")
# a word that may contain '+' marks, e.g. '+атлас', 'зам+ок'
_MARKED_WORD = re.compile(rf"(?:\+(?=[{VOWELS}]))?[А-Яа-яЁё]+(?:\+(?=[{VOWELS}])[А-Яа-яЁё]+)*")

# е-forms that are real words on their own: never turn them into ё automatically.
# Extend as you meet new ones (lowercase).
AMBIGUOUS_YO = frozenset({
    "все", "всем",  # все/всё, всем/всём
    "небо", "осел", "мел", "слез", "падеж", "лет", "узнаем", "совершенный", "совершенно",
    "берет", "плачем", "передохнем", "истекший",
})


def split_paragraphs(text: str) -> list[str]:
    """Split on blank lines; collapse whitespace inside each paragraph; drop empties.

    Lines starting with '#' are comments.
    """
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    paragraphs = (_WS.sub(" ", p).strip() for p in _BLANK_LINES.split("\n".join(lines)))
    return [p for p in paragraphs if p]


def strip_stress(text: str) -> str:
    """Remove stress marks in both notations."""
    return _PLUS_MARK.sub("", text.replace(COMBINING_ACUTE, ""))


def render_marks(text: str, mode: MarkMode) -> str:
    """Render explicit '+vowel' marks from the source in an engine's preferred notation."""
    if mode == "plus":
        return text
    if mode == "strip":
        return _PLUS_MARK.sub("", text)
    if mode == "caps":
        return re.sub(rf"\+([{VOWELS}])", lambda m: m.group(1).upper(), text)
    raise ValueError(f"unknown marks mode: {mode!r}")


def _only_yo_differences(plain: str, candidate: str) -> bool:
    return len(plain) == len(candidate) and all(
        a == b or (a == "е" and b == "ё") or (a == "Е" and b == "Ё")
        for a, b in zip(plain, candidate)
    )


def _apply_yo(marked_word: str, yo_word: str) -> str:
    """Copy ё positions from yo_word (no marks) into marked_word (may contain '+')."""
    out, it = [], iter(yo_word)
    for ch in marked_word:
        out.append(ch if ch == "+" else next(it))
    return "".join(out)


def restore_yo(text: str, stressor=None) -> str:
    """Restore ё using stressonnx, but only as е->ё substitutions on unambiguous words.

    Punctuation, explicit '+' marks and everything else in `text` are preserved;
    the stress model is used purely as a lookup.
    """
    if stressor is None:
        from stressonnx import stress as stressor  # lazy: model download on first use

    plain = _PLUS_MARK.sub("", text)
    guessed = strip_stress(stressor(plain, "ru"))
    plain_words = _WORD.findall(plain)
    guessed_words = _WORD.findall(guessed)
    if len(plain_words) != len(guessed_words):
        log.warning("ё restoration skipped (tokenization mismatch): %.60s…", text)
        return text

    replacements = iter(
        g if (p.lower() not in AMBIGUOUS_YO and p != g and _only_yo_differences(p, g)) else None
        for p, g in zip(plain_words, guessed_words)
    )

    def substitute(m: re.Match) -> str:
        yo_word = next(replacements)
        return _apply_yo(m.group(0), yo_word) if yo_word else m.group(0)

    return _MARKED_WORD.sub(substitute, text)


def prepare_text(text: str, lang: str, stress: StressMode = "none",
                 marks: MarkMode = "strip") -> str:
    """Apply an engine profile's text preparation. English text is left as is."""
    if lang != "ru":
        return text
    if stress == "yo":
        text = restore_yo(text)
    elif stress != "none":
        raise ValueError(f"unknown stress mode: {stress!r}")
    return render_marks(text, marks)
