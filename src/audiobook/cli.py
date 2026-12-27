"""Command line: `audiobook build|voices ...` and `audiobook-prep`. Thin: parse options, call
the pipeline (build.py, voice_ops.py, prep.py), print what it returns. The web server calls
the same functions, so nothing here may do work of its own.

    uv run audiobook build mybook                      # engines/voice from project.yaml
    uv run audiobook build mybook -e qwen3-ru          # one engine
    uv run audiobook build mybook --prep-only          # stop after prep; read the reviews
    uv run audiobook voices list
    uv run audiobook voices compare --lang ru            # every voice reads the same text
    uv run audiobook voices try ru-narrator --text "Своя фраза."
    uv run audiobook voices design calm-woman --lang ru -n 6 \\
        --instruct "A calm adult woman, native Russian speaker, soft low voice, slow pace."
    uv run audiobook voices save calm-woman 4            # keep candidate seed 4
    uv run audiobook voices clone my-voice ~/rec/me.m4a --start 3 --end 18
    uv run audiobook serve                                # the web app on 127.0.0.1:8765
    uv run audiobook install-app                          # ~/Applications/Озвучка.app
    uv run audiobook stop | restart                       # the app started from the Dock
    uv run audiobook-prep story.txt
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

import click

from .build import BuildOptions, build_project
from .errors import AudiobookError
from .homographs import load_lexicon
from .prep import DEFAULT_BASE_URL, DEFAULT_MODEL, make_llm, prepare_text_file
from .progress import Progress
from .voice_ops import clone_voice, compare_samples, design_candidates, save_candidate, try_voice
from .voices import VOICE_FILE, list_voices
from .workspace import DEFAULT_CONFIG, DEFAULT_PROJECTS, Workspace

T = TypeVar("T")

# shared option help (prep LLM)
BASE_URL_HELP = ("OpenAI-compatible server for prep (e.g. LM Studio http://localhost:1234/v1). "
                 "Default: run the LLM in-process with mlx-lm.")
MODEL_HELP = "Hugging Face MLX repo id; with --base-url, the server's model name."


class ClickProgress(Progress):
    def track(self, stage: str, items: Iterable[T], label: str | None = None) -> Iterator[T]:
        items = list(items)
        show = (lambda t: (t or "")[:40]) if stage == "render" else None
        with click.progressbar(items, label=label or stage, item_show_func=show) as bar:
            yield from bar

    def note(self, note) -> None:
        click.echo(note.message)


@contextmanager
def user_errors() -> Iterator[None]:
    """Problems the user can fix become a one-line `Error: ...`, not a traceback."""
    try:
        yield
    except AudiobookError as e:
        raise click.ClickException(e.message) from None


def setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    # per-request HTTP lines drown the progress bars; a level set on the "httpx" logger gets
    # reset by a model loader at runtime, so filter at the handler instead
    for handler in logging.getLogger().handlers:
        handler.addFilter(lambda r: r.levelno >= logging.WARNING
                          or not r.name.startswith(("httpx", "openai")))


config_option = click.option("--config", "config_path",
                             type=click.Path(exists=True, path_type=Path),
                             default=DEFAULT_CONFIG, show_default=True)


@click.group()
def cli() -> None:
    """Local audiobook generator."""


# --------------------------------------------------------------------------- build


@cli.command("build")
@click.argument("project")
@click.option("-e", "--engine", "engines", multiple=True,
              help="Profile from the config (repeatable). Default: project.yaml `engine`, "
                   "else all for the language.")
@config_option
@click.option("--projects", "projects_root", type=click.Path(file_okay=False, path_type=Path),
              default=DEFAULT_PROJECTS, show_default=True,
              help="Where project names are looked up.")
@click.option("--chapters", help="Audiobook: only these chapters, e.g. 1,3-5 (no M4B then).")
@click.option("--prep-only", is_flag=True, help="Stop after prep: read the reviews first.")
@click.option("--reprep", is_flag=True, help="Re-run prep even if up to date (old file -> .bak).")
@click.option("--skip-qa", is_flag=True, help="No Whisper check / re-rolls.")
@click.option("--title", help="Default: project.yaml, else document title, else project name.")
@click.option("--author", help="Default: project.yaml, else document author.")
@click.option("--cover", type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="Audiobook cover. Default: project.yaml `cover`.")
@click.option("--base-url", default=DEFAULT_BASE_URL, help=BASE_URL_HELP)
@click.option("--model", default=DEFAULT_MODEL, show_default=True, help=MODEL_HELP)
@click.option("--no-homographs", is_flag=True)
@click.option("-v", "--verbose", is_flag=True)
def build_cmd(project: str, engines: tuple[str, ...], config_path: Path, projects_root: Path,
              chapters: str | None, prep_only: bool, reprep: bool, skip_qa: bool,
              title: str | None, author: str | None, cover: Path | None, base_url: str | None,
              model: str, no_homographs: bool, verbose: bool) -> None:
    """Turn PROJECT (a name under --projects, or a directory) into an audiobook or, with
    `kind: voiceover` in its project.yaml, a voice-over track.

    The project directory must hold exactly one source.<docx|md|txt> (voice-over: source.txt).
    See docs/projects.md."""
    setup_logging(verbose)
    opts = BuildOptions(engines=list(engines), chapters=chapters, prep_only=prep_only,
                        reprep=reprep, skip_qa=skip_qa, title=title, author=author, cover=cover,
                        base_url=base_url, model=model, homographs=not no_homographs)
    ws = Workspace.load(config_path, projects_root)
    with user_errors():
        result = build_project(ws, ws.project_dir(project), opts, ClickProgress())

    what = (f"{result.chapters} chapters" if result.kind == "audiobook" else "voice-over")
    click.echo(f"{result.title!r}: {what}, lang {result.lang}")
    for note in result.notes:
        click.echo(note.message)
    if prep_only:
        click.echo(f"prepared text: {result.prepared}")
        return
    for name, r in result.engines.items():
        click.echo(f"{name} ({r.voice}): {r.render.rendered}/{r.render.chunks} chunks "
                   f"rendered in {r.render.render_s:.0f}s, {r.audio_s / 60:.1f} min audio, "
                   f"{len(r.render.flagged)} flagged by QA")
        if r.output and r.lufs is not None:
            capped = ", gain capped by peaks" if r.peak_limited else ""
            click.echo(f"  -> {r.output} ({r.lufs} LUFS{capped})")
        elif r.output:
            click.echo(f"  -> {r.output}")
    click.echo(f"listen: {result.listen_page}")


# --------------------------------------------------------------------------- voices


@cli.group("voices")
@config_option
@click.pass_context
def voices_cli(ctx: click.Context, config_path: Path) -> None:
    """Voice library: voices/<name>/voice.yaml. See voices/README.md."""
    ctx.obj = Workspace.load(config_path)


@voices_cli.command("list")
@click.pass_obj
def list_cmd(ws: Workspace) -> None:
    """Voices in the library."""
    with user_errors():
        voices = list_voices(ws.voices_root)
    for v in voices:
        missing = " (no ref.wav yet)" if v.engine == "qwen3" and not v.ref_wav.exists() else ""
        click.echo(f"{v.name:18} {v.lang}  {v.kind:15} {v.description}{missing}")
    click.echo(f"\n{len(voices)} voices in {ws.voices_root}")


@voices_cli.command("export")
@click.argument("names", nargs=-1)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), required=True)
@click.option("--with-source", is_flag=True, help="Include cloned voices' original recordings.")
@click.pass_obj
def export_cmd(ws: Workspace, names: tuple[str, ...], output: Path, with_source: bool) -> None:
    """Voices (default: all with a ref.wav) -> a zip, for another checkout or account."""
    from .voice_ops import export_voices

    with user_errors():
        done = export_voices(ws, output, list(names) or None, with_source)
    click.echo(f"{output}: {', '.join(done)}")


@voices_cli.command("import")
@click.argument("archive", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--replace", is_flag=True, help="Overwrite files that exist here.")
@click.pass_obj
def import_cmd(ws: Workspace, archive: Path, replace: bool) -> None:
    """Add voices from `voices export`: missing files only, unless --replace."""
    from .voice_ops import import_voices

    with user_errors():
        added = import_voices(ws, archive, replace)
    for name, files in added.items():
        click.echo(f"{name}: {', '.join(files)}")
    click.echo(f"{len(added)} voices updated" if added else "nothing new")


@voices_cli.command("try")
@click.argument("name")
@click.option("--text", help="Default: the standard sample, saved as sample.wav.")
@click.pass_obj
def try_cmd(ws: Workspace, name: str, text: str | None) -> None:
    """Render a voice reading the sample text (or your --text)."""
    with user_errors():
        try:
            out = try_voice(ws, name, text)
        except FileNotFoundError as e:
            raise click.ClickException(str(e)) from None
    click.echo(f"-> {out}")


@voices_cli.command("compare")
@click.option("--lang", default="ru", show_default=True)
@click.option("--again", is_flag=True, help="Re-render samples that already exist.")
@click.pass_obj
def compare_cmd(ws: Workspace, lang: str, again: bool) -> None:
    """Render the sample for every voice of a language -> voices/listen-<lang>.html."""
    with user_errors():
        _, page = compare_samples(ws, lang, again, ClickProgress())
    click.echo(f"listen: {page}")


@voices_cli.command("design")
@click.argument("name")
@click.option("--instruct", required=True,
              help="Describe the voice in English: who, age, pitch, pace, mood. "
                   "See voices/README.md.")
@click.option("--lang", default="ru", show_default=True)
@click.option("-n", "count", default=6, show_default=True, help="Candidates (seeds 1..n).")
@click.option("--seeds", help="Exact seeds instead of -n, e.g. 3,17,42.")
@click.pass_obj
def design_cmd(ws: Workspace, name: str, instruct: str, lang: str, count: int,
               seeds: str | None) -> None:
    """Qwen3 VoiceDesign: several candidate voices from one description, to pick by ear.

    Each candidate reads the design text (-> ref.wav, what gets cloned) and then the sample
    text *through the clone*, which is what a book will sound like."""
    picked = [int(s) for s in seeds.split(",")] if seeds else list(range(1, count + 1))
    with user_errors():
        result = design_candidates(ws, name, instruct, lang, picked, ClickProgress())
    if result.reset:
        click.echo("description changed: old candidates removed")
    click.echo(f"listen: {result.page}\nkeep one: uv run audiobook voices save {name} <seed>")


@voices_cli.command("save")
@click.argument("name")
@click.argument("seed", type=int)
@click.option("--description", help="Shown in `voices list`. Default: the instruct text.")
@click.pass_obj
def save_cmd(ws: Workspace, name: str, seed: int, description: str | None) -> None:
    """Keep design candidate SEED as voice NAME (other candidates are deleted)."""
    with user_errors():
        voice = save_candidate(ws, name, seed, description)
    click.echo(f"-> {voice.dir / VOICE_FILE}")


@voices_cli.command("clone")
@click.argument("name")
@click.argument("recording", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--lang", default="ru", show_default=True)
@click.option("--start", type=float, help="Seconds into the recording to start at.")
@click.option("--end", type=float, help="Seconds into the recording to stop at.")
@click.option("--transcript", help="Exact words in the clip. Default: Whisper, then check it.")
@click.option("--description", default="", help="Shown in `voices list`.")
@click.pass_obj
def clone_cmd(ws: Workspace, name: str, recording: Path, lang: str, start: float | None,
              end: float | None, transcript: str | None, description: str) -> None:
    """Make a voice from a real recording (any format ffmpeg reads).

    Use 5-20 s of one person speaking: no music, no noise, no other voices. Only clone a
    voice you have the right to use."""
    with user_errors():
        try:
            result = clone_voice(ws, name, recording, lang, start, end, transcript, description)
        except RuntimeError as e:  # ffmpeg missing
            raise click.ClickException(str(e)) from None
    for note in result.notes:
        click.echo(note.message)
    if result.transcribed:
        click.echo(f"Whisper heard: {result.voice.ref_text}\n⚠ check `ref_text` in "
                   f"{result.voice.dir / VOICE_FILE}: it must match the clip word for word, "
                   "or the clone mumbles")
    click.echo(f"-> {result.voice.dir}\nlisten: {result.voice.sample_wav}")


# --------------------------------------------------------------------------- serve


@cli.command("serve")
@config_option
@click.option("--projects", "projects_root", type=click.Path(file_okay=False, path_type=Path),
              default=DEFAULT_PROJECTS, show_default=True)
@click.option("--port", default=8765, show_default=True)
@click.option("--no-browser", is_flag=True, help="Don't open the browser.")
@click.option("-v", "--verbose", is_flag=True)
def serve_cmd(config_path: Path, projects_root: Path, port: int, no_browser: bool,
              verbose: bool) -> None:
    """The web app on http://127.0.0.1:PORT (this machine only)."""
    import threading
    import webbrowser

    import uvicorn

    from .web.app import create_app

    setup_logging(verbose)
    app = create_app(Workspace.load(config_path, projects_root))
    url = f"http://127.0.0.1:{port}/"
    if not no_browser:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    click.echo(f"Audiobook studio: {url} (Ctrl+C to stop)")
    # 127.0.0.1 only: no one else on the network can reach it
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info" if verbose else "warning")


