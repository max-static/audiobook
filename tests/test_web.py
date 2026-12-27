"""The JSON API end to end: fake engine + fake Whisper, jobs run inline (queue.drain)."""

import shutil
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from audiobook.web.app import create_app

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")

SCRIPT = "Первая строка.\nСтарый замок.\n\nКонец.\n"


class Whisper:
    def __init__(self, model_id=None):
        pass

    def transcribe(self, path, lang):
        return "Первая строка."  # right for line 0 only: the others get flagged + re-rolled


@pytest.fixture
def api(workspace, monkeypatch):
    ws, _ = workspace
    monkeypatch.setattr("audiobook.web.app.Transcriber", Whisper)
    monkeypatch.setattr("audiobook.build.Transcriber", Whisper)
    app = create_app(ws, start_workers=False)
    client = TestClient(app)
    client.queue = app.state.queue
    return client


def run(api, response):
    assert response.status_code == 202, response.text
    api.queue.drain()
    job = api.get(f"/api/jobs/{response.json()['id']}").json()
    assert job["status"] == "done", job
    return job


def new_project(api, title="Тест: озвучка"):
    r = api.post("/api/projects", data={"title": title, "kind": "voiceover",
                                        "voice": "ru-narrator", "text": SCRIPT})
    assert r.status_code == 201, r.text
    return r.json()


def test_page_files_are_revalidated(api):
    # a cached projects.js once hid a new button after an update
    for path in ("/", "/js/projects.js"):
        r = api.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"


def test_voices_and_projects(api):
    voices = api.get("/api/voices", params={"lang": "ru"}).json()
    assert {"ru-narrator", "silero-eugene"} <= {v["name"] for v in voices}
    assert all(v["lang"] == "ru" for v in voices)

    p = new_project(api)
    assert p["name"] == "тест-озвучка" and p["engine"] == "qwen3-ru" and not p["prepared"]
    assert new_project(api)["name"] == "тест-озвучка-2"
    listed = api.get("/api/projects").json()
    assert [x["name"] for x in listed][:2] and listed[0]["job"] is None

    r = api.patch(f"/api/projects/{p['name']}", json={"voice": "silero-baya"})
    assert r.json()["engine"] == "silero-ru"
    dup = api.post(f"/api/projects/{p['name']}/duplicate", json={"title": "Копия"}).json()
    assert dup["name"] == "копия" and dup["voice"] == "silero-baya"
    assert api.delete("/api/projects/копия").status_code == 200
    assert api.get("/api/projects/копия").json()["code"] == "project_not_found"


def test_build_then_listen_and_fix(api):
    name = new_project(api)["name"]
    job = run(api, api.post(f"/api/projects/{name}/build", json={}))
    track = job["result"]["engines"]["qwen3-ru"]["output"]
    assert track == f"/files/projects/{quote(name)}/{quote(name)}.qwen3-ru.wav"
    assert api.get(track).status_code == 200
    assert "attachment" in api.get(track, params={"download": 1}).headers["content-disposition"]

    state = api.get(f"/api/projects/{name}/script").json()
    lines = state["lines"]
    assert not state["track_stale"] and lines[0]["span"] and not lines[0]["flagged"]
    assert lines[1]["flagged"] and len(lines[1]["chunks"][0]["takes"]) == 3  # QA re-rolled
    assert lines[1]["words"][1]["readings"][0]["word"] == "з+амок"

    # another take for line 0: picked, the track is reassembled in the same job
    job = run(api, api.post(f"/api/projects/{name}/lines/0/takes", json={"chunk": 0}))
    assert job["result"]["line"]["chunks"][0]["chosen"] == 1 and job["result"]["track"]
    # back to take 0 (a light job)
    run(api, api.post(f"/api/projects/{name}/lines/0/pick", json={"chunk": 0, "attempt": 0}))
    assert api.get(f"/api/projects/{name}/script").json()["lines"][0]["chunks"][0]["chosen"] == 0

    # edit text + stress + pause: no audio yet, the track goes stale until re-rendered
    r = api.patch(f"/api/projects/{name}/lines/2", json={"text": "Конец истории.",
                                                         "blank_after": 0})
    assert r.json()["text"] == "Конец истории." and not r.json()["rendered"]
    r = api.post(f"/api/projects/{name}/lines/1/stress", json={"word": 1, "reading": 1})
    assert r.json()["text"] == "Старый зам+ок."
    assert api.get(f"/api/projects/{name}/script").json()["track_stale"]
    run(api, api.post(f"/api/projects/{name}/lines/2/render"))
    job = run(api, api.post(f"/api/projects/{name}/lines/1/render"))
    assert job["result"]["track"]  # every line has audio again: reassembled
    assert not api.get(f"/api/projects/{name}/script").json()["track_stale"]


def test_errors_are_codes(api):
    assert api.get("/api/projects/nope/script").json()["code"] == "project_not_found"
    name = new_project(api)["name"]
    assert api.get(f"/api/projects/{name}/script").json()["code"] == "not_prepared"
    r = api.post("/api/projects", data={"title": "x", "voice": "nobody", "text": "Раз."})
    assert r.status_code == 404 and r.json()["code"] == "voice_not_found"
    api.post(f"/api/projects/{name}/build", json={})  # queued, not run
    r = api.patch(f"/api/projects/{name}", json={"title": "y"})
    assert r.status_code == 409 and r.json()["code"] == "project_busy"
    assert api.get("/files/projects/../config/engines.yaml").status_code == 404
    bad_host = api.get("/api/voices", headers={"host": "evil.example"})
    assert bad_host.status_code == 400
