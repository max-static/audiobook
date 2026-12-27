"""Pipeline dataclasses -> JSON for the API.

Fields and @property values both go out (LineState.rendered, Job.eta_s: the UI shouldn't
re-derive them). Paths become URLs under /files/ when they are inside the projects or voices
folder, so the browser can play them; anything else goes out as its file name only (no
absolute paths in the API).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from urllib.parse import quote

from ..workspace import Workspace

_SKIP = {"renderer"}  # RenderResult.renderer: an engine object, not data


def file_url(ws: Workspace, path: Path) -> str | None:
    path = path.resolve()
    for prefix, root in (("projects", ws.projects_root), ("voices", ws.voices_root)):
        try:
            rel = path.relative_to(root.resolve())
        except ValueError:
            continue
        return f"/files/{prefix}/{quote(rel.as_posix())}"
    return None


def to_json(obj, ws: Workspace):
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        out = {f.name: to_json(getattr(obj, f.name), ws) for f in dataclasses.fields(obj)
               if f.name not in _SKIP}
        for name in dir(type(obj)):
            if isinstance(getattr(type(obj), name, None), property) and not name.startswith("_"):
                out[name] = to_json(getattr(obj, name), ws)
        return out
    if isinstance(obj, Path):
        return file_url(ws, obj) or obj.name
    if isinstance(obj, dict):
        return {str(k): to_json(v, ws) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json(v, ws) for v in obj]
    return obj
