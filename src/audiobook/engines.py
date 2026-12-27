"""TTS engines behind one tiny interface: `synthesize(text) -> np.ndarray` + `sample_rate`."""

from __future__ import annotations

import gc
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .audio import join, save_wav, to_numpy

log = logging.getLogger(__name__)

DEFAULT_SR = 24_000


class Engine(Protocol):
    sample_rate: int

    def synthesize(self, text: str) -> np.ndarray: ...


# --------------------------------------------------------------------------- mlx-audio

# Keep at most one MLX model in memory: 24 GB is plenty for one, and swapping
# between variants is cheap once weights are in the HF cache. The prep LLM (llm.MlxLLM)
# lives in the same slot, so loading a TTS model evicts it.
_loaded: tuple[str, Any] | None = None


def load_mlx_model(model_id: str, loader: Callable[[str], Any] | None = None) -> Any:
    """The model in the single slot, loading it (default: an mlx-audio TTS model) if needed."""
    global _loaded
    if _loaded and _loaded[0] == model_id:
        return _loaded[1]
    unload_models()
    if loader is None:
        from mlx_audio.tts.utils import load_model as loader

    log.info("loading %s", model_id)
    model = loader(model_id)
    _loaded = (model_id, model)
    return model


def unload_models() -> None:
    global _loaded
    _loaded = None
    gc.collect()
    try:
        import mlx.core as mx

        (getattr(mx, "clear_cache", None) or mx.metal.clear_cache)()
    except Exception:  # freeing the Metal cache is best effort
        log.debug("could not clear the MLX cache", exc_info=True)


class MlxAudioEngine:
    """Generic wrapper: calls `model.<method>(text=..., **params)` and joins the yielded segments.

    Works for Qwen3-TTS (generate / generate_custom_voice / generate_voice_design),
    Kokoro, and most other mlx-audio models - only `params` differ.
    """

    def __init__(self, model_id: str, method: str = "generate", params: dict | None = None,
                 seed: int | None = None):
        self.model_id = model_id
        self.method = method
        self.params = dict(params or {})
        self.seed = seed
        self.sample_rate = DEFAULT_SR

    def synthesize(self, text: str) -> np.ndarray:
        model = load_mlx_model(self.model_id)
        if self.seed is not None:
            import mlx.core as mx

            mx.random.seed(self.seed)
        fn = getattr(model, self.method)
        segments = []
        for result in fn(text=text, **self.params):
            segments.append(to_numpy(result.audio))
            sr = getattr(result, "sample_rate", None) or getattr(model, "sample_rate", None)
            if sr:
                self.sample_rate = int(sr)
        if not segments:
            raise RuntimeError(f"{self.model_id} returned no audio")
        return np.concatenate(segments)


class QwenDesignedVoiceEngine:
    """Design a voice once, then clone it for every chunk.

    VoiceDesign samples a *new* voice on every call, so using it per paragraph
    makes the narrator drift. Instead: render one reference clip with VoiceDesign,
    save it to `voice_file`, and synthesize everything with the Base model cloning
    that clip. Delete the wav to re-roll the voice.

    Without `design_params` the wav is a cloned real recording: nothing to regenerate.
    `design_seed` (default: `seed`) is separate so re-rolling a chunk never changes the voice.
    """

    def __init__(self, design_model: str | None, base_model: str, voice_file: Path,
                 ref_text: str, design_params: dict | None, base_params: dict | None = None,
                 seed: int | None = None, design_seed: int | None = None):
        self.voice_file = voice_file
        self.ref_text = ref_text
        self.can_design = bool(design_model and design_params)
        self._design = MlxAudioEngine(design_model or "", "generate_voice_design",
                                      design_params,
                                      seed if design_seed is None else design_seed)
        self._base = MlxAudioEngine(
            base_model,
            "generate",
            {"ref_audio": str(voice_file), "ref_text": ref_text, **(base_params or {})},
            seed,
        )

    @property
    def sample_rate(self) -> int:
        return self._base.sample_rate

    @property
    def seed(self) -> int | None:
        return self._base.seed

    @seed.setter
    def seed(self, value: int | None) -> None:
        """Only the clone call is re-seeded: changing the design seed would change the voice."""
        self._base.seed = value

    def ensure_voice(self) -> None:
        if self.voice_file.exists():
            return
        if not self.can_design:
            raise FileNotFoundError(f"cloned voice recording missing: {self.voice_file}")
        log.info("designing reference voice -> %s", self.voice_file)
        audio = self._design.synthesize(self.ref_text)
        save_wav(self.voice_file, audio, self._design.sample_rate)

    def synthesize(self, text: str) -> np.ndarray:
        self.ensure_voice()
        return self._base.synthesize(text)


