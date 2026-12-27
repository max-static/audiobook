import docx

from audiobook.ingest import detect_lang, ingest


def make_docx(path, rows, title=None, author=None):
    d = docx.Document()
    for style, text in rows:
        d.add_paragraph(text, style=style)
    d.core_properties.title = title or ""
    d.core_properties.author = author or ""
    d.save(str(path))
    return path


def test_docx_splits_at_top_heading_level_and_keeps_subheadings_separate(tmp_path):
    path = make_docx(tmp_path / "story.docx", [
        ("Title", "Старый дом"),
        ("Normal", "Посвящение."),
        ("Heading 1", "Глава 1"),
        ("Normal", "Первый абзац.\nс переносом строки."),
        ("Heading 2", "Утро"),
        ("Normal", "Второй абзац."),
        ("Normal", ""),
        ("Heading 1", "Глава 2"),
        ("Normal", "Третий абзац."),
    ], author="Автор")
    book = ingest(path)
    assert (book.title, book.author) == ("Старый дом", "Автор")
    assert [(c.title, c.paragraphs) for c in book.chapters] == [
        (None, ["Посвящение."]),
        ("Глава 1", ["Первый абзац. с переносом строки.", "Утро", "Второй абзац."]),
        ("Глава 2", ["Третий абзац."]),
    ]
    assert book.chapters[1].narrated[0] == "Глава 1"


def test_docx_without_headings_is_one_chapter_named_by_file(tmp_path):
    book = ingest(make_docx(tmp_path / "рассказ.docx", [("Normal", "Раз."), ("Normal", "Два.")]))
    assert book.title == "рассказ" and len(book.chapters) == 1
    assert book.chapters[0].paragraphs == ["Раз.", "Два."]


def test_markdown(tmp_path):
    path = tmp_path / "b.md"
    path.write_text("# Один\n\nТекст\nпродолжение.\n\n## Под\n\nЕщё.\n\n# Два\n\nКонец.\n", "utf-8")
    book = ingest(path)
    assert [(c.title, c.paragraphs) for c in book.chapters] == [
        ("Один", ["Текст продолжение.", "Под", "Ещё."]), ("Два", ["Конец."])]


def test_text_with_one_line_paragraphs(tmp_path):
    path = tmp_path / "t.txt"
    path.write_text("Введение\nПервая строка.\nВторая строка.", "utf-8")
    assert ingest(path).chapters[0].paragraphs == ["Введение", "Первая строка.", "Вторая строка."]


def test_detect_lang():
    assert detect_lang("Старый замок, OK") == "ru" and detect_lang("An old castle") == "en"
