import pytest

from audiobook.numerals import lookup, numbers, roman


@pytest.mark.parametrize("text, expected", [
    ("тысяча девятьсот девяносто пятом году", [1995]),
    ("тысяча девятьсот девяностом году", [1990]),
    ("сорок два километра за три часа пятнадцать минут", [42, 3, 15]),
    ("в восемнадцать сорок", [18, 40]),              # time: two numbers, not 58
    ("двенадцать пять", [12, 5]),
    ("сто двадцать третьего", [123]),
    ("одна тысяча двести пятьдесят рублей", [1250]),
    ("тысячу двести пятьдесят рублей", [1250]),
    ("две тысячи пятом", [2005]),
    ("в двухтысячном году", [2000]),
    ("миллион двести тысяч триста", [1200300]),
    ("седьмого марта со второй платформы", [7, 2]),
    ("в девятнадцатом веке", [19]),
    ("их было трое", [3]),
    ("дом пять, квартира двенадцать", [5, 12]),
    ("с+орок два", [42]),                            # stress marks don't matter
])
def test_words(text, expected):
    assert numbers(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("В 1995 году, в 18:40, с 2 платформы", [1995, 18, 40, 2]),
    ("Билет стоил 1 250 рублей", [1250]),
    ("Около 2 тыс. человек", [2000]),
    ("В XIX в.", [19]),
])
def test_digits_and_roman(text, expected):
    assert numbers(text) == expected


def test_ordinary_words_are_not_numbers():
    for word in ["вторник", "пятница", "сотня", "пятам", "первоклассник", "семья", "Старый"]:
        assert lookup(word) is None, word


def test_roman():
    assert [roman(r) for r in ["XIX", "MCMXCV", "IV", "IIII", "VX"]] == [19, 1995, 4, None, None]
