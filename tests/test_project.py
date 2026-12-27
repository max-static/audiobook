import pytest

from audiobook.ingest import ingest
from audiobook.project import ProjectError, find_source, resolve_project


def test_resolve_by_name_or_path(tmp_path):
    (tmp_path / "mybook").mkdir()
    assert resolve_project("mybook", tmp_path) == tmp_path / "mybook"
    assert resolve_project(str(tmp_path / "mybook"), tmp_path / "elsewhere") == tmp_path / "mybook"
    with pytest.raises(ProjectError, match="not found"):
        resolve_project("missing", tmp_path)


def test_find_source_exactly_one(tmp_path):
    with pytest.raises(ProjectError, match="no source"):
        find_source(tmp_path)
    (tmp_path / "source.txt").write_text("Раз.", "utf-8")
    (tmp_path / "book.json").write_text("{}", "utf-8")
    (tmp_path / "source.txt.bak").write_text("", "utf-8")  # not source.<ext>
    assert find_source(tmp_path) == tmp_path / "source.txt"
    (tmp_path / "source.pages").write_text("", "utf-8")  # unsupported still counts
    with pytest.raises(ProjectError, match="more than one.*source.pages, source.txt"):
        find_source(tmp_path)


def test_find_source_unsupported(tmp_path):
    (tmp_path / "source.rtf").write_text("", "utf-8")
    with pytest.raises(ProjectError, match="unsupported"):
        find_source(tmp_path)


def test_book_named_after_project_unless_document_says(tmp_path):
    (tmp_path / "source.txt").write_text("Раз.", "utf-8")
    assert ingest(tmp_path / "source.txt", fallback_title="mybook").title == "mybook"
    (tmp_path / "source.md").write_text("Раз.", "utf-8")
    assert ingest(tmp_path / "source.md").title == "source"


def test_project_config_defaults_and_validation(tmp_path):
    from audiobook.project import load_project_config

    assert load_project_config(tmp_path).kind == "audiobook"
    (tmp_path / "project.yaml").write_text("kind: voiceover\nengine: silero-ru\nvoice: x\n"
                                           "pauses: {line: 0.5}\n", "utf-8")
    cfg = load_project_config(tmp_path)
    assert (cfg.kind, cfg.engines, cfg.voice, cfg.pauses) == (
        "voiceover", ["silero-ru"], "x", {"line": 0.5})
    (tmp_path / "project.yaml").write_text("kind: podcast\n", "utf-8")
    with pytest.raises(ProjectError, match="kind must be"):
        load_project_config(tmp_path)
    (tmp_path / "project.yaml").write_text("voise: x\n", "utf-8")
    with pytest.raises(ProjectError, match="unknown keys.*voise"):
        load_project_config(tmp_path)
    (tmp_path / "project.yaml").write_text("cover: cover.jpg\n", "utf-8")
    with pytest.raises(ProjectError, match="cover not found"):
        load_project_config(tmp_path)


def test_examples_are_valid():
    from pathlib import Path

    from audiobook.project import load_project_config

    examples = Path(__file__).resolve().parent.parent / "examples"
    assert load_project_config(examples / "voiceover").kind == "voiceover"
    assert load_project_config(examples / "audiobook").title == "Старый дом"
    assert find_source(examples / "voiceover").name == "source.txt"
