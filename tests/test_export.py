import shutil

import numpy as np
import pytest
import soundfile as sf

from audiobook.export import export_wav, gain_db, loudnorm_json, measure


def test_loudnorm_json_is_the_last_block():
    stderr = 'Input #0 {junk}\n[Parsed_loudnorm_0 @ 0x1] \n{\n "input_i" : "-30.1"\n}\n'
    assert loudnorm_json(stderr) == {"input_i": "-30.1"}


def test_gain_reaches_target_unless_peaks_cap_it():
    assert gain_db(-21.0, -8.0, -16.0, -1.5) == (5.0, False)
    assert gain_db(-21.0, -4.0, -16.0, -1.5) == (2.5, True)   # peak would hit +1 dBTP
    assert gain_db(-12.0, -1.0, -16.0, -1.5) == (-4.0, False)  # too loud: turn down


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_export_is_48k_24bit_mono_at_target_loudness(tmp_path):
    sr = 24_000
    t = np.arange(4 * sr) / sr
    # a quiet "voice": 220 Hz tone with syllable-like amplitude modulation
    audio = 0.05 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    src = tmp_path / "track.wav"
    sf.write(str(src), audio.astype(np.float32), sr, subtype="PCM_16")
    result = export_wav(src, tmp_path / "out.wav")
    info = sf.info(str(result.path))
    assert (info.samplerate, info.subtype, info.channels) == (48_000, "PCM_24", 1)
    assert not result.peak_limited and result.input_lufs < -25 and result.lufs == -18
    lufs, peak = measure(result.path)
    assert abs(lufs + 18) < 0.3 and peak < -1.5
