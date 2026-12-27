"""Small audio helpers: array conversion, silence, joining, saving."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf


def to_numpy(audio: Any) -> np.ndarray:
    """Convert an mx.array / torch.Tensor / sequence into a mono float32 numpy array."""
    module = type(audio).__module__
    if module.startswith("mlx"):
        import mlx.core as mx

        # bf16 arrays can't go through the buffer protocol directly.
        audio = np.array(audio.astype(mx.float32))
    elif hasattr(audio, "detach"):  # torch.Tensor
        audio = audio.detach().cpu().float().numpy()
    else:
        audio = np.asarray(audio)

    audio = np.asarray(audio, dtype=np.float32).squeeze()
    if audio.ndim != 1:
        raise ValueError(f"expected mono audio, got shape {audio.shape}")
    return audio


def silence(seconds: float, sample_rate: int) -> np.ndarray:
    return np.zeros(round(seconds * sample_rate), dtype=np.float32)


def join(segments: Iterable[np.ndarray], sample_rate: int, gap_s: float) -> np.ndarray:
    """Concatenate segments with `gap_s` seconds of silence between them."""
    parts: list[np.ndarray] = []
    gap = silence(gap_s, sample_rate)
    for i, seg in enumerate(segments):
        if i:
            parts.append(gap)
        parts.append(seg)
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)


def save_wav(path: Path, audio: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 1.0:  # avoid clipping on int16 conversion
        audio = audio / peak
    sf.write(str(path), audio, sample_rate, subtype="PCM_16")

