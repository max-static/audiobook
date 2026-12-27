"""Voice designer sessions for the web UI: a casting session, not a form.

One description = one session in voices/.design/<id>/ (design.yaml + seed-N/{ref,sample}.wav,
the same layout as the CLI's voices/<name>/candidates/, so voice_ops does the work). A new
description starts a new session and the old ones stay, to go back to. "More" designs the
next seeds into the same session. Favourites and which candidates were kept (as which
library voice) live in the session's state.yaml. The voice is named only when it is kept.
"""

from __future__ import annotations

import hashlib
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .errors import AudiobookError
from .progress import SILENT, Progress
from .project_ops import slugify
from .voice_ops import copy_candidate, design_into, design_spec
from .voices import QWEN_LANGUAGE, REF_WAV, SAMPLE_WAV, Voice
from .workspace import Workspace

SESSIONS = ".design"
STATE = "state.yaml"
BATCH = 6


class DesignError(AudiobookError):
    pass


@dataclass
class Candidate:
    seed: int
    ref: Path | None          # the designed reference ("Образец"); None = not designed yet
    sample: Path | None       # the clone reading ordinary text; None = not cloned yet
    starred: bool = False
    kept_as: str | None = None  # library voice made from it


@dataclass
class Session:
    id: str
    instruct: str
    lang: str
    created: float
    seeds: list[int]                      # asked for so far, in order
    candidates: list[Candidate] = field(default_factory=list)

    @property
    def ready(self) -> int:
        return sum(1 for c in self.candidates if c.ref and c.sample)


def _root(ws: Workspace) -> Path:
    return ws.voices_root / SESSIONS


def _dir(ws: Workspace, session_id: str) -> Path:
    d = _root(ws) / session_id
    if not session_id.isalnum() or not (d / "design.yaml").exists():
        raise DesignError(f"no design session {session_id!r}", "session_not_found",
                          session=session_id)
    return d


def _state(d: Path) -> dict:
    path = d / STATE
    return (yaml.safe_load(path.read_text("utf-8")) or {}) if path.exists() else {}


def _save_state(d: Path, state: dict) -> None:
    (d / STATE).write_text(yaml.safe_dump(state, allow_unicode=True), "utf-8")


def load_session(ws: Workspace, session_id: str) -> Session:
    d = _dir(ws, session_id)
    spec = yaml.safe_load((d / "design.yaml").read_text("utf-8"))
    st = _state(d)
    seeds = list(st.get("seeds", []))
    cands = []
    for seed in seeds:
        c = d / f"seed-{seed}"
        cands.append(Candidate(seed, c / REF_WAV if (c / REF_WAV).exists() else None,
                               c / SAMPLE_WAV if (c / SAMPLE_WAV).exists() else None,
                               seed in st.get("starred", []), st.get("kept", {}).get(seed)))
    return Session(session_id, spec["instruct"], spec["lang"], st.get("created", 0.0), seeds,
                   cands)


def list_sessions(ws: Workspace) -> list[Session]:
    root = _root(ws)
    if not root.is_dir():
        return []
    found = [load_session(ws, d.name) for d in root.iterdir() if (d / "design.yaml").exists()]
    return sorted(found, key=lambda s: s.created, reverse=True)


def start_session(ws: Workspace, instruct: str, lang: str = "ru") -> Session:
    """A session for this description; the same description again reopens its session."""
    instruct = " ".join(instruct.split())
    if not instruct:
        raise DesignError("describe the voice first", "empty_description")
    if lang not in QWEN_LANGUAGE:
        raise DesignError(f"no voice design for {lang!r}", "no_engine", lang=lang)
    spec = design_spec(instruct, lang)
    session_id = hashlib.sha256(f"{lang}\n{instruct}".encode()).hexdigest()[:12]
    d = _root(ws) / session_id
    if not (d / "design.yaml").exists():
        d.mkdir(parents=True, exist_ok=True)
        (d / "design.yaml").write_text(yaml.safe_dump(spec, allow_unicode=True), "utf-8")
        _save_state(d, {"created": time.time(), "seeds": []})
    else:  # reopened: newest again
        st = _state(d)
        st["created"] = time.time()
        _save_state(d, st)
    return load_session(ws, session_id)


def add_seeds(ws: Workspace, session_id: str, count: int = BATCH) -> list[int]:
    """Reserve the next `count` seeds (shown as waiting at once); generate() renders them."""
    d = _dir(ws, session_id)
    st = _state(d)
    seeds = st.setdefault("seeds", [])
    new = list(range(max(seeds, default=0) + 1, max(seeds, default=0) + 1 + count))
    seeds.extend(new)
    _save_state(d, st)
    return new


def generate(ws: Workspace, session_id: str, seeds: list[int],
             progress: Progress = SILENT) -> Session:
    d = _dir(ws, session_id)
    spec = yaml.safe_load((d / "design.yaml").read_text("utf-8"))
    design_into(ws, d, spec, seeds, progress)
    return load_session(ws, session_id)


def set_star(ws: Workspace, session_id: str, seed: int, on: bool) -> Session:
    d = _dir(ws, session_id)
    st = _state(d)
    starred = set(st.get("starred", []))
    (starred.add if on else starred.discard)(seed)
    st["starred"] = sorted(starred)
    _save_state(d, st)
    return load_session(ws, session_id)


def keep(ws: Workspace, session_id: str, seed: int, title: str) -> Voice:
    """Candidate -> a library voice, named by the user. The session stays (keep another one,
    or come back later)."""
    title = " ".join(title.split())
    if not title:
        raise DesignError("give the voice a name", "empty_name")
    d = _dir(ws, session_id)
    session = load_session(ws, session_id)
    c = next((c for c in session.candidates if c.seed == seed), None)
    if c is None or not c.ref:
        raise DesignError(f"no candidate {seed}", "candidate_not_found", voice=title, seed=seed)
    name = slugify(title)
    voice = copy_candidate(ws, d, seed, name, title=title)
    st = _state(d)
    st.setdefault("kept", {})[seed] = name
    _save_state(d, st)
    return voice


def delete_session(ws: Workspace, session_id: str) -> None:
    shutil.rmtree(_dir(ws, session_id))
