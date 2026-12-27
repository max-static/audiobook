"""Read the numbers back out of Russian text: digits, Roman numerals and number words.

Used to value-check LLM normalization ("1995" came back as "тысяча девятьсот
девяностом" — fluent, right case, wrong value). Deliberately small: a table of cardinal
forms in all cases/genders, ordinal stems + adjective endings, collectives (двое), and
тысяча/миллион/миллиард. No morphology library needed.

`numbers(text)` returns every number in reading order. Runs of number words are split the
way a listener would: "восемнадцать сорок" is 18, 40 (not 58), "тысяча девятьсот девяносто
пятом" is 1995. An ordinal ends its number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# --------------------------------------------------------------------------- vocabulary


def _forms(table: dict[int, str]) -> dict[str, int]:
    return {form: value for value, forms in table.items() for form in forms.split()}


CARDINALS = _forms({
    0: "ноль ноля нолю нолём нолем ноле нуль нуля нулю нулём нулем нуле",
    1: "один одна одно одни одного одной одному одним одном одну одною одними одних",
    2: "два две двух двум двумя",
    3: "три трёх трех трём трем тремя",
    4: "четыре четырёх четырех четырём четырем четырьмя",
    5: "пять пяти пятью", 6: "шесть шести шестью", 7: "семь семи семью",
    8: "восемь восьми восемью восьмью", 9: "девять девяти девятью",
    10: "десять десяти десятью", 11: "одиннадцать одиннадцати одиннадцатью",
    12: "двенадцать двенадцати двенадцатью", 13: "тринадцать тринадцати тринадцатью",
    14: "четырнадцать четырнадцати четырнадцатью", 15: "пятнадцать пятнадцати пятнадцатью",
    16: "шестнадцать шестнадцати шестнадцатью", 17: "семнадцать семнадцати семнадцатью",
    18: "восемнадцать восемнадцати восемнадцатью",
    19: "девятнадцать девятнадцати девятнадцатью",
    20: "двадцать двадцати двадцатью", 30: "тридцать тридцати тридцатью",
    40: "сорок сорока", 50: "пятьдесят пятидесяти пятьюдесятью",
    60: "шестьдесят шестидесяти шестьюдесятью", 70: "семьдесят семидесяти семьюдесятью",
    80: "восемьдесят восьмидесяти восемьюдесятью", 90: "девяносто девяноста",
    100: "сто ста", 200: "двести двухсот двумстам двумястами двухстах",
    300: "триста трёхсот трехсот трёмстам тремстам тремястами трёхстах трехстах",
    400: "четыреста четырёхсот четырехсот четырёмстам четыремстам четырьмястами "
         "четырёхстах четырехстах",
    500: "пятьсот пятисот пятистам пятьюстами пятистах",
    600: "шестьсот шестисот шестистам шестьюстами шестистах",
    700: "семьсот семисот семистам семьюстами семистах",
    800: "восемьсот восьмисот восьмистам восемьюстами восьмьюстами восьмистах",
    900: "девятьсот девятисот девятистам девятьюстами девятистах",
})

COLLECTIVES = _forms({
    2: "двое двоих двоим двоими", 3: "трое троих троим троими",
    4: "четверо четверых четверым четверыми", 5: "пятеро пятерых пятерым пятерыми",
    6: "шестеро шестерых шестерым шестерыми", 7: "семеро семерых семерым семерыми",
    8: "восьмеро восьмерых", 9: "девятеро девятерых", 10: "десятеро десятерых",
})

_MULT_STEMS = {"тысяч": 1000, "миллион": 10**6, "миллиард": 10**9}
# "тыс."/"млн"/"млрд" only occur in the original text, before expansion
_MULT_ABBR = {"тыс": 1000, "млн": 10**6, "млрд": 10**9}
_MULT_ENDINGS = ("", "а", "и", "е", "у", "ей", "ею", "ам", "ами", "ах", "ов", "ом", "ы")

_ORDINAL_STEMS = {
    "нулев": 0, "перв": 1, "втор": 2, "трет": 3, "четвёрт": 4, "четверт": 4, "пят": 5,
    "шест": 6, "седьм": 7, "восьм": 8, "девят": 9, "десят": 10, "одиннадцат": 11,
    "двенадцат": 12, "тринадцат": 13, "четырнадцат": 14, "пятнадцат": 15,
    "шестнадцат": 16, "семнадцат": 17, "восемнадцат": 18, "девятнадцат": 19,
    "двадцат": 20, "тридцат": 30, "сороков": 40, "пятидесят": 50, "шестидесят": 60,
    "семидесят": 70, "восьмидесят": 80, "девяност": 90, "сот": 100, "двухсот": 200,
    "трёхсот": 300, "трехсот": 300, "четырёхсот": 400, "четырехсот": 400, "пятисот": 500,
    "шестисот": 600, "семисот": 700, "восьмисот": 800, "девятисот": 900,
    "тысячн": 1000, "двухтысячн": 2000, "трёхтысячн": 3000, "трехтысячн": 3000,
    "миллионн": 10**6, "миллиардн": 10**9,
}
_ADJ_ENDINGS = ("ый", "ой", "ий", "ая", "яя", "ое", "ее", "ые", "ие", "ого", "его", "ому", "ему",
                "ым", "им", "ом", "ем", "ую", "юю", "ей", "ых", "их", "ыми", "ими")
_TRET = {"третий", "третья", "третье", "третьи", "третьего", "третьей", "третьему",
         "третьим", "третьем", "третью", "третьих", "третьими"}


@dataclass(frozen=True)
class Word:
    value: int
    kind: str  # unit | teen | ten | hundred | zero | mult | digits
    ordinal: bool = False


def _kind(value: int) -> str:
    if value == 0:
        return "zero"
    if value < 10:
        return "unit"
    if value < 20:
        return "teen"
    if value < 100:
        return "ten"
    if value < 1000:
        return "hundred"
    return "mult"


def lookup(word: str) -> Word | None:
    """A single number word -> its value and role, or None."""
    w = word.lower().replace("+", "")
    if w in CARDINALS:
        return Word(CARDINALS[w], _kind(CARDINALS[w]))
    if w in COLLECTIVES:
        return Word(COLLECTIVES[w], "unit" if COLLECTIVES[w] < 10 else "teen")
    if w in _MULT_ABBR:
        return Word(_MULT_ABBR[w], "mult")
    for stem, value in _MULT_STEMS.items():
        if w.startswith(stem) and w[len(stem):] in _MULT_ENDINGS:
            return Word(value, "mult")
    if w in _TRET:
        return Word(3, "unit", ordinal=True)
    for stem, value in _ORDINAL_STEMS.items():
        if w.startswith(stem) and w[len(stem):] in _ADJ_ENDINGS:
            return Word(value, _kind(value), ordinal=True)
    return None


_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
_ROMAN = re.compile(r"M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})")


def roman(token: str) -> int | None:
    if not token or not _ROMAN.fullmatch(token):
        return None
    total = 0
    for i, ch in enumerate(token):
        v = _ROMAN_VALUES[ch]
        total += -v if i + 1 < len(token) and _ROMAN_VALUES[token[i + 1]] > v else v
    return total


# --------------------------------------------------------------------------- parsing

# digits with thousands separators ("1 250", "1 250"), Roman numerals, words, other marks
_TOKENS = re.compile(r"\d{1,3}(?:[    ]\d{3})+(?!\d)|\d+|[IVXLCDM]+\b|"
                     r"[А-Яа-яЁё+]+|[^\sА-Яа-яЁё\d]")
_RANK = {"unit": 1, "teen": 2, "ten": 2, "hundred": 3}
_AFTER = {"unit": 1, "teen": 1, "ten": 2, "hundred": 3}  # what may still follow


def numbers(text: str) -> list[int]:
    """All numbers in reading order. Punctuation and ordinary words end a number."""
    out: list[int] = []
    total = group = 0
    room = 0  # ranks below this may still join the current number; 0 = no number open
    active = False

    def emit() -> None:
        nonlocal total, group, room, active
        if active:
            out.append(total + group)
        total = group = room = 0
        active = False

    for tok in _TOKENS.findall(text):
        if tok[0].isdigit():
            emit()
            group, room, active = int(re.sub(r"\D", "", tok)), 0, True  # "2 тысячи" may follow
            continue
        if tok[0] in _ROMAN_VALUES and (value := roman(tok)) is not None:
            emit()
            out.append(value)
            continue
        word = lookup(tok) if tok[0].isalpha() or tok[0] == "+" else None
        if word is None:
            emit()
            continue
        if word.kind == "zero":
            emit()
            out.append(0)
            continue
        if word.kind == "mult":
            if active and room == 4 and group == 0:
                emit()  # two multipliers in a row ("тысяча тысяч"): keep them apart
            total += (group or 1) * word.value
            group, room, active = 0, 4, True
        else:
            if active and _RANK[word.kind] >= room:
                emit()
            group += word.value
            room, active = _AFTER[word.kind], True
        if word.ordinal:
            emit()
    emit()
    return out
