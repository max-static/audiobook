from audiobook.homograph_tools import _to_plus, crosscheck, parse_ruaccent
from audiobook.homographs import parse_lexicon

RU = parse_ruaccent({
    "замок": ["за́мок", "замо́к"],
    "белка": ["бе+лка", "белка+"],   # '+'-after-vowel notation
    "бред": ["бред"],                # single variant: dropped
})


def test_parse_ruaccent_normalizes_notations():
    assert RU["замок"] == ["з+амок", "зам+ок"]
    assert RU["белка"] == ["б+елка", "белк+а"]
    assert "бред" not in RU


def test_to_plus_keeps_correct_plus_between_vowels():
    assert _to_plus("сто+ит") == "сто+ит"
    assert _to_plus("стои+т") == "сто+ит"


def test_crosscheck_reports_unknown_forms_and_foreign_stresses():
    lex = parse_lexicon({
        "замок": [{"gloss": "a", "forms": ["з+амок"]}, {"gloss": "b", "forms": ["зам+ок"]}],
        "белками": [{"gloss": "a", "forms": ["б+елками"]}, {"gloss": "b", "forms": ["белкам+и"]}],
        "пила": [{"gloss": "a", "forms": ["п+ила"]}, {"gloss": "b", "forms": ["пил+а"]}],
    })
    ru = RU | parse_ruaccent({"белками": ["б+елками", "белк+ами"]})
    assert crosscheck(lex, ru) == [
        "белками: белкамИ not in RUAccent's бЕлками, белкАми",
        "пила: not a homograph in RUAccent (ours: пИла, пилА)",
    ]
