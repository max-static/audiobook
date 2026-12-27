"""Chapter wavs -> one M4B audiobook (AAC, chapter markers, metadata, optional cover) via ffmpeg.

Loudness: single-pass `loudnorm` to ~-18 LUFS (audiobook-ish; ACX asks -18..-23 RMS). Single
pass is dynamic but fine for one steady narrator.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import soundfile as sf

LUFS = -18


def _escape(value: str) -> str:
    """FFMETADATA escaping: = ; # \\ and newlines."""
    for ch in "\\=;#":
        value = value.replace(ch, "\\" + ch)
    return value.replace("\n", " ")


def ffmetadata(title: str, author: str | None, chapters: list[tuple[str, float]]) -> str:
    """chapters: (title, duration in seconds) in order."""
    lines = [";FFMETADATA1", f"title={_escape(title)}", f"album={_escape(title)}",
             "genre=Audiobook"]
    if author:
        lines += [f"artist={_escape(author)}", f"album_artist={_escape(author)}"]
    start = 0
    for name, seconds in chapters:
        end = start + round(seconds * 1000)
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={end}",
                  f"title={_escape(name)}"]
        start = end
    return "\n".join(lines) + "\n"


def build_m4b(wavs: list[Path], titles: list[str], out: Path, title: str,
              author: str | None = None, cover: Path | None = None,
              bitrate: str = "64k") -> Path:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found: brew install ffmpeg")
    durations = [sf.info(str(w)).duration for w in wavs]
    sample_rate = sf.info(str(wavs[0])).samplerate
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        concat = Path(tmp) / "list.txt"
        concat.write_text("".join(f"file '{w.resolve()}'\n" for w in wavs), encoding="utf-8")
        meta = Path(tmp) / "meta.txt"
        meta.write_text(ffmetadata(title, author, list(zip(titles, durations))), "utf-8")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
               "-i", str(concat), "-i", str(meta)]
        if cover:
            cmd += ["-i", str(cover)]
        cmd += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1"]
        if cover:
            cmd += ["-map", "2:v", "-c:v", "copy", "-disposition:v", "attached_pic"]
        # loudnorm resamples to 192 kHz internally; bring it back to the engine's rate
        cmd += ["-af", f"loudnorm=I={LUFS}:TP=-1.5:LRA=11", "-ar", str(sample_rate),
                "-ac", "1", "-c:a", "aac", "-b:a", bitrate, "-f", "mp4", str(out)]
        subprocess.run(cmd, check=True)
    return out
