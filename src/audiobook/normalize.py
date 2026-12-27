"""LLM text normalization for Russian TTS: numbers, dates, abbreviations -> words.

Stress is NOT done here (see homographs.py): asked to place '+' in free text the
LLM picks the right meaning but the wrong vowel.

Every change is checked word by word against the original: anything not
explained by a number, Roman numeral or abbreviation is reported, because a
small model occasionally "improves" your prose. Expansions are then checked for
*value* ("1995" -> "девяностом" looked fine to the word diff).
"""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

from .numerals import lookup, numbers

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
Ты готовишь русский текст для синтеза речи (озвучки аудиокниги). Перепиши абзац по правилам:

1. Числа, даты, время, деньги, проценты, единицы измерения, порядковые числительные и римские \
цифры запиши словами, строго согласуя падеж, род и число с окружающими словами.
2. Раскрой сокращения полными словами в правильной форме: ул. → улица, д. → дом, кв. → квартира, \
т. д. → так далее, т. е. → то есть, в. → век, г. → год или город (по смыслу), руб. → рублей и т. п.
3. Знаки + в тексте оставь как есть, новых не добавляй.
4. Предлог перед числом согласуй с произношением: с второй → со второй, в втором → во втором, \
к второму → ко второму.
5. Больше ничего не меняй: те же слова, тот же порядок, та же пунктуация. Не исправляй стиль, \
не добавляй и не удаляй слова, не расставляй букву ё.

