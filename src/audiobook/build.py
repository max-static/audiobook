"""Build a project: an audiobook (M4B) or a voice-over track (WAV). `build_project` is what
`uv run audiobook build NAME` runs (cli.py) and what the web server's worker will run.

A project is a directory, projects/<name>/, holding exactly one source.<docx|md|txt> and an
optional project.yaml (docs/projects.md). `kind: voiceover` is handled by voiceover.py.
Audiobook output, next to the source:
    text/chNN.txt                    chapter as ingested (title = first paragraph)
    text/chNN.prepared.txt           what gets narrated: edit it, add '+', re-run -> only
                                     changed chunks re-render
    text/chNN.prepared.review.md     every LLM change and stress decision
    audio/<engine>/chNN.wav, qa.json, chunks/
    <name>.<engine>.m4b
    listen.html                     chapters per engine + chunks QA flagged, with players
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import soundfile as sf

from .engines import unload_models
from .errors import BuildError, Note
from .homographs import load_lexicon
from .ingest import Book, detect_lang, ingest
from .listen import write_listen_page
from .m4b import build_m4b
from .prep import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    make_llm,
    prepare_paragraph,
    retire_prepared,
    source_sha,
    write_prepared,
)
from .progress import SILENT, Progress
from .project import ProjectConfig, find_source, load_project_config
from .qa import Transcriber
from .render import Renderer, render_all
from .results import BuildResult, EngineResult
from .textprep import split_paragraphs
from .voiceover import build_voiceover
from .voices import load_voice, voices_root, with_voice
from .workspace import Workspace

log = logging.getLogger(__name__)


@dataclass
class BuildOptions:
    engines: list[str] = field(default_factory=list)  # empty: project.yaml, else all for lang
    chapters: str | None = None   # audiobook: "1,3-5" (no M4B then)
    prep_only: bool = False
    reprep: bool = False          # re-run prep even if up to date (old file -> .bak)
    skip_qa: bool = False
    title: str | None = None      # override project.yaml / the document
    author: str | None = None
    cover: Path | None = None
    base_url: str | None = DEFAULT_BASE_URL  # prep LLM server; None: in-process mlx-lm
    model: str = DEFAULT_MODEL
    homographs: bool = True


def parse_chapters(spec: str | None, count: int) -> list[int]:
    """'1,3-5' -> [1, 3, 4, 5] (1-based); None -> all."""
    if not spec:
        return list(range(1, count + 1))
    picked: set[int] = set()
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        picked.update(range(int(a), int(b or a) + 1))
    if bad := [n for n in picked if not 1 <= n <= count]:
        raise BuildError(f"chapters {bad} out of range 1-{count}", "chapters_out_of_range",
                         chapters=sorted(bad), count=count)
    return sorted(picked)


# --------------------------------------------------------------------------- prep


def prep_chapters(book: Book, lang: str, selected: list[int], book_dir: Path, manifest: dict,
                  llm_factory, lexicon_factory, model: str, reprep: bool,
                  progress: Progress = SILENT) -> list[Note]:
    """Write text/chNN.txt and (re)prepare where the source changed. Returns notes."""
    text_dir = book_dir / "text"
    text_dir.mkdir(parents=True, exist_ok=True)
    recorded = {c["n"]: c for c in manifest.get("chapters", [])}
    notes = []
    llm = lexicon = None
    for n in selected:
        chapter = book.chapters[n - 1]
        source = "\n\n".join(chapter.narrated)
        sha = source_sha(source)
        (text_dir / f"ch{n:02d}.txt").write_text(source + "\n", encoding="utf-8")
        prepared = text_dir / f"ch{n:02d}.prepared.txt"
        entry = recorded.setdefault(n, {"n": n})
        entry["title"] = chapter.title
        needed, note = retire_prepared(prepared, entry.get("prepared_from"), sha, reprep)
        if not needed:
            continue
        if note:
            notes.append(Note(note.code, f"ch{n:02d}: {note.message}",
                              {**note.params, "chapter": n}))
        if lang == "ru":
            llm = llm or llm_factory()
            lexicon = lexicon if lexicon is not None else lexicon_factory()
            items = [prepare_paragraph(p, llm.complete, lexicon)
                     for p in progress.track("prep", chapter.narrated, f"prep ch{n:02d}")]
            review = write_prepared(items, prepared, f"chapter {n}", model)
            attention = [i for i, p in enumerate(items, 1) if p.needs_attention]
            if attention:
                notes.append(Note("needs_attention", f"ch{n:02d}: ⚠ paragraphs "
                                  f"{', '.join(map(str, attention))} -> {review}",
                                  {"chapter": n, "items": attention, "review": str(review)}))
        else:  # English prep (normalization) isn't built yet: narrate the text as is
            prepared.write_text(f"# chapter {n}, not prepared (no English prep yet)\n\n"
                                + source + "\n", encoding="utf-8")
        entry["prepared_from"] = sha
    manifest["chapters"] = sorted(recorded.values(), key=lambda c: c["n"])
    return notes


# --------------------------------------------------------------------------- render


def select_profiles(config: dict, base_dir: Path, lang: str, engines: list[str],
                    voice: str | None) -> dict[str, dict]:
    """Engine profiles to render, each merged with its voice.

    No engines named: every profile for the language (with a voice: only those of the voice's
    engine). No voice: each profile's default voice. Raises VoiceError / BuildError."""
    known = config["engines"]
    if unknown := [n for n in engines if n not in known]:
        raise BuildError(f"unknown engines {unknown}; known: {list(known)}", "unknown_engine",
                         engines=unknown)
    root = voices_root(config, base_dir)
    chosen = load_voice(root, voice) if voice else None
    names = engines or [n for n, p in known.items() if p["lang"] == lang
                        and (chosen is None or p["engine"] == chosen.engine)]
    if not names:
        raise BuildError(f"no engine profile for lang {lang}"
                         + (f" and voice {voice!r}" if voice else ""), "no_engine",
                         lang=lang, voice=voice)
    return {n: with_voice(known[n], chosen or load_voice(root, known[n]["voice"]), base_dir)
            for n in names}


