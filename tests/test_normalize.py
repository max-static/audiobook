from audiobook.normalize import (
    _clean,
    check_expansion,
    diff_words,
    needs_normalization,
    normalize,
)


def test_expansions_are_explained():
    changes = diff_words(
        "На ул. Садовой, д. 5 жили врачи и т. д. Об этом писали в XIX в.",
        "На улице Садовой, дом пять жили врачи и так далее. Об этом писали в девятнадцатом веке.",
    )
    assert changes and all(c.explained for c in changes)


def test_numbers_are_explained():
    changes = diff_words("Билет стоил 1250 рублей.", "Билет стоил тысячу двести пятьдесят рублей.")
    assert changes and all(c.explained for c in changes)


def test_stress_marks_and_yo_are_not_changes():
    assert diff_words("Сам замок на двери заржавел ещё.", "Сам зам+ок на двери заржавел еще.") == []


def test_rewording_is_flagged():
    changes = diff_words("Старый замок давно опустел.", "Древний замок давно опустел.")
    assert [c.explained for c in changes] == [False]
    assert changes[0].before == "Старый" and changes[0].after == "Древний"


def test_clean_strips_fences_and_quotes():
    assert _clean("«Текст абзаца.»") == "Текст абзаца."
    assert _clean("```\nТекст\n```") == "Текст"


def test_plain_paragraph_skips_llm():
    assert not needs_normalization("Старый замок на холме давно опустел.")

    def boom(messages):
        raise AssertionError("LLM must not be called")

    assert normalize("Старый замок на холме давно опустел.", boom) == \
        "Старый замок на холме давно опустел."


# The four errors an early prep run made, verbatim.
SRC4 = ("В 1995 году Андрей прошёл 42 километра за 3 часа 15 минут. Билет стоил 1250 рублей, "
        "а поезд отправлялся 7 марта в 18:40 с 2 платформы.")
BAD4 = ("В тысяча девятьсот девяностом году Андрей прошёл сорок два километра за три часа "
        "пятнадцать минут. Билет стоил одна тысяча двести пятьдесят рублей, а поезд отправлялся "
        "седьмого марта в восемнадцать сорок с второй платформы.")
GOOD4 = ("В тысяча девятьсот девяносто пятом году Андрей прошёл сорок два километра за три часа "
         "пятнадцать минут. Билет стоил тысячу двести пятьдесят рублей, а поезд отправлялся "
         "седьмого марта в восемнадцать сорок со второй платформы.")
SRC5 = "Об этом доме писали ещё в XIX в."


def messages(original, output):
    return [p.message for p in check_expansion(original, output)]


def test_wrong_year_value_is_flagged():
    assert "number value: expected 1995, output reads 1990" in messages(SRC4, BAD4)


def test_vek_expanded_as_god_is_flagged():
    problems = messages(SRC5, "Об этом доме писали ещё в девятнадцатом году.")
    assert problems == ["«в.» after a number should become a form of «век»"]


def test_odna_tysyacha_is_flagged():
    assert any(p.startswith("«одна тысяча»") for p in messages(SRC4, BAD4))


def test_s_vtoroy_is_flagged():
    assert "«с второй»: preposition should be «со второй»" in messages(SRC4, BAD4)


def test_correct_expansions_pass():
    assert check_expansion(SRC4, GOOD4) == []
    assert check_expansion(SRC5, "Об этом доме писали ещё в девятнадцатом веке.") == []
    assert check_expansion("В 1812 г. армия ушла.", "В тысяча восемьсот двенадцатом году армия ушла.") == []


def test_wording_already_in_the_original_is_not_flagged():
    text = "Она пришла с вторника на одна тысяча мелочей и ушла в 18:00."  # odd, but the author's
    assert check_expansion(text, text.replace("18:00", "восемнадцать часов")) == []


def test_dropped_number_is_flagged():
    assert messages("Прошло 3 года и 5 дней.", "Прошло три года и дней.") == [
        "number value: expected 5, output reads —"]


def scripted(*answers):
    """Fake LLM returning the given answers in order; records the conversations."""
    calls = []

    def complete(msgs):
        calls.append(msgs)
        return answers[len(calls) - 1]
    complete.calls = calls
    return complete


def test_repair_round_fixes_flagged_problems():
    llm = scripted(BAD4, GOOD4)
    assert normalize(SRC4, llm) == GOOD4
    feedback = llm.calls[1][-1]["content"]
    assert "1995" in feedback and "«со второй»" in feedback and "тысячу" in feedback


def test_repair_that_rewords_prose_is_rejected():
    worse = GOOD4.replace("Андрей прошёл", "Андрей пробежал")
    assert normalize(SRC4, scripted(BAD4, worse)) == BAD4


def test_clean_first_answer_needs_no_repair():
    llm = scripted(GOOD4)
    assert normalize(SRC4, llm) == GOOD4 and len(llm.calls) == 1


def test_reword_next_to_a_number_is_flagged():
    changes = diff_words("Андрей прошёл 42 километра.", "Андрей пробежал сорок два километра.")
    assert [c.explained for c in changes] == [False]


def test_full_preposition_is_not_an_edit():
    assert [c.before for c in diff_words("с 2 платформы", "со второй платформы")] == ["2"]


def test_number_suffix_is_part_of_the_number():
    changes = diff_words("в середине 70-х годов", "в середине семидесятых годов")
    assert [c.explained for c in changes] == [True]


def test_repair_that_trades_one_problem_for_another_is_rejected():
    dropped = GOOD4.replace("тысячу двести пятьдесят", "тысячу")  # seen in a real run
    assert normalize(SRC4, scripted(BAD4, dropped)) == BAD4


def test_odna_tysyacha_hint_quotes_the_whole_number():
    hints = [p.hint for p in check_expansion(SRC4, BAD4)]
    assert any("«одна тысяча двести пятьдесят»" in h and "«тысячу двести пятьдесят»" in h
               for h in hints), hints
