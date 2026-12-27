from audiobook.script import Line, parse_script, pause_after, render_script

PAUSES = {"line": 0.4, "blank_lines": [0.7, 1.5, 3.0]}

# the user's example: line breaks inside a paragraph are kept, blank lines lengthen the pause
SCRIPT = "lalala. lala.la\n\nbebebe.bebe.be\nlalala.la\n\n\nhehehe.he.\nhhh.\nbooo!\n"


def test_parse_user_example():
    assert parse_script(SCRIPT) == [
        Line("lalala. lala.la", 1), Line("bebebe.bebe.be", 0), Line("lalala.la", 2),
        Line("hehehe.he.", 0), Line("hhh.", 0), Line("booo!", 0)]
    assert render_script(parse_script(SCRIPT)) == SCRIPT


def test_comments_whitespace_and_edges():
    text = "# header\n\n\n  Раз   два.  \n \t \n# note\n\n\n\n\nТри.\n\n\n"
    assert parse_script(text) == [Line("Раз два.", 5), Line("Три.", 0)]
    assert parse_script("# only a comment\n\n") == []


def test_pauses():
    gaps = [pause_after(Line("x", n), PAUSES) for n in range(5)]
    assert gaps == [0.4, 0.7, 1.5, 3.0, 3.0]