# --------------------------------------------------------------------------- the Mac app

port_option = click.option("--port", default=8765, show_default=True)


@cli.command("start")
@port_option
def start_cmd(port: int) -> None:
    """Start the web app in the background (the Dock app does this). Log:
    ~/Library/Logs/Ozvuchka/server.log"""
    from . import launcher

    with user_errors():
        info = launcher.start(port)
    click.echo(f"{'already running' if info['already'] else 'started'}: {launcher.url(port)}/ "
               f"(pid {info['pid']})")


@cli.command("stop")
@port_option
@click.option("--wait", is_flag=True, help="Let unfinished jobs finish first.")
@click.option("--yes", is_flag=True, help="Don't ask, even if something is being made.")
@click.option("--force", is_flag=True, help="Kill it (a hung model).")
@click.option("--check", is_flag=True,
              help="Only print what is being made (empty: nothing), stop nothing.")
@click.option("--lang", type=click.Choice(["ru", "en"]), default="en", show_default=True,
              help="Language of --check's lines.")
def stop_cmd(port: int, wait: bool, yes: bool, force: bool, check: bool, lang: str) -> None:
    """Stop the web app. Unfinished jobs are re-queued and carry on at the next start."""
    from . import launcher

    jobs = launcher.active_jobs(port)
    if check:
        if jobs:
            click.echo(launcher.describe_jobs(jobs, lang))
        return
    if not launcher.running(port):
        click.echo("not running")
        return
    if jobs and wait:
        click.echo("waiting for:\n" + launcher.describe_jobs(jobs))
        launcher.wait_idle(port)
    elif jobs and not (yes or force):
        click.echo("still working on:\n" + launcher.describe_jobs(jobs))
        if not click.confirm("Stop anyway? (it carries on at the next start)"):
            raise SystemExit(1)
    with user_errors():
        launcher.stop(port, force=force)
    click.echo("stopped")