Выведи только переписанный абзац, без пояснений и кавычек."""

# Values differ from the test page on purpose: the few-shots teach the constructions that
# failed in early runs (year in the prepositional case, "тысячу" in the accusative,
# "ко второму", "в XX в." -> "веке") without leaking test answers.
FEW_SHOT: list[tuple[str, str]] = [
    (
        "В 1812 г. армия прошла 300 км до Москвы.",
        "В тысяча восемьсот двенадцатом году армия прошла триста километров до Москвы.",
    ),
    (
        "Встреча в 15:30 на пр. Мира, д. 7, стр. 2, около 40% мест уже занято.",
        ("Встреча в пятнадцать тридцать на проспекте Мира, дом семь, строение два, "
         "около сорока процентов мест уже занято."),
    ),
    (
        "В 1987 г. мы заплатили 1340 руб. и подошли к 2 подъезду.",
        ("В тысяча девятьсот восемьдесят седьмом году мы заплатили тысячу триста сорок рублей "
         "и подошли ко второму подъезду."),
    ),
    (
        "Книги XVIII в. стоили по 5 руб., а в XX в. сторож з+амка их не читал.",
        ("Книги восемнадцатого века стоили по пять рублей, а в двадцатом веке сторож з+амка "
         "их не читал."),
    ),
]

# "70-х", "2-й", "90-е": the suffix belongs to the number
_TOKEN = re.compile(r"\d+(?:[.,:]\d+)*(?:-[а-яё]{1,3})?|[^\W\d_]+\.?", re.UNICODE)
_ROMAN = re.compile(r"[IVXLCDM]+\.?")


# --------------------------------------------------------------------------- validation


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.replace("+", "").replace("́", ""))


_PREPOSITION_KEY = {"со": "с", "во": "в", "ко": "к"}  # "с 2" -> "со второй" is not an edit


def _key(token: str) -> str:
    key = token.rstrip(".").lower().replace("ё", "е")
    return _PREPOSITION_KEY.get(key, key)


def _explains_change(token: str) -> bool:
    """Original tokens that legitimately turn into different words."""
    return (
        any(ch.isdigit() for ch in token)
        or bool(_ROMAN.fullmatch(token))
        or (token.endswith(".") and len(token) <= 5)  # ул. д. кв. т. в. руб. стр.
    )


@dataclass
class Change:
    before: str
    after: str
    explained: bool


def diff_words(original: str, output: str) -> list[Change]:
    a, b = _tokens(original), _tokens(output)
    matcher = difflib.SequenceMatcher(a=[_key(t) for t in a], b=[_key(t) for t in b],
                                      autojunk=False)
    changes = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        context = a[max(i1 - 1, 0):i2 + 1]  # "1250" may align as an insert next to the number
        # an ordinary word swallowed into a number's chunk must survive: "прошёл 42" ->
        # "пробежал сорок два" is a reword, not an expansion
        kept = {_key(t) for t in b[j1:j2]}
        words_kept = all(_key(t) in kept for t in a[i1:i2] if not _explains_change(t))
        changes.append(Change(
            before=" ".join(a[i1:i2]),
            after=" ".join(b[j1:j2]),
            explained=words_kept and any(_explains_change(t) for t in context),
        ))
    return changes


# --------------------------------------------------------------------------- value checks

_LETTER = "А-Яа-яЁё"
_CONSONANT = "бвгджзйклмнпрстфхцчшщ"
# number/Roman numeral, then "в."/"вв." (век) or "г."/"гг." (год)
_ABBR_AFTER_NUMBER = re.compile(rf"(?:\d|\b[IVXLCDM]+)[\s\u00a0]*(вв?|гг?)\.(?![{_LETTER}])")
_VEK = re.compile(rf"(?<![{_LETTER}])век(?:а|е|у|ом|ов|ам|ами|ах)?(?![{_LETTER}])", re.IGNORECASE)
_GOD = re.compile(rf"(?<![{_LETTER}])(?:год(?:а|у|ом|е|ы|ов|ам|ами|ах)?|лет|"
                  rf"город(?:а|у|ом|е|ов|ам|ами|ах)?|грамм\w*)(?![{_LETTER}])", re.IGNORECASE)
_ODNA_TYSYACHA = re.compile(rf"(?<![{_LETTER}])одн(?:а|у|ой)\s+тысяч[{_LETTER}]*", re.IGNORECASE)
# в/с/к that must be во/со/ко before a consonant cluster: "со второй", "во втором", "ко мне"
_PREPOSITION = re.compile(
    rf"(?<![{_LETTER}])(?:с\s+(?:[сзшжщ][{_CONSONANT}]|вт|вс|мн)|в\s+(?:[вф][{_CONSONANT}]|мн)|"
    rf"к\s+(?:вт|вс|мн))[{_LETTER}]*", re.IGNORECASE)


def _new_matches(pattern: re.Pattern, original: str, output: str) -> list[str]:
    before = {m.lower() for m in pattern.findall(original)}
    return [m for m in pattern.findall(output) if m.lower() not in before]


def _with_number_tail(text: str, match: str) -> str:
    """'одна тысяча' -> 'одна тысяча двести пятьдесят': quote the whole number in hints,
    otherwise the repair "fixed" it to «тысячу» and dropped the rest."""
    start = text.find(match) + len(match)
    words = [match]
    for word in text[start:].split():
        if lookup(word) is None:
            break
        words.append(word)
    return " ".join(words)


@dataclass
class Problem:
    message: str  # for the review
    hint: str  # Russian, fed back to the LLM for one repair round


_FULL_PREPOSITION = {"с": "со", "в": "во", "к": "ко", "С": "Со", "В": "Во", "К": "Ко"}


def check_expansion(original: str, output: str) -> list[Problem]:
    """Problems an LLM expansion can hide behind fluent Russian. Each one is a ⚠ in the review.

    - values: the numbers in the original (digits, Roman, number words) must read back
      from the output in the same order. Zeros are ignored ("18:00" -> "восемнадцать часов").
      Decimals ("1,5" -> "полтора") come out as false alarms: check them by eye.
    - "XIX в." must become a form of "век", "1995 г." a form of "год" (got "году" for "в.").
    - "одна тысяча" is never what a narrator says ("стоил тысячу двести").
    - "с второй" -> "со второй" (also во/ко before consonant clusters).
    """
    problems = []
    expected = [n for n in numbers(original) if n]
    got = [n for n in numbers(output) if n]
    matcher = difflib.SequenceMatcher(a=expected, b=got, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            before = " ".join(map(str, expected[i1:i2])) or "—"
            after = " ".join(map(str, got[j1:j2])) or "—"
            problems.append(Problem(
                f"number value: expected {before}, output reads {after}",
                f"число {before} в ответе читается как {after}: запиши значение {before} точно"))

    abbrs = [m.group(1) for m in _ABBR_AFTER_NUMBER.finditer(original)]
    for abbr, pattern, word in (("в", _VEK, "век"), ("г", _GOD, "год")):
        n = sum(a.startswith(abbr) for a in abbrs)
        if n and len(pattern.findall(output)) - len(pattern.findall(original)) < n:
            problems.append(Problem(
                f"«{abbr}.» after a number should become a form of «{word}»",
                f"«{abbr}.» после числа — это «{word}»: запиши слово «{word}» в нужном падеже"))

    for m in _new_matches(_ODNA_TYSYACHA, original, output):
        number = _with_number_tail(output, m)
        rest = number.split(maxsplit=2)[2] if number.count(" ") > 1 else ""
        problems.append(Problem(
            f"«{m}»: say «тысяча»/«тысячу», not «одна тысяча»",
            f"«{number}»: убери «одна» и сохрани всё число — «тысяча {rest}», а в винительном "
            f"падеже (стоил, заплатил) — «тысячу {rest}»".replace("  ", " ").replace(" »", "»")))
    for m in _new_matches(_PREPOSITION, original, output):
        fixed = _FULL_PREPOSITION[m[0]] + m[1:]
        problems.append(Problem(f"«{m}»: preposition should be «{fixed}»",
                                f"«{m}»: перед этим словом нужен предлог как в «{fixed}»"))
    return problems


# --------------------------------------------------------------------------- LLM


def _clean(output: str) -> str:
    output = output.strip()
    output = re.sub(r"^```\w*\n?|\n?```$", "", output).strip()
    pairs = {'"': '"', "'": "'", "«": "»", "“": "”"}
    if len(output) > 1 and pairs.get(output[0]) == output[-1]:
        output = output[1:-1].strip()
    return re.sub(r"\s+", " ", output)


def needs_normalization(paragraph: str) -> bool:
    """Skip the LLM for paragraphs with nothing to expand (cheaper, and zero risk of edits)."""
    return any(_explains_change(t) for t in _tokens(paragraph))


def _plausible(paragraph: str, output: str) -> bool:
    return bool(output) and len(output) <= 4 * len(paragraph) + 200


def _unexplained(paragraph: str, output: str) -> int:
    return sum(not c.explained for c in diff_words(paragraph, output))


def normalize(paragraph: str, complete: Callable[[list[dict[str, str]]], str]) -> str:
    """LLM expansion, plus one repair round if check_expansion finds problems.

    qwen3.5-9b ignored the prompt's rules for "одна тысяча" and "с второй", but fixed both
    when told exactly what was wrong. The repair is kept only if its problems
    are a strict subset of the first answer's (nothing new) and it has no more unexplained
    edits; otherwise the first answer stays and its problems show up in the review.
    """
    if not needs_normalization(paragraph):
        return paragraph
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for src, dst in FEW_SHOT:
        messages += [{"role": "user", "content": src}, {"role": "assistant", "content": dst}]
    messages.append({"role": "user", "content": paragraph})
    output = _clean(complete(messages))
    if not _plausible(paragraph, output):
        log.warning("suspicious LLM output, keeping original: %.80s", output)
        return paragraph

    problems = check_expansion(paragraph, output)
    if not problems:
        return output
    feedback = ("Проверка нашла ошибки:\n" + "\n".join(f"- {p.hint}" for p in problems)
                + "\nИсправь только это и выведи абзац целиком.")
    messages += [{"role": "assistant", "content": output}, {"role": "user", "content": feedback}]
    repaired = _clean(complete(messages))
    before = {p.message for p in problems}
    after = {p.message for p in check_expansion(paragraph, repaired)}
    e1, e2 = _unexplained(paragraph, output), _unexplained(paragraph, repaired)
    # no *new* problem allowed: a repair once fixed «тысячу» by dropping "двести пятьдесят"
    if _plausible(paragraph, repaired) and after < before and e2 <= e1:
        log.info("repaired after feedback (%d -> %d problems)", len(before), len(after))
        return repaired
    log.info("repair rejected (problems %s -> %s, unexplained edits %d -> %d)",
             sorted(before), sorted(after), e1, e2)
    return output
