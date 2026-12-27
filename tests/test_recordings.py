"""Voice from a recording (recordings.py): upload, suggested piece, transcript, voice."""

import shutil

import numpy as np
import pytest
import soundfile as sf
from conftest import REPO
from fastapi.testclient import TestClient

from audiobook import qa, recordings, voice_ops
from audiobook.errors import AudiobookError
from audiobook.voices import load_voice
from audiobook.web.app import create_app
from audiobook.workspace import Workspace

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
RATE = recordings.RATE


def speech(seconds_on: list[tuple[float, float]], total: float) -> np.ndarray:
    """A tone where someone 'speaks', silence elsewhere."""
    x = np.zeros(int(total * RATE), dtype=np.float32)
    t = np.arange(len(x)) / RATE
    for a, b in seconds_on:
        on = (t >= a) & (t < b)
        x[on] = 0.3 * np.sin(2 * np.pi * 220 * t[on])
    return x


class FakeWhisper:
    def __init__(self, model_id):
        pass

    def transcribe(self, path, lang):
        return f"  кусок   {sf.info(str(path)).duration:.0f} секунд "


class FakeClone:
    sample_rate = 8000

    def synthesize(self, text):
        return np.full(800, 0.1, dtype=np.float32)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "Transcriber", FakeWhisper)
    monkeypatch.setattr(voice_ops, "_engine", lambda v, ws: (FakeClone(), {}))
    ws = Workspace.load(REPO / "config/engines.yaml", tmp_path / "projects")
    ws.config = {**ws.config, "voices": str(tmp_path / "voices")}
    return ws


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / "бабушка.wav"
    # 1.5 s of silence, speech with a pause at 12.0-12.6, more speech
    sf.write(str(path), speech([(1.5, 12.0), (12.6, 30.0)], 32.0), RATE)
    return path


def test_upload_suggests_a_piece_ending_in_a_pause(ws, recording):
    rec = recordings.upload(ws, recording.name, recording.read_bytes())
    assert rec.name == "бабушка.wav" and rec.seconds == 32.0
    assert len(rec.peaks) == recordings.PEAKS and max(rec.peaks) == 1.0 and rec.peaks[0] == 0
    start, end = rec.suggested
    assert 1.2 <= start <= 1.5 and 12.0 <= end <= 12.6  # speech start, the pause


def test_transcribe_then_voice(ws, recording):
    rec = recordings.upload(ws, recording.name, recording.read_bytes())
    draft = recordings.transcribe(ws, rec.id, 1.3, 12.3, "ru")
    assert draft["transcript"] == "кусок 11 секунд" and draft["notes"] == []
    short = recordings.transcribe(ws, rec.id, 2, 5, "ru")
    assert short["notes"][0].code == "clip_length"

    voice = recordings.make_voice(ws, rec.id, 1.3, 12.3, "Жили-были  старик со старухой.",
                                  "Бабушка", "ru")
    lib = load_voice(ws.voices_root, "бабушка")
    assert (lib.title, lib.ref_text, lib.engine) == ("Бабушка", "Жили-были старик со старухой.",
                                                     "qwen3")
    assert abs(sf.info(str(lib.ref_wav)).duration - 11.0) < 0.01
    assert (voice.dir / "source.wav").exists() and lib.sample_wav.exists()
    assert not (ws.voices_root / ".recordings" / rec.id).exists()


def test_mistakes_she_can_fix(ws, recording, tmp_path):
    rec = recordings.upload(ws, recording.name, recording.read_bytes())
    for args, code in [((5, 5.5, "текст", "Имя"), "bad_selection"),
                       ((1, 12, "", "Имя"), "empty_transcript"),
                       ((1, 12, "текст", "  "), "empty_name")]:
        with pytest.raises(AudiobookError) as e:
            recordings.make_voice(ws, rec.id, *args, "ru")
        assert e.value.code == code
    with pytest.raises(AudiobookError) as e:
        recordings.upload(ws, "notes.m4a", b"not audio at all")
    assert e.value.code == "recording_unreadable"
    assert [d.name for d in (ws.voices_root / ".recordings").iterdir()] == [rec.id]


def test_api(ws, recording):
    app = create_app(ws, start_workers=False)
    api = TestClient(app)
    with recording.open("rb") as f:
        rec = api.post("/api/recordings", files={"file": (recording.name, f, "audio/wav")}).json()
    assert rec["audio"].startswith("/files/voices/.recordings/") and len(rec["peaks"]) == 160
    assert api.get(rec["audio"]).status_code == 200
    job = api.post(f"/api/recordings/{rec['id']}/transcribe",
                   json={"start": 1.3, "end": 12.3, "lang": "ru"}).json()
    app.state.queue.drain()
    assert api.get(f"/api/jobs/{job['id']}").json()["result"]["transcript"] == "кусок 11 секунд"
    bad = api.post(f"/api/recordings/{rec['id']}/voice",
                   json={"start": 1, "end": 12, "transcript": "", "title": "Бабушка"})
    assert bad.status_code == 400 and bad.json()["code"] == "empty_transcript"
    job = api.post(f"/api/recordings/{rec['id']}/voice", json={
        "start": 1.3, "end": 12.3, "transcript": "Жили-были.", "title": "Бабушка"}).json()
    app.state.queue.drain()
    done = api.get(f"/api/jobs/{job['id']}").json()
    assert done["status"] == "done" and done["result"] == {"name": "бабушка", "title": "Бабушка"}
    assert api.get("/api/recordings/nope").status_code == 404
