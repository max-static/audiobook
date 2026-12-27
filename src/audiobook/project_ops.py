"""Project management for the UI: create, list, duplicate, delete, change settings. A project
is still just projects/<name>/ with source.<ext> + project.yaml (docs/projects.md), so the CLI
builds whatever the UI made and the other way round.
"""

from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from .errors import AudiobookError
from .ingest import SOURCE_SUFFIXES
from .project import CONFIG_FILE, KINDS, ProjectError, find_source, load_project_config
from .voices import load_voice, profile_for
from .workspace import Workspace

TRASH = ".trash"  # deleted projects go here, not to oblivion: they hold the user's edits
# outputs a duplicate doesn't copy: audio is re-rendered (or cached under the new name)
_NOT_COPIED = {"audio", ".cache", "listen.html"}


@dataclass
class ProjectSummary:
    name: str
    kind: str
    title: str
    voice: str | None
    engine: str | None
    outputs: list[Path]    # delivered files: <name>.<engine>.wav / .m4b
    prepared: bool         # prep has run (the script can be opened)
    updated: float         # mtime of the newest file directly in the project dir


def slugify(title: str) -> str:
    """A directory name from a title: letters (Cyrillic too), digits, '-'."""
    slug = re.sub(r"[^\w-]+", "-", title.strip().lower(), flags=re.UNICODE).strip("-_")
    return slug[:60] or "project"


def _unique(root: Path, slug: str) -> str:
    name, n = slug, 2
    while (root / name).exists():
        name, n = f"{slug}-{n}", n + 1
    return name


def _project_dir(ws: Workspace, name: str) -> Path:
    if not name or name.startswith(".") or "/" in name or "\\" in name:
        raise ProjectError(f"bad project name {name!r}", "project_not_found", project=name)
    d = ws.projects_root / name
    if not d.is_dir():
        raise ProjectError(f"project not found: {d}", "project_not_found", project=name)
    return d


def engine_for_voice(ws: Workspace, voice: str) -> str:
    """The engine profile that renders this voice (its engine and language)."""
    v = load_voice(ws.voices_root, voice)
    return profile_for(ws.config, v.engine, v.lang)[0]


def write_config(directory: Path, **values) -> None:
    """Update project.yaml keys (None removes a key). Comments in the file are not kept."""
    path = directory / CONFIG_FILE
    data = (yaml.safe_load(path.read_text("utf-8")) or {}) if path.exists() else {}
    data.update(values)
    data = {k: v for k, v in data.items() if v is not None}
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), "utf-8")
    load_project_config(directory)  # validate what we wrote


def create_project(ws: Workspace, title: str, kind: str, voice: str,
                   text: str | None = None, upload: tuple[str, bytes] | None = None) -> str:
    """New project from pasted text or an uploaded file (name, bytes). Returns its name."""
    if kind not in KINDS:
        raise ProjectError(f"kind must be one of {KINDS}", "bad_kind", kind=kind)
    if (text is None) == (upload is None):
        raise ProjectError("give either text or a file", "source_missing")
    if upload:
        suffix = Path(upload[0]).suffix.lower()
        allowed = (".txt",) if kind == "voiceover" else SOURCE_SUFFIXES
        if suffix not in allowed:
            raise ProjectError(f"unsupported file {upload[0]!r}: one of {', '.join(allowed)}",
                               "source_unsupported", file=upload[0])
    elif not text.strip():
        raise ProjectError("the text is empty", "no_text")
    engine = engine_for_voice(ws, voice)
    ws.projects_root.mkdir(parents=True, exist_ok=True)
    name = _unique(ws.projects_root, slugify(title))
    d = ws.projects_root / name
    d.mkdir()
    if upload:
        (d / f"source{Path(upload[0]).suffix.lower()}").write_bytes(upload[1])
    else:
        (d / "source.txt").write_text(text.replace("\r\n", "\n"), "utf-8")
    write_config(d, kind=kind, title=title.strip() or None, engine=engine, voice=voice)
    return name


def summary(ws: Workspace, name: str) -> ProjectSummary:
    d = _project_dir(ws, name)
    cfg = load_project_config(d)
    outputs = sorted(p for p in d.iterdir()
                     if p.is_file() and p.name.startswith(f"{name}.")
                     and p.suffix in (".wav", ".m4b"))
    files = [p for p in d.iterdir() if p.is_file()]
    prepared = (d / "script.json").exists() or (d / "book.json").exists()
    return ProjectSummary(name, cfg.kind, cfg.title or name, cfg.voice,
                          cfg.engines[0] if cfg.engines else None, outputs, prepared,
                          max((p.stat().st_mtime for p in files), default=d.stat().st_mtime))


def list_projects(ws: Workspace) -> list[ProjectSummary]:
    """Newest first. A broken project (bad project.yaml) is skipped, not fatal."""
    if not ws.projects_root.is_dir():
        return []
    found = []
    for d in ws.projects_root.iterdir():
        if d.is_dir() and not d.name.startswith("."):
            try:
                find_source(d)
                found.append(summary(ws, d.name))
            except AudiobookError:
                continue
    return sorted(found, key=lambda p: p.updated, reverse=True)


def update_settings(ws: Workspace, name: str, title: str | None = None,
                    voice: str | None = None) -> ProjectSummary:
    """Rename the title or switch the voice (and with it the engine)."""
    d = _project_dir(ws, name)
    values = {}
    if title is not None:
        values["title"] = title.strip() or None
    if voice is not None:
        values.update(voice=voice, engine=engine_for_voice(ws, voice))
    write_config(d, **values)
    return summary(ws, name)


def duplicate_project(ws: Workspace, name: str, title: str | None = None) -> str:
    """Copy source, settings and prepared text (with the user's edits); not the audio."""
    d = _project_dir(ws, name)
    title = title or f"{load_project_config(d).title or name} (2)"
    new = _unique(ws.projects_root, slugify(title))
    shutil.copytree(d, ws.projects_root / new,
                    ignore=lambda src, names: [n for n in names if Path(src) == d and (
                        n in _NOT_COPIED or n.startswith(f"{name}."))])
    write_config(ws.projects_root / new, title=title)
    return new


def delete_project(ws: Workspace, name: str) -> Path:
    """Move to projects/.trash/<name>-<time>/ (recoverable in Finder). Returns where."""
    d = _project_dir(ws, name)
    trash = ws.projects_root / TRASH
    trash.mkdir(exist_ok=True)
    target = trash / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    d.rename(target)
    return target
