"""Cached chat LLM for prep: in-process MLX (default) or any OpenAI-compatible server.

The MLX backend exists so prep needs no LM Studio: the model runs in this process and shares
the single MLX model slot with the TTS models (`engines.load_mlx_model`), so loading a TTS
model evicts it instead of both fighting for memory ("Insufficient Memory" with LM Studio).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)

# 8-bit, not 4-bit: the 4-bit MLX quant got 2 of 21 test-page homographs wrong that LM Studio's
# GGUF got right (мукой, белки); 8-bit matched all 21. ~9.7 GB peak, which is
# fine because the LLM has the memory to itself during prep. Newer Qwen (3.6 35B-A3B, 3.8 27B)
# don't fit 24 GB next to macOS.
DEFAULT_MLX_MODEL = "mlx-community/Qwen3.5-9B-MLX-8bit"
# A runaway-repetition guard, not a length budget: the longest answer prep asks for is a
# paragraph rewritten with numerals spelled out.
MAX_TOKENS = 4096


class LLM:
    """`complete(messages)` at temperature 0, cached on (model, messages)."""

    def __init__(self, model: str, cache_path: Path | None = None):
        self.model = model
        self.cache_path = cache_path
        self._cache: dict[str, str] = {}
        if cache_path and cache_path.exists():
            self._cache = json.loads(cache_path.read_text(encoding="utf-8"))

    def complete(self, messages: list[dict[str, str]]) -> str:
        key = hashlib.sha256(
            json.dumps([self.model, messages], ensure_ascii=False).encode()
        ).hexdigest()
        if key in self._cache:
            return self._cache[key]
        text = _THINK.sub("", self._generate(messages)).strip()
        self._cache[key] = text
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
        return text

    def _generate(self, messages: list[dict[str, str]]) -> str:
        raise NotImplementedError


class MlxLLM(LLM):
    """mlx-lm in this process. `model` is a Hugging Face repo id (downloaded on first use)."""

    def __init__(self, model: str = DEFAULT_MLX_MODEL, thinking: bool = False,
                 cache_path: Path | None = None):
        super().__init__(model, cache_path)
        self.thinking = thinking

    def _generate(self, messages: list[dict[str, str]]) -> str:
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_sampler

        from .engines import load_mlx_model

        # fetched from the shared slot on every call, never kept on self: a reference here
        # would keep the weights alive after a TTS model took the slot
        model, tokenizer = load_mlx_model(self.model, loader=_load_mlx_lm)
        # Qwen3.x template: enable_thinking=False emits an empty <think></think> block; the
        # flag LM Studio ignored (it needed reasoning_effort) works directly here
        prompt = tokenizer.apply_chat_template(messages, add_generation_prompt=True,
                                               tokenize=False, enable_thinking=self.thinking)
        return generate(model, tokenizer, prompt, max_tokens=MAX_TOKENS,
                        sampler=make_sampler(temp=0.0))


def _load_mlx_lm(model_id: str) -> Any:
    from mlx_lm import load

    return load(model_id)


class ServerLLM(LLM):
    """Any OpenAI-compatible server (LM Studio, Ollama, mlx_lm.server)."""

    def __init__(self, base_url: str, model: str, thinking: bool = False,
                 cache_path: Path | None = None, api_key: str = "local",
                 timeout: float = 180.0):
        from openai import OpenAI

        super().__init__(model, cache_path)
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)
        # LM Studio (2026-12) ignores chat_template_kwargs.enable_thinking: qwen3.5-9b then
        # thought for every paragraph (300 of 300 tokens on "Скажи привет"). reasoning_effort
        # "none" is what it honors; the kwarg stays for servers that read the template flag.
        self.extra_body: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": thinking}}
        if not thinking:
            self.extra_body["reasoning_effort"] = "none"

    def _generate(self, messages: list[dict[str, str]]) -> str:
        response = self.client.chat.completions.create(
            model=self.model, messages=messages, temperature=0.0, extra_body=self.extra_body,
        )
        return response.choices[0].message.content or ""
