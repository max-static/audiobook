"""build_project end to end with a fake engine and fake LLM: what the web worker will call."""

import shutil

import pytest
from conftest import Recorder, make_project

from audiobook.build import BuildOptions, build_project
from audiobook.errors import AudiobookError


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_voiceover_build_reports_stages_and_returns_result(workspace):
    ws, engine = workspace
    d = make_project(ws, "vo", "Первая строка.\nВторая строка.\n", kind="voiceover",
                engine="silero-ru")
    progress = Recorder()
    result = build_project(ws, d, BuildOptions(skip_qa=True), progress)
    assert result.kind == "voiceover" and result.lang == "ru"
    assert [s for s, _ in progress.stages] == ["prep", "render"]
    assert progress.stages[1] == ("render", 2) and progress.steps == 4
    r = result.engines["silero-ru"]
    assert r.output == d / "vo.silero-ru.wav" and r.output.exists() and r.lufs is not None
    assert (r.render.rendered, r.render.chunks) == (2, 2)

    again = build_project(ws, d, BuildOptions(skip_qa=True))  # nothing changed: all cached
    assert again.engines["silero-ru"].render.rendered == 0 and len(engine.calls) == 2


def test_prep_only_and_user_errors(workspace):
    ws, engine = workspace
    d = make_project(ws, "vo", "Строка.\n", kind="voiceover", engine="silero-ru")
    result = build_project(ws, d, BuildOptions(prep_only=True))
    assert result.engines == {} and result.prepared.exists() and engine.calls == []

    with pytest.raises(AudiobookError) as e:
        build_project(ws, d, BuildOptions(engines=["nope"]))
    assert e.value.code == "unknown_engine" and e.value.params == {"engines": ["nope"]}
    (d / "source.md").write_text("x", "utf-8")
    with pytest.raises(AudiobookError) as e:
        build_project(ws, d)
    assert e.value.code == "source_several"
