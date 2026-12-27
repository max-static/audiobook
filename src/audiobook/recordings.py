"""Voice from a recording, in steps the web app can show:
upload -> pick 5-20 s on a waveform -> Whisper writes what is said -> the user checks it -> voice.

The CLI does it in one go (`voice_ops.clone_voice`); here the steps are split because the
transcript must be checked by a person before it becomes `ref_text`: Qwen3 Base clones from
the (audio, text) pair, and a wrong word in the text gets read into every chunk.

    voices/.recordings/<id>/original.<ext>   the upload, as is
                            audio.wav        24 kHz mono: what the browser plays and we cut
                            info.json        {name, seconds, peaks, created}
"""

from __future__ import annotations

import json
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

from .errors import AudiobookError, Note
from .voice_ops import CLONE_SECONDS, _check_new_name, render_sample
from .voices import REF_WAV, SAMPLE_TEXT, Voice
from .workspace import Workspace

PEAKS = 160          # waveform bars: enough to aim at a 0.3 s gap in a 1-minute file
MAX_SECONDS = 15 * 60
RATE = 24000         # Qwen3's rate: ref.wav is made at it anyway


class RecordingError(AudiobookError):
    pass


@dataclass
class Recording:
    id: str
    name: str            # the file name as uploaded
    seconds: float
    peaks: list[float]   # 0..1, PEAKS of them
    audio: Path
    suggested: tuple[float, float] = (0.0, 0.0)
    created: str = ""
    notes: list[Note] = field(default_factory=list)


def _root(ws: Workspace) -> Path:
    return ws.voices_root / ".recordings"


def _dir(ws: Workspace, rec_id: str) -> Path:
    d = _root(ws) / rec_id
    if not rec_id.isalnum() or not (d / "info.json").exists():
        raise RecordingError(f"no recording {rec_id!r}", "recording_not_found", id=rec_id)
    return d


def _peaks(samples: np.ndarray, n: int = PEAKS) -> list[float]:
    if not len(samples):
        return [0.0] * n
    bins = np.array_split(np.abs(samples), n)
    peak = np.array([b.max() if len(b) else 0.0 for b in bins])
    top = peak.max() or 1.0
    return [round(float(p / top), 3) for p in peak]


