"""Voice library management: rename, describe, default, delete (refused while in use)."""

import pytest
import yaml
from conftest import REPO
from fastapi.testclient import TestClient

from audiobook import voice_ops
from audiobook.errors import AudiobookError
from audiobook.voices import load_voice
from audiobook.web.app import create_app
from audiobook.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    ws = Workspace.load(REPO / "config/engines.yaml", tmp_path / "projects")
    ws.config = {**ws.config, "voices": str(tmp_path / "voices")}
    for name in ("calm", "silero-eugene"):
        d = tmp_path / "voices" / name
        d.mkdir(parents=True)
        (d / "voice.yaml").write_text(yaml.safe_dump(
            {"engine": "silero", "lang": "ru", "speaker": "eugene", "description": "old"}), "utf-8")
    return ws


def test_rename_and_describe_keep_the_directory(ws):
    v = voice_ops.update_voice(ws, "calm", title="  Спокойный  голос ", description="мягкий")
    again = load_voice(ws.voices_root, "calm")
    assert (v.dir.name, again.title, again.description) == ("calm", "Спокойный голос", "мягкий")


def test_delete_refused_while_used_then_moved_to_trash(ws):
    d = ws.projects_root / "vo"
    d.mkdir(parents=True)
    (d / "project.yaml").write_text("kind: voiceover\nvoice: calm\n", "utf-8")
    with pytest.raises(AudiobookError) as e:
        voice_ops.delete_voice(ws, "calm")
    assert e.value.code == "voice_in_use" and e.value.params["projects"] == ["vo"]
    with pytest.raises(AudiobookError) as e:  # an engine profile's default voice
        voice_ops.delete_voice(ws, "silero-eugene")
    assert e.value.params["engines"] == ["silero-ru"]

    (d / "project.yaml").write_text("kind: voiceover\nvoice: silero-eugene\n", "utf-8")
    target = voice_ops.delete_voice(ws, "calm")
    assert target.parent.name == ".trash" and (target / "voice.yaml").exists()
    assert not (ws.voices_root / "calm").exists()


def test_api_default_voice_and_delete(ws):
    api = TestClient(create_app(ws, start_workers=False))
    assert api.patch("/api/settings", json={"default_voice": "calm"}).json() == {
        "default_voice": "calm"}
    voices = {v["name"]: v for v in api.get("/api/voices").json()}
    assert voices["calm"]["default"] and not voices["silero-eugene"]["default"]
    r = api.patch("/api/voices/calm", json={"title": "Тихий"})
    assert r.json()["title"] == "Тихий" and r.json()["default"]
    assert api.delete("/api/voices/silero-eugene").status_code == 409
    assert api.delete("/api/voices/calm").status_code == 200
    assert api.get("/api/settings").json() == {}  # the default went with it
    assert api.patch("/api/settings", json={"default_voice": "nobody"}).status_code == 404
    job = api.post("/api/voices/silero-eugene/sample").json()
    assert job["kind"] == "sample" and job["status"] == "queued"
