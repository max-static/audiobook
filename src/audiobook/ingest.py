"""Source document -> book: title, author, chapters of plain paragraphs.

DOCX (headings from paragraph styles), Markdown ('#' headings) and plain text. Chapters
split at the *top* heading level the document uses; lower headings stay inside the chapter
as their own paragraphs. Headings are never glued to the following text: in `ru_test.txt` a
glued heading made the prep LLM "fix" the grammar across it.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

_WS = re.compile(r"\s+")
_HEADING_STYLE = re.compile(r"^(?:heading|заголовок)\s*(\d)", re.IGNORECASE)
_TITLE_STYLE = re.compile(r"^(?:title|название|заголовок)$", re.IGNORECASE)
_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


@dataclass
class Chapter:
    title: str | None
    paragraphs: list[str] = field(default_factory=list)

    @property
    def narrated(self) -> list[str]:
        """What is read aloud: the title, then the paragraphs."""
        return ([self.title] if self.title else []) + self.paragraphs


@dataclass
class Book:
    title: str
    author: str | None
    chapters: list[Chapter]

    @property
    def text(self) -> str:
        return "\n".join(p for c in self.chapters for p in c.narrated)


@dataclass
class _Block:
    text: str
    level: int | None  # heading level (0 = document title), None = body text


def _clean(text: str) -> str:
    return _WS.sub(" ", text.replace("­", "")).strip()  # soft hyphens, line breaks


def _to_book(blocks: list[_Block], fallback_title: str, author: str | None,
             title: str | None) -> Book:
    blocks = [b for b in blocks if b.text]
    if blocks and blocks[0].level == 0:  # "Title" style paragraph names the book
        title = title or blocks[0].text
        blocks = blocks[1:]
    levels = [b.level for b in blocks if b.level]
    top = min(levels) if levels else None
    chapters: list[Chapter] = []
    for b in blocks:
        if b.level == top and top is not None:
            chapters.append(Chapter(b.text))
            continue
        if not chapters:  # text before the first heading: an untitled opening chapter
            chapters.append(Chapter(None))
        chapters[-1].paragraphs.append(b.text)
    chapters = [c for c in chapters if c.paragraphs or c.title]
    return Book(title or fallback_title, author, chapters)


def read_docx(path: Path) -> Book:
    import docx  # python-docx

    document = docx.Document(str(path))
    blocks = []
    for p in document.paragraphs:
        style = p.style.name if p.style is not None else ""
        level = None
        if m := _HEADING_STYLE.match(style):
            level = int(m.group(1))
        elif _TITLE_STYLE.match(style):
            level = 0
        blocks.append(_Block(_clean(p.text), level))
    if document.tables:
        log.warning("%s: %d table(s) ignored", path.name, len(document.tables))
    props = document.core_properties
    return _to_book(blocks, path.stem, props.author or None, props.title or None)


def read_markdown(path: Path) -> Book:
    blocks, buffer = [], []

    def flush() -> None:
        if buffer:
            blocks.append(_Block(_clean(" ".join(buffer)), None))
            buffer.clear()

    for line in path.read_text(encoding="utf-8").splitlines():
        if m := _MD_HEADING.match(line):
            flush()
            blocks.append(_Block(_clean(m.group(2)), len(m.group(1))))
        elif not line.strip():
            flush()
        else:
            buffer.append(line)
    flush()
    return _to_book(blocks, path.stem, None, None)


def read_text(path: Path) -> Book:
    """Blank lines separate paragraphs; without any blank line, every line is a paragraph."""
    text = path.read_text(encoding="utf-8")
    parts = re.split(r"\n\s*\n", text) if re.search(r"\n\s*\n", text) else text.splitlines()
    return _to_book([_Block(_clean(p), None) for p in parts], path.stem, None, None)


SOURCE_SUFFIXES = (".docx", ".md", ".markdown", ".txt")


def ingest(path: Path, fallback_title: str | None = None) -> Book:
    """`fallback_title` names the book when the document doesn't (default: the file stem)."""
    suffix = path.suffix.lower()
    if suffix == ".docx":
        book = read_docx(path)
    elif suffix in (".md", ".markdown"):
        book = read_markdown(path)
    elif suffix == ".txt":
        book = read_text(path)
    else:
        raise ValueError(f"unsupported source format: {path.suffix} (docx, md, txt)")
    if fallback_title and book.title == path.stem:
        book.title = fallback_title
    return book


def detect_lang(text: str) -> str:
    """'ru' or 'en' by script; books are never mixed (CLAUDE.md)."""
    cyrillic = len(re.findall(r"[А-Яа-яЁё]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return "ru" if cyrillic >= latin else "en"