def render_audiobook(name: str, profile: dict, base_dir: Path, book: Book, selected: list[int],
                     book_dir: Path, config: dict, transcriber: Transcriber | None,
                     progress: Progress = SILENT) -> EngineResult:
    renderer = Renderer(name, profile, base_dir, book_dir)
    chapters = {n: split_paragraphs((book_dir / "text" / f"ch{n:02d}.prepared.txt")
                                    .read_text(encoding="utf-8")) for n in selected}
    texts = [t for paras in chapters.values() for p in paras for t in renderer.chunks(p)]
    rendered = render_all(renderer, texts, transcriber, config.get("qa", {}), progress)
    wavs = [renderer.assemble(n, chapters[n], book.chapters[n - 1].title is not None,
                              config["pauses"]) for n in selected]
    unload_models()
    audio_s = sum(sf.info(str(w)).duration for w in wavs)
    return EngineResult(name, profile["voice"], rendered, wavs, audio_s)


# --------------------------------------------------------------------------- build


def build_audiobook(source: Path, project_dir: Path, project_name: str, cfg: ProjectConfig,
                    config: dict, base_dir: Path, opts: BuildOptions, prep: dict,
                    transcriber: Transcriber | None, progress: Progress = SILENT) -> BuildResult:
    book = ingest(source, fallback_title=project_name)
    book.title = opts.title or cfg.title or book.title
    book.author = opts.author or cfg.author or book.author
    lang = detect_lang(book.text)
    if not book.chapters:
        raise BuildError(f"{source}: no text found", "no_text")
    selected = parse_chapters(opts.chapters, len(book.chapters))
    profiles = select_profiles(config, base_dir, lang, opts.engines or cfg.engines, cfg.voice)
    result = BuildResult("audiobook", book.title, lang, project_dir / "text",
                         chapters=len(book.chapters))

    manifest_path = project_dir / "book.json"
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {}
    manifest.update(source=source.name, title=book.title, author=book.author, lang=lang)
    result.notes = prep_chapters(book, lang, selected, project_dir, manifest, **prep,
                                 progress=progress)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8")
    if opts.prep_only:
        return result

    for name, profile in profiles.items():
        r = render_audiobook(name, profile, base_dir, book, selected, project_dir, config,
                             transcriber, progress)
        if opts.chapters is None:
            fallback = "Глава" if lang == "ru" else "Chapter"
            titles = [c.title or f"{fallback} {i}" for i, c in enumerate(book.chapters, 1)]
            r.output = build_m4b(r.wavs, titles, project_dir / f"{project_name}.{name}.m4b",
                                 book.title, book.author, opts.cover or cfg.cover)
        result.engines[name] = r
    rows = [f"{n}. {book.chapters[n - 1].title or f'Chapter {n}'}" for n in selected]
    result.listen_page = write_listen_page(book.title, rows, result.engines, project_dir,
                                           "Fix the text in text/chNN.prepared.txt and re-run.")
    return result


def build_project(ws: Workspace, project_dir: Path, opts: BuildOptions | None = None,
                  progress: Progress = SILENT) -> BuildResult:
    """Prep, render, check and assemble one project. Raises AudiobookError subclasses for
    problems the user can fix (missing source, unknown voice, ...)."""
    opts = opts or BuildOptions()
    source = find_source(project_dir)
    cfg = load_project_config(project_dir)
    project_name = project_dir.resolve().name
    prep = {"llm_factory": lambda: make_llm(opts.base_url, opts.model, False,
                                            project_dir / ".cache" / "llm.json"),
            "lexicon_factory": lambda: load_lexicon() if opts.homographs else {},
            "model": opts.model, "reprep": opts.reprep}
    transcriber = None if opts.skip_qa else Transcriber(ws.config["whisper_model"])  # lazy

    if cfg.kind == "voiceover":
        if opts.chapters or opts.cover:
            raise BuildError("--chapters and --cover are for audiobooks", "audiobook_only")
        if source.suffix != ".txt":
            raise BuildError(f"{source}: a voice-over reads source.txt (markdown later)",
                             "voiceover_needs_txt")
        text = source.read_text(encoding="utf-8")
        lang = detect_lang(text)
        profiles = select_profiles(ws.config, ws.base_dir, lang, opts.engines or cfg.engines,
                                   cfg.voice)
        return build_voiceover(text, source.name, project_dir,
                               opts.title or cfg.title or project_name, project_name, lang, cfg,
                               ws.config, ws.base_dir, profiles, prep, opts.prep_only,
                               transcriber, progress)
    return build_audiobook(source, project_dir, project_name, cfg, ws.config, ws.base_dir, opts,
                           prep, transcriber, progress)
