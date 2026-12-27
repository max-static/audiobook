"""Voice library operations: samples, VoiceDesign casting, cloning a recording (voices.py has
the data model). The CLI `audiobook voices ...` (cli.py) and the web server call these.

    sample / compare     every voice reads SAMPLE_TEXT, so voices compare by ear
    design_candidates    one description, N seeds -> candidates/seed-N/{ref,sample}.wav
    save_candidate       keep one candidate as a library voice
    clone_voice          a recording -> ref.wav (+ Whisper transcript) -> a library voice
"""

from __future__ import annotations

import html
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import soundfile as sf
import yaml

from .audio import save_wav
from .engines import QwenDesignedVoiceEngine, build_engine, unload_models
from .errors import Note
from .progress import SILENT, Progress
from .textprep import prepare_text
from .voices import (
    DESIGN_TEXT,
    QWEN_LANGUAGE,
    REF_WAV,
    SAMPLE_TEXT,
    SAMPLE_WAV,
    VOICE_FILE,
    Voice,
    VoiceError,
    list_voices,
    load_voice,
    profile_for,
    with_voice,
)
from .workspace import Workspace

CANDIDATES = "candidates"
# Qwen3 clones from a few seconds of speech; past ~20 s it only gets slower, under ~5 s
# the voice is underdetermined.
CLONE_SECONDS = (5.0, 20.0)


def _engine(voice: Voice, ws: Workspace):
    _, profile = profile_for(ws.config, voice.engine, voice.lang)
    merged = with_voice(profile, voice, ws.base_dir)
    return build_engine(merged, ws.base_dir), merged


def render_sample(ws: Workspace, voice: Voice, text: str, out: Path) -> Path:
    engine, profile = _engine(voice, ws)
    audio = engine.synthesize(prepare_text(text, voice.lang, profile.get("stress", "none"),
                                           profile.get("marks", "strip")))
    save_wav(out, audio, engine.sample_rate)
    return out


def _page(path: Path, title: str, intro: str, rows: list[tuple[str, list[Path]]]) -> Path:
    css = ("body{font:15px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;"
           "padding:0 1rem}td{padding:.3rem .6rem;vertical-align:top}audio{width:20rem}")
    out = [(f"<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title>"
            f"<style>{css}</style><h1>{html.escape(title)}</h1><p>{html.escape(intro)}</p>"
            "<table>")]
    for label, wavs in rows:
        players = "".join(f'<td><audio controls preload="none" '
                          f'src="{html.escape(str(w.relative_to(path.parent)))}"></audio></td>'
                          for w in wavs)
        out.append(f"<tr><td>{html.escape(label)}</td>{players}</tr>")
    path.write_text("\n".join(out) + "</table>", encoding="utf-8")
    return path


def try_voice(ws: Workspace, name: str, text: str | None = None) -> Path:
    """The voice reading `text` (-> try.wav) or the standard sample (-> sample.wav)."""
    voice = load_voice(ws.voices_root, name)
    out = voice.dir / ("try.wav" if text else SAMPLE_WAV)
    return render_sample(ws, voice, text or SAMPLE_TEXT[voice.lang], out)


def compare_samples(ws: Workspace, lang: str, again: bool = False,
                    progress: Progress = SILENT) -> tuple[list[Voice], Path]:
    """Render missing samples for every voice of a language -> voices/listen-<lang>.html."""
    voices = [v for v in list_voices(ws.voices_root) if v.lang == lang]
    # Qwen3 first, then Silero: one model swap instead of one per voice
    voices.sort(key=lambda v: v.engine)
    todo = [v for v in voices if again or not v.sample_wav.exists()]
    for v in progress.track("sample", todo, "samples"):
        render_sample(ws, v, SAMPLE_TEXT[lang], v.sample_wav)
    unload_models()
    page = _page(ws.voices_root / f"listen-{lang}.html", f"Voices ({lang})", SAMPLE_TEXT[lang],
                 [(f"{v.name} · {v.kind} · {v.description}", [v.sample_wav]) for v in voices])
    return voices, page


@dataclass
class DesignResult:
    candidates: list[Voice]  # seed in .design["seed"]; ref_wav = designed, sample_wav = cloned
    reset: bool              # the description changed: older candidates were removed
    page: Path


def _check_new_name(ws: Workspace, name: str) -> Path:
    voice_dir = ws.voices_root / name
    if (voice_dir / VOICE_FILE).exists():
        raise VoiceError(f"voice {name!r} exists; pick another name", "voice_exists", voice=name)
    return voice_dir


def design_spec(instruct: str, lang: str) -> dict:
    """What a set of candidates was designed from (candidates/design.yaml)."""
    return {"instruct": " ".join(instruct.split()), "language": QWEN_LANGUAGE[lang],
            "lang": lang, "ref_text": DESIGN_TEXT[lang]}


