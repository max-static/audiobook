from audiobook.m4b import ffmetadata


def test_ffmetadata_chapters_and_escaping():
    meta = ffmetadata("Дом; сад", "Автор", [("Глава 1", 1.5), ("Глава 2 = финал", 2.0)])
    assert r"title=Дом\; сад" in meta and "artist=Автор" in meta
    assert "START=0\nEND=1500\ntitle=Глава 1" in meta
    assert "START=1500\nEND=3500\n" r"title=Глава 2 \= финал" in meta