@cli.command("restart")
@port_option
def restart_cmd(port: int) -> None:
    """Stop and start again (after `git pull`); an open Dock app stays open."""
    from . import launcher

    with user_errors():
        info = launcher.restart(port)
    click.echo(f"running: {launcher.url(port)}/ (pid {info['pid']})")


@cli.command("install-app")
@port_option
@click.option("--name", default="Озвучка", show_default=True, help="The app's name.")
@click.option("--dir", "target_dir", type=click.Path(file_okay=False, path_type=Path),
              help="Default: ~/Applications")
@click.option("--pull", is_flag=True,
              help="git pull at every launch (a second checkout that follows a shared repo).")
def install_app_cmd(port: int, name: str, target_dir: Path | None, pull: bool) -> None:
    """Make the Dock app for this checkout (re-run after moving the repo)."""
    from . import launcher

    with user_errors():
        app = launcher.install_app(Path.cwd(), target_dir, name, port, pull)
    click.echo(f"{app}\nDrag it to the Dock (or: open {app.parent}). Quit from the Dock stops "
               "the server.")


# --------------------------------------------------------------------------- audiobook-prep


@click.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path),
              help="Default: <source>.prepared.txt")
@click.option("--base-url", default=DEFAULT_BASE_URL, help=BASE_URL_HELP)
@click.option("--model", default=DEFAULT_MODEL, show_default=True, help=MODEL_HELP)
@click.option("--thinking/--no-thinking", default=False, show_default=True,
              help="Qwen3.x thinking mode.")
