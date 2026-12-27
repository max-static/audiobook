"""Prepare a text for TTS:  normalize (LLM)  ->  homograph stress (curated lexicon + LLM).

`prepare_text_file` is what `uv run audiobook-prep FILE` runs (cli.py):
    story.prepared.txt          feed this to TTS; edit freely
    story.prepared.review.md    every change and every stress decision

'+' before a vowel marks stress; engines render it as caps (Qwen3) or keep it (Silero).
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from .errors import Note
from .homographs import HomographResult, Lexicon, display, resolve
from .llm import DEFAULT_MLX_MODEL, LLM, MlxLLM, ServerLLM
from .normalize import Change, check_expansion, diff_words, normalize
from .progress import SILENT, Progress
from .textprep import split_paragraphs

# No base URL: the LLM runs in this process (mlx-lm). A URL (LM Studio: http://localhost:1234/v1)
# sends prep to that OpenAI-compatible server instead; --model is then the server's model name.
DEFAULT_BASE_URL = os.environ.get("AUDIOBOOK_LLM_BASE_URL") or None
DEFAULT_MODEL = os.environ.get("AUDIOBOOK_LLM_MODEL", DEFAULT_MLX_MODEL)


@dataclass
class Prepared:
    original: str
    normalized: str
    changes: list[Change]
    problems: list[str]  # check_expansion: wrong values, в. -> год, "одна тысяча", "с второй"
    homographs: HomographResult

    @property
    def text(self) -> str:
        return self.homographs.text

    @property
    def needs_attention(self) -> bool:
        return (any(not c.explained for c in self.changes) or bool(self.problems)
                or bool(self.homographs.unresolved))


def prepare_paragraph(paragraph: str, complete, lexicon: Lexicon) -> Prepared:
    """Normalize, value-check, then resolve homographs. `complete` is `LLM.complete`."""
    normalized = normalize(paragraph, complete)
    homographs = (resolve(normalized, lexicon, complete) if lexicon
                  else HomographResult(normalized))
    problems = [p.message for p in check_expansion(paragraph, normalized)]
    return Prepared(paragraph, normalized, diff_words(paragraph, normalized), problems,
                    homographs)


def make_llm(base_url: str | None, model: str, thinking: bool, cache_path: Path | None) -> LLM:
    if base_url:
        return ServerLLM(base_url, model, thinking, cache_path)
    return MlxLLM(model, thinking, cache_path)


def prepared_header(source_name: str, model: str) -> str:
    return (f"# Prepared from {source_name} by audiobook-prep ({model}).\n"
            "# '+' before a vowel = stress. Edit freely; this file is what gets narrated.\n\n")


def write_prepared(items: list[Prepared], output: Path, source_name: str, model: str) -> Path:
    """Write <output> (what gets narrated) and its .review.md; return the review path."""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(prepared_header(source_name, model)
                      + "\n\n".join(p.text for p in items) + "\n", encoding="utf-8")
    return write_review(items, output, source_name)


def write_review(items: list[Prepared], output: Path, source_name: str) -> Path:
    review = output.with_suffix(".review.md")
    review.write_text(_review(items, source_name), encoding="utf-8")
    return review


def source_sha(text: str) -> str:
    """What a prepared file was made from (recorded in the project manifest)."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def retire_prepared(prepared: Path, recorded_sha: str | None, sha: str,
                    reprep: bool) -> tuple[bool, Note | None]:
    """Is prep needed? If an old prepared file is in the way, move it to .bak (never silently
    drop the user's edits). Returns (needed, note for the user)."""
    if not prepared.exists():
        return True, None
    if recorded_sha == sha and not reprep:
        return False, None
    backup = prepared.with_suffix(".txt.bak")
    prepared.replace(backup)
    why = "source changed" if recorded_sha != sha else "--reprep"
    return True, Note("reprepared", f"{why}, re-prepared; your old version: {backup}",
                      {"reason": "source_changed" if recorded_sha != sha else "reprep",
                       "backup": str(backup)})


def _review(items: list[Prepared], source_name: str) -> str:
    lines = [f"# Review: {source_name}", "",
             ("✓ = edit explained by a number/abbreviation. ⚠ = edit not explained by one (the "
              "LLM may have changed your text), a number whose value or wording looks wrong, or "
              "a homograph the LLM did not resolve."), ""]
    for i, p in enumerate(items, 1):
        lines += [f"## {i}{' ⚠' if p.needs_attention else ''}", "",
                  f"- before: {p.original}", f"- after:  {p.text}"]
        lines += [f"  - ⚠ {problem}" for problem in p.problems]
        for c in p.changes:
            lines.append(f"  - {'✓' if c.explained else '⚠'} `{c.before}` → `{c.after}`")
        for d in p.homographs.decisions:
            others = "; ".join(f"{display(o.stressed)} = {o.gloss}"
                               for o in d.options if o is not d.chosen)
            if d.chosen:
                lines.append(f"  - stress: **{display(d.chosen.stressed)}** = {d.chosen.gloss} "
                             f"(not: {others})")
            else:
                lines.append(f"  - ⚠ stress unresolved: {d.word} (options: {others})")
        lines.append("")
    return "\n".join(lines)


def prepare_text_file(source: Path, output: Path, llm: LLM, lexicon: Lexicon, model: str,
                      progress: Progress = SILENT) -> tuple[list[Prepared], Path]:
    """Prepare a whole text file (paragraphs) -> output + review. Returns items, review path."""
    paragraphs = split_paragraphs(source.read_text(encoding="utf-8"))
    items = [prepare_paragraph(paragraph, llm.complete, lexicon)
             for paragraph in progress.track("prep", paragraphs, "preparing")]
    return items, write_prepared(items, output, source.name, model)
