"""listen.html for a project: a row per chapter (or the one voice-over track) and a column per
engine, then the chunks QA flagged, with players. CER can't hear stress: listen anyway."""

from __future__ import annotations

import html
from pathlib import Path

from .results import EngineResult


def _audio(path: Path, base: Path) -> str:
    rel = html.escape(str(path.relative_to(base)))
    return f'<audio controls preload="none" src="{rel}"></audio>'


def write_listen_page(title: str, rows: list[str], results: dict[str, EngineResult],
                      project_dir: Path, fix_hint: str) -> Path:
    """results[engine].wavs[i] is row i's audio."""
    css = ("body{font:15px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;"
           "padding:0 1rem}td{padding:.3rem .6rem;vertical-align:top}audio{width:22rem}"
           ".t{color:#555}.bad{background:#fff3f0}")
    out = [(f"<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title>"
            f"<style>{css}</style><h1>{html.escape(title)}</h1>")]
    out.append("<table><tr><th></th>"
               + "".join(f"<th>{html.escape(n)}</th>" for n in results) + "</tr>")
    for i, label in enumerate(rows):
        out.append(f"<tr><td>{html.escape(label)}</td>"
                   + "".join(f"<td>{_audio(r.wavs[i], project_dir)}</td>"
                             for r in results.values()) + "</tr>")
    out.append("</table>")
    for name, r in results.items():
        out.append(f"<h2>{html.escape(name)}: chunks flagged by QA ({len(r.render.flagged)})</h2>")
        if not r.render.flagged:
            out.append("<p>None (or QA skipped). QA can't hear stress: listen anyway.</p>")
            continue
        out.append("<p>CER excludes numbers; a number mismatch is flagged separately. "
                   f"{html.escape(fix_hint)}</p><table>")
        for text, check in r.render.flagged:
            wav = r.render.renderer.chosen(text)
            numbers = "" if check.numbers_ok else " · numbers differ"
            out.append(f"<tr class=bad><td>{_audio(wav, project_dir)}<br>CER {check.cer:.0%}"
                       f"{numbers}</td><td>{html.escape(text)}<br>"
                       f"<span class=t>heard: {html.escape(check.transcript)}</span></td></tr>")
        out.append("</table>")
    page = project_dir / "listen.html"
    page.write_text("\n".join(out), encoding="utf-8")
    return page
