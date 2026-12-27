"""Words of a line and their stress, for the listen-and-fix screen: a homograph shows its
readings as buttons (за́мок / замо́к), any word can have its stressed vowel set by a click.

The stored notation stays '+' before the stressed vowel (the user never types it); this
module only reads and rewrites it. Positions are indexes into the word's letters (no '+').
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .homographs import Lexicon, apply_variant

VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"
# a Russian word, possibly with one '+' before a vowel (also at its start: "+Устали")
_WORD = re.compile(rf"(?:\+(?=[{VOWELS}]))?[А-Яа-яЁё]+(?:\+(?=[{VOWELS}])[А-Яа-яЁё]+)*")


@dataclass
class Reading:
    """One reading of a homograph: what it means and where its stress is."""

    gloss: str
    stress: int      # vowel position in the word
    word: str        # the word as it would be written with this reading ('+' notation)


@dataclass
class Word:
    index: int       # n-th Russian word of the line
    start: int       # span in the line text, '+' included
    end: int
    letters: str     # without '+'
    stress: int | None             # marked stressed vowel, None = the engine decides
    vowels: list[int]              # positions a click may stress
    readings: list[Reading] = field(default_factory=list)  # homograph: >= 2, else empty

    @property
    def chosen_reading(self) -> int | None:
        """Which reading the current mark matches (prep's or the user's choice)."""
        for i, r in enumerate(self.readings):
            if r.stress == self.stress:
                return i
        return None


def words(text: str, lexicon: Lexicon | None = None) -> list[Word]:
    found = []
    for i, m in enumerate(_WORD.finditer(text)):
        marked = m.group(0)
        letters = marked.replace("+", "")
        plus = marked.find("+")
        readings = []
        for option in (lexicon or {}).get(letters.lower(), []):
            readings.append(Reading(option.gloss, option.stressed.find("+"),
                                    apply_variant(letters, option.stressed)))
        found.append(Word(i, m.start(), m.end(), letters, plus if plus >= 0 else None,
                          [j for j, ch in enumerate(letters) if ch in VOWELS], readings))
    return found


def _word(text: str, index: int, lexicon: Lexicon | None = None) -> Word:
    found = words(text, lexicon)
    if not 0 <= index < len(found):
        raise ValueError(f"no word {index} in {text!r} ({len(found)} words)")
    return found[index]


def set_stress(text: str, index: int, vowel: int | None) -> str:
    """Mark `vowel` (a position in the word's letters) as stressed; None removes the mark."""
    w = _word(text, index)
    if vowel is not None and vowel not in w.vowels:
        raise ValueError(f"{w.letters!r}: position {vowel} is not a vowel")
    marked = w.letters if vowel is None else w.letters[:vowel] + "+" + w.letters[vowel:]
    return text[:w.start] + marked + text[w.end:]


def set_reading(text: str, index: int, reading: int, lexicon: Lexicon) -> str:
    """Choose a homograph reading for word `index` (also restores its ё, if the reading
    has one)."""
    w = _word(text, index, lexicon)
    if not 0 <= reading < len(w.readings):
        raise ValueError(f"{w.letters!r}: no reading {reading}")
    return text[:w.start] + w.readings[reading].word + text[w.end:]
