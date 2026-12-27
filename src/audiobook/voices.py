"""Voice library: voices/<name>/voice.yaml (+ ref.wav for Qwen3, sample.wav to listen to).

A voice says *who* speaks; an engine profile (config/engines.yaml) says *how* text reaches
the model (stress marks, chunking, seed). `with_voice` merges the two into the dict
`engines.build_engine` takes.

    engine: qwen3     ref.wav + its exact transcript (ref_text); every chunk clones ref.wav.
                      `design:` present = ref.wav was made by VoiceDesign from a description
                      and is regenerated from it if missing; absent = a cloned real recording
                      (ref.wav is the only copy).
    engine: silero    one of Silero's built-in speakers; nothing to generate.

Qwen3 VoiceDesign samples a new voice per call, hence design once -> ref.wav.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from .errors import AudiobookError

VOICE_FILE = "voice.yaml"
REF_WAV = "ref.wav"
SAMPLE_WAV = "sample.wav"
ENGINES = ("qwen3", "silero")
QWEN_LANGUAGE = {"ru": "Russian", "en": "English"}

# What a designed voice reads to become ref.wav: calm, varied, no homographs or numbers.
DESIGN_TEXT = {
    "ru": ("Добрый вечер. Сегодня я прочитаю вам несколько страниц из новой книги. "
           "Устраивайтесь поудобнее, налейте себе чаю, и давайте начнём."),
    "en": ("Good evening. Tonight I will read you a few pages from a new book. "
           "Make yourself comfortable, pour a cup of tea, and let's begin."),
}

# What every voice reads for sample.wav, so voices compare on the same text:
# narration, a question, an exclamation, dialogue.
SAMPLE_TEXT = {
    "ru": ("Осенью в деревне становилось тихо. Дачники разъезжались, и по вечерам было слышно "
           "только, как скрипит соседская калитка. — Ты опять до ночи? — спросила мама. "
           "Я кивнул и вышел на крыльцо. Какой холодный, ясный вечер!"),
    "en": ("In autumn the village grew quiet. The summer people left, and in the evenings all "
           "you could hear was the neighbours' gate creaking. \"Out till midnight again?\" "
           "Mother asked. I nodded and stepped onto the porch. What a cold, clear evening!"),
}


class VoiceError(AudiobookError):
    pass


@dataclass
class Voice:
    name: str
    dir: Path
    engine: str
    lang: str
    description: str = ""
    title: str | None = None     # what the UI shows ("Тёплая рассказчица"); default: name
    ref_text: str | None = None  # qwen3: exact words spoken in ref.wav
    design: dict | None = None   # qwen3 designed: instruct, seed, language
    source: str | None = None    # qwen3 cloned: where the recording came from (informational)
    speaker: str | None = None   # silero

    @property
    def ref_wav(self) -> Path:
        return self.dir / REF_WAV

    @property
    def sample_wav(self) -> Path:
        return self.dir / SAMPLE_WAV

    @property
    def kind(self) -> str:
        if self.engine == "silero":
            return "silero speaker"
        return "qwen3 designed" if self.design else "qwen3 cloned"

    def to_yaml(self) -> str:
        data = {"engine": self.engine, "lang": self.lang, "title": self.title,
                "description": self.description,
                "ref_text": self.ref_text, "design": self.design, "source": self.source,
                "speaker": self.speaker}
        return yaml.safe_dump({k: v for k, v in data.items() if v}, allow_unicode=True,
                              sort_keys=False, width=100)

    def save(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / VOICE_FILE
        path.write_text(self.to_yaml(), encoding="utf-8")
        return path


_FIELDS = {"engine", "lang", "title", "description", "ref_text", "design", "source", "speaker"}


def parse_voice(name: str, directory: Path, data: dict) -> Voice:
    where = directory / VOICE_FILE

    def bad(message: str) -> VoiceError:
        return VoiceError(f"{where}: {message}", "voice_invalid", voice=name)

    if unknown := set(data) - _FIELDS:
        raise bad(f"unknown keys {sorted(unknown)}; known: {sorted(_FIELDS)}")
    if missing := {"engine", "lang"} - set(data):
        raise bad(f"missing {sorted(missing)}")
    voice = Voice(name, directory, **data)
    if voice.engine not in ENGINES:
        raise bad(f"engine must be one of {ENGINES}, got {voice.engine!r}")
    if voice.engine == "silero" and not voice.speaker:
        raise bad("a silero voice needs `speaker`")
    if voice.engine == "qwen3":
        if not voice.ref_text:
            raise bad("a qwen3 voice needs `ref_text` (the words in ref.wav)")
        if voice.design is not None and not (voice.design.get("instruct")
                                             and isinstance(voice.design.get("seed"), int)):
            raise bad("`design` needs `instruct` and an integer `seed`")
    return voice


def load_voice(root: Path, name: str) -> Voice:
    directory = root / name
    path = directory / VOICE_FILE
    if not path.exists():
        known = ", ".join(sorted(p.parent.name for p in root.glob(f"*/{VOICE_FILE}"))) or "none"
        raise VoiceError(f"no voice {name!r} ({path} missing); known: {known}", "voice_not_found",
                         voice=name)
    return parse_voice(name, directory, yaml.safe_load(path.read_text("utf-8")) or {})


def list_voices(root: Path) -> list[Voice]:
    if not root.is_dir():
        return []
    return [load_voice(root, d.name) for d in sorted(root.iterdir())
            if (d / VOICE_FILE).exists()]


def with_voice(profile: dict, voice: Voice, base_dir: Path) -> dict:
    """Engine profile + voice -> a dict for `engines.build_engine` (paths relative to base_dir).

    Everything the voice contributes ends up in the dict, so the render cache fingerprint
    changes when the voice does.
    """
    if (voice.engine, voice.lang) != (profile["engine"], profile["lang"]):
        raise VoiceError(f"voice {voice.name!r} is {voice.engine}/{voice.lang}, the engine "
                         f"profile is {profile['engine']}/{profile['lang']}",
                         "voice_engine_mismatch",
                         voice=voice.name)
    merged = {k: v for k, v in profile.items() if k not in ("voice", "model")}
    merged["voice"] = voice.name
    if voice.engine == "silero":
        merged["params"] = {**(profile.get("params") or {}), "speaker": voice.speaker}
        return merged
    design = voice.design or {}
    merged.update(
        engine="qwen3_designed",
        base_model=profile["model"],
        design_model=profile.get("design_model"),
        voice_file=os.path.relpath(voice.ref_wav, base_dir),
        ref_text=voice.ref_text,
        params={"language": design.get("language", QWEN_LANGUAGE[voice.lang]),
                "instruct": design["instruct"]} if design else {},
        design_seed=design.get("seed"),
    )
    return merged


def voices_root(config: dict, base_dir: Path) -> Path:
    return (base_dir / config.get("voices", "../voices")).resolve()


def profile_for(config: dict, engine: str, lang: str) -> tuple[str, dict]:
    """First engine profile of this engine kind and language (for the voice tools)."""
    for name, profile in config["engines"].items():
        if (profile["engine"], profile["lang"]) == (engine, lang):
            return name, profile
    raise VoiceError(f"no {engine}/{lang} profile in the engine config", "no_engine",
                     engine=engine, lang=lang)
