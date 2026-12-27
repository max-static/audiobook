import json

import pytest

from audiobook.homographs import (
    apply_variant,
    build_question,
    find,
    load_lexicon,
    parse_answer,
    parse_lexicon,
    resolve,
)

LEX = parse_lexicon({
    "замок": [
        {"gloss": "крепость", "forms": ["з+амок", "з+амка"]},
        {"gloss": "запор", "forms": ["зам+ок", "замк+а"]},
    ],
    "белка/белок": [
        {"gloss": "зверёк", "forms": ["б+елка", "б+елкой"]},
        {"gloss": "протеин", "forms": ["белк+а", "белк+ом"]},
    ],
})


def test_parse_lexicon_keeps_only_forms_whose_stress_differs():
    assert set(LEX) == {"замок", "замка", "белка"}  # белкой / белком: one reading each
    assert [(o.gloss, o.stressed) for o in LEX["замок"]] == [
        ("крепость", "з+амок"), ("запор", "зам+ок")]


@pytest.mark.parametrize("raw, message", [
    ({"x": [{"gloss": "a", "forms": ["з+амок"]}]}, "at least 2 senses"),
    ({"x": [{"gloss": "a", "forms": ["замок"]}, {"gloss": "b", "forms": ["зам+ок"]}]},
     "bad form"),
    ({"x": [{"gloss": "a", "forms": ["з+ам+ок"]}, {"gloss": "b", "forms": ["зам+ок"]}]},
     "bad form"),
    ({"x": [{"forms": ["з+амок"]}, {"gloss": "b", "forms": ["зам+ок"]}]}, "needs 'gloss'"),
    ({"x": [{"gloss": "a", "forms": ["з+амок", "зам+ок"]}, {"gloss": "b", "forms": ["зам+ок"]}]},
     "listed twice"),
    ({"x": [{"gloss": "a", "forms": ["з+амок"]}, {"gloss": "b", "forms": ["з+амок"]}]},
     "no form whose stress differs"),
])
def test_parse_lexicon_rejects_mistakes(raw, message):
    with pytest.raises(ValueError, match=message):
        parse_lexicon(raw)


def test_find_brackets_each_occurrence_and_skips_hand_marked():
    text = "Старый замок опустел, но сам замок на двери цел. Сторож з+амка спал."
    occ = find(text, LEX)
    assert [o.sentence for o in occ] == [
        "Старый [замок] опустел, но сам замок на двери цел.",
        "Старый замок опустел, но сам [замок] на двери цел.",
    ]


def test_question_shows_glosses_never_stressed_spellings():
    q = build_question(find("Старый замок опустел.", LEX))
    assert q == "Пункт 1: «Старый [замок] опустел.»\n   1) крепость\n   2) запор"


def test_apply_variant_keeps_case_and_restores_yo():
    assert apply_variant("Замок", "з+амок") == "З+амок"
    assert apply_variant("все", "вс+ё") == "вс+ё"


def test_parse_answer_tolerates_noise_and_drops_bad_items():
    answer = 'Вот ответ:\n[{"id": 1, "choice": 1}, {"id": 9, "choice": 1}, {"id": 2, "choice": "x"}]'
    assert parse_answer(answer, 2) == {1: 1}
    assert parse_answer("no json here", 2) == {}


def test_resolve_end_to_end_with_fake_llm():
    text = "Старый замок опустел, а сам замок на двери заржавел. Много белка в яйцах."

    def fake(messages):
        assert "+" not in messages[-1]["content"]
        return json.dumps([{"id": 1, "choice": 1}, {"id": 2, "choice": 2},
                           {"id": 3, "choice": 2}])

    r = resolve(text, LEX, fake)
    assert r.text == "Старый з+амок опустел, а сам зам+ок на двери заржавел. Много белк+а в яйцах."
    assert [d.chosen.gloss for d in r.decisions] == ["крепость", "запор", "протеин"]
    assert not r.unresolved


def test_resolve_leaves_unanswered_and_out_of_range_unmarked():
    r = resolve("Сам замок цел, и замок цел.", LEX, lambda m: '[{"id": 2, "choice": 3}]')
    assert r.text == "Сам замок цел, и замок цел." and len(r.unresolved) == 2


# ----------------------------------------------------------- the packaged lexicon vs test pages


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


# The stress probe: 6 homographs x 2 stresses, hand-marked. Each must be a lexicon option.
PROBE = ["з+амок", "зам+ок", "Мук+а", "м+укой", "Б+елки", "Белк+и", "+атлас", "атл+аса",
         "орг+ан", "+орган", "пр+опасть", "проп+асть"]

# The adversarial test page's homograph paragraphs.
TEST_PAGE = (
    "Старый замок на холме давно опустел. Ключ висел у входа, но сам замок на двери "
    "заржавел ещё при прадеде. Мука в мешке отсырела, и печь хлеб стало настоящей мукой. "
    "Белки в лесу собирали орехи, а в яйцах, как известно, много белка. Все устали, но всё "
    "равно продолжали работу.")


def test_lexicon_covers_every_probe_homograph(lexicon):
    for word in PROBE:
        word = word.lower()
        options = lexicon.get(word.replace("+", ""), [])
        assert word in {o.stressed for o in options}, word


def test_lexicon_ignores_ordinary_words_the_dictionary_flagged(lexicon):
    """RUAccent's full dictionary flagged these, and the LLM broke several of them."""
    ordinary = ["лесу", "устали", "равно", "ждала", "глядя", "году", "часа", "писали", "маленькой",
                "пуховом", "двери", "потом", "была", "после", "уже", "мою"]
    assert [w for w in ordinary if w in lexicon] == []


def test_lexicon_finds_the_homographs_of_the_test_page(lexicon):
    assert [o.word for o in find(TEST_PAGE, lexicon)] == [
        "замок", "замок", "Мука", "мукой", "Белки", "белка"]
