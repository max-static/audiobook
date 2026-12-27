"""Voice-over project (`kind: voiceover`): source.txt -> prep per line (layout kept) -> chunk ->
synthesize (cached) -> QA -> one track with pauses from the line breaks -> delivery WAV.

Voice first, video second: no timecodes, the video is cut to the audio. Pauses mark the
paragraph boundaries so they're easy to find in the editor's waveform (script.py).

Output in projects/<name>/:
    text/script.prepared.txt         what gets narrated, same line layout as source.txt: fix
                                     words, add '+', change blank lines (= pauses), re-run;
                                     only changed lines re-render
    text/script.prepared.review.md   every LLM change and stress decision
    text/script.prep.json            the same per line, for the UI's sidebar (lines.py)
    audio/<engine>/track.wav, qa.json, chunks/
    <name>.<engine>.wav              48 kHz / 24-bit mono, -18 LUFS (export.py): the editor's file
    listen.html
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import soundfile as sf

from .engines import unload_models
from .errors import BuildError, Note
from .export import export_wav
from .listen import write_listen_page
from .prep import (
    prepare_paragraph,
    prepared_header,
    retire_prepared,
    source_sha,
    write_review,
)
from .progress import SILENT, Progress
from .project import ProjectConfig, ProjectError
from .qa import Transcriber
from .render import Renderer, render_all
from .results import BuildResult, EngineResult
from .script import Line, parse_script, render_script

PREPARED = "script.prepared.txt"
PREP_INFO = "script.prep.json"
MANIFEST = "script.json"


def settings(config: dict, cfg: ProjectConfig) -> tuple[dict, dict]:
    """Pauses and output: config/engines.yaml `voiceover`, overridden by project.yaml."""
    base = config["voiceover"]
    merged = []
    for key, override in (("pauses", cfg.pauses), ("output", cfg.output)):
        if unknown := set(override) - set(base[key]):
            raise ProjectError(f"project.yaml {key}: unknown keys {sorted(unknown)}; "
                               f"known: {sorted(base[key])}", "project_config_invalid",
                               path="project.yaml", keys=sorted(unknown))
        merged.append({**base[key], **override})
    return merged[0], merged[1]


def prep_script(text: str, source_name: str, lang: str, text_dir: Path, manifest: dict,
                llm_factory, lexicon_factory, model: str, reprep: bool,
                progress: Progress = SILENT) -> list[Note]:
    """(Re)write text/script.prepared.txt when the source changed. Returns notes.

    Each line is prepared on its own: a line is a unit of speech here, and joining lines for
    the LLM would lose where the user's line breaks were."""
    text_dir.mkdir(parents=True, exist_ok=True)
    prepared = text_dir / PREPARED
    sha = source_sha(text)
    needed, note = retire_prepared(prepared, manifest.get("prepared_from"), sha, reprep)
    notes = [note] if note else []
    if not needed:
        return notes
    lines = parse_script(text)
    if lang == "ru":
        llm, lexicon = llm_factory(), lexicon_factory()
        items = [prepare_paragraph(line.text, llm.complete, lexicon)
                 for line in progress.track("prep", lines, "prep")]
        # the LLM may answer with a line break inside a line; that would be a new pause
        lines = [Line(" ".join(p.text.split()), line.blank_after)
                 for p, line in zip(items, lines)]
        prepared.write_text(prepared_header(source_name, model) + render_script(lines),
                            encoding="utf-8")
        review = write_review(items, prepared, source_name)
        info = [{"source": p.original, "prepared": line.text,
                 "changes": [asdict(c) for c in p.changes], "problems": p.problems,
                 "needs_attention": p.needs_attention} for p, line in zip(items, lines)]
        (text_dir / PREP_INFO).write_text(json.dumps(info, ensure_ascii=False, indent=1),
                                          "utf-8")
        attention = [i for i, p in enumerate(items, 1) if p.needs_attention]
        if attention:
            notes.append(Note("needs_attention", f"⚠ lines {', '.join(map(str, attention))} "
                              f"(numbered in the review) -> {review}",
                              {"items": attention, "review": str(review)}))
    else:  # English prep (normalization) isn't built yet: narrate the text as is
        (text_dir / PREP_INFO).unlink(missing_ok=True)
        prepared.write_text("# not prepared (no English prep yet)\n\n" + render_script(lines),
                            encoding="utf-8")
    manifest["prepared_from"] = sha
    return notes


def build_voiceover(text: str, source_name: str, project_dir: Path, title: str,
                    project_name: str, lang: str, cfg: ProjectConfig, config: dict,
                    base_dir: Path, profiles: dict[str, dict], prep: dict, prep_only: bool,
                    transcriber: Transcriber | None,
                    progress: Progress = SILENT) -> BuildResult:
    pauses, output = settings(config, cfg)
    if not parse_script(text):
        raise BuildError(f"{source_name}: no text found", "no_text")
    prepared = project_dir / "text" / PREPARED
    result = BuildResult("voiceover", title, lang, prepared)
    manifest_path = project_dir / MANIFEST
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {}
    manifest.update(source=source_name, lang=lang)
    result.notes = prep_script(text, source_name, lang, project_dir / "text", manifest, **prep,
                               progress=progress)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8")
    if prep_only:
        return result

    lines = parse_script(prepared.read_text(encoding="utf-8"))
    for name, profile in profiles.items():
        renderer = Renderer(name, profile, base_dir, project_dir)
        texts = [t for line in lines for t in renderer.chunks(line.text)]
        rendered = render_all(renderer, texts, transcriber, config.get("qa", {}), progress)
        track = renderer.assemble_track(lines, pauses)
        unload_models()
        exported = export_wav(track, project_dir / f"{project_name}.{name}.wav", **output)
        result.engines[name] = EngineResult(
            name, profile["voice"], rendered, [exported.path],
            sf.info(str(exported.path)).duration, output=exported.path, lufs=exported.lufs,
            peak_limited=exported.peak_limited)
    result.listen_page = write_listen_page(title, ["Track"], result.engines, project_dir,
                                           f"Fix the text in text/{PREPARED} and re-run.")
    return result