def suggest(samples: np.ndarray, rate: int = RATE, want: float = 12.0) -> tuple[float, float]:
    """A first selection: from where speech starts, `want` s long, ending in a pause if one
    is near; the user moves it by ear. Pause = a 0.1 s window well below the file's loudness."""
    win = int(rate * 0.1)
    if len(samples) < win:
        return 0.0, round(len(samples) / rate, 1)
    frames = np.sqrt(np.mean(samples[: len(samples) // win * win].reshape(-1, win) ** 2, axis=1))
    loud = frames > max(frames.max() * 0.1, 1e-4)
    first = int(np.argmax(loud)) if loud.any() else 0
    start = max(0.0, first * 0.1 - 0.2)
    total = len(samples) / rate
    end = min(total, start + want)
    # move the end back to a quiet frame within the last 3 s, so no word is cut in half
    lo, hi = int((end - 3) * 10), int(end * 10)
    quiet = [k for k in range(max(lo, first + 1), min(hi, len(frames))) if not loud[k]]
    if quiet and end < total:
        end = quiet[-1] * 0.1 + 0.05
    return round(start, 1), round(end, 1)


def upload(ws: Workspace, filename: str, data: bytes) -> Recording:
    """Store an upload and convert it with ffmpeg (m4a from the phone, mp3, wav, ...)."""
    if not shutil.which("ffmpeg"):
        raise RecordingError("ffmpeg not found: brew install ffmpeg", "no_ffmpeg")
    rec_id = secrets.token_hex(6)
    d = _root(ws) / rec_id
    d.mkdir(parents=True)
    suffix = Path(filename).suffix.lower()[:8] or ".bin"
    original = d / f"original{suffix}"
    original.write_bytes(data)
    audio = d / "audio.wav"
    done = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(original),
                           "-t", str(MAX_SECONDS), "-ac", "1", "-ar", str(RATE),
                           "-c:a", "pcm_s16le", str(audio)],
                          check=False, capture_output=True, text=True)
    if done.returncode or not audio.exists():
        shutil.rmtree(d)
        raise RecordingError(f"can't read {filename}: {done.stderr.strip()[-200:]}",
                             "recording_unreadable", file=filename)
    samples, _ = sf.read(str(audio), dtype="float32")
    if not len(samples):
        shutil.rmtree(d)
        raise RecordingError(f"{filename} has no sound", "recording_unreadable", file=filename)
    info = {"name": Path(filename).name, "seconds": round(len(samples) / RATE, 2),
            "peaks": _peaks(samples), "suggested": list(suggest(samples)),
            "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (d / "info.json").write_text(json.dumps(info, ensure_ascii=False), "utf-8")
    return load(ws, rec_id)


def load(ws: Workspace, rec_id: str) -> Recording:
    d = _dir(ws, rec_id)
    info = json.loads((d / "info.json").read_text("utf-8"))
    return Recording(rec_id, info["name"], info["seconds"], info["peaks"], d / "audio.wav",
                     tuple(info.get("suggested", (0.0, info["seconds"]))), info["created"])


def span(rec: Recording, start: float, end: float) -> tuple[float, float]:
    start, end = max(0.0, float(start)), min(rec.seconds, float(end))
    if end - start < 1.0:
        raise RecordingError("select at least a second", "bad_selection",
                             start=start, end=end)
    return start, end


def cut(rec: Recording, start: float, end: float, out: Path) -> float:
    start, end = span(rec, start, end)
    samples, rate = sf.read(str(rec.audio), dtype="float32")
    piece = samples[int(start * rate): int(end * rate)]
    # 20 ms fades: a hard cut clicks, and the clone copies the click
    fade = min(int(rate * 0.02), len(piece) // 4)
    if fade:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        piece[:fade] *= ramp
        piece[-fade:] *= ramp[::-1]
    out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out), piece, rate, subtype="PCM_16")
    return len(piece) / rate


def length_notes(seconds: float) -> list[Note]:
    low, high = CLONE_SECONDS
    if low <= seconds <= high:
        return []
    return [Note("clip_length", f"clip is {seconds:.1f} s; {low:.0f}-{high:.0f} s works best",
                 {"seconds": round(seconds, 1), "low": low, "high": high})]


def transcribe(ws: Workspace, rec_id: str, start: float, end: float, lang: str,
               transcriber=None) -> dict:
    """What Whisper hears in the selection: a draft for the user to check word by word."""
    rec = load(ws, rec_id)
    clip = rec.audio.parent / "clip.wav"
    seconds = cut(rec, start, end, clip)
    if transcriber is None:
        from .qa import Transcriber

        transcriber = Transcriber(ws.config["whisper_model"])
    text = " ".join(transcriber.transcribe(clip, lang).split())
    return {"transcript": text, "seconds": round(seconds, 2), "start": start, "end": end,
            "notes": length_notes(seconds)}


def check_new(ws: Workspace, title: str, transcript: str) -> Path:
    """Before queueing the (slow) voice job: the mistakes the user can fix right away."""
    from .project_ops import slugify

    if not title.strip():
        raise RecordingError("give the voice a name", "empty_name")
    if not transcript.strip():
        raise RecordingError("write what is said in the piece", "empty_transcript")
    return _check_new_name(ws, slugify(" ".join(title.split())))


def make_voice(ws: Workspace, rec_id: str, start: float, end: float, transcript: str,
               title: str, lang: str, description: str = "", progress=None) -> Voice:
    """The selection + the checked transcript -> a library voice, with its standard sample.
    The original upload is kept next to it (source.<ext>): a cloned voice can't be re-rolled
    like a designed one, the recording is all there is."""
    title, transcript = " ".join(title.split()), " ".join(transcript.split())
    rec = load(ws, rec_id)
    voice_dir = check_new(ws, title, transcript)
    original = next(rec.audio.parent.glob("original.*"))
    try:
        cut(rec, start, end, voice_dir / REF_WAV)
        shutil.copy2(original, voice_dir / f"source{original.suffix}")
        voice = Voice(voice_dir.name, voice_dir, "qwen3", lang, description=description,
                      title=title, ref_text=transcript, source=rec.name)
        voice.save()
        steps = progress.track("sample", [voice], title) if progress else [voice]
        for v in steps:
            render_sample(ws, v, SAMPLE_TEXT[lang], v.sample_wav)
    except Exception:
        shutil.rmtree(voice_dir, ignore_errors=True)
        raise
    shutil.rmtree(rec.audio.parent, ignore_errors=True)  # its copy lives in the voice now
    return voice
