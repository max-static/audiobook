from audiobook.chunking import chunk_paragraph

PARA = "Первое предложение. Второе предложение, чуть длиннее первого. Третье."


def test_pack_whole_sentences():
    assert chunk_paragraph(PARA, 60) == [
        "Первое предложение.", "Второе предложение, чуть длиннее первого. Третье."]
    assert chunk_paragraph(PARA, 1000) == [PARA]


def test_one_sentence_per_chunk():
    assert len(chunk_paragraph(PARA, 0)) == 3


def test_overlong_sentence_splits_at_commas():
    long = ", ".join(["слово " * 10] * 6).strip() + "."
    chunks = chunk_paragraph(long, 100)
    assert len(chunks) > 1 and all(len(c) <= 200 for c in chunks)
    assert " ".join(chunks).split() == long.split()
