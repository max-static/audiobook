"""Homograph stress via a curated lexicon + LLM choice of *meaning*.

History:
- An LLM asked to *place* '+' in free text got the meaning right but the vowel wrong
  ("много б+елка"): it sees tokens, not letters.
- With RUAccent's full dictionary as multiple choice over stressed spellings
  ("1) зАмок 2) замОк") it still mapped meaning -> spelling badly ("замОк (крепость)"),
  and the dictionary flagged ordinary words that it then broke ("Все +Устали").

So now:
1. `data/homographs.yaml` lists only genuinely ambiguous words; each sense has a gloss and
   its stressed forms. Forms whose stress is the same in every sense are never asked about.
2. The LLM sees the word bracketed in its sentence and picks a *gloss* by number; it never
   sees a stressed spelling, so no phonology is needed.
3. Code maps gloss -> stressed form and inserts the '+'. The LLM never edits text here.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

log = logging.getLogger(__name__)

VOWELS = "аеёиоуыэюя"
_WORD = re.compile(r"[А-Яа-яЁё]+")
_FORM = re.compile(rf"[а-яё]*\+[{VOWELS}][а-яё]*")
_JSON_ARRAY = re.compile(r"\[.*\]", re.DOTALL)


# --------------------------------------------------------------------------- lexicon


@dataclass(frozen=True)
class Option:
    """One reading of an ambiguous word form."""

    cluster: str  # yaml key, e.g. "замок"
    gloss: str
    stressed: str  # '+' notation, e.g. "зам+ок"


Lexicon = dict[str, list[Option]]  # lowercase form -> readings (>= 2 distinct stresses)


def parse_lexicon(raw: object) -> Lexicon:
    """Validate the YAML structure and index the ambiguous forms. Raises ValueError."""
    if not isinstance(raw, dict):
        raise TypeError("homograph lexicon must be a mapping: cluster -> list of senses")
    index: dict[str, list[Option]] = {}
    for cluster, senses in raw.items():
        if not isinstance(senses, list) or len(senses) < 2:
            raise ValueError(f"{cluster}: needs a list of at least 2 senses")
        for sense in senses:
            gloss, forms = (sense.get("gloss"), sense.get("forms")) if isinstance(
                sense, dict) else (None, None)
            if not isinstance(gloss, str) or not gloss.strip() or not isinstance(forms, list):
                raise ValueError(f"{cluster}: each sense needs 'gloss' and a 'forms' list")
            seen = set()
            for form in forms:
                if not isinstance(form, str) or not _FORM.fullmatch(form) or form.count("+") != 1:
                    raise ValueError(f"{cluster}: bad form {form!r} (lowercase, one '+' before "
                                     "the stressed vowel)")
                plain = form.replace("+", "")
                if plain in seen:
                    raise ValueError(f"{cluster}: form {plain!r} listed twice in one sense")
                seen.add(plain)
                index.setdefault(plain, []).append(Option(str(cluster), gloss.strip(), form))
    lexicon = {w: opts for w, opts in index.items() if len({o.stressed for o in opts}) > 1}
    useless = {str(c) for c in raw} - {o.cluster for opts in lexicon.values() for o in opts}
    if useless:
        raise ValueError(f"clusters with no form whose stress differs: {sorted(useless)}")
    return lexicon


def load_lexicon(path: Path | None = None) -> Lexicon:
    """The curated lexicon shipped in the package (or a custom YAML file)."""
    import yaml

    text = (path.read_text(encoding="utf-8") if path else
            resources.files("audiobook").joinpath("data/homographs.yaml").read_text("utf-8"))
    return parse_lexicon(yaml.safe_load(text))


# --------------------------------------------------------------------------- finding


@dataclass
class Occurrence:
    start: int
    end: int
    word: str
    sentence: str  # with the word bracketed: "Сам [замок] на двери заржавел."
    options: list[Option]


def display(stressed: str) -> str:
    """'з+амок' -> 'зАмок' (for humans in the review)."""
    return re.sub(r"\+(.)", lambda m: m.group(1).upper(), stressed)


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    try:
        from razdel import sentenize

        return [(s.start, s.stop) for s in sentenize(text)]
    except ImportError:
        return [(m.start(), m.end()) for m in re.finditer(r"[^.!?…]+[.!?…]*", text)]


def find(paragraph: str, lexicon: Lexicon) -> list[Occurrence]:
    spans = _sentence_spans(paragraph)
    found = []
    for m in _WORD.finditer(paragraph):
        before = paragraph[m.start() - 1] if m.start() else ""
        after = paragraph[m.end()] if m.end() < len(paragraph) else ""
        if "+" in (before, after):  # already marked by hand
            continue
        options = lexicon.get(m.group(0).lower())
        if not options:
            continue
        a, b = next(((a, b) for a, b in spans if a <= m.start() < b), (0, len(paragraph)))
        # bracket this very occurrence, so repeats in one sentence are unambiguous
        sentence = (paragraph[a:m.start()] + f"[{m.group(0)}]" + paragraph[m.end():b]).strip()
        found.append(Occurrence(m.start(), m.end(), m.group(0), sentence, options))
    return found


# --------------------------------------------------------------------------- asking

SYSTEM_PROMPT = """\
Ты определяешь, в каком значении употреблено слово в предложении.
В каждом пункте слово выделено квадратными скобками, ниже перечислены его возможные значения.
Выбери номер значения, в котором слово употреблено именно в этом предложении.
Ответь только JSON-массивом без пояснений:
[{"id": <номер пункта>, "choice": <номер значения>}]"""

# "Пункт N: «…»" rather than "N. …": a sentence starting with its own list number ("6. Распро-
# страните…") made qwen3.5-9b answer with id 6 (book check).
FEW_SHOT_USER = """\
Пункт 1: «Этот билет [стоит] недорого, а дом стоит на холме.»
   1) от «стоить» — иметь цену
   2) от «стоять» — находиться на месте
