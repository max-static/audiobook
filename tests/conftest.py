"""Shared fakes for pipeline tests: no models, no LLM."""

from pathlib import Path

import numpy as np
import pytest
import yaml

from audiobook import render
from audiobook.progress import Progress
from audiobook.workspace import Workspace

REPO = Path(__file__).resolve().parent.parent


class FakeEngine:
    """800 samples at 8 kHz (0.1 s) per call; the level encodes the seed, so takes differ."""

    sample_rate = 8000

    def __init__(self):
        self.calls = []
        self.seed = None

    def synthesize(self, text):
        self.calls.append((text, self.seed))
        level = 0.1 if self.seed is None else 0.1 + (self.seed % 7) / 100
        return np.full(800, level, dtype=np.float32)


class Recorder(Progress):
    def __init__(self):
        self.stages = []
        self.steps = 0

    def on_stage(self, stage, total, label):
        self.stages.append((stage, total))

    def on_step(self, stage, done, total):
        self.steps += 1


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr(render, "build_engine", lambda profile, base_dir: engine)
    monkeypatch.setattr("audiobook.build.make_llm", lambda *a: FakeLLM())
    ws = Workspace.load(REPO / "config/engines.yaml", tmp_path)
    return ws, engine


class FakeLLM:
    def complete(self, messages):
        return "[]"


def make_project(ws, name, source, **config):
    d = ws.projects_root / name
    d.mkdir(parents=True)
    (d / "source.txt").write_text(source, "utf-8")
    (d / "project.yaml").write_text(yaml.safe_dump(config), "utf-8")
    return d
