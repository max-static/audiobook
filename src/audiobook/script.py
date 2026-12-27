"""Voice-over script (.txt): lines are read in order; the line breaks after a line set the pause.

    lalala. lala.         one line break    -> pauses.line         (a reader's breath)
    bebebe.               1 blank line      -> pauses.blank_lines[0] (paragraph)
                          2 blank lines     -> pauses.blank_lines[1]
    hehehe.               3+ blank lines    -> pauses.blank_lines[-1]

Unlike a book, a line break inside a paragraph is *not* joined away: the user writes line
breaks where a reader would make a short pause. Lines starting with '#' are comments (the
prepared file's header) and count as nothing, not as blank lines.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Line:
    text: str
    blank_after: int = 0  # blank lines between this line and the next; 0 = plain line break


def parse_script(text: str) -> list[Line]:
    lines: list[Line] = []
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        clean = " ".join(raw.split())
        if clean:
            lines.append(Line(clean))
        elif lines:
            lines[-1].blank_after += 1
    if lines:
        lines[-1].blank_after = 0  # trailing blank lines: the track ends with `tail` anyway
    return lines


def render_script(lines: list[Line]) -> str:
    """Inverse of parse_script (normalized whitespace): the prepared file keeps the layout,
    so pauses can be tuned there too."""
    return "".join(line.text + "\n" * (1 + line.blank_after) for line in lines)


def pause_after(line: Line, pauses: dict) -> float:
    if not line.blank_after:
        return float(pauses["line"])
    gaps = pauses["blank_lines"]
    return float(gaps[min(line.blank_after, len(gaps)) - 1])