def candidate(cand_dir: Path, spec: dict, seed: int, name: str = "candidate") -> Voice:
    return Voice(name, cand_dir / f"seed-{seed}", "qwen3", spec["lang"],
                 ref_text=spec["ref_text"],
                 design={"instruct": spec["instruct"], "seed": seed,
                         "language": spec["language"]})


def design_into(ws: Workspace, cand_dir: Path, spec: dict, seeds: list[int],
                progress: Progress = SILENT) -> list[Voice]:
    """Design candidates seed-N/{ref,sample}.wav in cand_dir (existing ones are kept).

    Each candidate reads the design text (-> ref.wav, what gets cloned) and then the sample
    text *through the clone*, which is what a book will sound like. All designs first, then
    all clones: two model loads per batch instead of two per candidate."""
    voices = [candidate(cand_dir, spec, s) for s in seeds]
    engines = [_engine(v, ws)[0] for v in voices]
    for engine in progress.track("design", engines, "designing"):
        assert isinstance(engine, QwenDesignedVoiceEngine)
        engine.ensure_voice()
    for v in progress.track("sample", voices, "cloned samples"):
        if not v.sample_wav.exists():
            render_sample(ws, v, SAMPLE_TEXT[spec["lang"]], v.sample_wav)
    unload_models()
    return voices


def copy_candidate(ws: Workspace, cand_dir: Path, seed: int, name: str,
                   description: str | None = None, title: str | None = None) -> Voice:
    """Candidate seed-N of cand_dir -> library voice `name` (voices/<name>/)."""
    voice_dir = _check_new_name(ws, name)
    chosen = cand_dir / f"seed-{seed}"
    if not (chosen / REF_WAV).exists():
        raise VoiceError(f"no candidate {chosen}", "candidate_not_found", voice=name, seed=seed)
    spec = yaml.safe_load((cand_dir / "design.yaml").read_text("utf-8"))
    voice = Voice(name, voice_dir, "qwen3", spec["lang"], title=title,
                  description=description or spec["instruct"], ref_text=spec["ref_text"],
                  design={"instruct": spec["instruct"], "seed": seed,
                          "language": spec["language"]})
    voice_dir.mkdir(parents=True, exist_ok=True)
    for wav in (REF_WAV, SAMPLE_WAV):
        if (chosen / wav).exists():
            shutil.copy2(chosen / wav, voice_dir / wav)
    voice.save()
    return voice


def design_candidates(ws: Workspace, name: str, instruct: str, lang: str, seeds: list[int],
                      progress: Progress = SILENT) -> DesignResult:
    """CLI `voices design NAME`: candidates in voices/NAME/candidates/; a changed description
    replaces the old set (the web designer keeps old sets instead: designer.py)."""
    cand_dir = _check_new_name(ws, name) / CANDIDATES
    spec = design_spec(instruct, lang)
    path = cand_dir / "design.yaml"
    reset = path.exists() and yaml.safe_load(path.read_text("utf-8")) != spec
    if reset:
        shutil.rmtree(cand_dir)
    cand_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(spec, allow_unicode=True), encoding="utf-8")
    voices = design_into(ws, cand_dir, spec, seeds, progress)
    page = _page(cand_dir / "listen.html", f"Voice candidates: {name}",
                 f"{spec['instruct']} — left: designed reference, right: cloned sample "
                 "(what a book sounds like).",
                 [(f"seed {v.design['seed']}", [v.ref_wav, v.sample_wav]) for v in voices])
    return DesignResult(voices, reset, page)


def save_candidate(ws: Workspace, name: str, seed: int, description: str | None = None) -> Voice:
    """CLI `voices save NAME SEED`: keep that candidate, delete the others."""
    cand_dir = ws.voices_root / name / CANDIDATES
    if not (cand_dir / f"seed-{seed}" / REF_WAV).exists():
        raise VoiceError(f"no candidate seed {seed}; run `voices design {name}` first",
                         "candidate_not_found", voice=name, seed=seed)
    # the candidates live inside the voice's own dir: copy beside them, then drop them
    staging = ws.voices_root / f".{name}-candidates"
    shutil.move(str(cand_dir), staging)
    try:
        voice = copy_candidate(ws, staging, seed, name, description)
    except Exception:
        shutil.move(str(staging), cand_dir)
        raise
    shutil.rmtree(staging)
    return voice


# --------------------------------------------------------------------------- library


def update_voice(ws: Workspace, name: str, title: str | None = None,
                 description: str | None = None) -> Voice:
    """Rename (the title shown in the UI) or re-describe a voice. The directory name stays:
    projects and engine profiles refer to the voice by it."""
    voice = load_voice(ws.voices_root, name)
    if title is not None:
        voice.title = " ".join(title.split()) or None
    if description is not None:
        voice.description = " ".join(description.split())
    voice.save()
    return voice


