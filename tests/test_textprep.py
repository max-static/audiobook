from audiobook.textprep import (
    prepare_text,
    render_marks,
    restore_yo,
    split_paragraphs,
    strip_stress,
)


def test_split_paragraphs_drops_comments_and_collapses_whitespace():
    text = "# comment\nПервый   абзац,\nвторая строка.\n\n\n# 2\nВторой абзац.\n"
    assert split_paragraphs(text) == ["Первый абзац, вторая строка.", "Второй абзац."]


def test_strip_stress_both_notations():
    assert strip_stress("замо\u0301к") == "замок"
    assert strip_stress("зам+ок и C++") == "замок и C++"


def test_render_marks():
    src = "сам зам+ок, +атлас"
    assert render_marks(src, "strip") == "сам замок, атлас"
    assert render_marks(src, "plus") == src
    assert render_marks(src, "caps") == "сам замОк, Атлас"


def fake_stressor(text, lang):
    # mimics stressonnx: adds accents, restores ё (including the wrong все -> всё), drops «»
    table = {"Ее": "Её", "еще": "ещё", "пришел": "пришёл", "Все": "Всё", "замок": "за\u0301мок"}
    text = text.replace("«", "").replace("»", "")
    for k, v in table.items():
        text = text.replace(k, v)
    return text


def test_restore_yo_only_unambiguous_and_keeps_punctuation_and_marks():
    src = "Ее муж еще не пришел. Все устали, «сам зам+ок» цел."
    assert restore_yo(src, fake_stressor) == "Её муж ещё не пришёл. Все устали, «сам зам+ок» цел."


def test_restore_yo_mismatch_returns_input():
    assert restore_yo("еще раз", lambda t, lang: "ещё") == "еще раз"


def test_prepare_text_english_untouched():
    assert prepare_text("I read it, C++", "en", "yo", "caps") == "I read it, C++"


def test_prepare_text_marks_only():
    assert prepare_text("сам зам+ок", "ru", "none", "caps") == "сам замОк"
