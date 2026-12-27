"""Listen and fix (lines.py) on a built voice-over, with the fake engine from conftest."""

import json
import shutil

import pytest
import soundfile as sf
from conftest import make_project

from audiobook.build import BuildOptions, build_project
from audiobook.errors import AudiobookError
from audiobook.lines import open_script

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")

SCRIPT = "Первая строка.\nСтарый замок.\n\nКонец.\n"


class Whisper:
    def __init__(self, heard=None):
        self.heard = heard or {}

    def transcribe(self, path, lang):
        return self.heard.get(path.name, "")


@pytest.fixture
def built(workspace):
    ws, engine = workspace
    d = make_project(ws, "vo", SCRIPT, kind="voiceover", engine="qwen3-ru")
    build_project(ws, d, BuildOptions(skip_qa=True))
    return ws, engine, d


def test_state_after_build(built):
    ws, _, d = built
    state = open_script(ws, d).state()
    assert state.engine == "qwen3-ru" and state.can_retake and not state.track_stale
    assert [ln.text for ln in state.lines] == ["Первая строка.", "Старый замок.", "Конец."]
    assert [ln.blank_after for ln in state.lines] == [0, 1, 0]
    assert [ln.pause_s for ln in state.lines] == [0.4, 0.7, 0.0]
    assert all(ln.rendered and not ln.flagged for ln in state.lines)
    # lead 0.5, then 0.1 s per line with the pauses between
    assert [ln.span for ln in state.lines] == [[0.5, 0.6], [1.0, 1.1], [1.8, 1.9]]
    assert state.lines[1].words[1].readings and state.track == d / "vo.qwen3-ru.wav"


def test_new_take_is_picked_and_track_goes_stale_until_assembled(built):
    ws, engine, d = built
    script = open_script(ws, d)
    line = script.new_take(1)
    chunk = line.chunks[0]
    assert [t.attempt for t in chunk.takes] == [0, 1] and chunk.chosen == 1 and chunk.picked
    assert engine.calls[-1] == ("Старый замок.", 42 + 1000)  # a new seed
    assert script.state().track_stale
    script.assemble()
    assert not open_script(ws, d).state().track_stale

    script.pick_take(1, 0, 0)  # back to the first take
    assert open_script(ws, d).state().lines[1].chunks[0].chosen == 0
    with pytest.raises(AudiobookError) as e:
        script.pick_take(1, 0, 5)
    assert e.value.code == "no_take"


def test_picked_take_survives_a_rebuild_with_qa(built, monkeypatch):
    ws, _, d = built
    script = open_script(ws, d)
    script.new_take(0)
    # attempt 0 transcribes perfectly, the picked take 1 badly: QA must not switch back
    renderer = script.renderer
    good = renderer.path("Первая строка.", 0).name
    monkeypatch.setattr("audiobook.build.Transcriber", lambda model: Whisper(
        {good: "Первая строка."}))
    result = build_project(ws, d, BuildOptions())
    assert open_script(ws, d).state().lines[0].chunks[0].chosen == 1
    assert result.engines["qwen3-ru"].render.rendered == 0


def test_edit_stress_pause_then_render_and_assemble(built):
    ws, _, d = built
    script = open_script(ws, d)
    script.set_reading(1, 1, 1)  # замок -> зам+ок
    script.set_pause(0, 2)
    line = script.edit_line(2, "Конец  истории.\n")
    assert line.text == "Конец истории." and not line.rendered
    prepared = (d / "text" / "script.prepared.txt").read_text("utf-8")
    assert prepared.startswith("# ") and "Старый зам+ок.\n\nКонец" in prepared
    assert "Первая строка.\n\n\nСтарый" in prepared  # two blank lines = the longer pause
    with pytest.raises(AudiobookError) as e:
        script.assemble()
    assert e.value.code == "lines_not_rendered" and e.value.params["lines"] == [1, 2]

    script.render_line(1)
    script.render_line(2, Whisper())  # QA: heard nothing -> flagged after re-rolls
    state = open_script(ws, d).state()
    assert state.lines[2].flagged and len(state.lines[2].chunks[0].takes) == 3
    exported = script.assemble()
    assert sf.info(str(exported.path)).samplerate == 48000
    spans = json.loads((d / "audio/qwen3-ru/track.json").read_text("utf-8"))["spans"]
    assert spans[1][0] == pytest.approx(0.6 + 1.5)  # the 2-blank-line pause


def test_user_errors(built):
    ws, _, d = built
    script = open_script(ws, d)
    for call, code in [(lambda: script.edit_line(0, "  "), "empty_line"),
                       (lambda: script.edit_line(7, "x"), "no_line"),
                       (lambda: script.set_pause(0, 9), "bad_pause"),
                       (lambda: script.set_stress(0, 0, 0), "bad_stress")]:
        with pytest.raises(AudiobookError) as e:
            call()
        assert e.value.code == code
    silero = make_project(ws, "s", "Раз.\n", kind="voiceover", engine="silero-ru")
    build_project(ws, silero, BuildOptions(skip_qa=True))
    with pytest.raises(AudiobookError) as e:
        open_script(ws, silero).new_take(0)
    assert e.value.code == "no_retake"