# --------------------------------------------------------------------------- Silero


class SileroEngine:
    """Silero v5 Russian (PyTorch, CPU). Auto-stress, ё and homographs built in.

    Install with: uv sync --extra silero
    """

    def __init__(self, model_id: str = "v5_5_ru", speaker: str = "eugene",
                 sample_rate: int = 48_000, language: str = "ru",
                 sentence_split: bool = False, sentence_gap_s: float = 0.25,
                 **apply_kwargs: Any):
        self.model_id = model_id
        self.speaker = speaker
        self.sample_rate = sample_rate
        self.language = language
        # Silero's homograph resolution degrades on multi-sentence input
        # (same sentence: right alone, wrong inside a paragraph), so optionally
        # synthesize sentence by sentence.
        self.sentence_split = sentence_split
        self.sentence_gap_s = sentence_gap_s
        self.apply_kwargs = apply_kwargs
        self._model = None

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from silero import silero_tts

            self._model, _ = silero_tts(language=self.language, speaker=self.model_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("silero package load failed (%s); trying torch.hub", exc)
            import torch

            self._model, _ = torch.hub.load(
                "snakers4/silero-models", "silero_tts",
                language=self.language, speaker=self.model_id, trust_repo=True,
            )
        return self._model

    def synthesize(self, text: str) -> np.ndarray:
        if not self.sentence_split:
            return self._synthesize_one(text)
        from razdel import sentenize

        sentences = [s.text for s in sentenize(text)] or [text]
        return join((self._synthesize_one(s) for s in sentences), self.sample_rate,
                    self.sentence_gap_s)

    def _synthesize_one(self, text: str) -> np.ndarray:
        model = self._load()
        kwargs: dict[str, Any] = {
            "text": text, "speaker": self.speaker, "sample_rate": self.sample_rate,
            "put_accent": True, "put_yo": True, "put_stress_homo": True, "put_yo_homo": True,
        }
        kwargs.update(self.apply_kwargs)
        try:
            audio = model.apply_tts(**kwargs)
        except TypeError as exc:  # older model versions lack the homograph flags
            if not getattr(self, "_warned", False):
                log.warning("silero %s: homograph flags rejected (%s); running without them",
                            self.model_id, exc)
                self._warned = True
            kwargs.pop("put_stress_homo", None)
            kwargs.pop("put_yo_homo", None)
            audio = model.apply_tts(**kwargs)
        return to_numpy(audio)


# --------------------------------------------------------------------------- factory


def _resolve(base_dir: Path, value: str) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else (base_dir / p)


def build_engine(variant: dict, base_dir: Path) -> Engine:
    """Create an engine from the dict `voices.with_voice` makes of a profile + voice."""
    kind = variant["engine"]
    params = dict(variant.get("params") or {})
    seed = variant.get("seed")

    if kind == "qwen3_designed":
        return QwenDesignedVoiceEngine(
            design_model=variant.get("design_model"),
            base_model=variant["base_model"],
            voice_file=_resolve(base_dir, variant["voice_file"]),
            ref_text=variant["ref_text"],
            design_params=params,
            base_params=variant.get("base_params"),
            seed=seed,
            design_seed=variant.get("design_seed"),
        )

    if kind == "silero":
        return SileroEngine(**params)

    raise ValueError(f"unknown engine kind: {kind!r}")
