from audiobook.qa import cer, normalize_for_cer


def test_normalize_ignores_case_punct_stress_and_yo():
    assert normalize_for_cer("Всё — за́мок!") == "все замок"


def test_cer():
    assert cer("привет мир", "привет мир") == 0.0
    assert cer("абвг", "абвд") == 0.25
    assert cer("", "") == 0.0


def test_check_chunk_ignores_number_spelling_but_not_values():
    from audiobook.qa import check_chunk

    ref = "В тысяча девятьсот девяносто пятом году Андрей прошёл с+орок два километра."
    ok = check_chunk(ref, "В 1995 году Андрей прошел 42 километра.")
    assert ok.cer == 0 and ok.numbers_ok
    wrong = check_chunk(ref, "В 1990 году Андрей прошел 42 километра.")
    assert not wrong.numbers_ok and wrong.bad(0.1)
    skipped = check_chunk(ref, "В 1995 году прошел 42 километра.")
    assert skipped.cer > 0.1
