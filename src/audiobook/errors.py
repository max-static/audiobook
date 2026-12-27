"""Errors and notes the pipeline hands to whoever runs it (CLI, web server).

Each carries an English `message` (what the CLI prints) plus a stable `code` and `params`,
so the web UI can show its own wording in the user's language instead of
parsing English.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class AudiobookError(Exception):
    """A problem the user can fix (bad project, unknown voice, ...), not a bug."""

    def __init__(self, message: str, code: str = "error", **params):
        super().__init__(message)
        self.message = message
        self.code = code
        self.params = params


class BuildError(AudiobookError):
    pass


@dataclass
class Note:
    """Something worth telling the user that isn't an error (prep backed up an edited file,
    lines need a look)."""

    code: str
    message: str
    params: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message
