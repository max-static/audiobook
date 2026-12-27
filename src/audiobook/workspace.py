"""Where things live: the engine config (config/engines.yaml), projects/ and the voice library.

One object the CLI builds from its options and the web server builds once at start, so the
pipeline functions don't each take config + base_dir + roots.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from .project import resolve_project
from .voices import voices_root

DEFAULT_CONFIG = Path("config/engines.yaml")
DEFAULT_PROJECTS = Path("projects")


@dataclass
class Workspace:
    config: dict
    base_dir: Path       # the config file's directory: paths in the config are relative to it
    projects_root: Path

    @classmethod
    def load(cls, config_path: Path = DEFAULT_CONFIG,
             projects_root: Path = DEFAULT_PROJECTS) -> Workspace:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        return cls(config, config_path.resolve().parent, projects_root)

    @property
    def voices_root(self) -> Path:
        return voices_root(self.config, self.base_dir)

    def project_dir(self, project: str) -> Path:
        """A project name under projects_root, or a path to a project directory."""
        return resolve_project(project, self.projects_root)

    # ------------------------------------------------------------------ app settings

    @property
    def settings_path(self) -> Path:
        """The web app's own settings (default voice, ...): user data, next to the projects."""
        return self.projects_root / ".settings.json"

    def settings(self) -> dict:
        path = self.settings_path
        return json.loads(path.read_text("utf-8")) if path.exists() else {}

    def update_settings(self, **values) -> dict:
        data = {**self.settings(), **values}
        data = {k: v for k, v in data.items() if v is not None}
        self.projects_root.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        return data