def voice_users(ws: Workspace, name: str) -> dict[str, list[str]]:
    """Who would break if the voice went away: projects (project.yaml) and engine profiles
    (config/engines.yaml defaults)."""
    from .project import ProjectError, load_project_config

    projects = []
    if ws.projects_root.is_dir():
        for d in sorted(ws.projects_root.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                try:
                    if load_project_config(d).voice == name:
                        projects.append(d.name)
                except ProjectError:
                    continue
    engines = [e for e, p in ws.config["engines"].items() if p.get("voice") == name]
    return {"projects": projects, "engines": engines}


def delete_voice(ws: Workspace, name: str) -> Path:
    """Move voices/<name>/ to voices/.trash/ (a cloned voice's ref.wav is the only copy).
    Refused while a project or an engine profile uses it."""
    import time

    voice = load_voice(ws.voices_root, name)
    users = voice_users(ws, name)
    if users["projects"] or users["engines"]:
        raise VoiceError(f"voice {name!r} is used by {users}", "voice_in_use", voice=name,
                         **users)
    trash = ws.voices_root / ".trash"
    trash.mkdir(exist_ok=True)
    target = trash / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    voice.dir.rename(target)
    return target


# --------------------------------------------------------------------------- transfer

# what makes a voice: the wavs are git-ignored, so another checkout (e.g. a second macOS account) has
# voice.yaml for the committed voices but no ref.wav, and would re-roll a designed voice
TRANSFER_FILES = ("voice.yaml", REF_WAV, "sample.wav")


def export_voices(ws: Workspace, out: Path, names: list[str] | None = None,
                  with_source: bool = False) -> list[str]:
    """voices/<name>/{voice.yaml, ref.wav, sample.wav}[, source.*] -> a zip. Default: every
    voice that has files a git checkout lacks (all but the built-in Silero ones)."""
    import zipfile

    voices = [load_voice(ws.voices_root, n) for n in names] if names else [
        v for v in list_voices(ws.voices_root) if (v.dir / REF_WAV).exists()]
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for v in voices:
            files = [v.dir / f for f in TRANSFER_FILES if (v.dir / f).exists()]
            files += sorted(v.dir.glob("source.*")) if with_source else []
            for f in files:
                z.write(f, f"{v.name}/{f.name}")
    return [v.name for v in voices]


def import_voices(ws: Workspace, archive: Path, replace: bool = False) -> dict[str, list[str]]:
    """Files missing here are added; existing ones are kept unless replace. Returns
    {voice: [files added]} (voices with nothing new are left out)."""
    import zipfile

    added: dict[str, list[str]] = {}
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            parts = Path(member.filename).parts
            if member.is_dir() or len(parts) != 2 or parts[0].startswith(".") or ".." in parts:
                continue  # only <voice>/<file>: nothing can land outside voices/
            target = ws.voices_root / parts[0] / parts[1]
            if target.exists() and not replace:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(member))
            added.setdefault(parts[0], []).append(parts[1])
    for name in added:
        load_voice(ws.voices_root, name)  # a broken voice.yaml shows up now, not mid-build
    return added


@dataclass
class CloneResult:
    voice: Voice
    seconds: float              # clip length; CLONE_SECONDS is the range that works best
    transcribed: bool           # ref_text came from Whisper: the user must check it
    notes: list[Note]


def clone_voice(ws: Workspace, name: str, recording: Path, lang: str,
                start: float | None = None, end: float | None = None,
                transcript: str | None = None, description: str = "") -> CloneResult:
    """Make a voice from a real recording (any format ffmpeg reads).

    Use 5-20 s of one person speaking: no music, no noise, no other voices. Only clone a
    voice you have the right to use."""
    voice_dir = _check_new_name(ws, name)
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found: brew install ffmpeg")
    voice_dir.mkdir(parents=True, exist_ok=True)
    ref = voice_dir / REF_WAV
    trim = (["-ss", str(start)] if start is not None else []) + (
        ["-to", str(end)] if end is not None else [])
    # Qwen3 works at 24 kHz mono; converting here keeps ref.wav small and format-proof
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(recording), *trim,
                    "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(ref)], check=True)
    seconds = sf.info(str(ref)).duration
    notes = []
    low, high = CLONE_SECONDS
    if not low <= seconds <= high:
        notes.append(Note("clip_length", f"⚠ clip is {seconds:.1f} s; {low:.0f}-{high:.0f} s "
                          "works best (use --start/--end)",
                          {"seconds": seconds, "low": low, "high": high}))
    transcribed = not transcript
    if transcribed:
        from .qa import Transcriber

        transcript = Transcriber(ws.config["whisper_model"]).transcribe(ref, lang)
    voice = Voice(name, voice_dir, "qwen3", lang, description=description,
                  ref_text=" ".join(transcript.split()), source=recording.name)
    voice.save()
    render_sample(ws, voice, SAMPLE_TEXT[lang], voice.sample_wav)
    return CloneResult(voice, seconds, transcribed, notes)
