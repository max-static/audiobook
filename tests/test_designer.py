"""Voice designer sessions (designer.py) and their API, with a fake VoiceDesign engine."""

from typing import ClassVar

import numpy as np
import pytest
from conftest import REPO
from fastapi.testclient import TestClient

from audiobook import designer, voice_ops
from audiobook.audio import save_wav
from audiobook.engines import QwenDesignedVoiceEngine
from audiobook.errors import AudiobookError
from audiobook.voices import load_voice
from audiobook.web.app import create_app
from audiobook.workspace import Workspace


class FakeDesign(QwenDesignedVoiceEngine):
    sample_rate = 8000
    designed: ClassVar[list[str]] = []

    def __init__(self, ref):
        self.voice_file = ref

    def ensure_voice(self):
        if not self.voice_file.exists():
            FakeDesign.designed.append(self.voice_file.parent.name)
            save_wav(self.voice_file, np.full(800, 0.1, dtype=np.float32), 8000)

    def synthesize(self, text):
        return np.full(800, 0.2, dtype=np.float32)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    FakeDesign.designed = []
    monkeypatch.setattr(voice_ops, "_engine", lambda v, ws: (FakeDesign(v.ref_wav), {}))
    ws = Workspace.load(REPO / "config/engines.yaml", tmp_path / "projects")
    ws.config = {**ws.config, "voices": str(tmp_path / "voices")}
    return ws


def test_session_batches_stars_and_keep(ws):
    s = designer.start_session(ws, "  A calm   woman, native Russian speaker. ", "ru")
    assert s.instruct == "A calm woman, native Russian speaker." and s.seeds == []
    seeds = designer.add_seeds(ws, s.id)
    assert seeds == [1, 2, 3, 4, 5, 6]
    pending = designer.load_session(ws, s.id)
    assert [c.ref for c in pending.candidates] == [None] * 6  # shown as waiting at once
    done = designer.generate(ws, s.id, seeds)
    assert done.ready == 6 and FakeDesign.designed == [f"seed-{n}" for n in seeds]
    assert designer.add_seeds(ws, s.id, 2) == [7, 8]  # "more": the next seeds

    designer.set_star(ws, s.id, 3, True)
    voice = designer.keep(ws, s.id, 3, "Тёплая рассказчица")
    assert voice.name == "тёплая-рассказчица" and voice.title == "Тёплая рассказчица"
    lib = load_voice(ws.voices_root, voice.name)
    assert lib.design["seed"] == 3 and lib.ref_wav.exists() and lib.sample_wav.exists()
    again = designer.load_session(ws, s.id)
    assert again.candidates[2].starred and again.candidates[2].kept_as == voice.name
    with pytest.raises(AudiobookError) as e:
        designer.keep(ws, s.id, 4, "Тёплая рассказчица")
    assert e.value.code == "voice_exists"


def test_new_description_new_session_old_kept(ws):
    a = designer.start_session(ws, "first voice")
    b = designer.start_session(ws, "second voice")
    assert a.id != b.id and designer.start_session(ws, "first  voice").id == a.id
    assert [s.instruct for s in designer.list_sessions(ws)] == ["first voice", "second voice"]
    with pytest.raises(AudiobookError) as e:
        designer.start_session(ws, "   ")
    assert e.value.code == "empty_description"


def test_cli_design_and_save_still_work(ws):
    result = voice_ops.design_candidates(ws, "calm", "calm voice", "ru", [4, 5])
    assert [v.design["seed"] for v in result.candidates] == [4, 5]
    voice = voice_ops.save_candidate(ws, "calm", 5)
    assert voice.design["seed"] == 5 and not (ws.voices_root / "calm" / "candidates").exists()
    assert not list(ws.voices_root.glob(".calm-*"))


def test_api(ws):
    app = create_app(ws, start_workers=False)
    api = TestClient(app)
    r = api.post("/api/designer", json={"instruct": "A warm voice", "lang": "ru"})
    session = r.json()
    assert r.status_code == 201 and session["job"]["status"] == "queued"
    assert len(session["candidates"]) == 6 and session["ready"] == 0
    assert api.post(f"/api/designer/{session['id']}/more").json()["code"] == "session_busy"
    app.state.queue.drain()
    session = api.get(f"/api/designer/{session['id']}").json()
    assert session["ready"] == 6 and session["job"] is None
    assert session["candidates"][0]["sample"].startswith("/files/voices/.design/")
    assert api.get(session["candidates"][0]["sample"]).status_code == 200
    api.post(f"/api/designer/{session['id']}/star", json={"seed": 2, "on": True})
    r = api.post(f"/api/designer/{session['id']}/keep", json={"seed": 2, "title": "Голос"})
    assert r.status_code == 201 and r.json()["name"] == "голос"
    titles = {v["name"]: v["title"] for v in api.get("/api/voices").json()}
    assert titles["голос"] == "Голос"
    assert api.get("/api/designer/nope").json()["code"] == "session_not_found"
