"""The Mac-app side: idle model unloading, voice transfer between checkouts, stop's job list."""

import zipfile

import yaml
from conftest import REPO
from fastapi.testclient import TestClient

from audiobook import launcher, voice_ops
from audiobook.web.app import create_app
from audiobook.web.jobs import JobQueue
from audiobook.workspace import Workspace


def test_models_unloaded_once_after_idle(tmp_path):
    freed = []
    q = JobQueue(tmp_path, {"m": lambda job, p: None, "light": lambda job, p: None},
                 on_idle=lambda: freed.append(1), idle_s=0)
    assert not q.unload_if_idle()              # nothing loaded yet
    q.submit("light", needs_model=False)
    q.drain()
    assert not q.unload_if_idle()              # light jobs load no model
    q.submit("m")
    q.drain()
    assert q.unload_if_idle() and freed == [1]
    assert not q.unload_if_idle()              # once, until the next model job
    q.idle_s = 3600
    q.submit("m")
    q.drain()
    assert not q.unload_if_idle()              # not idle long enough


def _voice(root, name, files):
    d = root / name
    d.mkdir(parents=True)
    (d / "voice.yaml").write_text(yaml.safe_dump({"engine": "qwen3", "lang": "ru",
                                                  "ref_text": "текст"}), "utf-8")
    for f in files:
        (d / f).write_bytes(f"{name}/{f}".encode())


def test_voices_move_to_another_checkout(tmp_path):
    main = Workspace.load(REPO / "config/engines.yaml", tmp_path / "a" / "projects")
    main.config = {**main.config, "voices": str(tmp_path / "a" / "voices")}
    _voice(main.voices_root, "narrator", ["ref.wav", "sample.wav", "candidates.html"])
    _voice(main.voices_root, "reader", ["ref.wav", "source.m4a"])
    _voice(main.voices_root, "builtin", [])     # nothing a checkout lacks: not exported
    out = tmp_path / "voices.zip"
    assert voice_ops.export_voices(main, out) == ["narrator", "reader"]
    assert sorted(zipfile.ZipFile(out).namelist()) == [
        "narrator/ref.wav", "narrator/sample.wav", "narrator/voice.yaml", "reader/ref.wav",
        "reader/voice.yaml"]
    voice_ops.export_voices(main, out, ["reader"], with_source=True)
    assert "reader/source.m4a" in zipfile.ZipFile(out).namelist()

    other = Workspace.load(REPO / "config/engines.yaml", tmp_path / "b" / "projects")
    other.config = {**other.config, "voices": str(tmp_path / "b" / "voices")}
    _voice(other.voices_root, "reader", [])      # a git checkout: voice.yaml, no wavs
    (other.voices_root / "reader" / "voice.yaml").write_text(
        yaml.safe_dump({"engine": "qwen3", "lang": "ru", "ref_text": "её"}, allow_unicode=True),
        "utf-8")
    added = voice_ops.import_voices(other, out)
    assert added == {"reader": ["ref.wav", "source.m4a"]}  # its own voice.yaml kept
    assert "её" in (other.voices_root / "reader" / "voice.yaml").read_text("utf-8")
    assert voice_ops.import_voices(other, out) == {}

    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../../outside.txt", "x")
        z.writestr("a/b/c.txt", "x")
    assert voice_ops.import_voices(other, evil) == {}
    assert not (tmp_path / "outside.txt").exists()


def test_describe_jobs():
    jobs = [{"kind": "build", "project": "ролик", "status": "running", "done": 3, "total": 10,
             "eta_s": 170},
            {"kind": "design", "project": None, "status": "queued"}]
    assert launcher.describe_jobs(jobs, "ru") == ("сборка «ролик»: 3/10, ~3 мин\n"
                                                 "новый голос: в очереди")
    assert launcher.describe_jobs(jobs, "en").splitlines()[1] == "new voice: queued"


def test_version_endpoint(tmp_path):
    ws = Workspace.load(REPO / "config/engines.yaml", tmp_path / "projects")
    v = TestClient(create_app(ws, start_workers=False)).get("/api/version").json()
    assert v["version"] == launcher.code_version() and v["pid"] > 0
