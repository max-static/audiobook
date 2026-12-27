import json

import numpy as np
import pytest
import soundfile as sf

from audiobook.build import parse_chapters, prep_chapters
from audiobook.ingest import Book, Chapter
from audiobook.render import Renderer

PAUSES = {"sentence": 0.1, "paragraph": 0.2, "title": 0.3, "chapter_lead": 0.1,
          "chapter_tail": 0.1}


def test_parse_chapters():
    assert parse_chapters(None, 3) == [1, 2, 3]
    assert parse_chapters("1,3-4", 5) == [1, 3, 4]
    with pytest.raises(Exception, match="out of range"):
        parse_chapters("7", 3)


def fake_llm():
    class LLM:
        calls = 0

        def complete(self, messages):
            LLM.calls += 1
            return "[]"
    return LLM()


def test_prep_skips_up_to_date_and_backs_up_on_source_change(tmp_path):
    book = Book("b", None, [Chapter("Глава", ["Старый дом опустел."])])
    manifest = {}
    llm = fake_llm()
    run = lambda: prep_chapters(book, "ru", [1], tmp_path, manifest, lambda: llm, dict,
                                "m", reprep=False)
    run()
    prepared = tmp_path / "text" / "ch01.prepared.txt"
    assert "Старый дом опустел." in prepared.read_text("utf-8")
    prepared.write_text(prepared.read_text("utf-8") + "\nМоя правка.\n", "utf-8")
    assert run() == [] and "Моя правка." in prepared.read_text("utf-8")  # edits survive

    book.chapters[0].paragraphs.append("Новый абзац.")
    notes = run()
    assert "source changed" in notes[0].message
    assert "Моя правка." in (tmp_path / "text" / "ch01.prepared.txt.bak").read_text("utf-8")
    assert "Новый абзац." in prepared.read_text("utf-8")
    json.dumps(manifest)  # serializable


SILERO = {"lang": "ru", "engine": "silero", "params": {"sample_rate": 8000},
          "marks": "plus", "chunk_chars": 0}


def fake_renderer(tmp_path, profile=SILERO):
    r = Renderer("fake", profile, tmp_path, tmp_path)
    calls = []

    def synthesize(text):
        calls.append(text)
        return np.full(800, 0.1, dtype=np.float32)
    r.engine.synthesize = synthesize
    r.engine.sample_rate = 8000
    return r, calls


def test_render_caches_by_text_and_profile(tmp_path):
    r, calls = fake_renderer(tmp_path)
    r.render("Сам зам+ок цел.")
    r.render("Сам зам+ок цел.")
    assert calls == ["Сам зам+ок цел."]
    assert r.key("Сам зам+ок цел.") != r.key("Сам з+амок цел.")
    other, _ = fake_renderer(tmp_path, SILERO | {"marks": "caps"})
    assert other.key("Сам зам+ок цел.") != r.key("Сам зам+ок цел.")


def test_qa_rerolls_seeded_engine_and_keeps_best(tmp_path):
    r, calls = fake_renderer(tmp_path, SILERO | {"seed": 1})
    r.engine.seed = None  # make the fake engine seedable
    heard = iter(["Сам цел.", "Сам замок цел.", "unused"])

    class Whisper:
        def transcribe(self, path, lang):
            return next(heard)

    check = r.check("Сам зам+ок цел.", Whisper(), max_cer=0.1, rerolls=2)
    assert check.cer == 0 and len(calls) == 2 and r.qa[r.key("Сам зам+ок цел.")]["chosen"] == 1
    assert r.chosen("Сам зам+ок цел.") == r.path("Сам зам+ок цел.", 1)


def test_assemble_chapter_with_pauses(tmp_path):
    r, _ = fake_renderer(tmp_path)
    paragraphs = ["Глава", "Раз. Два."]
    for p in paragraphs:
        for t in r.chunks(p):
            r.render(t)
    wav = r.assemble(1, paragraphs, has_title=True, pauses=PAUSES)
    # lead + 'Глава' + title gap + 'Раз.' + sentence gap + 'Два.' + tail, 8 kHz
    assert sf.info(str(wav)).frames == 800 + 800 + 2400 + 800 + 800 + 800 + 800


def test_select_profiles_by_language_voice_and_name():
    from pathlib import Path

    import yaml

    from audiobook.build import select_profiles

    repo = Path(__file__).resolve().parent.parent
    config = yaml.safe_load((repo / "config/engines.yaml").read_text("utf-8"))
    base = repo / "config"
    assert list(select_profiles(config, base, "ru", [], None)) == ["qwen3-ru", "silero-ru"]
    picked = select_profiles(config, base, "ru", [], "silero-baya")  # voice picks the engine
    assert list(picked) == ["silero-ru"] and picked["silero-ru"]["params"]["speaker"] == "baya"
    assert select_profiles(config, base, "ru", ["qwen3-ru"], None)["qwen3-ru"]["voice"] == (
        "ru-narrator")
    with pytest.raises(Exception, match="silero/ru"):
        select_profiles(config, base, "ru", ["qwen3-ru"], "silero-baya")
    with pytest.raises(Exception, match="unknown engines"):
        select_profiles(config, base, "ru", ["nope"], None)


def test_voiceover_prep_keeps_line_layout_and_backs_up(tmp_path):
    from audiobook.voiceover import PREPARED, prep_script

    script = "Первая строка.\nВторая строка.\n\n\nПосле паузы.\n"
    manifest = {}
    run = lambda text: prep_script(text, "source.txt", "ru", tmp_path, manifest,
                                   llm_factory=fake_llm, lexicon_factory=dict, model="m",
                                   reprep=False)
    run(script)
    prepared = tmp_path / PREPARED
    body = "\n".join(ln for ln in prepared.read_text("utf-8").splitlines()
                     if not ln.startswith("#")).strip("\n") + "\n"
    assert body == script
    prepared.write_text(prepared.read_text("utf-8").replace("После", "Пос+ле"), "utf-8")
    assert run(script) == [] and "Пос+ле" in prepared.read_text("utf-8")  # edits survive
    assert "source changed" in run(script + "\nКонец.\n")[0].message


def test_assemble_track_pauses_from_line_breaks(tmp_path):
    from audiobook.script import parse_script

    r, _ = fake_renderer(tmp_path)
    lines = parse_script("Раз.\nДва. Три.\n\n\nЧетыре.\n")
    for line in lines:
        for t in r.chunks(line.text):
            r.render(t)
    pauses = {"sentence": 0.1, "line": 0.2, "blank_lines": [0.5, 1.0], "lead": 0.1, "tail": 0.1}
    wav = r.assemble_track(lines, pauses)
    # lead + Раз + line + Два + sentence + Три + 2 blank lines + Четыре + tail; 800 = 0.1 s
    assert sf.info(str(wav)).frames == 800 + 800 + 1600 + 800 + 800 + 800 + 8000 + 800 + 800
