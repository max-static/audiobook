from pathlib import Path

import pytest
import yaml

from audiobook.engines import QwenDesignedVoiceEngine, SileroEngine, build_engine
from audiobook.voices import Voice, VoiceError, list_voices, load_voice, with_voice

REPO = Path(__file__).resolve().parent.parent
QWEN = {"lang": "ru", "engine": "qwen3", "voice": "x", "model": "base", "design_model": "design",
        "seed": 42, "marks": "caps", "chunk_chars": 300}
SILERO = {"lang": "ru", "engine": "silero", "voice": "x",
          "params": {"model_id": "v5_5_ru", "sample_rate": 48000}, "marks": "plus"}


def write(root, name, **data):
    (root / name).mkdir(parents=True)
    (root / name / "voice.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), "utf-8")


def test_repo_library_is_valid_and_matches_engine_profiles():
    config = yaml.safe_load((REPO / "config/engines.yaml").read_text("utf-8"))
    voices = {v.name: v for v in list_voices(REPO / "voices")}
    assert {"ru-narrator", "en-narrator", "silero-eugene"} <= set(voices)
    for profile in config["engines"].values():
        with_voice(profile, voices[profile["voice"]], REPO / "config")


def test_validation(tmp_path):
    write(tmp_path, "a", engine="qwen3", lang="ru")
    with pytest.raises(VoiceError, match="ref_text"):
        load_voice(tmp_path, "a")
    write(tmp_path, "b", engine="silero", lang="ru", speaker="eugene", pitch=3)
    with pytest.raises(VoiceError, match="unknown keys.*pitch"):
        load_voice(tmp_path, "b")
    write(tmp_path, "c", engine="qwen3", lang="ru", ref_text="Раз.", design={"instruct": "x"})
    with pytest.raises(VoiceError, match="seed"):
        load_voice(tmp_path, "c")
    with pytest.raises(VoiceError, match="no voice 'zz'"):
        load_voice(tmp_path, "zz")


def test_designed_voice_merges_into_profile(tmp_path):
    voice = Voice("calm", tmp_path / "voices" / "calm", "qwen3", "ru", ref_text="Раз.",
                  design={"instruct": "calm", "seed": 7, "language": "Russian"})
    merged = with_voice(QWEN, voice, tmp_path / "config")
    assert merged["voice"] == "calm" and merged["voice_file"] == "../voices/calm/ref.wav"
    assert merged["params"] == {"language": "Russian", "instruct": "calm"}
    assert (merged["seed"], merged["design_seed"]) == (42, 7)
    engine = build_engine(merged, tmp_path / "config")
    assert isinstance(engine, QwenDesignedVoiceEngine) and engine.can_design
    assert engine._design.seed == 7 and engine.seed == 42  # re-rolls never change the voice


def test_cloned_voice_without_recording_fails_instead_of_designing(tmp_path):
    voice = Voice("me", tmp_path / "me", "qwen3", "ru", ref_text="Раз.")
    engine = build_engine(with_voice(QWEN, voice, tmp_path), tmp_path)
    with pytest.raises(FileNotFoundError, match="cloned voice"):
        engine.ensure_voice()


def test_silero_voice_sets_speaker_and_engine_must_match(tmp_path):
    voice = Voice("baya", tmp_path, "silero", "ru", speaker="baya")
    engine = build_engine(with_voice(SILERO, voice, tmp_path), tmp_path)
    assert isinstance(engine, SileroEngine) and engine.speaker == "baya"
    with pytest.raises(VoiceError, match="silero/ru"):
        with_voice(QWEN, voice, tmp_path)


def test_save_roundtrip(tmp_path):
    voice = Voice("v", tmp_path / "v", "qwen3", "ru", description="тест", ref_text="Раз.",
                  source="me.m4a")
    voice.save()
    assert load_voice(tmp_path, "v") == voice