@click.option("--no-cache", is_flag=True)
@click.option("--no-homographs", is_flag=True, help="Only normalize numbers/abbreviations.")
@click.option("--lexicon", "lexicon_path", type=click.Path(exists=True, path_type=Path),
              help="Homograph YAML. Default: the packaged data/homographs.yaml")
@click.option("-v", "--verbose", is_flag=True)
def prep_main(source: Path, output: Path | None, base_url: str | None, model: str,
              thinking: bool, no_cache: bool, no_homographs: bool, lexicon_path: Path | None,
              verbose: bool) -> None:
    """Prepare a text for TTS: numbers/abbreviations -> words, homograph stress."""
    setup_logging(verbose)
    output = output or source.with_suffix(".prepared.txt")
    llm = make_llm(base_url, model, thinking,
                   None if no_cache else source.parent / ".cache" / "llm.json")
    lexicon = {} if no_homographs else load_lexicon(lexicon_path)
    if lexicon:
        click.echo(f"homograph lexicon: {len(lexicon)} ambiguous word forms")
    items, review = prepare_text_file(source, output, llm, lexicon, model, ClickProgress())

    n_stress = sum(len(p.homographs.decisions) for p in items)
    attention = [str(i) for i, p in enumerate(items, 1) if p.needs_attention]
    click.echo(f"{len(items)} paragraphs, {n_stress} homographs -> {output}")
    click.echo(f"review: {review}")
    if attention:
        click.echo(f"⚠ check paragraphs: {', '.join(attention)}")


if __name__ == "__main__":
    cli()
