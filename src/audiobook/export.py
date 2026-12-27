"""Voice-over track -> delivery WAV for a video editor (Premiere, Final Cut, Audition).

Video conventions, not taste:
- 48 kHz: the audio rate of video; a 44.1 or 24 kHz file gets resampled by the editor anyway.
- 24-bit PCM: headroom for the editor's processing. WAV, not AAC: no generation loss.
- mono: one voice. Editors place a mono clip in the center of a stereo mix.
- Loudness: one plain gain towards -18 LUFS integrated, capped so the true peak stays
  <= -1.5 dBTP. Nothing else touches the dynamics, so compression/EQ in Audition works on
  the voice as rendered; the final YouTube master (-14 LUFS) is made there, after
  compression. -18 because TTS speech peaks ~17 dB above its loudness: a plain gain to -16
  hit the peak ceiling on both engines' samples and stopped at about -18.5. If the peaks
  cap the gain, the file comes out a little quieter, which beats a limiter nobody asked for.

ffmpeg's loudnorm is only used to *measure*: its two-pass `linear=true` mode fell back to
dynamic gain riding on every input tried, speech and test tones alike (ffmpeg 9.0).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

CODECS = {16: "pcm_s16le", 24: "pcm_s24le"}


@dataclass
class Exported:
    path: Path
    input_lufs: float
    lufs: float         # integrated loudness of the delivered file
    peak_limited: bool  # the true-peak ceiling, not the loudness target, set the gain


def loudnorm_json(stderr: str) -> dict:
    """loudnorm prints its JSON block last on stderr."""
    start = stderr.rindex("{")
    return json.loads(stderr[start:stderr.index("}", start) + 1])


def measure(path: Path) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP)."""
    stderr = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
                             "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                            check=True, capture_output=True, text=True).stderr
    m = loudnorm_json(stderr)
    return float(m["input_i"]), float(m["input_tp"])


def gain_db(lufs: float, peak: float, loudness: float, true_peak: float) -> tuple[float, bool]:
    """Gain to reach `loudness`, or less if the peak would pass `true_peak`."""
    wanted, allowed = loudness - lufs, true_peak - peak
    return (allowed, True) if wanted > allowed else (wanted, False)


def export_wav(src: Path, out: Path, sample_rate: int = 48_000, bit_depth: int = 24,
               loudness: float = -18.0, true_peak: float = -1.5) -> Exported:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found: brew install ffmpeg")
    if bit_depth not in CODECS:
        raise ValueError(f"bit_depth must be one of {sorted(CODECS)}")
    lufs, peak = measure(src)
    gain, limited = gain_db(lufs, peak, loudness, true_peak)
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
                    "-af", f"volume={gain:.2f}dB", "-ar", str(sample_rate), "-ac", "1",
                    "-c:a", CODECS[bit_depth], str(out)], check=True)
    return Exported(out, lufs, round(lufs + gain, 1), limited)
