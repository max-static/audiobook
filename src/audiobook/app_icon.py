"""The Dock icon, drawn here (no image library, no binary in git): the app's accent blue as a
rounded square with a white waveform, in macOS icon proportions (824 px tile on 1024)."""

from __future__ import annotations

import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

import numpy as np

SIZE = 1024
BARS = [0.30, 0.52, 0.80, 0.62, 0.90, 0.48, 0.32]


def _rounded_rect(x, y, cx, cy, half_w, half_h, r):
    """Signed distance to a rounded rectangle (negative inside)."""
    qx = np.abs(x - cx) - (half_w - r)
    qy = np.abs(y - cy) - (half_h - r)
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    return outside + np.minimum(np.maximum(qx, qy), 0) - r


def render(size: int = SIZE) -> np.ndarray:
    """RGBA uint8 image."""
    s = size / SIZE
    y, x = np.mgrid[0:size, 0:size].astype(np.float32) + 0.5
    cover = lambda d: np.clip(0.5 - d, 0.0, 1.0)  # 1 px anti-aliasing

    tile = cover(_rounded_rect(x, y, size / 2, size / 2, 412 * s, 412 * s, 185 * s))
    t = (y / size)[..., None]
    top, bottom = np.array([0x45, 0x72, 0xE8]), np.array([0x23, 0x45, 0xB2])
    rgb = top * (1 - t) + bottom * t

    bar_w, gap = 62 * s, 44 * s
    span = len(BARS) * bar_w + (len(BARS) - 1) * gap
    left = size / 2 - span / 2
    wave = np.zeros_like(x)
    for k, h in enumerate(BARS):
        cx = left + k * (bar_w + gap) + bar_w / 2
        half_h = h * 250 * s
        wave = np.maximum(wave, cover(_rounded_rect(x, y, cx, size / 2, bar_w / 2, half_h,
                                                    bar_w / 2)))
    rgb = rgb * (1 - wave[..., None]) + 255 * wave[..., None]
    alpha = tile * 255
    return np.dstack([rgb, alpha]).clip(0, 255).astype(np.uint8)


def write_png(path: Path, rgba: np.ndarray) -> None:
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[row].tobytes() for row in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def write_icns(out: Path) -> Path:
    """All the sizes macOS wants, through iconutil (ships with macOS)."""
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "app.iconset"
        iconset.mkdir()
        for px in (16, 32, 128, 256, 512):
            write_png(iconset / f"icon_{px}x{px}.png", render(px))
            write_png(iconset / f"icon_{px}x{px}@2x.png", render(px * 2))
        subprocess.run(["iconutil", "-c", "icns", "-o", str(out), str(iconset)], check=True,
                       capture_output=True)
    return out


if __name__ == "__main__":  # preview: python -m audiobook.app_icon icon.png
    import sys

    target = Path(sys.argv[1] if len(sys.argv) > 1 else "icon.png")
    write_png(target, render())
    print(target)