Пункт 2: «Этот билет стоит недорого, а дом [стоит] на холме.»
   1) от «стоить» — иметь цену
   2) от «стоять» — находиться на месте
Пункт 3: «2. Книжные [полки] прогнулись под тяжестью словарей.»
   1) полка — мебель, доска для вещей
   2) полк — воинская часть"""

FEW_SHOT_ASSISTANT = '[{"id": 1, "choice": 1}, {"id": 2, "choice": 2}, {"id": 3, "choice": 1}]'


def build_question(occurrences: list[Occurrence]) -> str:
    lines = []
    for i, occ in enumerate(occurrences, 1):
        lines.append(f"Пункт {i}: «{occ.sentence}»")
        lines += [f"   {j}) {o.gloss}" for j, o in enumerate(occ.options, 1)]
    return "\n".join(lines)


@dataclass
class Decision:
    word: str
    sentence: str
    options: list[Option]
    choice: int | None = None  # 1-based; None = unresolved

    @property
    def chosen(self) -> Option | None:
        return self.options[self.choice - 1] if self.choice else None


def parse_answer(answer: str, count: int) -> dict[int, int]:
    """-> {item_id: choice} for well-formed items only (choice range is checked later)."""
    m = _JSON_ARRAY.search(answer)
    if not m:
        return {}
    try:
        items = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    result = {}
    for item in items if isinstance(items, list) else []:
        try:
            item_id, choice = int(item["id"]), int(item["choice"])
        except (KeyError, TypeError, ValueError):
            continue
        if 1 <= item_id <= count:
            result[item_id] = choice
    return result


def apply_variant(word: str, variant: str) -> str:
    """Insert the variant's '+' (and ё) into the original word, keeping its capitalization."""
    plus_at = variant.find("+")
    letters = variant.replace("+", "")
    out = []
    for i, ch in enumerate(word):
        if i == plus_at:
            out.append("+")
        if ch.lower() == "е" and letters[i] == "ё":
            ch = "Ё" if ch.isupper() else "ё"
        out.append(ch)
    return "".join(out)


@dataclass
class HomographResult:
    text: str
    decisions: list[Decision] = field(default_factory=list)

    @property
    def unresolved(self) -> list[Decision]:
        return [d for d in self.decisions if d.choice is None]


def resolve(paragraph: str, lexicon: Lexicon,
            complete: Callable[[list[dict[str, str]]], str]) -> HomographResult:
    occurrences = find(paragraph, lexicon)
    if not occurrences:
        return HomographResult(paragraph)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": FEW_SHOT_USER},
        {"role": "assistant", "content": FEW_SHOT_ASSISTANT},
        {"role": "user", "content": build_question(occurrences)},
    ]
    answers = parse_answer(complete(messages), len(occurrences))
    if len(answers) < len(occurrences):
        log.warning("LLM answered %d of %d homographs", len(answers), len(occurrences))

    decisions, text = [], paragraph
    # apply right-to-left so earlier offsets stay valid
    for i, occ in reversed(list(enumerate(occurrences, 1))):
        d = Decision(occ.word, occ.sentence, occ.options)
        if 1 <= answers.get(i, 0) <= len(occ.options):
            d.choice = answers[i]
            text = text[:occ.start] + apply_variant(occ.word, d.chosen.stressed) + text[occ.end:]
        decisions.append(d)
    decisions.reverse()
    return HomographResult(text, decisions)
