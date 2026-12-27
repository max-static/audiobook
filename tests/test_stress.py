import pytest

from audiobook.homographs import load_lexicon
from audiobook.stress import set_reading, set_stress, words


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


def test_words_with_marks_and_homograph_readings(lexicon):
    ws = words("Старый зам+ок, +Устали все.", lexicon)
    assert [w.letters for w in ws] == ["Старый", "замок", "Устали", "все"]
    assert ws[1].stress == 3 and ws[1].vowels == [1, 3]
    assert ws[2].stress == 0 and ws[0].stress is None
    assert [r.word for r in ws[1].readings] == ["з+амок", "зам+ок"]
    assert ws[1].chosen_reading == 1 and ws[0].readings == []


def test_set_stress_moves_adds_and_removes_the_mark():
    text = "Старый зам+ок, +Устали все."
    assert set_stress(text, 1, 1) == "Старый з+амок, +Устали все."
    assert set_stress(text, 0, 2) == "Ст+арый зам+ок, +Устали все."
    assert set_stress(text, 2, None) == "Старый зам+ок, Устали все."
    with pytest.raises(ValueError, match="not a vowel"):
        set_stress(text, 0, 0)
    with pytest.raises(ValueError, match="no word"):
        set_stress(text, 9, 0)


def test_set_reading_keeps_capitals(lexicon):
    assert set_reading("Замок стоял.", 0, 1, lexicon) == "Зам+ок стоял."
    assert set_reading("Зам+ок стоял.", 0, 0, lexicon) == "З+амок стоял."
    with pytest.raises(ValueError, match="no reading"):
        set_reading("Дом стоял.", 0, 0, lexicon)
