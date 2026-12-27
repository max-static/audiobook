"""Project directory: everything about one book or voice-over lives in projects/<name>/,
starting from exactly one source.<ext> (docx, md, txt) and an optional project.yaml
(docs/projects.md). Outputs (text/, audio/, book.json, listen.html, *.m4b / *.wav) are
written next to it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .errors import AudiobookError
from .ingest import SOURCE_SUFFIXES

SOURCE_STEM = "source"
CONFIG_FILE = "project.yaml"
KINDS = ("audiobook", "voiceover")


class ProjectError(AudiobookError):
    pass


@dataclass
class ProjectConfig:
    kind: str = "audiobook"
    engines: list[str] = field(default_factory=list)  # empty: every engine for the language
    voice: str | None = None                          # None: each engine's default voice
    title: str | None = None
    author: str | None = None
    cover: Path | None = None
    pauses: dict = field(default_factory=dict)        # voice-over: overrides config pauses
    output: dict = field(default_factory=dict)        # voice-over: overrides config output


_KEYS = {"kind", "engine", "voice", "title", "author", "cover", "pauses", "output"}


def load_project_config(directory: Path) -> ProjectConfig:
    """project.yaml, validated; no file = an audiobook with defaults. Unknown keys are errors:
    a typo like `voise:` would otherwise silently render the default voice."""
    path = directory / CONFIG_FILE
    if not path.exists():
        return ProjectConfig()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ProjectError(f"{path}: expected `key: value` lines",
                           "project_config_invalid", path=str(path))
    if unknown := set(data) - _KEYS:
        raise ProjectError(f"{path}: unknown keys {sorted(unknown)}; known: {sorted(_KEYS)}",
                           "project_config_invalid", path=str(path), keys=sorted(unknown))
    kind = data.get("kind", "audiobook")
    if kind not in KINDS:
        raise ProjectError(f"{path}: kind must be one of {KINDS}, got {kind!r}",
                           "project_config_invalid", path=str(path))
    engine = data.get("engine") or []
    cover = directory / data["cover"] if data.get("cover") else None
    if cover and not cover.is_file():
        raise ProjectError(f"{path}: cover not found: {cover}",
                           "project_config_invalid", path=str(path))
    for key in ("pauses", "output"):
        if not isinstance(data.get(key, {}), dict):
            raise ProjectError(f"{path}: `{key}` must be a mapping",
                               "project_config_invalid", path=str(path))
    return ProjectConfig(kind=kind, engines=[engine] if isinstance(engine, str) else list(engine),
                         voice=data.get("voice"), title=data.get("title"),
                         author=data.get("author"), cover=cover,
                         pauses=data.get("pauses") or {}, output=data.get("output") or {})


def resolve_project(project: str, root: Path) -> Path:
    """A path to an existing directory, else a name under `root`."""
    path = Path(project)
    directory = path if path.is_dir() else root / project
    if not directory.is_dir():
        raise ProjectError(f"project not found: {directory}", "project_not_found",
                           project=project)
    return directory


def find_source(directory: Path) -> Path:
    """The one source.<ext> file. None or several (even if one is unsupported) is an error:
    picking one silently would build the wrong text."""
    found = sorted(p for p in directory.iterdir()
                   if p.is_file() and p.stem == SOURCE_STEM and p.suffix)
    if not found:
        raise ProjectError(f"{directory}: no {SOURCE_STEM}.<ext> file "
                           f"(one of: {', '.join(SOURCE_SUFFIXES)})", "source_missing")
    if len(found) > 1:
        raise ProjectError(f"{directory}: more than one source file: "
                           f"{', '.join(p.name for p in found)}; keep exactly one",
                           "source_several", files=[p.name for p in found])
    source = found[0]
    if source.suffix.lower() not in SOURCE_SUFFIXES:
        raise ProjectError(f"{source}: unsupported format (one of: {', '.join(SOURCE_SUFFIXES)})",
                           "source_unsupported", file=source.name)
    return source
