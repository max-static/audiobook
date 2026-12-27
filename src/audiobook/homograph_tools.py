"""Maintain the curated homograph lexicon (`data/homographs.yaml`).

    uv run audiobook-homographs check              # validate + cross-check stresses vs RUAccent
    uv run audiobook-homographs scan book.txt      # curated hits + uncurated RUAccent candidates

RUAccent's dictionary is only a *source* here: at runtime it flagged ordinary words and the
LLM broke them. It is still a good second opinion on where the stress falls.
"""

from __future__ import annotations

import collections
import gzip
import json
import re
from pathlib import Path

import click

from .homographs import VOWELS, Lexicon, display, load_lexicon

RuDictionary = dict[str, list[str]]  # lowercase form -> stressed variants in '+' notation


def _to_plus(variant: str) -> str:
    """'за́мок' / 'за+мок' / 'з+амок' -> 'з+амок' (plus before the stressed vowel)."""
    variant = variant.strip().lower()
    if "́" in variant:  # acute after the vowel -> plus before it
        variant = re.sub(r"(.)́", r"+\1", variant)
    # some sources put '+' after the vowel: normalize 'за+мок' (a before +) -> 'з+амок'
    variant = re.sub(rf"([{VOWELS}])\+(?![{VOWELS}])", r"+\1", variant)
    return variant


def parse_ruaccent(raw: object) -> RuDictionary:
    """Accept {word: [variants]} or {word: "v1,v2"}; keep entries with >= 2 valid variants."""
    if not isinstance(raw, dict):
        raise TypeError(f"unexpected homograph dictionary type: {type(raw).__name__}")
    result: RuDictionary = {}
    for word, variants in raw.items():
        if isinstance(variants, str):
            variants = re.split(r"[,;|]", variants)
        elif isinstance(variants, dict):
            variants = list(variants)
        if not isinstance(variants, (list, tuple)):
            continue
        key = word.lower()
        clean = []
        for v in variants:
            if not isinstance(v, str):
                continue
            v = _to_plus(v)
            if v.replace("+", "") == key and v.count("+") <= 1 and v not in clean:
                clean.append(v)
        if len(clean) >= 2:
            result[key] = clean
    if not result:
        sample = list(raw.items())[:3]
        raise ValueError(f"no usable homograph entries; sample of raw data: {sample!r}")
    return result


def load_ruaccent() -> RuDictionary:
    """RUAccent omographs from the stressonnx model bundle (downloaded to the HF cache)."""
    from stressonnx.download import _download_files  # private API, pinned via stressonnx

    path = _download_files("ru_ruaccent", ["dictionary/omographs.json.gz"])[
        "dictionary/omographs.json.gz"]
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return parse_ruaccent(json.load(fh))


def crosscheck(lexicon: Lexicon, ruaccent: RuDictionary) -> list[str]:
    """Problems where our stresses disagree with RUAccent (a hint, not proof: verify by ear)."""
    problems = []
    for form, options in sorted(lexicon.items()):
        ours = {o.stressed for o in options}
        if form not in ruaccent:
            problems.append(f"{form}: not a homograph in RUAccent (ours: "
                            f"{', '.join(sorted(map(display, ours)))})")
        elif extra := ours - set(ruaccent[form]):
            problems.append(f"{form}: {', '.join(sorted(map(display, extra)))} not in RUAccent's "
                            f"{', '.join(map(display, ruaccent[form]))}")
    return problems


@click.group()
def main() -> None:
    """Maintain the curated homograph lexicon."""


@main.command()
@click.option("--lexicon", "lexicon_path", type=click.Path(exists=True, path_type=Path),
              help="Default: the packaged data/homographs.yaml")
def check(lexicon_path: Path | None) -> None:
    """Validate the lexicon and cross-check its stresses against RUAccent."""
    lexicon = load_lexicon(lexicon_path)
    clusters = {o.cluster for opts in lexicon.values() for o in opts}
    click.echo(f"ok: {len(clusters)} clusters, {len(lexicon)} ambiguous forms")
    problems = crosscheck(lexicon, load_ruaccent())
    for p in problems:
        click.echo(f"  ? {p}")
    click.echo(f"{len(problems)} disagreements with RUAccent")


@main.command()
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--lexicon", "lexicon_path", type=click.Path(exists=True, path_type=Path))
@click.option("-n", "--top", default=60, show_default=True, help="Candidates to list.")
def scan(source: Path, lexicon_path: Path | None, top: int) -> None:
    """Count curated homographs in a text, and list frequent uncurated RUAccent ones."""
    lexicon = load_lexicon(lexicon_path)
    words = collections.Counter(w.lower() for w in re.findall(r"[А-Яа-яЁё]+",
                                                              source.read_text("utf-8")))
    total = sum(words.values())
    curated = {w: n for w, n in words.items() if w in lexicon}
    click.echo(f"{total} words; curated homographs: {sum(curated.values())} occurrences")
    for w, n in sorted(curated.items(), key=lambda x: -x[1]):
        click.echo(f"  {n:5d}  {w}  ({' / '.join(display(o.stressed) for o in lexicon[w])})")
    ruaccent = load_ruaccent()
    other = sorted(((w, n) for w, n in words.items() if w in ruaccent and w not in lexicon),
                   key=lambda x: -x[1])
    click.echo(f"uncurated RUAccent homographs: {sum(n for _, n in other)} occurrences; "
               f"top {top} (add only if both readings are plausible here):")
    for w, n in other[:top]:
        click.echo(f"  {n:5d}  {w}  ({' / '.join(map(display, ruaccent[w]))})")
